"""本地员工账号创建的公共工具（2026-12-30 从 system_users 路由抽出）。

供两处复用：
- ``routes/v1/system_users.py`` 的 ``POST /v1/system/users/register``；
- ``services/hr_onboarding.py`` 的入职办理（建号 + 写花名册）。

口径与原实现完全一致：8 位数字登录账号、不含易混淆字符的 12 位初始口令、
中国大陆 11 位手机号校验。
"""

from __future__ import annotations

import re
import secrets
import string
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.models import Employee

#: 中国大陆手机号格式（前端 ``EmployeeRegister.vue`` / ``EmployeeManagement.vue`` 同口径）。
MOBILE_PATTERN = re.compile(r"^1\d{10}$")


def generate_initial_password(length: int = 12) -> str:
    """生成随机初始口令（字符集不含易混淆的 ``0/O``、``1/l/I``）。"""
    alphabet = string.ascii_letters + string.digits
    ambiguous = set("0O1lI")
    pool = [c for c in alphabet if c not in ambiguous]
    return "".join(secrets.choice(pool) for _ in range(length))


def next_login_account(db: Session) -> str:
    """生成唯一的 8 位数字登录账号（递增探测，极端情况用前缀兜底）。"""
    existing = {
        str(row)
        for row in db.execute(select(Employee.login_account)).scalars().all()
        if row
    }
    for candidate in range(10000000, 10000100):
        text = str(candidate)
        if text not in existing:
            return text
    fallback = f"u{uuid.uuid4().hex[:8]}"
    while fallback in existing:
        fallback = f"u{uuid.uuid4().hex[:8]}"
    return fallback


def new_local_employee_id() -> str:
    return f"LOCAL_{uuid.uuid4().hex[:16]}"


__all__ = [
    "MOBILE_PATTERN",
    "generate_initial_password",
    "new_local_employee_id",
    "next_login_account",
]
