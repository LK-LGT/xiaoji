"""周报模板配置服务（2026-12-09）。

职责
----
1. 权限判定 —— 与前端菜单同一口径（``system:weekly-report:manage``）。
2. **字段模板** —— 管理员配置「通用字段」+「部门自定义字段」：
   - 通用字段：所有部门继承，部门可改标题 / 提示语 / 必填 / 顺序，不能删；
   - 部门字段：部门自己加，可删、可作表格版额外列；
   - 字段类型：长文本 / 数字 / 单选 / 多选 / 指标表格。
3. **草稿编辑 / 发布生效** —— 管理员改草稿不下发，点「发布」才生成新版本；
   主管端只读发布快照。
4. **模板快照** —— 每条周报保存时把当时生效的字段定义存进
   ``weekly_report.template_snapshot``，之后改模板不影响历史周报。
5. ISO 周工具 —— 周报按 ``2026-W50`` 归档。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.models import Department, Employee
from ..domain.weekly_report_models import (
    REPORT_TYPE_DEPARTMENT,
    WeeklyReportConfigVersion,
    WeeklyReportDeptConfig,
    WeeklyReportGeneralConfig,
    WeeklyReportGeneralVersion,
    WeeklyReportMetric,
)

WEEKLY_REPORT_MANAGE_PERMISSION = "system:weekly-report:manage"

# ── 字段类型 ────────────────────────────────────────────────────────────
FIELD_TEXT = "text"
FIELD_NUMBER = "number"
FIELD_SELECT = "select"
FIELD_MULTISELECT = "multiselect"
FIELD_METRIC_TABLE = "metric_table"
FIELD_TYPES: tuple[str, ...] = (
    FIELD_TEXT,
    FIELD_NUMBER,
    FIELD_SELECT,
    FIELD_MULTISELECT,
    FIELD_METRIC_TABLE,
)
FIELD_TYPE_LABELS = {
    FIELD_TEXT: "长文本",
    FIELD_NUMBER: "数字",
    FIELD_SELECT: "单选",
    FIELD_MULTISELECT: "多选",
    FIELD_METRIC_TABLE: "指标表格",
}

#: 默认通用字段（也是内置模板：没配过就用它，历史数据按这四个 key 对齐）
DEFAULT_TEXT_SECTIONS: tuple[dict, ...] = (
    {
        "key": "done",
        "title": "本周完成",
        "placeholder": "写清做成了什么，一行一件",
        "required": True,
        "type": FIELD_TEXT,
    },
    {
        "key": "data",
        "title": "关键数据",
        "placeholder": "引用表格版指标口径",
        "required": False,
        "type": FIELD_TEXT,
    },
    {
        "key": "next",
        "title": "下周计划",
        "placeholder": "下周要推进的事",
        "required": True,
        "type": FIELD_TEXT,
    },
    {
        "key": "help",
        "title": "问题与需要支持",
        "placeholder": "要谁配合、卡在哪",
        "required": False,
        "type": FIELD_TEXT,
    },
)

MAX_TEXT_SECTIONS = 16
MAX_SECTION_TITLE = 32
MAX_SECTION_PLACEHOLDER = 200
MAX_FIELD_OPTIONS = 30
MAX_OPTION_LENGTH = 32

#: 通用字段在本部门没显式排序时的落位偏移（新增通用字段排在本部门已有字段之后）
_GENERAL_ONLY_OFFSET = 1000


def week_key_for(day: date) -> str:
    """ISO 周标识，如 2026-12-09 → ``2026-W50``。"""
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def has_weekly_report_manage(db: Session, employee: Employee) -> bool:
    """这个员工有没有「周报维度管理」权限。

    ⚠️ **口径必须与前端一致**：前端 ``ROLE_UI_PERMISSIONS`` 里 hr/admin
    带这个串 ⇒ 这里按同一套角色解析判定，避免两处规则漂移。
    """
    from ..routes.auth import ROLE_UI_PERMISSIONS
    from ..services.access_control import build_access_context

    context = build_access_context(db, employee)
    for role in context.roles:
        if WEEKLY_REPORT_MANAGE_PERMISSION in ROLE_UI_PERMISSIONS.get(role, []):
            return True
    return False


# ─────────────────────────────────────────────────────────────────────────
# 字段模板：清洗 / 合并
# ─────────────────────────────────────────────────────────────────────────


def default_text_sections() -> list[dict]:
    """内置四段（带类型/选项等完整字段形态）。"""
    return normalize_fields([dict(section) for section in DEFAULT_TEXT_SECTIONS])


def _clean_options(raw: object) -> list[str]:
    options: list[str] = []
    if not isinstance(raw, list):
        return options
    for item in raw:
        text = str(item or "").strip()[:MAX_OPTION_LENGTH]
        if text and text not in options:
            options.append(text)
    return options[:MAX_FIELD_OPTIONS]


def normalize_fields(
    raw: object, *, allow_empty: bool = False
) -> list[dict]:
    """把配置里的字段模板收拾干净。

    - 非法 / 空 ⇒ ``allow_empty`` 为真时返回空，否则回落内置四段；
    - 字段名必填，空名字的行丢弃；
    - ``key`` 缺失或重复 ⇒ 生成新 key（带 key 的改名不动 key，历史数据按 key 对齐）；
    - 类型不认识 ⇒ 当长文本；单选/多选才保留选项；
    - ``sortOrder`` 按数组顺序重排。
    """
    if not isinstance(raw, list) or not raw:
        return [] if allow_empty else default_text_sections()

    result: list[dict] = []
    seen: set[str] = set()
    for item in raw[:MAX_TEXT_SECTIONS]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        key = str(item.get("key") or "").strip()
        if not key or key in seen:
            key = f"sec-{uuid.uuid4().hex[:8]}"
        seen.add(key)
        field_type = str(item.get("type") or FIELD_TEXT).strip()
        if field_type not in FIELD_TYPES:
            field_type = FIELD_TEXT
        options = (
            _clean_options(item.get("options"))
            if field_type in (FIELD_SELECT, FIELD_MULTISELECT)
            else []
        )
        result.append(
            {
                "key": key,
                "title": title[:MAX_SECTION_TITLE],
                "placeholder": str(item.get("placeholder") or "").strip()[
                    :MAX_SECTION_PLACEHOLDER
                ],
                "required": bool(item.get("required", False)),
                "type": field_type,
                "options": options,
                "sortOrder": len(result),
                "sheetColumn": bool(item.get("sheetColumn", False)),
            }
        )
    if result:
        return result
    return [] if allow_empty else default_text_sections()


#: 兼容旧名字（旧测试 / 旧调用点）
def normalize_text_sections(raw: object) -> list[dict]:
    return normalize_fields(raw)


def merge_fields(general: Iterable[dict], department: Iterable[dict]) -> list[dict]:
    """通用字段 ⊕ 部门字段 → 部门实际看到的字段列表。

    口径（2026-12-09 用户确认）：
    - 同 key（或同标题）⇒ 视为同一字段，部门可覆盖标题/提示语/必填/顺序，
      **类型与选项由通用模板决定**；
    - 部门新加的字段 ⇒ ``source="department"``；
    - 通用新增、本部门没提到的字段 ⇒ 追加在后面（``source="general"``），
      所以管理员加通用字段后所有部门下一屏就有；
    - 通用字段不会被某个部门删掉。
    """
    general_list = list(general)
    by_key = {f["key"]: f for f in general_list}
    by_title = {str(f.get("title") or ""): f for f in general_list}

    merged: list[dict] = []
    used_general: set[str] = set()

    for item in department:
        key = str(item.get("key") or "")
        base = by_key.get(key) or by_title.get(str(item.get("title") or ""))
        if base is None:
            merged.append({**item, "source": "department"})
            continue
        used_general.add(base["key"])
        merged.append(
            {
                "key": base["key"],
                "title": str(item.get("title") or base["title"])[:MAX_SECTION_TITLE],
                "placeholder": str(
                    item.get("placeholder", base["placeholder"]) or ""
                )[:MAX_SECTION_PLACEHOLDER],
                "required": bool(item.get("required", base.get("required", False))),
                "type": base.get("type", FIELD_TEXT),
                "options": list(base.get("options") or []),
                "sortOrder": int(
                    item.get("sortOrder", base.get("sortOrder", 0)) or 0
                ),
                "sheetColumn": bool(
                    item.get("sheetColumn", base.get("sheetColumn", False))
                ),
                "source": "general",
            }
        )

    for base in general_list:
        if base["key"] in used_general:
            continue
        merged.append(
            {
                **base,
                "sortOrder": int(base.get("sortOrder", 0) or 0) + _GENERAL_ONLY_OFFSET,
                "source": "general",
            }
        )

    merged.sort(key=lambda f: f.get("sortOrder", 0))
    for index, field in enumerate(merged):
        field["sortOrder"] = index
    return merged


# ─────────────────────────────────────────────────────────────────────────
# 通用字段模板（草稿 + 发布）
# ─────────────────────────────────────────────────────────────────────────


def get_or_create_general_config(
    db: Session, *, report_type: str = REPORT_TYPE_DEPARTMENT
) -> WeeklyReportGeneralConfig:
    """按 ``report_type`` 取通用模板行；员工模板首次访问时懒创建。

    ⚠️ 2026-12-10 起不再假设 id=1：主管周报、员工周报各有一行，
    自增 id 顺序取决于谁先被访问。
    """
    row = db.scalars(
        select(WeeklyReportGeneralConfig).where(
            WeeklyReportGeneralConfig.report_type == report_type
        )
    ).first()
    if row is None:
        row = WeeklyReportGeneralConfig(
            report_type=report_type, fields=default_text_sections()
        )
        db.add(row)
        db.flush()
    return row


def general_draft_fields(
    db: Session, *, report_type: str = REPORT_TYPE_DEPARTMENT
) -> list[dict]:
    row = db.scalars(
        select(WeeklyReportGeneralConfig).where(
            WeeklyReportGeneralConfig.report_type == report_type
        )
    ).first()
    raw = row.fields if row is not None else None
    return normalize_fields(raw)


def replace_general_fields(
    db: Session, fields: object, *, report_type: str = REPORT_TYPE_DEPARTMENT
) -> WeeklyReportGeneralConfig:
    """保存通用字段**草稿**（要 ``publish_general_fields`` 才下发）。"""
    row = get_or_create_general_config(db, report_type=report_type)
    row.fields = normalize_fields(fields)
    db.flush()
    return row


def latest_general_version(
    db: Session, *, report_type: str = REPORT_TYPE_DEPARTMENT
) -> WeeklyReportGeneralVersion | None:
    return db.scalars(
        select(WeeklyReportGeneralVersion)
        .where(WeeklyReportGeneralVersion.report_type == report_type)
        .order_by(WeeklyReportGeneralVersion.version.desc())
    ).first()


def published_general_fields(
    db: Session, *, report_type: str = REPORT_TYPE_DEPARTMENT
) -> list[dict]:
    """主管/员工端读的通用字段（最新发布快照；没发布过回落到内置四段）。"""
    row = latest_general_version(db, report_type=report_type)
    payload = dict(row.payload) if row is not None and row.payload else {}
    fields = payload.get("fields")
    return normalize_fields(fields)


def publish_general_fields(
    db: Session,
    publisher_id: str | None,
    *,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> WeeklyReportGeneralVersion:
    """把通用字段草稿发布成新版本（内容没变不新增版本）。"""
    payload = {"fields": general_draft_fields(db, report_type=report_type)}
    latest = latest_general_version(db, report_type=report_type)
    if latest is not None and latest.payload == payload:
        return latest
    row = WeeklyReportGeneralVersion(
        report_type=report_type,
        version=(latest.version + 1) if latest else 1,
        payload=payload,
        published_by=publisher_id,
        published_at=datetime.now(),
    )
    db.add(row)
    db.flush()
    return row


def serialize_general_config(
    db: Session, *, report_type: str = REPORT_TYPE_DEPARTMENT
) -> dict:
    """后台「通用模板」编辑区用。"""
    draft = general_draft_fields(db, report_type=report_type)
    latest = latest_general_version(db, report_type=report_type)
    if latest is None:
        # 没发布过任何版本 ⇒ 后端按内置四段兜底，等价于「v1 已发布」
        fallback = default_text_sections()
        return {
            "fields": draft,
            "publishedVersion": 1,
            "publishedAt": None,
            "hasUnpublishedChanges": draft != fallback,
        }
    return {
        "fields": draft,
        "publishedVersion": latest.version,
        "publishedAt": latest.published_at.isoformat(),
        "hasUnpublishedChanges": latest.payload != {"fields": draft},
    }


# ─────────────────────────────────────────────────────────────────────────
# 部门配置（草稿）
# ─────────────────────────────────────────────────────────────────────────


def get_or_create_dept_config(
    db: Session,
    department_id: str,
    *,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> WeeklyReportDeptConfig:
    # ⚠️ 主键是 (report_type, department_id)，不能再用单值 db.get。
    config = db.get(WeeklyReportDeptConfig, (report_type, department_id))
    if config is None:
        config = WeeklyReportDeptConfig(
            report_type=report_type,
            department_id=department_id,
            extra_columns=[],
        )
        db.add(config)
        db.flush()
    return config


def list_metrics(
    db: Session,
    department_id: str,
    *,
    active_only: bool = True,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> list[WeeklyReportMetric]:
    stmt = select(WeeklyReportMetric).where(
        WeeklyReportMetric.report_type == report_type,
        WeeklyReportMetric.department_id == department_id,
    )
    if active_only:
        stmt = stmt.where(WeeklyReportMetric.active.is_(True))
    stmt = stmt.order_by(WeeklyReportMetric.sort_order, WeeklyReportMetric.id)
    return list(db.scalars(stmt).all())


def dept_draft_fields(
    db: Session,
    department_id: str,
    *,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> list[dict]:
    """本部门**自己那份**字段（含对通用字段的覆盖 + 部门字段），不是合并后的。"""
    config = db.get(WeeklyReportDeptConfig, (report_type, department_id))
    raw = config.text_sections if config is not None else None
    return normalize_fields(raw, allow_empty=True)


def build_draft_payload(
    db: Session,
    department: Department,
    *,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> dict:
    """草稿的「可发布形态」—— 也是发布快照的内容。"""
    config = db.get(WeeklyReportDeptConfig, (report_type, department.id))
    metrics = list_metrics(
        db, department.id, active_only=False, report_type=report_type
    )
    fields = dept_draft_fields(
        db, department.id, report_type=report_type
    )
    return {
        "extraColumns": list(config.extra_columns or []) if config else [],
        "enabled": True if config is None else bool(config.enabled),
        # 兼容旧字段名：老版本发布快照里只有 textSections
        "textSections": fields,
        "fields": fields,
        "metrics": [
            {
                "metricKey": m.metric_key,
                "name": m.name,
                "target": m.target,
                "unit": m.unit,
                "sortOrder": m.sort_order,
                "active": m.active,
            }
            for m in metrics
        ],
    }


def replace_dept_config(
    db: Session,
    department: Department,
    *,
    extra_columns: list[str],
    metrics: list[dict],
    fields: list[dict] | None = None,
    text_sections: list[dict] | None = None,
    enabled: bool = True,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> WeeklyReportDeptConfig:
    """整部门覆盖保存**草稿**（不生效，要 ``publish_dept_config`` 才下发）。

    - ``fields`` 是页面上看到的整张表（通用字段的覆盖 + 部门字段）；
    - ``metricKey`` 为空 ⇒ 新指标，生成新 key；
    - 配置里没有的旧指标 ⇒ 删除（历史值已快照，不影响）。
    """
    config = get_or_create_dept_config(
        db, department.id, report_type=report_type
    )
    config.extra_columns = [c.strip() for c in extra_columns if c and c.strip()]
    config.text_sections = normalize_fields(
        fields if fields is not None else text_sections, allow_empty=True
    )
    config.enabled = enabled

    existing = {
        m.metric_key: m
        for m in list_metrics(
            db, department.id, active_only=False, report_type=report_type
        )
    }
    kept_keys: set[str] = set()

    for index, item in enumerate(metrics):
        name = (item.get("name") or "").strip()
        if not name:
            continue
        key = (item.get("metricKey") or "").strip()
        row = existing.get(key) if key else None
        if row is None:
            key = key or str(uuid.uuid4())
            row = WeeklyReportMetric(
                report_type=report_type,
                department_id=department.id,
                metric_key=key,
                name=name,
            )
            db.add(row)
        row.name = name
        row.target = (item.get("target") or "").strip()
        row.unit = (item.get("unit") or "").strip()
        row.sort_order = index
        row.active = bool(item.get("active", True))
        kept_keys.add(row.metric_key)

    for key, row in existing.items():
        if key not in kept_keys:
            db.delete(row)

    db.flush()
    return config


# ─────────────────────────────────────────────────────────────────────────
# 发布（主管端只认这个）
# ─────────────────────────────────────────────────────────────────────────


def latest_published(
    db: Session,
    department_id: str,
    *,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> WeeklyReportConfigVersion | None:
    return db.scalars(
        select(WeeklyReportConfigVersion)
        .where(
            WeeklyReportConfigVersion.report_type == report_type,
            WeeklyReportConfigVersion.department_id == department_id,
        )
        .order_by(WeeklyReportConfigVersion.version.desc())
    ).first()


def published_payload(
    db: Session,
    department_id: str,
    *,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> dict | None:
    row = latest_published(db, department_id, report_type=report_type)
    return dict(row.payload) if row is not None and row.payload else None


def publish_dept_config(
    db: Session,
    department: Department,
    publisher_id: str | None,
    *,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> WeeklyReportConfigVersion:
    """把当前草稿发布成新版本（内容没变则不新增版本）。"""
    payload = build_draft_payload(db, department, report_type=report_type)
    latest = latest_published(db, department.id, report_type=report_type)
    if latest is not None and latest.payload == payload:
        return latest
    row = WeeklyReportConfigVersion(
        report_type=report_type,
        department_id=department.id,
        version=(latest.version + 1) if latest else 1,
        payload=payload,
        published_by=publisher_id,
        published_at=datetime.now(),
    )
    db.add(row)
    db.flush()
    return row


def _payload_fields(payload: dict | None) -> list[dict]:
    if not payload:
        return []
    raw = payload.get("fields")
    if raw is None:
        raw = payload.get("textSections")
    return normalize_fields(raw, allow_empty=True)


def _extra_columns(payload: dict | None, fields: list[dict]) -> list[str]:
    """表格版额外列 = 历史「额外列」配置 ∪ 标了「作表格额外列」的字段。"""
    result: list[str] = []
    for name in list((payload or {}).get("extraColumns") or []):
        text = str(name).strip()
        if text and text not in result:
            result.append(text)
    for field in fields:
        if field.get("source") == "department" and field.get("sheetColumn"):
            title = str(field.get("title") or "").strip()
            if title and title not in result:
                result.append(title)
    return result


# ─────────────────────────────────────────────────────────────────────────
# 序列化
# ─────────────────────────────────────────────────────────────────────────


def serialize_dept_config(
    db: Session,
    department: Department,
    *,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> dict:
    """**后台编辑区**用：草稿内容 + 发布状态。"""
    draft = build_draft_payload(db, department, report_type=report_type)
    latest = latest_published(db, department.id, report_type=report_type)
    general = published_general_fields(db, report_type=report_type)
    merged = merge_fields(general, draft["fields"])
    metrics = list_metrics(
        db, department.id, active_only=False, report_type=report_type
    )
    return {
        "departmentId": department.id,
        "departmentName": department.name,
        "enabled": draft["enabled"],
        "extraColumns": draft["extraColumns"],
        "fields": merged,
        # 兼容旧字段名
        "textSections": merged,
        "generalFields": general,
        "metrics": [
            {
                "id": m.id,
                "metricKey": m.metric_key,
                "name": m.name,
                "target": m.target,
                "unit": m.unit,
                "sortOrder": m.sort_order,
                "active": m.active,
            }
            for m in metrics
        ],
        "publishedVersion": latest.version if latest else None,
        "publishedAt": latest.published_at.isoformat() if latest else None,
        "hasUnpublishedChanges": latest is None or latest.payload != draft,
    }


def serialize_effective_config(
    db: Session,
    department: Department,
    *,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> dict:
    """**主管端 / 员工端 / 汇总**用：只读最新发布快照。

    字段 = 通用发布快照 ⊕ 部门发布快照；部门没有发布版本时
    ``published=False``，后端拒绝提交（避免拿草稿当正式模板收数据）。
    """
    latest = latest_published(db, department.id, report_type=report_type)
    payload = dict(latest.payload) if latest is not None and latest.payload else None
    general = published_general_fields(db, report_type=report_type)
    fields = merge_fields(general, _payload_fields(payload))
    if payload is None:
        return {
            "departmentId": department.id,
            "departmentName": department.name,
            "published": False,
            "publishedVersion": None,
            "publishedAt": None,
            "enabled": True,
            "extraColumns": [],
            "fields": fields,
            "textSections": fields,
            "metrics": [],
        }
    return {
        "departmentId": department.id,
        "departmentName": department.name,
        "published": True,
        "publishedVersion": latest.version,
        "publishedAt": latest.published_at.isoformat(),
        "enabled": bool(payload.get("enabled", True)),
        "extraColumns": _extra_columns(payload, fields),
        "fields": fields,
        "textSections": fields,
        "metrics": [
            {
                "id": 0,
                "metricKey": m.get("metricKey"),
                "name": m.get("name", ""),
                "target": m.get("target", ""),
                "unit": m.get("unit", ""),
                "sortOrder": m.get("sortOrder", 0),
                "active": bool(m.get("active", True)),
            }
            for m in (payload.get("metrics") or [])
        ],
    }


def snapshot_for_report(
    db: Session,
    department: Department,
    *,
    report_type: str = REPORT_TYPE_DEPARTMENT,
) -> list[dict[str, Any]]:
    """保存周报时写进 ``template_snapshot`` 的字段定义。"""
    return serialize_effective_config(
        db, department, report_type=report_type
    )["fields"]
