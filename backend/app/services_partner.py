"""合作机构预拨与核销领域服务。

核心约定（本平台选定 **定额补足法**）：
- 既有基金付款是预拨的真实转出：预拨只产生一笔基金付款（kind=advance），
  费用核销只解释这笔钱被怎样使用，不再扣一次基金余额，也不把「核销通过」
  伪作第二笔银行支付。
- 每次核销后把合作方手持未核销预拨补到批准的定额（未核销上限），
  同时受剩余已批准总额约束；合作方未交证据（未核销不降）就不能继续取款。
- 两条硬上限（原子条件更新守卫，并发不突破）：
    未核销预拨 = 已拨 - 已核销 - 已退回 ≤ 未核销上限
    净已拨     = 已拨 - 已退回           ≤ 已批准总额
- 合作方不自行垫资：登记真实支出不得超过其在手预拨金。
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from .models import (
    Advance, Fund, FundShare, PartnerAgreement, PartnerExpense, PartnerPlan,
    PartnerReturn, Payment, Project, SimBankRecord, User, Voucher,
    VoucherApplication,
)
from .services import BizError, _gen_payment_no, write_log

# 费用仍占用合作方在手现金的状态（钱在供应商处或我方手上未结清）
CASHOUT_STATUSES = ("reported", "verified", "returned")


def _guarded_update(db: Session, stmt, err_msg: str, code: str) -> None:
    """执行原子条件更新：rowcount≠1 说明额度/状态守卫不满足；SQLite 写锁
    冲突（并发演练）同样回滚并转为业务拒绝，绝不放行突破上限。"""
    try:
        res = db.execute(stmt)
    except OperationalError as e:
        db.rollback()
        raise BizError(f"并发写冲突，请重试：{err_msg}", code="lock_busy") from e
    if res.rowcount != 1:
        db.rollback()
        raise BizError(err_msg, code=code)


# ---------------------------------------------------------------- 头寸
def spent_cashout(db: Session, agreement_id: int) -> int:
    """合作方已真实花出去的合计（实支待核 + 已核销 + 被退回未结清）。"""
    return int(db.scalar(
        select(func.coalesce(func.sum(PartnerExpense.amount_cents), 0)).where(
            PartnerExpense.agreement_id == agreement_id,
            PartnerExpense.status.in_(CASHOUT_STATUSES),
        )
    ) or 0)


def agreement_position(db: Session, agreement: PartnerAgreement) -> dict:
    """合作方资金去向一页看清：已拨 / 已实支 / 已核销 / 伙伴闲置 / 未核销敞口。

    未核销预拨是「上限约束的敞口」，不是损失：最高未核销 120 不等于已损失 120。
    """
    spent = spent_cashout(db, agreement.id)
    advanced = agreement.advanced_cents
    returned = agreement.returned_cents
    verified = agreement.verified_cents
    unverified = advanced - verified - returned          # 未核销敞口
    idle = advanced - returned - spent                    # 伙伴在手未用（闲置）
    remaining_approved = agreement.approved_total_cents - (advanced - returned)
    pending_verify = int(db.scalar(
        select(func.coalesce(func.sum(PartnerExpense.amount_cents), 0)).where(
            PartnerExpense.agreement_id == agreement.id,
            PartnerExpense.status == "reported",
        )
    ) or 0)
    returned_open = int(db.scalar(
        select(func.coalesce(func.sum(PartnerExpense.amount_cents), 0)).where(
            PartnerExpense.agreement_id == agreement.id,
            PartnerExpense.status == "returned",
        )
    ) or 0)
    return {
        "agreement_id": agreement.id,
        "status": agreement.status,
        "approved_total_cents": agreement.approved_total_cents,
        "unverified_limit_cents": agreement.unverified_limit_cents,
        "advanced_cents": advanced,                # 已拨（成功转出）
        "inflight_cents": agreement.inflight_cents,  # 在途指令
        "spent_cents": spent,                      # 已实支
        "verified_cents": verified,                # 已核销
        "returned_cents": returned,                # 合作方已退回
        "pending_verify_cents": pending_verify,    # 实支待核
        "returned_open_cents": returned_open,      # 被退回待结清
        "idle_cents": idle,                        # 伙伴闲置（在手未用）
        "unverified_cents": unverified,            # 未核销预拨敞口（≤上限，非损失）
        "remaining_approved_cents": remaining_approved,
        "quote_cents": advance_quote(agreement),
    }


def advance_quote(agreement: PartnerAgreement) -> int:
    """定额补足法建议拨付额：补到未核销上限，但不超过剩余已批准总额。

    有在途指令或协议非 active 时建议为 0（先凭原号查清 / 已停止新预拨）。
    """
    if agreement.status != "active" or agreement.inflight_cents > 0:
        return 0
    unverified = (agreement.advanced_cents - agreement.verified_cents
                  - agreement.returned_cents)
    headroom_limit = agreement.unverified_limit_cents - unverified
    headroom_total = (agreement.approved_total_cents
                      - (agreement.advanced_cents - agreement.returned_cents))
    return max(0, min(headroom_limit, headroom_total))


# ---------------------------------------------------------------- 基金承接
def _eligible_funds(db: Session, agreement: PartnerAgreement) -> list[Fund]:
    """逐只独立判定：项目一致、用途覆盖、币种一致、有效期覆盖活动全程、未冻结、有可用。"""
    funds = list(db.scalars(
        select(Fund).where(Fund.project_id == agreement.project_id).order_by(Fund.id)))
    out = []
    for f in funds:
        if f.frozen_cents > 0:
            continue
        if f.currency != "CNY":
            continue
        if agreement.purpose_code not in f.purpose_codes:
            continue
        if not (f.valid_from <= agreement.activity_start
                and f.valid_to >= agreement.activity_end):
            continue
        if f.usable_cents <= 0:
            continue
        out.append(f)
    return out


def fund_snapshot(db: Session, agreement: PartnerAgreement) -> list[dict]:
    """预拨承接预览：每只基金是否合格及原因（不合格不得参与，不能用总余额掩盖）。"""
    funds = list(db.scalars(
        select(Fund).where(Fund.project_id == agreement.project_id).order_by(Fund.id)))
    rows = []
    for f in funds:
        reason = ""
        if f.frozen_cents > 0:
            reason = "基金已冻结"
        elif f.currency != "CNY":
            reason = f"币种不一致（{f.currency}）"
        elif agreement.purpose_code not in f.purpose_codes:
            reason = f"用途 {agreement.purpose_code} 不在捐方声明范围 {f.purpose_codes} 内"
        elif not (f.valid_from <= agreement.activity_start
                  and f.valid_to >= agreement.activity_end):
            reason = (f"有效期 {f.valid_from}~{f.valid_to} 未覆盖活动期 "
                      f"{agreement.activity_start}~{agreement.activity_end}")
        elif f.usable_cents <= 0:
            reason = "可用余额为 0"
        rows.append({
            "fund_id": f.id, "usable_cents": f.usable_cents,
            "purpose_codes": f.purpose_codes, "eligible": reason == "",
            "ineligible_reason": reason,
        })
    return rows


# ---------------------------------------------------------------- 预拨
def create_advance(db: Session, agreement: PartnerAgreement, actor: User,
                   sim_outcome: str, amount_cents: int | None = None) -> Advance:
    """发起一笔预拨：原子额度守卫 + 基金份额一次锁齐 + 生成付款单（真实转出）。"""
    if sim_outcome not in ("success", "failed", "unknown"):
        raise BizError("模拟结果只能是 success / failed / unknown")
    project = db.get(Project, agreement.project_id)
    if project.status != "active":
        raise BizError(f"项目状态 {project.status}，不得新发起预拨")
    if agreement.status != "active":
        raise BizError(f"协议状态 {agreement.status}：已停止新预拨，请先核清未核销余额")

    quote = advance_quote(agreement)
    amount = quote if amount_cents is None else amount_cents
    if amount <= 0:
        raise BizError("当前无可拨额度（未核销上限或批准总额已用尽，须先核销或退回）")
    if amount > quote:
        raise BizError(
            f"拨付 {amount} 分超过建议额度 {quote} 分：受未核销上限 "
            f"{agreement.unverified_limit_cents} 分与剩余已批准总额约束，"
            "合作方未交证据不能继续无限取款")

    # 原子守卫：单一在途 + 未核销上限 + 剩余已批准总额（并发安全）
    _guarded_update(
        db,
        update(PartnerAgreement)
        .where(
            PartnerAgreement.id == agreement.id,
            PartnerAgreement.status == "active",
            PartnerAgreement.inflight_cents == 0,
            PartnerAgreement.advanced_cents - PartnerAgreement.returned_cents + amount
            <= PartnerAgreement.approved_total_cents,
            PartnerAgreement.advanced_cents - PartnerAgreement.verified_cents
            - PartnerAgreement.returned_cents + amount
            <= PartnerAgreement.unverified_limit_cents,
        )
        .values(inflight_cents=PartnerAgreement.inflight_cents + amount),
        "额度守卫拒绝：存在在途预拨指令（未知付款先查原号，不当失败再拨），"
        "或将突破未核销上限/已批准总额",
        code="limit_guard",
    )

    # 基金份额一次锁齐（greedy 按基金创建顺序；不合格基金不得参与）
    funds = _eligible_funds(db, agreement)
    shares: list[dict] = []
    remaining = amount
    for f in funds:
        if remaining <= 0:
            break
        take = min(f.usable_cents, remaining)
        shares.append({"fund": f, "amount": take})
        remaining -= take
    if remaining > 0:
        db.rollback()
        eligible_total = sum(f.usable_cents for f in funds)
        raise BizError(
            f"合格基金可用合计 {eligible_total} 分，不足本次预拨 {amount} 分；"
            "不合格基金不得参与，不能用总余额掩盖用途限制")

    payment = Payment(
        payment_no=_gen_payment_no(),
        kind="advance",
        expense_id=None,
        amount_cents=amount,
        currency="CNY",
        payee=agreement.partner.display_name,
        status="processing",
    )
    db.add(payment)
    db.flush()
    for s in shares:
        fund = s["fund"]
        fund.usable_cents -= s["amount"]
        fund.reserved_cents += s["amount"]
        db.add(FundShare(
            expense_id=None, payment_id=payment.id, fund_id=fund.id,
            amount_cents=s["amount"], status="reserved",
        ))
    db.add(SimBankRecord(
        ref_no=payment.payment_no, record_type="payment",
        amount_cents=amount, declared_outcome=sim_outcome,
        note="财务发起合作机构预拨时预置",
    ))
    advance = Advance(agreement_id=agreement.id, payment_id=payment.id,
                      amount_cents=amount)
    db.add(advance)
    write_log(db, actor.id, "advance_create", {
        "agreement_id": agreement.id, "payment_no": payment.payment_no,
        "amount_cents": amount, "sim_outcome": sim_outcome,
        "shares": [{"fund_id": s["fund"].id, "amount_cents": s["amount"]}
                   for s in shares],
    })
    db.flush()
    db.refresh(agreement)
    return advance


# ---------------------------------------------------------------- 凭证
def register_voucher(db: Session, partner: User, voucher_no: str, issuer: str,
                     total_amount_cents: int, issued_date: dt.date,
                     note: str = "") -> Voucher:
    if total_amount_cents <= 0:
        raise BizError("凭证金额必须为正")
    if db.scalar(select(Voucher).where(Voucher.voucher_no == voucher_no)):
        raise BizError(f"凭证号 {voucher_no} 已登记（同一凭证不得重复开立）")
    voucher = Voucher(
        voucher_no=voucher_no, partner_id=partner.id, issuer=issuer,
        total_amount_cents=total_amount_cents, issued_date=issued_date, note=note,
    )
    db.add(voucher)
    write_log(db, partner.id, "voucher_register", {
        "voucher_no": voucher_no, "total_amount_cents": total_amount_cents})
    db.flush()
    return voucher


def _apply_voucher(db: Session, voucher: Voucher, expense_id: int,
                   amount_cents: int) -> VoucherApplication:
    """原子占用凭证可用余额：同一凭证已核销/占用部分不得再拿来填单。"""
    if amount_cents <= 0:
        raise BizError("凭证使用金额必须为正")
    _guarded_update(
        db,
        update(Voucher)
        .where(Voucher.id == voucher.id,
               Voucher.used_cents + amount_cents <= Voucher.total_amount_cents)
        .values(used_cents=Voucher.used_cents + amount_cents),
        f"凭证 {voucher.voucher_no} 可用余额仅 "
        f"{voucher.total_amount_cents - voucher.used_cents} 分，"
        f"无法再占用 {amount_cents} 分（已核销/已占用部分不得重复使用）",
        code="voucher_guard",
    )
    app = VoucherApplication(voucher_id=voucher.id, expense_id=expense_id,
                             amount_cents=amount_cents, status="applied")
    db.add(app)
    db.flush()
    return app


def voucher_coverage(db: Session, expense_id: int) -> int:
    return int(db.scalar(
        select(func.coalesce(func.sum(VoucherApplication.amount_cents), 0)).where(
            VoucherApplication.expense_id == expense_id,
            VoucherApplication.status == "applied",
        )
    ) or 0)


# ---------------------------------------------------------------- 合作方支出
def register_expense(db: Session, agreement: PartnerAgreement, partner: User,
                     *, purpose_code: str, amount_cents: int,
                     spent_date: dt.date, payee: str, note: str = "",
                     plan_id: int | None = None,
                     replaces_id: int | None = None,
                     voucher_apps: list[dict] | None = None) -> PartnerExpense:
    """合作方登记真实支出：不垫资、用途限定、凭证占用原子守卫。"""
    if agreement.status == "closed":
        raise BizError("合作已终止结清，不能再登记支出")
    if amount_cents <= 0:
        raise BizError("支出金额必须为正")
    if purpose_code != agreement.purpose_code:
        raise BizError(
            f"用途 {purpose_code} 与协议批准用途 {agreement.purpose_code} 不一致")

    plan = None
    if plan_id is not None:
        plan = db.get(PartnerPlan, plan_id)
        if plan is None or plan.agreement_id != agreement.id:
            raise BizError("支付计划不存在或不属于本协议")
        if plan.status == "cancelled":
            raise BizError("该支付计划已取消，不能再登记支出（钱已拨的余额须核清）")

    replaces = None
    if replaces_id is not None:
        replaces = db.get(PartnerExpense, replaces_id)
        if (replaces is None or replaces.agreement_id != agreement.id
                or replaces.status != "returned"):
            raise BizError("被替代费用不存在或不处于「已退回待处理」状态")

    # 不垫资红线：登记后累计实支不得超过在手预拨金（替代旧费用时旧额不再占用）
    spent = spent_cashout(db, agreement.id)
    if replaces is not None:
        spent -= replaces.amount_cents
    cash_in_hand = agreement.advanced_cents - agreement.returned_cents - spent
    if amount_cents > cash_in_hand:
        raise BizError(
            f"登记后累计实支将超过合作方在手预拨金 {cash_in_hand} 分；"
            "本平台预拨先行，不允许合作方自行垫资")

    expense = PartnerExpense(
        agreement_id=agreement.id, plan_id=plan.id if plan else None,
        purpose_code=purpose_code, amount_cents=amount_cents,
        spent_date=spent_date, payee=payee, note=note,
        replaces_id=replaces.id if replaces else None,
        status="reported",
    )
    db.add(expense)
    db.flush()

    covered = 0
    for app in voucher_apps or []:
        voucher = db.scalar(select(Voucher).where(
            Voucher.voucher_no == app["voucher_no"]))
        if voucher is None or voucher.partner_id != partner.id:
            db.rollback()
            raise BizError(f"凭证 {app['voucher_no']} 不存在或不属于本合作机构")
        _apply_voucher(db, voucher, expense.id, int(app["amount_cents"]))
        covered += int(app["amount_cents"])
    if covered > amount_cents:
        db.rollback()
        raise BizError("凭证占用合计超过支出金额")

    write_log(db, partner.id, "partner_expense_register", {
        "agreement_id": agreement.id, "expense_id": expense.id,
        "amount_cents": amount_cents, "voucher_covered_cents": covered,
        "voucher_pending": covered < amount_cents,
        "replaces_id": replaces_id,
    })
    db.flush()
    db.refresh(agreement)
    return expense


def supplement_expense(db: Session, expense: PartnerExpense, partner: User,
                       voucher_apps: list[dict]) -> PartnerExpense:
    """补证：给被退回/待核费用追加凭证占用（保实支待核，不自动当合规或零）。"""
    if expense.status not in ("reported", "returned"):
        raise BizError(f"费用状态 {expense.status} 不可补证")
    covered = voucher_coverage(db, expense.id)
    for app in voucher_apps:
        voucher = db.scalar(select(Voucher).where(
            Voucher.voucher_no == app["voucher_no"]))
        if voucher is None or voucher.partner_id != partner.id:
            db.rollback()
            raise BizError(f"凭证 {app['voucher_no']} 不存在或不属于本合作机构")
        _apply_voucher(db, voucher, expense.id, int(app["amount_cents"]))
        covered += int(app["amount_cents"])
    if covered > expense.amount_cents:
        db.rollback()
        raise BizError("凭证占用合计超过支出金额")
    write_log(db, partner.id, "partner_expense_supplement", {
        "expense_id": expense.id, "covered_cents": covered})
    db.flush()
    return expense


def resubmit_expense(db: Session, expense: PartnerExpense, partner: User) -> PartnerExpense:
    """补证后重新送核：仅「已退回待处理」可重送。"""
    if expense.status != "returned":
        raise BizError("仅被退回的费用可补证后重新送核")
    expense.status = "reported"
    expense.review_note = ""
    write_log(db, partner.id, "partner_expense_resubmit", {"expense_id": expense.id})
    db.flush()
    return expense


# ---------------------------------------------------------------- 核销
def verify_expense(db: Session, expense: PartnerExpense, actor: User) -> PartnerExpense:
    """核销通过：只解释预拨金被怎样使用——不动基金余额、不产生第二笔付款。

    系统硬校验：用途与协议一致、凭证覆盖足额（原凭证身份逐张可查）、
    已核销累计不得超过净已拨。期间与金额是否超计划由核销员人工判断。
    """
    if expense.status != "reported":
        raise BizError(f"费用状态 {expense.status} 不可核销（须为实支待核）")
    agreement = db.get(PartnerAgreement, expense.agreement_id)
    if agreement.status == "closed":
        raise BizError("合作已终止结清，不能再核销")
    if expense.purpose_code != agreement.purpose_code:
        raise BizError("用途与协议批准用途不一致，不得核销")

    covered = voucher_coverage(db, expense.id)
    if covered < expense.amount_cents:
        raise BizError(
            f"凭证未齐：已覆盖 {covered} 分 < 支出 {expense.amount_cents} 分；"
            "付款给供应商但凭证待补的，保实支待核，不自动当合规或零")
    if covered > expense.amount_cents:
        raise BizError("凭证覆盖超过支出金额，请先调整占用行")

    # 原子守卫：已核销累计 ≤ 净已拨（核销只解释已拨的钱）
    _guarded_update(
        db,
        update(PartnerAgreement)
        .where(PartnerAgreement.id == agreement.id,
               PartnerAgreement.verified_cents + expense.amount_cents
               <= PartnerAgreement.advanced_cents - PartnerAgreement.returned_cents)
        .values(verified_cents=PartnerAgreement.verified_cents + expense.amount_cents),
        "已核销累计不得超过净已拨预拨金",
        code="verify_guard",
    )

    apps = list(db.scalars(select(VoucherApplication).where(
        VoucherApplication.expense_id == expense.id,
        VoucherApplication.status == "applied")))
    for app in apps:
        app.status = "consumed"   # 永久消耗：该凭证此部分不得再用于任何活动

    expense.status = "verified"
    expense.verifier_id = actor.id
    expense.reviewed_at = dt.datetime.now()

    # 换合格支出：新费用核销通过，被替代的旧费用结清
    if expense.replaces_id is not None:
        old = db.get(PartnerExpense, expense.replaces_id)
        if old is not None and old.status == "returned":
            old.status = "replaced"
            old.review_note = (old.review_note + f"｜已由费用 #{expense.id} 替代结清").strip("｜")

    write_log(db, actor.id, "partner_expense_verify", {
        "expense_id": expense.id, "amount_cents": expense.amount_cents,
        "note": "核销只解释预拨金用途，不再扣基金、不产生第二笔付款",
    })
    db.flush()
    db.refresh(agreement)
    return expense


def return_expense(db: Session, expense: PartnerExpense, actor: User,
                   note: str) -> PartnerExpense:
    """核销员退回：只撤其核销资格，不凭空收回已付给供应商的钱。

    凭证占用释放回可用余额；合作方须补证、换合格支出或退回款项后才能结清。
    """
    if expense.status not in ("reported", "verified"):
        raise BizError(f"费用状态 {expense.status} 不可退回")
    agreement = db.get(PartnerAgreement, expense.agreement_id)
    if expense.status == "verified":
        # 撤已核销：已核销累计原子扣回
        _guarded_update(
            db,
            update(PartnerAgreement)
            .where(PartnerAgreement.id == agreement.id,
                   PartnerAgreement.verified_cents >= expense.amount_cents)
            .values(verified_cents=PartnerAgreement.verified_cents
                    - expense.amount_cents),
            "已核销累计扣回失败",
            code="verify_guard",
        )
    apps = list(db.scalars(select(VoucherApplication).where(
        VoucherApplication.expense_id == expense.id,
        VoucherApplication.status.in_(["applied", "consumed"]))))
    for app in apps:
        app.status = "released"
        voucher = db.get(Voucher, app.voucher_id)
        voucher.used_cents -= app.amount_cents   # 占用释放回凭证可用余额

    expense.status = "returned"
    expense.verifier_id = actor.id
    expense.review_note = note
    expense.reviewed_at = dt.datetime.now()
    write_log(db, actor.id, "partner_expense_return", {
        "expense_id": expense.id, "note": note,
        "detail": "仅撤核销资格，未凭空收回已付供应商的钱；待补证/换合格支出/退回款项结清",
    })
    db.flush()
    db.refresh(agreement)
    return expense


# ---------------------------------------------------------------- 合作方退款
def declare_return(db: Session, agreement: PartnerAgreement, actor: User,
                   amount_cents: int, external_ref: str,
                   settles_expense_id: int | None = None) -> PartnerReturn:
    """合作方声明退款：金额不得超过在手现金；可指定结清某笔被退回费用。"""
    if agreement.status == "closed":
        raise BizError("合作已终止结清")
    if amount_cents <= 0:
        raise BizError("退款金额必须为正")
    if db.scalar(select(PartnerReturn).where(
            PartnerReturn.external_ref == external_ref)):
        raise BizError(f"流水号 {external_ref} 已声明过（重复声明幂等拦截）")

    settles = None
    if settles_expense_id is not None:
        settles = db.get(PartnerExpense, settles_expense_id)
        if (settles is None or settles.agreement_id != agreement.id
                or settles.status != "returned"):
            raise BizError("结清对象不存在或不处于「已退回待处理」状态")
        if settles.amount_cents != amount_cents:
            raise BizError(
                f"退回款项结清须与被退回费用等额（{settles.amount_cents} 分）")

    cash_in_hand = (agreement.advanced_cents - agreement.returned_cents
                    - spent_cashout(db, agreement.id))
    if settles is not None:
        # 退回款项结清：供应商先把该笔退回合作方，合作方才有钱退回我方
        cash_in_hand += settles.amount_cents
    if amount_cents > cash_in_hand:
        raise BizError(
            f"退款 {amount_cents} 分超过合作方在手预拨金 {cash_in_hand} 分")
    ret = PartnerReturn(
        agreement_id=agreement.id, amount_cents=amount_cents,
        external_ref=external_ref, status="declared",
        settles_expense_id=settles.id if settles else None,
    )
    db.add(ret)
    write_log(db, actor.id, "partner_return_declare", {
        "agreement_id": agreement.id, "amount_cents": amount_cents,
        "external_ref": external_ref,
        "settles_expense_id": settles_expense_id,
    })
    db.flush()
    return ret


def confirm_return(db: Session, ret: PartnerReturn, actor: User) -> PartnerReturn:
    """财务确认退款：须有真实银行到账（虚构银行端 refund 记录），
    并追原预拨资金来源逐份还原基金份额。"""
    if ret.status != "declared":
        raise BizError(f"退款状态 {ret.status}，仅待确认状态可办理")
    agreement = db.get(PartnerAgreement, ret.agreement_id)
    bank = db.scalar(select(SimBankRecord).where(
        SimBankRecord.ref_no == ret.external_ref,
        SimBankRecord.record_type == "refund"))
    if bank is None:
        raise BizError(
            f"银行端查无流水 {ret.external_ref} 的到账记录：每笔退回须有真实到账，"
            "请先在虚构银行端登记或凭原流水号再查")
    if bank.declared_outcome == "unknown":
        raise BizError("银行端对该流水暂未知：不能入账，凭原流水号再查，不当失败处理")
    if bank.declared_outcome == "failed":
        ret.status = "failed"
        ret.fail_reason = bank.note or "银行端明确失败"
        write_log(db, actor.id, "partner_return_failed", {
            "return_id": ret.id, "external_ref": ret.external_ref})
        db.flush()
        return ret
    if bank.amount_cents != ret.amount_cents:
        raise BizError(
            f"银行到账 {bank.amount_cents} 分与声明 {ret.amount_cents} 分不符，不得入账")

    # 原子守卫：累计退回 ≤ 未核销敞口（退回的是尚未核销解释的钱）
    _guarded_update(
        db,
        update(PartnerAgreement)
        .where(PartnerAgreement.id == agreement.id,
               PartnerAgreement.returned_cents + ret.amount_cents
               <= PartnerAgreement.advanced_cents - PartnerAgreement.verified_cents)
        .values(returned_cents=PartnerAgreement.returned_cents + ret.amount_cents),
        "累计退回不得超过未核销预拨余额",
        code="return_guard",
    )

    # 追原预拨资金来源：按时间顺序逐笔预拨付款的已付份额还原
    advance_payments = list(db.scalars(
        select(Payment)
        .join(Advance, Advance.payment_id == Payment.id)
        .where(Advance.agreement_id == agreement.id, Payment.status == "success")
        .order_by(Payment.id)))
    remaining = ret.amount_cents
    restore_lines = []
    for payment in advance_payments:
        if remaining <= 0:
            break
        shares = list(db.scalars(select(FundShare).where(
            FundShare.payment_id == payment.id,
            FundShare.status == "paid").order_by(FundShare.id)))
        for share in shares:
            if remaining <= 0:
                break
            cap = share.amount_cents - share.refunded_cents
            restore = min(cap, remaining)
            if restore <= 0:
                continue
            fund = db.get(Fund, share.fund_id)
            share.refunded_cents += restore
            fund.paid_cents -= restore
            fund.refunded_cents += restore
            if fund.frozen_cents > 0:
                fund.frozen_cents += restore
            else:
                fund.usable_cents += restore
            restore_lines.append({"fund_id": fund.id, "restore_cents": restore})
            remaining -= restore
    if remaining != 0:
        db.rollback()
        raise BizError("预拨资金来源还原失败：可还原份额不足，未变动任何余额")

    ret.status = "confirmed"
    ret.operator_id = actor.id
    ret.confirmed_at = dt.datetime.now()
    if ret.settles_expense_id is not None:
        settles = db.get(PartnerExpense, ret.settles_expense_id)
        if settles is not None and settles.status == "returned":
            settles.status = "settled"
            settles.review_note = (settles.review_note
                                   + f"｜已由退款 {ret.external_ref} 结清").strip("｜")
    write_log(db, actor.id, "partner_return_confirm", {
        "return_id": ret.id, "amount_cents": ret.amount_cents,
        "external_ref": ret.external_ref, "restore_lines": restore_lines,
    })
    db.flush()
    db.refresh(agreement)
    return ret


# ---------------------------------------------------------------- 终止合作
def terminate_agreement(db: Session, agreement: PartnerAgreement, actor: User,
                        responsible: str = "", deadline: str = "") -> dict:
    """终止合作：立即停止新预拨；查在途指令、伙伴未用款与未知退款。

    未核销余额必须登记责任人与截止说明；全部核清才真正结清。
    """
    if agreement.status == "closed":
        raise BizError("合作已终止结清，请勿重复操作")
    # 再次申请时缺省沿用已登记的责任人与截止说明
    responsible = responsible or agreement.terminate_responsible
    deadline = deadline or agreement.terminate_deadline

    blockers: list[str] = []
    if agreement.inflight_cents > 0:
        open_payment = db.scalar(
            select(Payment)
            .join(Advance, Advance.payment_id == Payment.id)
            .where(Advance.agreement_id == agreement.id,
                   Payment.status.in_(["processing", "unknown"])))
        no = open_payment.payment_no if open_payment else ""
        blockers.append(
            f"存在在途预拨指令 {no}（{agreement.inflight_cents} 分）："
            "未知付款先查原号，不得当失败再拨")

    unverified = (agreement.advanced_cents - agreement.verified_cents
                  - agreement.returned_cents)
    if unverified > 0:
        if not responsible or not deadline:
            raise BizError(
                f"尚有未核销预拨 {unverified} 分：终止须登记未核销责任人与截止说明")
        blockers.append(
            f"伙伴未用款/未核销 {unverified} 分：责任人 {responsible}，截止说明 {deadline}")

    declared = list(db.scalars(select(PartnerReturn).where(
        PartnerReturn.agreement_id == agreement.id,
        PartnerReturn.status == "declared")))
    for r in declared:
        blockers.append(
            f"关项时尚有未知退款：流水 {r.external_ref}（{r.amount_cents} 分）"
            "已声明未确认，须凭真实到账核清")

    agreement.terminate_responsible = responsible
    agreement.terminate_deadline = deadline
    if blockers:
        agreement.status = "terminating"   # 停止新预拨，保留待办
        write_log(db, actor.id, "agreement_terminate_request", {
            "agreement_id": agreement.id, "blockers": blockers})
        db.flush()
        return {"status": agreement.status, "finalized": False, "blockers": blockers}

    agreement.status = "closed"
    write_log(db, actor.id, "agreement_terminate_final", {
        "agreement_id": agreement.id})
    db.flush()
    return {"status": agreement.status, "finalized": True, "blockers": []}


# ---------------------------------------------------------------- 逐层对账
def reconciliation(db: Session, agreement: PartnerAgreement) -> dict:
    """基本基金账与合作方资金去向逐层对上：计数器 vs 逐笔明细 vs 基金份额。"""
    advances = list(db.scalars(select(Advance).where(
        Advance.agreement_id == agreement.id).order_by(Advance.id)))
    payments = {a.payment_id: db.get(Payment, a.payment_id) for a in advances}

    succ = sum(p.amount_cents for p in payments.values() if p.status == "success")
    inflight = sum(p.amount_cents for p in payments.values()
                   if p.status in ("processing", "unknown"))

    # 基金层：本协议全部预拨付款的已付份额净额（扣除已退回）
    share_rows = list(db.scalars(
        select(FundShare)
        .join(Payment, FundShare.payment_id == Payment.id)
        .join(Advance, Advance.payment_id == Payment.id)
        .where(Advance.agreement_id == agreement.id, FundShare.status == "paid")))
    fund_net: dict[int, int] = {}
    for s in share_rows:
        fund_net[s.fund_id] = fund_net.get(s.fund_id, 0) + s.amount_cents - s.refunded_cents
    fund_net_total = sum(fund_net.values())

    expenses = list(db.scalars(select(PartnerExpense).where(
        PartnerExpense.agreement_id == agreement.id).order_by(PartnerExpense.id)))
    by_status: dict[str, int] = {}
    for e in expenses:
        by_status[e.status] = by_status.get(e.status, 0) + e.amount_cents

    returns_confirmed = int(db.scalar(
        select(func.coalesce(func.sum(PartnerReturn.amount_cents), 0)).where(
            PartnerReturn.agreement_id == agreement.id,
            PartnerReturn.status == "confirmed")) or 0)

    a = agreement
    layers = [
        {
            "layer": "① 指令层：付款单 → 协议计数器",
            "balanced": succ == a.advanced_cents and inflight == a.inflight_cents,
            "detail": (f"成功预拨付款合计 {succ} = 已拨 {a.advanced_cents}；"
                       f"在途 {inflight} = 在途计数 {a.inflight_cents}"),
        },
        {
            "layer": "② 基金层：基金份额净额 → 净已拨",
            "balanced": fund_net_total == a.advanced_cents - a.returned_cents,
            "detail": (f"各基金已付净额合计 {fund_net_total} = "
                       f"已拨 {a.advanced_cents} - 已退回 {a.returned_cents}"),
        },
        {
            "layer": "③ 去向层：已核销 + 未核销 = 净已拨",
            "balanced": (a.verified_cents
                         + (a.advanced_cents - a.verified_cents - a.returned_cents)
                         == a.advanced_cents - a.returned_cents)
                        and by_status.get("verified", 0) == a.verified_cents,
            "detail": (f"已核销 {a.verified_cents}（明细 verified 费用合计 "
                       f"{by_status.get('verified', 0)}）+ 未核销 "
                       f"{a.advanced_cents - a.verified_cents - a.returned_cents} = "
                       f"净已拨 {a.advanced_cents - a.returned_cents}"),
        },
        {
            "layer": "④ 退款层：已确认退款 → 计数器",
            "balanced": returns_confirmed == a.returned_cents,
            "detail": f"已确认退款合计 {returns_confirmed} = 已退回 {a.returned_cents}",
        },
    ]
    return {
        "agreement_id": agreement.id,
        "all_balanced": all(x["balanced"] for x in layers),
        "layers": layers,
        "fund_net_by_fund": [
            {"fund_id": fid, "net_paid_cents": amt}
            for fid, amt in sorted(fund_net.items())
        ],
        "expense_by_status": by_status,
        "position": agreement_position(db, agreement),
    }
