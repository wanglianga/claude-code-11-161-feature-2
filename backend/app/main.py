"""FastAPI 应用入口。"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import Base, engine, get_db
from .deps import current_user
from .models import AuditLog, User
from .routers import auth, bank, donors, expenses, finance, partner
from .seed import ensure_seeded, reset_database


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    db = next(get_db())
    try:
        ensure_seeded(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="公益资助使用平台（本地虚构演练）",
    version="1.0.0",
    description="定向捐赠基金承接、审批、模拟付款与退回演练；所有金额整数分，全部为虚构数据。",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(donors.router)
app.include_router(expenses.router)
app.include_router(finance.router)
app.include_router(bank.router)
app.include_router(partner.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "system": "grant-platform-drill"}


@app.post("/api/admin/reset")
def reset(db: Session = Depends(get_db), user: User = Depends(current_user)):
    from .deps import require_roles
    require_roles(user, ("admin",))
    return reset_database(db)


@app.get("/api/admin/audit")
def audit(limit: int = 100, db: Session = Depends(get_db),
          user: User = Depends(current_user)):
    from .deps import require_roles
    require_roles(user, ("admin", "finance"))
    rows = list(db.scalars(
        select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)))
    return [{
        "id": r.id, "actor_id": r.actor_id, "action": r.action,
        "detail": r.detail, "created_at": r.created_at,
    } for r in rows]
