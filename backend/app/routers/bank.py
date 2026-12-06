"""虚构银行操作端：为付款号预置/更正演练结果（成功、明确失败、暂未知）。

约束：银行端只登记结果与查询，真实资金动作由财务流程驱动；
未知期间财务只能凭原付款号查询，不能重发新付款。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import current_user, require_roles
from ..models import SimBankRecord, User
from ..schemas import SimBankIn, SimBankOut
from ..services import write_log

router = APIRouter(prefix="/api/bank", tags=["bank"])


@router.post("/records", response_model=SimBankOut)
def upsert_record(body: SimBankIn, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    require_roles(user, ("bank_operator", "admin"))
    if body.declared_outcome not in ("success", "failed", "unknown"):
        raise HTTPException(422, "演练结果只能是 success / failed / unknown")
    record = db.scalar(select(SimBankRecord).where(SimBankRecord.ref_no == body.ref_no))
    if record is None:
        record = SimBankRecord(
            ref_no=body.ref_no, record_type=body.record_type,
            amount_cents=body.amount_cents,
            declared_outcome=body.declared_outcome, note=body.note)
        db.add(record)
        action = "bank_record_create"
    else:
        record.declared_outcome = body.declared_outcome
        record.note = body.note
        record.amount_cents = body.amount_cents
        action = "bank_record_update"
    write_log(db, user.id, action, body.model_dump())
    db.commit()
    db.refresh(record)
    return record


@router.get("/records", response_model=list[SimBankOut])
def list_records(db: Session = Depends(get_db), user: User = Depends(current_user)):
    require_roles(user, ("bank_operator", "finance", "admin"))
    return list(db.scalars(select(SimBankRecord).order_by(SimBankRecord.id)))
