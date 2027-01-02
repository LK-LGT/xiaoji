"""四色性格测试（招聘版）路由（2027-01-02 从独立服务并入喜又人力）。

公网（小程序 / H5，无登录）：
  GET  /v1/personality/positions/{code}
  POST /v1/personality/submissions         （X-Request-Id 幂等）
  GET  /v1/personality/t                  通用测评 H5
  GET  /v1/personality/t/{code}           岗位测评 H5
  GET  /v1/personality/r/{submission_id}?token=...   H5 报告

工作台管理（需登录 + 人事台账查看权限）：
  GET/POST /v1/personality/admin/positions
  POST     /v1/personality/admin/positions/{code}/toggle
  GET      /v1/personality/admin/qrcode.png
  GET      /v1/personality/admin/positions/{code}/qrcode.png
  GET      /v1/personality/admin/submissions（筛选 + 分页 50）
  GET      /v1/personality/admin/submissions/export（CSV）
  DELETE   /v1/personality/admin/submissions/{sid}
  POST     /v1/personality/admin/outbox/{event_id}/retry
"""

from __future__ import annotations

import csv
import hmac
import io
import json
import logging
import re
import secrets
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...core.db import get_db
from ...core.observability import safe_exception_text
from ...dependencies import get_current_user
from ...domain.models import Employee
from ...domain.personality_models import (
    PersonalityOutbox,
    PersonalityPosition,
    PersonalitySubmission,
)
from ...services.access_control import PermissionAction, build_access_context
from ...services.personality import core, logic, templates

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/personality")

PUBLIC_ERROR_MESSAGE = {
    "INVALID_NAME": "请填写姓名（1-30 个字）",
    "INVALID_PHONE": "请输入正确的 11 位手机号",
    "INVALID_ANSWERS": "答题数据不完整，请重新提交",
    "INVALID_REQUEST_ID": "请求标识无效",
    "INVALID_ID": "请求标识不一致，请刷新重试",
    "INVALID_PAYLOAD": "请求参数格式错误",
    "POSITION_NOT_FOUND": "该岗位测评不存在或已停用",
}
CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
MAX_DURATION_MS = 7_200_000
PAGE_SIZE = 50
FEISHU_STATUS_TEXT = {"sent": "已推送", "pending": "待推送", "dead": "推送失败"}


def _err(status: int, code: str, message: str = "") -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error_code": code, "message": message or PUBLIC_ERROR_MESSAGE.get(code, code)},
    )


def _request_base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _position_dict(pos: PersonalityPosition, *, request_base: str = "") -> dict:
    return {
        "code": pos.code,
        "name": pos.name,
        "active": bool(pos.active),
        "created_at": core.iso(pos.created_at),
        "entry_url": core.entry_url(pos.code, request_base),
    }


class SubmissionIn(BaseModel):
    id: str
    position_code: str = ""
    name: str = ""
    phone: str = ""
    answers: list[str] = []
    duration_ms: int | None = None


class PositionIn(BaseModel):
    name: str = ""


# ───────────────────────────── 公网 ─────────────────────────────


@router.get("/positions/{code}")
def get_position(code: str, request: Request, db: Session = Depends(get_db)):
    pos = db.scalar(select(PersonalityPosition).where(PersonalityPosition.code == code))
    if pos is None or not pos.active:
        return _err(404, "POSITION_NOT_FOUND")
    return JSONResponse(
        {
            "code": pos.code,
            "name": pos.name,
            "general": pos.code == logic.GENERAL_CODE,
        }
    )


@router.post("/submissions")
def create_submission(body: SubmissionIn, request: Request, db: Session = Depends(get_db)):
    request_id = (request.headers.get("X-Request-Id") or "").strip()
    if not REQUEST_ID_RE.fullmatch(request_id):
        return _err(400, "INVALID_REQUEST_ID")
    if body.id != request_id:
        return _err(422, "INVALID_ID")
    name = (body.name or "").strip()
    if not (1 <= len(name) <= 30):
        return _err(422, "INVALID_NAME")
    phone = (body.phone or "").strip()
    if not PHONE_RE.fullmatch(phone):
        return _err(422, "INVALID_PHONE")

    is_general = body.position_code == logic.GENERAL_CODE
    position_name = logic.GENERAL_NAME
    if not is_general:
        pos = db.scalar(
            select(PersonalityPosition).where(PersonalityPosition.code == body.position_code)
        )
        if pos is None or not pos.active:
            return _err(404, "POSITION_NOT_FOUND")
        position_name = pos.name

    answers = [str(a).strip().upper() for a in (body.answers or [])]
    if len(answers) != 40 or any(a not in logic.TYPES for a in answers):
        return _err(422, "INVALID_ANSWERS")

    existing = db.get(PersonalitySubmission, body.id)
    if existing is not None:
        return _existing_response(db, existing)

    counts = logic.count_types(answers)
    if body.duration_ms is not None and not (0 <= body.duration_ms <= MAX_DURATION_MS):
        duration_ms = None
    else:
        duration_ms = body.duration_ms
    now = core.utc_now()
    sub = PersonalitySubmission(
        id=body.id,
        position_code=body.position_code,
        position_name=position_name,
        name=name,
        phone=phone,
        d=counts["D"],
        i=counts["I"],
        s=counts["S"],
        c=counts["C"],
        dominant=logic.dominant_label(logic.dominant_types(counts)),
        answers=json.dumps(answers),
        duration_ms=duration_ms,
        created_at=now,
    )
    try:
        db.add(sub)
        event = core.enqueue_feishu(db, sub, now)
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.get(PersonalitySubmission, body.id)
        if existing is None:
            raise
        return _existing_response(db, existing)

    deliver_now(db, event, now)
    logger.info(
        "personality submission accepted submission_id=%s position_code=%s",
        sub.id,
        sub.position_code,
    )
    return JSONResponse(
        {"id": sub.id, "duplicate": False, "synced": event.status == "sent"}
    )


