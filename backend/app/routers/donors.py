"""捐赠人操作端：承诺、到账通知、本人基金与用途视图、用途更正、改意冻结。

可见性红线：捐方只见本人到账/基金，以及获准公开（public）的支出用途；
看不到其他捐方身份，也看不到受助人/收款主体名单。
"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import current_user, require_roles
from ..models import (
    ArrivalNotice, Commitment, Expense, Fund, FundShare, User,
)
from ..schemas import (
    ArrivalIn, ArrivalOut, CommitmentIn, CommitmentOut, FreezeFundIn,
    FundOut, PurposeCorrectionIn,
)
from ..services import BizError, freeze_fund, write_log
from .finance import _verify_notice  # 复用核实逻辑

router = APIRouter(prefix="/api/donor", tags=["donor"])


@router.post("/commitments", response_model=CommitmentOut)
def create_commitment(body: CommitmentIn, db: Session = Depends(get_db),
                      user: User = Depends(current_user)):
    require_roles(user, ("donor",))
    if not body.purpose_codes:
        raise HTTPException(422, "至少声明一项允许用途")
    c = Commitment(
        donor_id=user.id, project_id=body.project_id,
        amount_cents=body.amount_cents, currency=body.currency,
        valid_from=body.valid_from, valid_to=body.valid_to, note=body.note,
    )
    c.purpose_codes = body.purpose_codes
    db.add(c)
    write_log(db, user.id, "commitment_create", {
        "commitment": body.model_dump(mode="json")})
    db.commit()
    db.refresh(c)
    return c


@router.get("/commitments", response_model=list[CommitmentOut])
def my_commitments(db: Session = Depends(get_db), user: User = Depends(current_user)):
    require_roles(user, ("donor",))
    return list(db.scalars(
        select(Commitment).where(Commitment.donor_id == user.id).order_by(Commitment.id)))


@router.post("/arrivals", response_model=ArrivalOut)
def report_arrival(body: ArrivalIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """捐方/银行端提交到账通知。重复外部流水号只计一笔（幂等）。"""
    require_roles(user, ("donor", "bank_operator"))
    commitment = db.get(Commitment, body.commitment_id)
    if commitment is None:
        raise HTTPException(404, "捐赠承诺不存在")
    if user.role == "donor" and commitment.donor_id != user.id:
        raise HTTPException(403, "只能为本人的捐赠承诺报到账")

    existing = db.scalar(
        select(ArrivalNotice).where(ArrivalNotice.external_ref == body.external_ref))
    if existing is not None:
        # 同一捐方（或同一流水）重复到账通知：标记重复，绝不重复入账
        if not existing.duplicated:
            existing.duplicated = True
            write_log(db, user.id, "arrival_duplicate", {
                "external_ref": body.external_ref,
                "note": "重复到账通知，只计第一笔",
            })
            db.commit()
            db.refresh(existing)
        return existing

    notice = ArrivalNotice(
        commitment_id=commitment.id, donor_id=commitment.donor_id,
        external_ref=body.external_ref,
        notified_amount_cents=body.notified_amount_cents,
        notified_currency=body.notified_currency,
        arrived_at=body.arrived_at, status="pending",
    )
    db.add(notice)
    write_log(db, user.id, "arrival_report", {"external_ref": body.external_ref})
    db.commit()
    db.refresh(notice)
    return notice


@router.get("/arrivals", response_model=list[ArrivalOut])
def my_arrivals(db: Session = Depends(get_db), user: User = Depends(current_user)):
    require_roles(user, ("donor",))
    return list(db.scalars(
        select(ArrivalNotice).where(ArrivalNotice.donor_id == user.id)
        .order_by(ArrivalNotice.id)))


@router.get("/funds", response_model=list[FundOut])
def my_funds(db: Session = Depends(get_db), user: User = Depends(current_user)):
    require_roles(user, ("donor",))
    return list(db.scalars(
        select(Fund).where(Fund.donor_id == user.id).order_by(Fund.id)))


@router.post("/funds/correct-purpose", response_model=FundOut)
def correct_purpose(body: PurposeCorrectionIn, db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    """用途更正：仅允许在该基金未发生任何份额占用/付款前进行。"""
    require_roles(user, ("donor", "finance"))
    fund = db.get(Fund, body.fund_id)
    if fund is None:
        raise HTTPException(404, "基金不存在")
    if user.role == "donor" and fund.donor_id != user.id:
        raise HTTPException(403, "只能更正本人基金的用途条件")
    if not body.purpose_codes:
        raise HTTPException(422, "用途列表不能为空")

    used = db.scalar(select(FundShare).where(FundShare.fund_id == fund.id).limit(1))
    if used is not None or fund.reserved_cents or fund.paid_cents:
        raise HTTPException(
            409, "该基金已发生资金占用或付款，用途更正只能发生在付款之前；历史不可删改")

    fund.purpose_codes = body.purpose_codes
    if body.valid_from is not None:
        fund.valid_from = body.valid_from
    if body.valid_to is not None:
        fund.valid_to = body.valid_to
    # 承诺条件同步留痕
    commitment = db.get(Commitment, fund.commitment_id)
    commitment.purpose_codes = body.purpose_codes
    write_log(db, user.id, "purpose_correct", {
        "fund_id": fund.id, "purpose_codes": body.purpose_codes})
    db.commit()
    db.refresh(fund)
    return fund


@router.post("/funds/freeze", response_model=FundOut)
def change_mind(body: FreezeFundIn, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    """捐方改意：不能删除历史，只冻结未用余额转人工协商。"""
    require_roles(user, ("donor",))
    fund = db.get(Fund, body.fund_id)
    if fund is None:
        raise HTTPException(404, "基金不存在")
    if fund.donor_id != user.id:
        raise HTTPException(403, "只能对本人基金操作")
    try:
        freeze_fund(db, fund, body.reason, user)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    db.refresh(fund)
    return fund


@router.get("/view")
def donor_view(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """捐方首页：本人到账/基金 + 获准公开的支出用途（隐去收款主体与他人身份）。"""
    require_roles(user, ("donor",))
    funds = list(db.scalars(
        select(Fund).where(Fund.donor_id == user.id).order_by(Fund.id)))
    arrivals = list(db.scalars(
        select(ArrivalNotice).where(ArrivalNotice.donor_id == user.id)
        .order_by(ArrivalNotice.id)))
    # 仅公开支出；不返回 payee（受助人/收款主体名单）、不返回其他捐方信息
    public_expenses = list(db.scalars(
        select(Expense).where(Expense.public.is_(True)).order_by(Expense.id)))

    # 本人基金在各公开支出上的承接份额（只看自己的钱用向了什么用途）
    my_fund_ids = [f.id for f in funds]
    my_shares = list(db.scalars(
        select(FundShare).where(FundShare.fund_id.in_(my_fund_ids)))) if my_fund_ids else []
    share_lines = [{
        "fund_id": s.fund_id,
        "expense_id": s.expense_id,
        "amount_cents": s.amount_cents,
        "refunded_cents": s.refunded_cents,
        "status": s.status,
    } for s in my_shares]

    return {
        "me": {"id": user.id, "display_name": user.display_name},
        "arrivals": [{
            "external_ref": a.external_ref,
            "amount_cents": a.notified_amount_cents,
            "currency": a.notified_currency,
            "status": a.status,
            "duplicated": a.duplicated,
            "reject_reason": a.reject_reason,
        } for a in arrivals],
        "funds": [{
            "fund_id": f.id,
            "purpose_codes": f.purpose_codes,
            "valid_from": f.valid_from, "valid_to": f.valid_to,
            "original_amount_cents": f.original_amount_cents,
            "usable_cents": f.usable_cents,
            "frozen_cents": f.frozen_cents,
            "reserved_cents": f.reserved_cents,
            "paid_cents": f.paid_cents,
            "refunded_cents": f.refunded_cents,
            "frozen_reason": f.frozen_reason,
        } for f in funds],
        "public_expenses": [{
            "expense_id": e.id,
            "purpose_code": e.purpose_code,
            "reason": e.reason,
            "service_date": e.service_date,
            "amount_cents": e.amount_cents,
            "status": e.status,
        } for e in public_expenses],
        "my_shares": share_lines,
    }
