"""领域服务：资格判定、承接协议、付款状态机、退回与守恒。

承接协议（本平台选定的方案）：多基金份额合付
- 每笔批准支出可由多只基金按份额合付，但每只参与基金必须【独立】满足该支出的
  全部用途条件（项目、币种、用途代码、服务日期在有效区间内、未被冻结）。
- 付款时一次锁齐全部份额；处理中/未知期间份额持续占用，不得重发新付款。
- 失败按份释放回可用；真实退回按原付款归属逐份还原，单份累计退回不超过原份额。
- 严禁跨用途放宽条件、严禁拆成虚假服务单。
"""
from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .models import (
    Advance, ArrivalNotice, AuditLog, Commitment, Expense, Fund, FundShare,
    PartnerAgreement, Payment, Project, Refund, SimBankRecord, User,
)

FUND_INVARIANT = "original_amount = usable + frozen + reserved + paid"


class BizError(Exception):
    def __init__(self, message: str, code: str = "biz_error"):
        super().__init__(message)
        self.message = message
        self.code = code


# ---------------------------------------------------------------- 审计
def write_log(db: Session, actor_id: int | None, action: str, detail: dict) -> None:
    log = AuditLog(actor_id=actor_id, action=action)
    log.detail = detail
    db.add(log)


# ---------------------------------------------------------------- 资格
def fund_eligibility(fund: Fund, expense: Expense) -> tuple[bool, str]:
    """单只基金对某笔支出的资格判定。条件逐项核对，不做跨基金合并放宽。"""
    if fund.frozen_cents > 0:
        return False, "基金已被捐方冻结，转人工协商，不得新承接支出"
    if fund.project_id != expense.project_id:
        return False, "项目不一致"
    if fund.currency != expense.currency:
        return False, f"币种不一致（基金 {fund.currency} / 支出 {expense.currency}）"
    if expense.purpose_code not in fund.purpose_codes:
        return False, f"用途 {expense.purpose_code} 不在捐方声明范围 {fund.purpose_codes} 内"
    if not (fund.valid_from <= expense.service_date <= fund.valid_to):
        return False, (
            f"服务日期 {expense.service_date} 不在有效支出日期 "
            f"{fund.valid_from}~{fund.valid_to} 内"
        )
    if fund.usable_cents <= 0:
        return False, "可用余额为 0"
    return True, ""


def _paid_total(db: Session, expense_id: int) -> int:
    rows = db.scalars(
        select(FundShare).where(
            FundShare.expense_id == expense_id,
            FundShare.status == "paid",
        )
    ).all()
    return sum(s.amount_cents - s.refunded_cents for s in rows)


def _outstanding(expense: Expense, paid_total: int) -> int:
    approved = expense.approved_amount_cents or 0
    return max(0, approved - paid_total)


# ---------------------------------------------------------------- 分担方案
def plan_allocation(db: Session, expense: Expense) -> dict:
    """greedy 先到先得（按基金创建顺序）规划份额；不合格基金只展示原因、不参与。"""
    paid_total = _paid_total(db, expense.id)
    need = _outstanding(expense, paid_total)

    funds = list(db.scalars(
        select(Fund).where(Fund.project_id == expense.project_id).order_by(Fund.id)
    ))
    candidates: list[dict] = []
    planned: list[dict] = []
    remaining = need
    eligible_total = 0

    for fund in funds:
        eligible, reason = fund_eligibility(fund, expense)
        candidates.append({
            "fund_id": fund.id,
            "usable_cents": fund.usable_cents,
            "purpose_codes": fund.purpose_codes,
            "valid_from": fund.valid_from,
            "valid_to": fund.valid_to,
            "eligible": eligible,
            "ineligible_reason": reason,
        })
        if not eligible:
            continue
        eligible_total += fund.usable_cents
        if remaining > 0 and fund.usable_cents > 0:
            take = min(fund.usable_cents, remaining)
            planned.append({"fund_id": fund.id, "amount_cents": take})
            remaining -= take

    fundable = min(need, eligible_total)
    shortfall = max(0, need - eligible_total)
    # 单基金协议对照：是否存在任一只基金可【独立全额】承担本笔
    single_fund = next((c for c in candidates
                        if c["eligible"] and c["usable_cents"] >= need), None)
    if need == 0:
        reason = "批准金额已全部付讫"
    elif shortfall > 0:
        reason = (
            f"合格基金可用合计 {eligible_total} 分，不足待付 {need} 分，"
            f"缺口 {shortfall} 分（不合格基金不得参与，不能用总余额掩盖用途限制）"
        )
    else:
        reason = f"可由 {len(planned)} 只合格基金一次锁齐份额合付"
    return {
        "expense_id": expense.id,
        "needed_cents": need,
        "eligible_total_cents": eligible_total,
        "fundable_cents": fundable,
        "shortfall_cents": shortfall,
        "can_pay": shortfall == 0 and need > 0,
        "single_fund_capable": single_fund is not None,
        "single_fund_fund_id": single_fund["fund_id"] if single_fund else None,
        "candidates": candidates,
        "planned_shares": planned,
        "reason": reason,
    }