def deliver_now(db: Session, event: PersonalityOutbox, now=None) -> str:
    try:
        return core.deliver_event(db, event, now)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning(
            "personality outbox deliver failed event_id=%s error=%s",
            event.event_id,
            safe_exception_text(exc),
        )
        return "pending"


def _existing_response(db: Session, sub: PersonalitySubmission) -> JSONResponse:
    event = db.scalar(
        select(PersonalityOutbox)
        .where(
            PersonalityOutbox.submission_id == sub.id,
            PersonalityOutbox.event_type == "feishu_card",
        )
        .order_by(desc(PersonalityOutbox.id))
    )
    if event is None:
        return JSONResponse({"id": sub.id, "duplicate": True, "synced": True})
    if event.status == "sent":
        return JSONResponse({"id": sub.id, "duplicate": True, "synced": True})
    now = core.utc_now()
    if event.status == "pending" and (
        event.next_attempt_at is not None and event.next_attempt_at <= now
    ):
        deliver_now(db, event, now)
    return JSONResponse(
        {"id": sub.id, "duplicate": True, "synced": event.status == "sent"}
    )


def _questions_for(code: str) -> list[dict]:
    return logic.load_questions()


def _entry_html(code: str | None) -> HTMLResponse:
    questions = _questions_for(code or "")
    if code is None:
        html = templates.h5_page(
            code=logic.GENERAL_CODE,
            position_name=logic.GENERAL_NAME,
            questions=questions,
            type_info=logic.TYPE_INFO,
            privacy_text=templates.PRIVACY_TEXT,
            general=True,
        )
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})
    return HTMLResponse(
        templates.h5_message_page("该测评已停止", "该岗位测评已停止，请联系招聘人员获取新的二维码。"),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/t", response_class=HTMLResponse)
def h5_general():
    return _entry_html(None)


@router.get("/t/{code}", response_class=HTMLResponse)
def h5_position(code: str, db: Session = Depends(get_db)):
    pos = db.scalar(select(PersonalityPosition).where(PersonalityPosition.code == code))
    if pos is None:
        return HTMLResponse(
            templates.h5_message_page("测评不存在", "该岗位测评不存在，请确认二维码是否正确。"),
            status_code=404,
            headers={"Cache-Control": "no-store"},
        )
    if not pos.active:
        return HTMLResponse(
            templates.h5_message_page("该测评已停止", "该岗位测评已停止，请联系招聘人员获取新的二维码。"),
            headers={"Cache-Control": "no-store"},
        )
    html = templates.h5_page(
        code=pos.code,
        position_name=pos.name,
        questions=_questions_for(pos.code),
        type_info=logic.TYPE_INFO,
        privacy_text=templates.PRIVACY_TEXT,
        general=False,
    )
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@router.get("/r/{submission_id}", response_class=HTMLResponse)
def view_report(submission_id: str, token: str = "", db: Session = Depends(get_db)):
    secret = core.report_secret()
    expected = core.report_token(submission_id, secret) if secret else ""
    if not token or not expected or not hmac.compare_digest(token, expected):
        return HTMLResponse(
            templates.h5_message_page("链接无效", "报告链接无效，请确认链接是否完整。"),
            status_code=403,
        )
    sub = db.get(PersonalitySubmission, submission_id)
    if sub is None:
        return HTMLResponse(
            templates.h5_message_page("报告不存在", "没有找到这份测评报告。"),
            status_code=404,
        )
    html = templates.report_page(sub, logic.load_questions(), "Asia/Shanghai")
    return HTMLResponse(html, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


# ───────────────────────────── 工作台管理 ─────────────────────────────


def _ensure_access(db: Session, current_user: Employee) -> None:
    context = build_access_context(db, current_user)
    if not context.has_permission(PermissionAction.VIEW_HR_LEDGER):
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="无权访问性格测试管理")


def _ok(data: Any) -> dict:
    return {"code": 0, "data": data}


def _new_code() -> str:
    return "p_" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


def _csv_safe(value: Any) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


@router.get("/admin/positions")
def admin_positions(
    request: Request,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    _ensure_access(db, current_user)
    base = _request_base(request)
    rows = db.scalars(
        select(PersonalityPosition).order_by(PersonalityPosition.id.asc())
    ).all()
    return _ok(
        {
            "positions": [_position_dict(p, request_base=base) for p in rows],
            "general": {
                "code": logic.GENERAL_CODE,
                "name": logic.GENERAL_NAME,
                "entry_url": core.entry_url("", base),
            },
        }
    )


@router.post("/admin/positions")
def admin_create_position(
    body: PositionIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
):
    _ensure_access(db, current_user)
    name = (body.name or "").strip()
    if not (1 <= len(name) <= 30):
        return JSONResponse(status_code=400, content={"code": 400, "message": "岗位名称需 1-30 个字"})
    for _ in range(5):
        code = _new_code()
        exists = db.scalar(select(PersonalityPosition.id).where(PersonalityPosition.code == code))
        if exists is None:
            break
    else:
        return JSONResponse(status_code=500, content={"code": 500, "message": "生成岗位码失败"})
    pos = PersonalityPosition(code=code, name=name, active=True, created_at=core.utc_now())
    db.add(pos)
    db.commit()
    logger.info("personality position created code=%s operator_id=%s", code, current_user.id)
    return _ok({"position": _position_dict(pos, request_base=_request_base(request))})


@router.post("/admin/positions/{code}/toggle")
def admin_toggle_position(
    code: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
):
    _ensure_access(db, current_user)
    pos = db.scalar(select(PersonalityPosition).where(PersonalityPosition.code == code))
    if pos is None or pos.code == logic.GENERAL_CODE:
        return JSONResponse(status_code=404, content={"code": 404, "message": "岗位不存在"})
    pos.active = not pos.active
    db.commit()
    logger.info(
        "personality position toggled code=%s active=%s operator_id=%s",
        code,
        pos.active,
        current_user.id,
    )
    return _ok({"position": _position_dict(pos, request_base=_request_base(request))})


@router.get("/admin/qrcode.png")
def admin_general_qrcode(
    request: Request,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> Response:
    _ensure_access(db, current_user)
    url = core.entry_url("", _request_base(request))
    return Response(content=core.qr_png(url), media_type="image/png")


@router.get("/admin/positions/{code}/qrcode.png")
def admin_position_qrcode(
    code: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> Response:
    _ensure_access(db, current_user)
    pos = db.scalar(select(PersonalityPosition).where(PersonalityPosition.code == code))
    if pos is None:
        return JSONResponse(status_code=404, content={"code": 404, "message": "岗位不存在"})
    url = core.entry_url(pos.code, _request_base(request))
    return Response(content=core.qr_png(url), media_type="image/png")


def _submission_row(sub: PersonalitySubmission, event: PersonalityOutbox | None, base: str) -> dict:
    report_url = core.report_url(sub.id, base)
    return {
        "id": sub.id,
        "created_at": core.iso(sub.created_at),
        "created_at_text": core.beijing_fmt(sub.created_at),
        "name": sub.name,
        "phone": sub.phone,
        "position_code": sub.position_code,
        "position_name": sub.position_name,
        "dominant": sub.dominant,
        "dominant_text": logic.dominant_text(str(sub.dominant or "D").split("/")),
        "duration_ms": sub.duration_ms,
        "duration_text": logic.format_duration(sub.duration_ms),
        "counts": {"D": sub.d, "I": sub.i, "S": sub.s, "C": sub.c},
        "counts_text": f"D{sub.d} I{sub.i} S{sub.s} C{sub.c}",
        "report_url": report_url,
        "event_id": event.event_id if event else None,
        "feishu_status": event.status if event else "pending",
        "feishu_status_text": FEISHU_STATUS_TEXT.get(
            event.status if event else "pending", event.status if event else "pending"
        ),
        "feishu_error": (event.last_error if event else "") or "",
        "attempts": event.attempts if event else 0,
    }


def _latest_events(db: Session, submission_ids: list[str]) -> dict[str, PersonalityOutbox]:
    if not submission_ids:
        return {}
    events = db.scalars(
        select(PersonalityOutbox)
        .where(PersonalityOutbox.submission_id.in_(submission_ids))
        .order_by(PersonalityOutbox.id.asc())
    ).all()
    latest: dict[str, PersonalityOutbox] = {}
    for ev in events:
        latest[ev.submission_id] = ev
    return latest


@router.get("/admin/submissions")
def admin_submissions(
    request: Request,
    position: str = Query("", max_length=40),
    page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> dict:
    _ensure_access(db, current_user)
    base = _request_base(request)
    conditions = []
    if position:
        conditions.append(PersonalitySubmission.position_code == position)
    total = db.scalar(
        select(func.count()).select_from(PersonalitySubmission).where(*conditions)
    ) or 0
    rows = db.scalars(
        select(PersonalitySubmission)
        .where(*conditions)
        .order_by(desc(PersonalitySubmission.created_at), desc(PersonalitySubmission.id))
        .offset((page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE)
    ).all()
    events = _latest_events(db, [r.id for r in rows])
    positions = db.scalars(
        select(PersonalityPosition).order_by(PersonalityPosition.id.asc())
    ).all()
    pages = max(1, (int(total) + PAGE_SIZE - 1) // PAGE_SIZE)
    return _ok(
        {
            "rows": [_submission_row(r, events.get(r.id), base) for r in rows],
            "total": int(total),
            "page": page,
            "pages": pages,
            "page_size": PAGE_SIZE,
            "position": position,
            "positions": [{"code": p.code, "name": p.name} for p in positions],
        }
    )


@router.get("/admin/submissions/export")
def admin_export_submissions(
    position: str = Query("", max_length=40),
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
) -> Response:
    _ensure_access(db, current_user)
    conditions = []
    if position:
        conditions.append(PersonalitySubmission.position_code == position)
    rows = db.scalars(
        select(PersonalitySubmission)
        .where(*conditions)
        .order_by(desc(PersonalitySubmission.created_at), desc(PersonalitySubmission.id))
    ).all()
    events = _latest_events(db, [r.id for r in rows])
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["提交时间(北京时间)", "姓名", "手机号", "应聘岗位", "主导类型", "用时", "D", "I", "S", "C", "飞书状态"]
    )
    for r in rows:
        ev = events.get(r.id)
        status = ev.status if ev else "pending"
        writer.writerow(
            [
                _csv_safe(core.beijing_fmt(r.created_at)),
                _csv_safe(r.name),
                _csv_safe(r.phone),
                _csv_safe(r.position_name),
                _csv_safe(r.dominant),
                _csv_safe(logic.format_duration(r.duration_ms)),
                r.d,
                r.i,
                r.s,
                r.c,
                FEISHU_STATUS_TEXT.get(status, status),
            ]
        )
    stamp = core.beijing_fmt(core.utc_now()).replace("-", "").replace(":", "")[:8]
    filename = f"submissions_{stamp}.csv"
    content = "\ufeff" + buf.getvalue()
    logger.info(
        "personality export submissions rows=%d operator_id=%s", len(rows), current_user.id
    )
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/admin/submissions/{sid}")
def admin_delete_submission(
    sid: str,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
):
    _ensure_access(db, current_user)
    sub = db.get(PersonalitySubmission, sid)
    if sub is None:
        return JSONResponse(status_code=404, content={"code": 404, "message": "记录不存在"})
    pending = db.scalars(
        select(PersonalityOutbox).where(
            PersonalityOutbox.submission_id == sid,
            PersonalityOutbox.status == "pending",
        )
    ).all()
    for ev in pending:
        ev.status = "dead"
        ev.last_error = "submission_deleted"
        ev.next_attempt_at = None
    db.delete(sub)
    db.commit()
    logger.info("personality submission deleted submission_id=%s operator_id=%s", sid, current_user.id)
    return _ok({"deleted": sid})


@router.post("/admin/outbox/{event_id}/retry")
def admin_retry_outbox(
    event_id: str,
    db: Session = Depends(get_db),
    current_user: Employee = Depends(get_current_user),
):
    _ensure_access(db, current_user)
    ev = db.scalar(select(PersonalityOutbox).where(PersonalityOutbox.event_id == event_id))
    if ev is None:
        return JSONResponse(status_code=404, content={"code": 404, "message": "事件不存在"})
    if ev.status != "sent":
        ev.attempts = 0
        ev.status = "pending"
        ev.last_error = ""
        ev.next_attempt_at = core.utc_now() - timedelta(seconds=1)
        db.commit()
        deliver_now(db, ev)
    logger.info(
        "personality outbox retry event_id=%s submission_id=%s status=%s operator_id=%s",
        ev.event_id,
        ev.submission_id,
        ev.status,
        current_user.id,
    )
    return _ok({"event_id": ev.event_id, "status": ev.status, "error": ev.last_error})
