"""合作机构预拨与核销：主管额度与计划、伙伴支出补证、核销员逐项审查、财务拨付退回。

角色分离：主管批额度与计划；合作方登记真实支出与凭证；核销员逐项核
用途/期间/金额/原凭证身份；财务执行预拨拨付与退款确认。核销不再扣基金。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import current_user, require_roles
from ..models import (
    PURPOSES, Advance, PartnerAgreement, PartnerExpense, PartnerPlan,
    PartnerReturn, Payment, User, Voucher, VoucherApplication,
)
from ..schemas import (
    AdvanceIn, AdvanceOut, AgreementIn, AgreementOut, PartnerExpenseIn,
    PartnerExpenseOut, PartnerReturnOut, PlanIn, PlanOut, ReturnDeclareIn,
    SupplementIn, TerminateIn, VerifyNoteIn, VoucherAppOut, VoucherIn,
    VoucherOut,
)
from ..services import BizError, write_log
from .. import services_partner as sp

router = APIRouter(prefix="/api/partner", tags=["partner"])

STAFF = ("supervisor", "finance", "verifier", "admin")


def _get_agreement(db: Session, agreement_id: int, user: User,
                   roles: tuple[str, ...]) -> PartnerAgreement:
    require_roles(user, roles)
    agreement = db.get(PartnerAgreement, agreement_id)
    if agreement is None:
        raise HTTPException(404, "预拨协议不存在")
    if user.role == "partner" and agreement.partner_id != user.id:
        raise HTTPException(403, "只能查看本机构的预拨协议")
    return agreement


def _expense_out(db: Session, e: PartnerExpense) -> dict:
    return {
        "id": e.id, "agreement_id": e.agreement_id, "plan_id": e.plan_id,
        "purpose_code": e.purpose_code, "amount_cents": e.amount_cents,
        "spent_date": e.spent_date, "payee": e.payee, "note": e.note,
        "status": e.status, "review_note": e.review_note,
        "verifier_id": e.verifier_id, "replaces_id": e.replaces_id,
        "covered_cents": sp.voucher_coverage(db, e.id),
        "created_at": e.created_at,
    }


def _voucher_out(v: Voucher) -> dict:
    return {
        "id": v.id, "voucher_no": v.voucher_no, "issuer": v.issuer,
        "total_amount_cents": v.total_amount_cents, "used_cents": v.used_cents,
        "available_cents": v.total_amount_cents - v.used_cents,
        "issued_date": v.issued_date, "note": v.note,
    }


def _return_out(r: PartnerReturn) -> dict:
    return {
        "id": r.id, "agreement_id": r.agreement_id,
        "amount_cents": r.amount_cents, "external_ref": r.external_ref,
        "status": r.status, "fail_reason": r.fail_reason,
        "settles_expense_id": r.settles_expense_id, "created_at": r.created_at,
    }


# ================================================================ 主管：额度与计划
@router.post("/agreements", response_model=AgreementOut)
def create_agreement(body: AgreementIn, db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    """主管批准伙伴、活动用途、已批准总额与未核销预拨上限。"""
    require_roles(user, ("supervisor", "admin"))
    from ..models import Project
    if db.get(Project, body.project_id) is None:
        raise HTTPException(404, "项目不存在")
    partner = db.get(User, body.partner_id)
    if partner is None or partner.role != "partner":
        raise HTTPException(422, "合作方账号不存在或角色不是 partner")
    if body.purpose_code not in PURPOSES:
        raise HTTPException(422, "用途代码非法")
    if body.unverified_limit_cents > body.approved_total_cents:
        raise HTTPException(422, "未核销预拨上限不得超过已批准总额")
    agreement = PartnerAgreement(
        project_id=body.project_id, partner_id=body.partner_id,
        supervisor_id=user.id, purpose_code=body.purpose_code,
        approved_total_cents=body.approved_total_cents,
        unverified_limit_cents=body.unverified_limit_cents,
        activity_start=body.activity_start, activity_end=body.activity_end,
        replenishment="float",
    )
    db.add(agreement)
    write_log(db, user.id, "agreement_create", {
        "agreement": body.model_dump(mode="json"),
        "replenishment": "float（定额补足：核销后补到未核销上限，受剩余批准总额约束）",
    })
    db.commit()
    db.refresh(agreement)
    return agreement


@router.get("/agreements", response_model=list[AgreementOut])
def list_agreements(db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    require_roles(user, STAFF + ("partner",))
    stmt = select(PartnerAgreement).order_by(PartnerAgreement.id)
    if user.role == "partner":
        stmt = stmt.where(PartnerAgreement.partner_id == user.id)
    return list(db.scalars(stmt))


def _agreement_out(a: PartnerAgreement) -> dict:
    return {
        "id": a.id, "project_id": a.project_id, "partner_id": a.partner_id,
        "supervisor_id": a.supervisor_id, "purpose_code": a.purpose_code,
        "approved_total_cents": a.approved_total_cents,
        "unverified_limit_cents": a.unverified_limit_cents,
        "activity_start": a.activity_start, "activity_end": a.activity_end,
        "replenishment": a.replenishment, "status": a.status,
        "advanced_cents": a.advanced_cents, "inflight_cents": a.inflight_cents,
        "verified_cents": a.verified_cents, "returned_cents": a.returned_cents,
        "terminate_responsible": a.terminate_responsible,
        "terminate_deadline": a.terminate_deadline,
    }


@router.get("/agreements/{agreement_id}")
def agreement_detail(agreement_id: int, db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    agreement = _get_agreement(db, agreement_id, user, STAFF + ("partner",))
    return {
        "agreement": _agreement_out(agreement),
        "position": sp.agreement_position(db, agreement),
        "fund_preview": sp.fund_snapshot(db, agreement),
    }


@router.post("/agreements/{agreement_id}/plans", response_model=PlanOut)
def create_plan(agreement_id: int, body: PlanIn, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    """主管批准未来支付计划（计划支付日期/用途/金额），作为核销核对基准。"""
    agreement = _get_agreement(db, agreement_id, user, ("supervisor", "admin"))
    purpose = body.purpose_code or agreement.purpose_code
    if purpose != agreement.purpose_code:
        raise HTTPException(422, "计划用途须与协议批准用途一致")
    plan = PartnerPlan(
        agreement_id=agreement.id, purpose_code=purpose,
        planned_date=body.planned_date, amount_cents=body.amount_cents,
        note=body.note,
    )
    db.add(plan)
    write_log(db, user.id, "plan_create", {
        "agreement_id": agreement.id, "plan": body.model_dump(mode="json")})
    db.commit()
    db.refresh(plan)
    return plan


@router.get("/agreements/{agreement_id}/plans", response_model=list[PlanOut])
def list_plans(agreement_id: int, db: Session = Depends(get_db),
               user: User = Depends(current_user)):
    agreement = _get_agreement(db, agreement_id, user, STAFF + ("partner",))
    return list(db.scalars(select(PartnerPlan).where(
        PartnerPlan.agreement_id == agreement.id).order_by(PartnerPlan.id)))


@router.post("/plans/{plan_id}/cancel", response_model=PlanOut)
def cancel_plan(plan_id: int, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    """取消计划：若钱已拨，预拨余额仍在合作方处，须通过核销或退款核清。"""
    require_roles(user, ("supervisor", "admin"))
    plan = db.get(PartnerPlan, plan_id)
    if plan is None:
        raise HTTPException(404, "支付计划不存在")
    if plan.status == "cancelled":
        raise HTTPException(409, "计划已取消，请勿重复操作")
    plan.status = "cancelled"
    agreement = db.get(PartnerAgreement, plan.agreement_id)
    write_log(db, user.id, "plan_cancel", {
        "plan_id": plan.id, "agreement_id": plan.agreement_id,
        "unverified_cents": (agreement.advanced_cents - agreement.verified_cents
                             - agreement.returned_cents),
        "note": "计划取消但钱已拨的，未核销余额仍须核清，不自动消失",
    })
    db.commit()
    db.refresh(plan)
    return plan


@router.post("/agreements/{agreement_id}/terminate")
def terminate_agreement(agreement_id: int, body: TerminateIn,
                        db: Session = Depends(get_db),
                        user: User = Depends(current_user)):
    """终止合作：停止新预拨，查在途指令/伙伴未用款/未知退款；未核销须责任人+截止说明。"""
    agreement = _get_agreement(db, agreement_id, user, ("supervisor", "admin"))
    try:
        result = sp.terminate_agreement(db, agreement, user,
                                        body.responsible, body.deadline)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    return result


# ================================================================ 财务：拨付与退回
@router.post("/agreements/{agreement_id}/advances", response_model=AdvanceOut)
def create_advance(agreement_id: int, body: AdvanceIn,
                   db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """财务拨付预拨金：基金真实转出（一笔付款），受未核销上限与批准总额约束。"""
    agreement = _get_agreement(db, agreement_id, user, ("finance", "admin"))
    try:
        advance = sp.create_advance(db, agreement, user, body.sim_outcome,
                                    body.amount_cents)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    payment = db.get(Payment, advance.payment_id)
    return {
        "id": advance.id, "agreement_id": advance.agreement_id,
        "payment_id": advance.payment_id, "amount_cents": advance.amount_cents,
        "payment_no": payment.payment_no, "payment_status": payment.status,
        "poll_count": payment.poll_count, "created_at": advance.created_at,
    }


@router.get("/agreements/{agreement_id}/advances", response_model=list[AdvanceOut])
def list_advances(agreement_id: int, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    agreement = _get_agreement(db, agreement_id, user, STAFF + ("partner",))
    rows = list(db.scalars(select(Advance).where(
        Advance.agreement_id == agreement.id).order_by(Advance.id)))
    out = []
    for a in rows:
        p = db.get(Payment, a.payment_id)
        out.append({
            "id": a.id, "agreement_id": a.agreement_id, "payment_id": a.payment_id,
            "amount_cents": a.amount_cents, "payment_no": p.payment_no,
            "payment_status": p.status, "poll_count": p.poll_count,
            "created_at": a.created_at,
        })
    return out


@router.get("/agreements/{agreement_id}/reconciliation")
def reconciliation(agreement_id: int, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """逐层对账：基本基金账与合作方资金去向。"""
    agreement = _get_agreement(db, agreement_id, user, STAFF)
    return sp.reconciliation(db, agreement)


@router.post("/returns/{return_id}/confirm", response_model=PartnerReturnOut)
def confirm_return(return_id: int, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """财务确认退款：凭真实银行到账（refund 流水），追原预拨资金来源还原。"""
    require_roles(user, ("finance", "admin"))
    ret = db.get(PartnerReturn, return_id)
    if ret is None:
        raise HTTPException(404, "退款声明不存在")
    try:
        sp.confirm_return(db, ret, user)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(ret)
    return _return_out(ret)


@router.get("/returns", response_model=list[PartnerReturnOut])
def list_returns(db: Session = Depends(get_db), user: User = Depends(current_user)):
    require_roles(user, STAFF)
    rows = list(db.scalars(select(PartnerReturn).order_by(PartnerReturn.id)))
    return [_return_out(r) for r in rows]


# ================================================================ 合作方：支出与补证
@router.post("/vouchers", response_model=VoucherOut)
def register_voucher(body: VoucherIn, db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    """合作方登记原始凭证（凭证号唯一，是核销员核对的凭证身份）。"""
    require_roles(user, ("partner",))
    try:
        voucher = sp.register_voucher(
            db, user, body.voucher_no, body.issuer, body.total_amount_cents,
            body.issued_date, body.note)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(voucher)
    return _voucher_out(voucher)


@router.get("/vouchers", response_model=list[VoucherOut])
def list_vouchers(db: Session = Depends(get_db), user: User = Depends(current_user)):
    require_roles(user, ("partner",))
    rows = list(db.scalars(select(Voucher).where(
        Voucher.partner_id == user.id).order_by(Voucher.id)))
    return [_voucher_out(v) for v in rows]


@router.get("/vouchers/{voucher_id}/applications", response_model=list[VoucherAppOut])
def voucher_applications(voucher_id: int, db: Session = Depends(get_db),
                         user: User = Depends(current_user)):
    """一张凭证的去向：被哪些费用占用/消耗（同一凭证部分用于本项目须保余额）。"""
    require_roles(user, STAFF + ("partner",))
    voucher = db.get(Voucher, voucher_id)
    if voucher is None:
        raise HTTPException(404, "凭证不存在")
    if user.role == "partner" and voucher.partner_id != user.id:
        raise HTTPException(403, "只能查看本机构的凭证")
    rows = list(db.scalars(select(VoucherApplication).where(
        VoucherApplication.voucher_id == voucher_id)
        .order_by(VoucherApplication.id)))
    return [{
        "id": a.id, "voucher_id": a.voucher_id, "voucher_no": voucher.voucher_no,
        "issuer": voucher.issuer, "expense_id": a.expense_id,
        "amount_cents": a.amount_cents, "status": a.status,
    } for a in rows]


@router.post("/expenses", response_model=PartnerExpenseOut)
def register_expense(body: PartnerExpenseIn, db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    """合作方登记真实支出（预拨金支付，不垫资）；凭证不足额则保实支待核。"""
    require_roles(user, ("partner",))
    agreement = _get_agreement(db, body.agreement_id, user, ("partner",))
    try:
        expense = sp.register_expense(
            db, agreement, user,
            purpose_code=body.purpose_code, amount_cents=body.amount_cents,
            spent_date=body.spent_date, payee=body.payee, note=body.note,
            plan_id=body.plan_id, replaces_id=body.replaces_id,
            voucher_apps=[a.model_dump() for a in body.voucher_apps])
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(expense)
    return _expense_out(db, expense)


@router.get("/expenses", response_model=list[PartnerExpenseOut])
def list_my_expenses(agreement_id: int | None = None,
                     db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    require_roles(user, ("partner",))
    stmt = (select(PartnerExpense)
            .join(PartnerAgreement,
                  PartnerExpense.agreement_id == PartnerAgreement.id)
            .where(PartnerAgreement.partner_id == user.id)
            .order_by(PartnerExpense.id))
    if agreement_id is not None:
        stmt = stmt.where(PartnerExpense.agreement_id == agreement_id)
    return [_expense_out(db, e) for e in db.scalars(stmt)]


@router.get("/agreements/{agreement_id}/expenses",
            response_model=list[PartnerExpenseOut])
def list_agreement_expenses(agreement_id: int, db: Session = Depends(get_db),
                            user: User = Depends(current_user)):
    agreement = _get_agreement(db, agreement_id, user, STAFF + ("partner",))
    rows = list(db.scalars(select(PartnerExpense).where(
        PartnerExpense.agreement_id == agreement.id).order_by(PartnerExpense.id)))
    return [_expense_out(db, e) for e in rows]


@router.post("/expenses/{expense_id}/supplement", response_model=PartnerExpenseOut)
def supplement_expense(expense_id: int, body: SupplementIn,
                       db: Session = Depends(get_db),
                       user: User = Depends(current_user)):
    """补证：追加凭证占用。付款给供应商但凭证待补的，保实支待核。"""
    require_roles(user, ("partner",))
    expense = db.get(PartnerExpense, expense_id)
    if expense is None:
        raise HTTPException(404, "支出不存在")
    agreement = _get_agreement(db, expense.agreement_id, user, ("partner",))
    try:
        sp.supplement_expense(db, expense, user,
                              [a.model_dump() for a in body.voucher_apps])
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(expense)
    return _expense_out(db, expense)


@router.post("/expenses/{expense_id}/resubmit", response_model=PartnerExpenseOut)
def resubmit_expense(expense_id: int, db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    require_roles(user, ("partner",))
    expense = db.get(PartnerExpense, expense_id)
    if expense is None:
        raise HTTPException(404, "支出不存在")
    _get_agreement(db, expense.agreement_id, user, ("partner",))
    try:
        sp.resubmit_expense(db, expense, user)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(expense)
    return _expense_out(db, expense)


@router.post("/returns", response_model=PartnerReturnOut)
def declare_return(body: ReturnDeclareIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """合作方声明退款：须真实到账才确认；可指定结清某笔被退回费用。"""
    require_roles(user, ("partner",))
    agreement = _get_agreement(db, body.agreement_id, user, ("partner",))
    try:
        ret = sp.declare_return(db, agreement, user, body.amount_cents,
                                body.external_ref, body.settles_expense_id)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(ret)
    return _return_out(ret)


@router.get("/returns/mine", response_model=list[PartnerReturnOut])
def my_returns(db: Session = Depends(get_db), user: User = Depends(current_user)):
    require_roles(user, ("partner",))
    rows = list(db.scalars(
        select(PartnerReturn)
        .join(PartnerAgreement, PartnerReturn.agreement_id == PartnerAgreement.id)
        .where(PartnerAgreement.partner_id == user.id)
        .order_by(PartnerReturn.id)))
    return [_return_out(r) for r in rows]


# ================================================================ 核销员：逐项审查
@router.get("/review-queue")
def review_queue(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """待核费用队列：系统预核用途/期间/金额/凭证，核销员逐项人工裁定。"""
    require_roles(user, ("verifier", "admin"))
    rows = list(db.scalars(select(PartnerExpense).where(
        PartnerExpense.status == "reported").order_by(PartnerExpense.id)))
    out = []
    for e in rows:
        agreement = db.get(PartnerAgreement, e.agreement_id)
        plan = db.get(PartnerPlan, e.plan_id) if e.plan_id else None
        apps = list(db.scalars(select(VoucherApplication).where(
            VoucherApplication.expense_id == e.id,
            VoucherApplication.status == "applied")))
        vouchers = []
        for a in apps:
            v = db.get(Voucher, a.voucher_id)
            vouchers.append({
                "voucher_no": v.voucher_no, "issuer": v.issuer,
                "amount_cents": a.amount_cents,
                "voucher_total_cents": v.total_amount_cents,
                "issued_date": v.issued_date,
            })
        covered = sum(a.amount_cents for a in apps)
        checks = {
            "purpose_match": e.purpose_code == agreement.purpose_code,
            "period_in_activity": (agreement.activity_start <= e.spent_date
                                   <= agreement.activity_end),
            "voucher_complete": covered == e.amount_cents,
            "over_plan": bool(plan and e.amount_cents > plan.amount_cents),
            "plan_cancelled": bool(plan and plan.status == "cancelled"),
            "date_far_from_plan": bool(
                plan and abs((e.spent_date - plan.planned_date).days) > 7),
        }
        out.append({
            "expense": _expense_out(db, e),
            "agreement": {
                "id": agreement.id, "purpose_code": agreement.purpose_code,
                "activity_start": agreement.activity_start,
                "activity_end": agreement.activity_end,
                "status": agreement.status,
            },
            "plan": None if plan is None else {
                "id": plan.id, "planned_date": plan.planned_date,
                "amount_cents": plan.amount_cents, "status": plan.status,
                "note": plan.note,
            },
            "vouchers": vouchers,
            "covered_cents": covered,
            "checks": checks,
        })
    return out


@router.post("/expenses/{expense_id}/verify", response_model=PartnerExpenseOut)
def verify_expense(expense_id: int, body: VerifyNoteIn | None = None,
                   db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """核销通过：只解释预拨金用途，不再扣基金、不产生第二笔付款。"""
    require_roles(user, ("verifier", "admin"))
    expense = db.get(PartnerExpense, expense_id)
    if expense is None:
        raise HTTPException(404, "支出不存在")
    try:
        sp.verify_expense(db, expense, user)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(expense)
    return _expense_out(db, expense)


@router.post("/expenses/{expense_id}/return", response_model=PartnerExpenseOut)
def return_expense(expense_id: int, body: VerifyNoteIn,
                   db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """核销员退回：只撤核销资格，不凭空收回已付给供应商的钱。"""
    require_roles(user, ("verifier", "admin"))
    expense = db.get(PartnerExpense, expense_id)
    if expense is None:
        raise HTTPException(404, "支出不存在")
    try:
        sp.return_expense(db, expense, user, body.note or "凭证/用途/期间/金额待补正")
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(expense)
    return _expense_out(db, expense)