# ---------------------------------------------------------------- 付款
def _gen_payment_no() -> str:
    return f"PAY-{dt.datetime.now():%Y%m%d}-{uuid.uuid4().hex[:10].upper()}"


def create_payment(
    db: Session,
    expense: Expense,
    actor: User,
    sim_outcome: str,
    shares_in: list[dict] | None = None,
    payee_override: str | None = None,
) -> Payment:
    if sim_outcome not in ("success", "failed", "unknown"):
        raise BizError("模拟结果只能是 success / failed / unknown")
    if expense.status not in ("approved", "partially_paid"):
        raise BizError(f"支出状态 {expense.status} 不可付款（须先经审核人批准）")
    project = db.get(Project, expense.project_id)
    if project.status != "active":
        raise BizError(f"项目状态 {project.status}，不得新发起付款")

    # 存在处理中/未知付款时禁止重发，防止吃掉同一份余额
    outstanding_payments = db.scalars(
        select(Payment).where(
            Payment.expense_id == expense.id,
            Payment.status.in_(["processing", "unknown"]),
        )
    ).all()
    if outstanding_payments:
        nos = ", ".join(p.payment_no for p in outstanding_payments)
        raise BizError(f"该支出存在未决付款 {nos}，未知期间继续占用原份额，不得重发新付款")

    plan = plan_allocation(db, expense)
    need = plan["needed_cents"]
    if need <= 0:
        raise BizError("该支出已付讫，无需再付款")

    if shares_in is None:
        if not plan["can_pay"]:
            raise BizError(plan["reason"])
        shares_in = plan["planned_shares"]

    # 校验手工份额：逐只独立合格、金额不超可用、合计恰等于待付金额（一次锁齐）
    if not shares_in:
        raise BizError("承接份额为空，无法付款")
    total = sum(s["amount_cents"] for s in shares_in)
    if total != need:
        raise BizError(f"份额合计 {total} 分必须等于待付 {need} 分，须一次锁齐")
    fund_map: dict[int, Fund] = {}
    for s in shares_in:
        if s["amount_cents"] <= 0:
            raise BizError("份额金额必须为正")
        fund = db.get(Fund, s["fund_id"])
        if fund is None:
            raise BizError(f"基金 {s['fund_id']} 不存在")
        eligible, reason = fund_eligibility(fund, expense)
        if not eligible:
            raise BizError(f"基金 {fund.id} 不合格：{reason}")
        if s["amount_cents"] > fund.usable_cents:
            raise BizError(
                f"基金 {fund.id} 可用仅 {fund.usable_cents} 分，无法承接 {s['amount_cents']} 分"
            )
        if fund.id in fund_map:
            raise BizError(f"基金 {fund.id} 重复出现在份额中")
        fund_map[fund.id] = fund

    payment = Payment(
        payment_no=_gen_payment_no(),
        expense_id=expense.id,
        amount_cents=need,
        currency=expense.currency,
        payee=payee_override or expense.payee,
        status="processing",
    )
    db.add(payment)
    db.flush()

    # 一次锁齐：可用 -> 已占
    for s in shares_in:
        fund = fund_map[s["fund_id"]]
        fund.usable_cents -= s["amount_cents"]
        fund.reserved_cents += s["amount_cents"]
        db.add(FundShare(
            expense_id=expense.id,
            payment_id=payment.id,
            fund_id=fund.id,
            amount_cents=s["amount_cents"],
            status="reserved",
        ))

    # 虚构银行端预置演练结果
    db.add(SimBankRecord(
        ref_no=payment.payment_no,
        record_type="payment",
        amount_cents=need,
        declared_outcome=sim_outcome,
        note="财务发起付款时预置",
    ))
    write_log(db, actor.id, "payment_create", {
        "payment_no": payment.payment_no,
        "expense_id": expense.id,
        "shares": shares_in,
        "sim_outcome": sim_outcome,
    })
    db.flush()
    return payment


