"""员工周报提醒配置服务（2026-12-10）。

职责
----
1. **单行配置的懒创建** —— ``weekly_report_reminder_config`` 固定 id=1，
   首次读取（管理页打开 / 调度器首轮）时用模型默认值建行，之后只更新。
2. **序列化 / 更新** —— API 用 camelCase，数据库用 snake_case；
   写入时记录操作人 ``updated_by`` 与 ``updated_at``，便于追溯「谁改的提醒时间」。
3. **时钟可注入** —— ``update_config(..., now=...)`` 便于测试固定时间，
   不依赖系统时钟、不 sleep。

⚠️ 星期口径：``first_weekday`` / ``second_weekday`` 采用 **1=周一 … 7=周日**
（ISO ``date.isoweekday()``），默认 5 = 周五、1 = 周一。
调度器（Task 8）必须用同一口径比较，不要混用 ``datetime.weekday()``（0=周一）。

本模块只做配置读写；真正的提醒发送在调度器里，配置由调度器消费。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..domain.weekly_report_models import WeeklyReportReminderConfig

#: 单行配置固定主键
CONFIG_ID = 1

#: API camelCase → 模型属性
_FIELD_MAP: dict[str, str] = {
    "enabled": "enabled",
    "firstWeekday": "first_weekday",
    "firstTime": "first_time",
    "secondEnabled": "second_enabled",
    "secondWeekday": "second_weekday",
    "secondTime": "second_time",
    "hrDigestEnabled": "hr_digest_enabled",
}


def _utcnow() -> datetime:
    """与模型 ``_now`` 保持一致：UTC、去掉 tzinfo（数据库存 naive UTC）。"""
    return datetime.now(UTC).replace(tzinfo=None)


def get_or_create_config(db: Session) -> WeeklyReportReminderConfig:
    """取单行配置；不存在则按模型默认值创建。

    并发安全：两处同时首读时，唯一主键会让其中一个 commit 失败；
    此时回滚并重新读取已存在的行，而不是把 500 抛给调用方。
    """
    config = db.get(WeeklyReportReminderConfig, CONFIG_ID)
    if config is not None:
        return config

    config = WeeklyReportReminderConfig(id=CONFIG_ID)
    db.add(config)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        config = db.get(WeeklyReportReminderConfig, CONFIG_ID)
        if config is None:  # pragma: no cover - 理论上不可达
            raise
        return config
    db.refresh(config)
    return config


def serialize_config(config: WeeklyReportReminderConfig) -> dict[str, Any]:
    """转成前端使用的 camelCase 结构。"""
    return {
        "enabled": bool(config.enabled),
        "firstWeekday": int(config.first_weekday),
        "firstTime": config.first_time,
        "secondEnabled": bool(config.second_enabled),
        "secondWeekday": int(config.second_weekday),
        "secondTime": config.second_time,
        "hrDigestEnabled": bool(config.hr_digest_enabled),
    }


def update_config(
    db: Session,
    *,
    data: dict[str, Any],
    actor_id: str,
    now: datetime | None = None,
) -> WeeklyReportReminderConfig:
    """写入配置并记录操作人。

    ``data`` 使用 API 的 camelCase 键（路由 ``model_dump(by_alias=True)``）；
    PUT 语义是整体替换：路由模型给缺省字段填了默认值，调用方应提交完整配置。
    """
    config = get_or_create_config(db)
    for api_key, attr in _FIELD_MAP.items():
        if api_key in data and data[api_key] is not None:
            setattr(config, attr, data[api_key])
    config.updated_by = actor_id
    config.updated_at = now or _utcnow()
    db.commit()
    db.refresh(config)
    return config
