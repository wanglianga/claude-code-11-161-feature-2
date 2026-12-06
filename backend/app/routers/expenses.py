"""项目方与审核人：支出申请提交、审核（申请人与审核人分离）、费用全生命周期视图。"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import current_user, require_roles
from ..models import Expense, FundShare, Payment, User
from ..models import PURPOSES
from ..schemas import ExpenseIn, ExpenseOut, ReviewIn
from ..services import write_log

router = APIRouter(prefix="/api/expenses", tags=["expenses"])


@router.post("", response_model=ExpenseOut)
def submit_expense(body: ExpenseIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    require_roles(user, ("project_owner",))
    if body.purpose_code not in PURPOSES:
        raise HTTPException(422, "用途代码非法")
    expense = Expense(
        project_id=body.project_id,
        applicant_id=user.id,
        purpose_code=body.purpose_code,
        reason=body.reason,
        service_date=body.service_date,
        payee=body.payee,
        amount_cents=body.amount_cents,
        currency=body.currency,
        status="submitted",
    )
    db.add(expense)
    write_log(db, user.id, "expense_submit", {
        "expense": body.model_dump(mode="json")})
    db.commit()
    db.refresh(expense)
    return expense


@router.get("", response_model=list[ExpenseOut])
def list_expenses(project_id: int | None = None, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    require_roles(user, ("project_owner", "reviewer", "finance", "admin"))
    stmt = select(Expense).order_by(Expense.id)
    if project_id is not None:
        stmt = stmt.where(Expense.project_id == project_id)
    return list(db.scalars(stmt))


@router.post("/review", response_model=ExpenseOut)
def review_expense(body: ReviewIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """审核人与申请人分离；批准金额独立记录，批准不等于已付款。"""
    require_roles(user, ("reviewer",))
    expense = db.get(Expense, body.expense_id)
    if expense is None:
        raise HTTPException(404, "支出不存在")
    if expense.status != "submitted":
        raise HTTPException(409, f"支出已处于 {expense.status}，不能重复审核")
    if expense.applicant_id == user.id:
        raise HTTPException(403, "审核人与申请人必须分离，不能审核本人提交的支出")

    expense.reviewer_id = user.id
    expense.review_note = body.review_note
    expense.public = body.public
    expense.reviewed_at = dt.datetime.now()
    if body.approved:
        approved = body.approved_amount_cents or expense.amount_cents
        if approved <= 0 or approved > expense.amount_cents:
            raise HTTPException(422, "批准金额须为正且不得超过申请金额")
        expense.approved_amount_cents = approved
        expense.status = "approved"
        action = "expense_approve"
    else:
        expense.status = "rejected"
        action = "expense_reject"
    write_log(db, user.id, action, {
        "expense_id": expense.id,
        "approved_amount_cents": expense.approved_amount_cents,
        "public": body.public,
        "note": body.review_note,
    })
    db.commit()
    db.refresh(expense)
    return expense


@router.get("/{expense_id}/timeline")
def expense_timeline(expense_id: int, db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    """项目方按费用展开：批准、资金占用、实际付款与退回，金额全部从基金与支出计算。"""
    require_roles(user, ("project_owner", "reviewer", "finance", "admin"))
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(404, "支出不存在")
    payments = list(db.scalars(
        select(Payment).where(Payment.expense_id == expense_id).order_by(Payment.id)))
    shares = list(db.scalars(
        select(FundShare).where(FundShare.expense_id == expense_id).order_by(FundShare.id)))
    paid_total = sum(
        s.amount_cents - s.refunded_cents for s in shares if s.status == "paid")
    reserved_total = sum(
        s.amount_cents for s in shares if s.status == "reserved")
    return {
        "expense_id": expense.id,
        "purpose_code": expense.purpose_code,
        "reason": expense.reason,
        "service_date": expense.service_date,
        "payee": expense.payee,
        "amount_cents": expense.amount_cents,
        "approved_amount_cents": expense.approved_amount_cents,
        "status": expense.status,
        "paid_total_cents": paid_total,
        "reserved_total_cents": reserved_total,
        "outstanding_cents": max(
            0, (expense.approved_amount_cents or 0) - paid_total),
        "payments": [{
            "payment_no": p.payment_no,
            "amount_cents": p.amount_cents,
            "status": p.status,
            "fail_reason": p.fail_reason,
            "poll_count": p.poll_count,
        } for p in payments],
        "attribution": [{
            "payment_id": s.payment_id,
            "fund_id": s.fund_id,
            "amount_cents": s.amount_cents,
            "refunded_cents": s.refunded_cents,
            "status": s.status,
        } for s in shares],
    }