def poll_payment(db: Session, payment_no: str, actor: User,
                 outcome_override: str | None = None) -> Payment:
    """凭原付款号向虚构银行端查询。未知保持占用；成功/失败才改变份额状态。"""
    payment = db.scalar(select(Payment).where(Payment.payment_no == payment_no))
    if payment is None:
        raise BizError(f"付款号 {payment_no} 不存在")

    # 已终态：幂等返回，绝不重复记账（回执丢失后可反复凭原号查询）
    if payment.status in ("success", "failed"):
        return payment

    bank = db.scalar(select(SimBankRecord).where(SimBankRecord.ref_no == payment_no))
    outcome = outcome_override or (bank.declared_outcome if bank else "unknown")
    if outcome not in ("success", "failed", "unknown"):
        raise BizError("查询结果只能是 success / failed / unknown")
    payment.poll_count += 1

    if outcome == "unknown":
        payment.status = "unknown"
        write_log(db, actor.id, "payment_poll", {
            "payment_no": payment_no, "outcome": "unknown",
            "note": "银行暂未知，份额继续占用，禁止重发",
        })
        db.flush()
        return payment

    shares = list(db.scalars(
        select(FundShare).where(
            FundShare.payment_id == payment.id,
            FundShare.status == "reserved",
        )
    ))
    payment.resolved_at = dt.datetime.now()

    if outcome == "success":
        for share in shares:
            fund = db.get(Fund, share.fund_id)
            fund.reserved_cents -= share.amount_cents
            fund.paid_cents += share.amount_cents
            share.status = "paid"
        payment.status = "success"
    else:  # failed：释放未支付份额
        for share in shares:
            fund = db.get(Fund, share.fund_id)
            fund.reserved_cents -= share.amount_cents
            fund.usable_cents += share.amount_cents
            share.status = "released"
        payment.status = "failed"
        payment.fail_reason = (bank.note if bank and bank.note else "银行端明确失败")

    # 预拨付款钩子：同步协议计数器（成功=真实转出计入已拨；失败=在途释放不占额度）
    advance = db.scalar(select(Advance).where(Advance.payment_id == payment.id))
    if advance is not None:
        agreement = db.get(PartnerAgreement, advance.agreement_id)
        agreement.inflight_cents -= payment.amount_cents
        if outcome == "success":
            agreement.advanced_cents += payment.amount_cents

    if payment.expense_id is not None:
        _refresh_expense_status(db, payment.expense_id)
    write_log(db, actor.id, "payment_poll", {
        "payment_no": payment_no, "outcome": outcome,
        "share_count": len(shares),
    })
    db.flush()
    return payment


def _refresh_expense_status(db: Session, expense_id: int) -> None:
    expense = db.get(Expense, expense_id)
    if expense.status in ("submitted", "rejected"):
        return
    paid_total = _paid_total(db, expense_id)
    approved = expense.approved_amount_cents or 0
    if paid_total >= approved and approved > 0:
        expense.status = "paid"
    elif paid_total > 0:
        expense.status = "partially_paid"
    else:
        expense.status = "approved"


# ---------------------------------------------------------------- 退回
def apply_refund(db: Session, payment: Payment, amount_cents: int,
                 reason: str, actor: User) -> Refund:
    """真实退回：严格按原付款归属逐份恢复，单份累计不超过原份额。"""
    if payment.kind != "expense":
        raise BizError(
            "预拨付款不走费用退回：须由合作方声明退款、财务凭真实到账确认，"
            "并追原预拨资金来源还原（否则协议计数器与基金层会对不上）")
    if payment.status != "success":
        raise BizError("仅成功付款可办理真实退回")
    shares = list(db.scalars(
        select(FundShare).where(
            FundShare.payment_id == payment.id,
            FundShare.status == "paid",
        ).order_by(FundShare.id)
    ))
    restorable = sum(s.amount_cents - s.refunded_cents for s in shares)
    if amount_cents > restorable:
        raise BizError(
            f"本次申请退回 {amount_cents} 分超过该付款可退回余额 {restorable} 分；"
            "退回必须按原份额归属，不能加到其他基金"
        )

    remaining = amount_cents
    restore_lines = []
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
        # 捐方已改意冻结的基金，退回款并入冻结余额继续人工协商；否则复原为可用
        if fund.frozen_cents > 0:
            fund.frozen_cents += restore
        else:
            fund.usable_cents += restore
        restore_lines.append({"fund_id": fund.id, "restore_cents": restore})
        remaining -= restore

    if remaining != 0:
        raise BizError("退回分摊失败，余额未变动")

    refund = Refund(
        payment_id=payment.id,
        expense_id=payment.expense_id,
        amount_cents=amount_cents,
        reason=reason,
        operator_id=actor.id,
    )
    db.add(refund)
    _refresh_expense_status(db, payment.expense_id)
    write_log(db, actor.id, "refund_apply", {
        "payment_no": payment.payment_no,
        "amount_cents": amount_cents,
        "lines": restore_lines,
    })
    db.flush()
    return refund


