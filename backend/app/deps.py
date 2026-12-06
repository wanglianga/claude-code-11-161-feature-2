"""演练用身份切换：请求头 X-User-Id 指定当前操作人，后端按角色鉴权。

本地演练平台不设密码；生产系统需替换为真实认证。
"""
from __future__ import annotations

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from .database import get_db
from .models import User


def current_user(x_user_id: int | None = Header(default=None),
                 db: Session = Depends(get_db)) -> User:
    if x_user_id is None:
        raise HTTPException(status_code=401, detail="缺少 X-User-Id 请求头（请先选择登录身份）")
    user = db.get(User, x_user_id)
    if user is None:
        raise HTTPException(status_code=401, detail=f"用户 {x_user_id} 不存在")
    return user


def require_roles(user: User, roles: tuple[str, ...]) -> None:
    if user.role not in roles:
        raise HTTPException(
            status_code=403,
            detail=f"当前身份 {user.display_name}（{user.role}）无权操作，需要角色 {roles}",
        )
