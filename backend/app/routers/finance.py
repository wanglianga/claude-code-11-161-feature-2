"""财务操作端：到账核实、基金总览、付款、凭原号查询、真实退回、守恒核对与结项。"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import current_user, require_roles
from ..models import (
    ArrivalNotice, Commitment, Fund, FundShare, Payment, Project, Refund, User,
)
from ..schemas import (
    AllocationPreviewOut, FundOut, PayIn, PaymentOut, PollIn,
    RefundIn, RefundOut, ShareOut,
)
from ..services import (
    BizError, apply_refund, conservation_report, create_payment,
    plan_allocation, poll_payment, request_termination, write_log,
)

router = APIRouter(prefix="/api/finance", tags=["finance"])


# ------------------------------------------------------------ 到账核实
def _verify_notice(db: Session, notice: ArrivalNotice, actor: User) -> Fund | None:
    """金额与币种均与承诺相符才形成基金余额；不符则拒绝并记录原因。重复通知不重复入账。"""
    if notice.status != "pending":
        return None
    commitment = db.get(Commitment, notice.commitment_id)
    if notice.notified_currency != commitment.currency:
        notice.status = "rejected"
        notice.reject_reason = (
            f"币种不符：到账 {notice.notified_currency} ≠ 承诺 {commitment.currency}")
    elif notice.notified_amount_cents != commitment.amount_cents:
        notice.status = "rejected"
        notice.reject_reason = (
            f"金额不符：到账 {notice.notified_amount_cents} 分 ≠ 承诺 "
            f"{commitment.amount_cents} 分，不得按总余额入账，须捐方更正后重报")
    else:
        notice.status = "verified"
        notice.verified_at = dt.datetime.now()
        fund = Fund(
            donor_id=commitment.donor_id,
            commitment_id=commitment.id,
            arrival_notice_id=notice.id,
            project_id=commitment.project_id,
            currency=commitment.currency,
            valid_from=commitment.valid_from,
            valid_to=commitment.valid_to,
            original_amount_cents=commitment.amount_cents,
            usable_cents=commitment.amount_cents,
        )
        fund.purpose_codes = commitment.purpose_codes
        db.add(fund)
        write_log(db, actor.id, "arrival_verify", {
            "external_ref": notice.external_ref,
            "amount_cents": commitment.amount_cents,
            "fund_created": True,
        })
        db.flush()
        return fund
    write_log(db, actor.id, "arrival_reject", {
        "external_ref": notice.external_ref, "reason": notice.reject_reason})
    return None


@router.post("/arrivals/{notice_id}/verify")
def verify_arrival(notice_id: int, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    require_roles(user, ("finance", "admin"))
    notice = db.get(ArrivalNotice, notice_id)
    if notice is None:
        raise HTTPException(404, "到账通知不存在")
    fund = _verify_notice(db, notice, user)
    db.commit()
    if notice.status == "rejected":
        raise HTTPException(422, notice.reject_reason)
    return {"notice_id": notice.id, "status": notice.status,
            "fund_id": fund.id if fund else None}


@router.get("/arrivals/pending")
def pending_arrivals(db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    require_roles(user, ("finance", "admin"))
    rows = list(db.scalars(
        select(ArrivalNotice).order_by(ArrivalNotice.id)))
    return [{
        "id": a.id, "external_ref": a.external_ref,
        "commitment_id": a.commitment_id, "donor_id": a.donor_id,
        "notified_amount_cents": a.notified_amount_cents,
        "notified_currency": a.notified_currency,
        "status": a.status, "reject_reason": a.reject_reason,
        "duplicated": a.duplicated, "arrived_at": a.arrived_at,
    } for a in rows]


# ------------------------------------------------------------ 基金与承接预览
@router.get("/funds", response_model=list[FundOut])
def all_funds(db: Session = Depends(get_db), user: User = Depends(current_user)):
    require_roles(user, ("finance", "admin", "reviewer", "project_owner"))
    return list(db.scalars(select(Fund).order_by(Fund.id)))


@router.get("/expenses/{expense_id}/allocation", response_model=AllocationPreviewOut)
def allocation_preview(expense_id: int, db: Session = Depends(get_db),
                       user: User = Depends(current_user)):
    require_roles(user, ("finance", "admin", "reviewer", "project_owner"))
    from ..models import Expense
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(404, "支出不存在")
    return plan_allocation(db, expense)


# ------------------------------------------------------------ 付款
@router.post("/payments", response_model=PaymentOut)
def pay(body: PayIn, db: Session = Depends(get_db),
        user: User = Depends(current_user)):
    require_roles(user, ("finance",))
    from ..models import Expense
    expense = db.get(Expense, body.expense_id)
    if expense is None:
        raise HTTPException(404, "支出不存在")
    shares_in = None
    if body.shares:
        shares_in = [s.model_dump() for s in body.shares]
    try:
        payment = create_payment(
            db, expense, user, body.sim_outcome, shares_in, body.payee)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(payment)
    return payment


@router.post("/payments/poll", response_model=PaymentOut)
def poll(body: PollIn, db: Session = Depends(get_db),
         user: User = Depends(current_user)):
    require_roles(user, ("finance", "bank_operator", "admin"))
    try:
        payment = poll_payment(db, body.payment_no, user, body.outcome)
    except BizError as e:
        raise HTTPException(404, e.message)
    db.commit()
    db.refresh(payment)
    return payment


@router.get("/payments", response_model=list[PaymentOut])
def list_payments(db: Session = Depends(get_db), user: User = Depends(current_user)):
    require_roles(user, ("finance", "admin", "project_owner", "reviewer"))
    return list(db.scalars(select(Payment).order_by(Payment.id)))


@router.get("/payments/{payment_id}/shares", response_model=list[ShareOut])
def payment_shares(payment_id: int, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    require_roles(user, ("finance", "admin", "project_owner", "reviewer"))
    return list(db.scalars(
        select(FundShare).where(FundShare.payment_id == payment_id)
        .order_by(FundShare.id)))


# ------------------------------------------------------------ 退回
@router.post("/refunds", response_model=RefundOut)
def refund(body: RefundIn, db: Session = Depends(get_db),
           user: User = Depends(current_user)):
    require_roles(user, ("finance",))
    payment = db.scalar(select(Payment).where(Payment.payment_no == body.payment_no))
    if payment is None:
        raise HTTPException(404, f"付款号 {body.payment_no} 不存在")
    try:
        r = apply_refund(db, payment, body.amount_cents, body.reason, user)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(r)
    return r


@router.get("/refunds", response_model=list[RefundOut])
def list_refunds(db: Session = Depends(get_db), user: User = Depends(current_user)):
    require_roles(user, ("finance", "admin", "project_owner"))
    return list(db.scalars(select(Refund).order_by(Refund.id)))


# ------------------------------------------------------------ 守恒与结项
@router.get("/conservation")
def conservation(project_id: int | None = None, db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    require_roles(user, ("finance", "admin", "project_owner", "reviewer"))
    return conservation_report(db, project_id)


@router.post("/projects/{project_id}/terminate")
def terminate(project_id: int, db: Session = Depends(get_db),
              user: User = Depends(current_user)):
    require_roles(user, ("finance", "admin"))
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "项目不存在")
    result = request_termination(db, project, user)
    db.commit()
    return result