# ---------------------------------------------------------------- 捐方改意
def freeze_fund(db: Session, fund: Fund, reason: str, actor: User) -> None:
    if fund.frozen_cents > 0:
        raise BizError("基金已冻结，请勿重复操作")
    if fund.reserved_cents > 0:
        raise BizError("基金存在已占份额（处理中/未知付款），须先结清再冻结未用余额")
    fund.frozen_reason = reason
    fund.frozen_cents = fund.usable_cents
    fund.usable_cents = 0
    write_log(db, actor.id, "fund_freeze", {
        "fund_id": fund.id, "reason": reason,
        "note": "历史出款保留，未用余额转人工协商，不删除任何记录",
    })
    db.flush()


# ---------------------------------------------------------------- 守恒核对
def conservation_report(db: Session, project_id: int | None = None) -> dict:
    stmt = select(Fund)
    if project_id is not None:
        stmt = stmt.where(Fund.project_id == project_id)
    funds = list(db.scalars(stmt))
    rows = []
    totals = {
        "original_amount_cents": 0,
        "usable_cents": 0,
        "frozen_cents": 0,
        "reserved_cents": 0,
        "paid_cents": 0,
        "refunded_cents": 0,
    }
    all_balanced = True
    for fund in funds:
        lhs = (fund.usable_cents + fund.frozen_cents
               + fund.reserved_cents + fund.paid_cents)
        balanced = lhs == fund.original_amount_cents
        all_balanced = all_balanced and balanced
        rows.append({
            "fund_id": fund.id,
            "original_amount_cents": fund.original_amount_cents,
            "usable_cents": fund.usable_cents,
            "frozen_cents": fund.frozen_cents,
            "reserved_cents": fund.reserved_cents,
            "paid_cents": fund.paid_cents,
            "refunded_cents": fund.refunded_cents,
            "balanced": balanced,
            "detail": (
                f"可用 {fund.usable_cents} + 冻结 {fund.frozen_cents} + "
                f"已占 {fund.reserved_cents} + 已付 {fund.paid_cents} = {lhs} "
                f"（原始 {fund.original_amount_cents}）"
            ),
        })
        for k in totals:
            totals[k] += getattr(fund, k)

    blockers: list[str] = []
    pending_notices = list(db.scalars(select(ArrivalNotice).where(
        ArrivalNotice.status == "pending")))
    for n in pending_notices:
        blockers.append(f"到账通知 {n.external_ref} 尚未核实（金额/币种待核）")
    open_payments = list(db.scalars(select(Payment).where(
        Payment.status.in_(["processing", "unknown"]))))
    for p in open_payments:
        blockers.append(
            f"付款 {p.payment_no} 状态为 {p.status}，份额仍占用，须凭原付款号查清"
        )
    if not all_balanced:
        blockers.append("存在基金守恒不平衡，必须先核账")
    return {
        "all_balanced": all_balanced,
        "funds": rows,
        "totals": totals,
        "blockers": blockers,
    }


def request_termination(db: Session, project: Project, actor: User) -> dict:
    """结项：有待办则进入 terminating 并保留待办；全部核清才允许 terminated。"""
    report = conservation_report(db, project.id)
    if report["blockers"]:
        project.status = "terminating"
        write_log(db, actor.id, "project_terminate_request", {
            "project_id": project.id, "blockers": report["blockers"],
        })
        db.flush()
        return {"status": project.status, "finalized": False,
                "blockers": report["blockers"]}
    project.status = "terminated"
    write_log(db, actor.id, "project_terminate_final", {"project_id": project.id})
    db.flush()
    return {"status": project.status, "finalized": True, "blockers": []}
