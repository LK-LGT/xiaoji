"""四色性格测试（招聘版）核心：报告签名、飞书 webhook 卡片、outbox 投递。

2027-01-02 从独立服务 ``四色性格测试复刻/04-招聘版`` 并入。
- 飞书：群自定义机器人 webhook（签名校验），卡片里只放业务字段 + 报告链接；
  日志只记 target/status/耗时/attempt/错误类，**不记姓名、手机号、webhook 地址**。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import logging
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.config import settings
from ...core.observability import log_outbound
from ...domain.personality_models import PersonalityOutbox, PersonalitySubmission
from . import logic

logger = logging.getLogger(__name__)

OUTBOUND_TIMEOUT_S = 5.0
MAX_ATTEMPTS = 8
RETRY_DELAYS_S = (30, 60, 300, 900, 3600, 21600)
BATCH_LIMIT = 20
REPORT_TOKEN_LEN = 24


def utc_now() -> datetime:
    """返回 UTC 的 naive datetime（与业务库 DateTime 列一致）。"""
    return datetime.now(UTC).replace(tzinfo=None)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    dt = dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_iso(value: str) -> datetime:
    s = (value or "").strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def beijing_fmt(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return (dt + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")


def report_secret() -> str:
    return (settings.personality_report_secret or settings.auth_token_secret or "").strip()


def report_token(submission_id: str, secret: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), f"report:{submission_id}".encode(), hashlib.sha256
    ).hexdigest()[:REPORT_TOKEN_LEN]


def public_base(request_base: str = "") -> str:
    base = (settings.personality_public_base_url or request_base or "").rstrip("/")
    return base


def entry_url(code: str, request_base: str = "") -> str:
    """H5 测评入口地址；``code`` 为空时返回通用测评入口 /t。"""
    base = public_base(request_base)
    return f"{base}/t/{code}" if code else f"{base}/t"


def report_url(submission_id: str, request_base: str = "") -> str | None:
    base = public_base(request_base)
    if not base:
        return None
    secret = report_secret()
    if not secret:
        return None
    return f"{base}/r/{submission_id}?token={report_token(submission_id, secret)}"


def qr_png(url: str) -> bytes:
    import segno

    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="png", scale=8, border=2)
    return buf.getvalue()


def build_card_payload(submission: PersonalitySubmission, url: str | None) -> dict:
    tops = str(submission.dominant or "D").split("/")
    lines = [
        f"**姓名：**{submission.name}",
        f"**应聘岗位：**{submission.position_name}",
        f"**手机号：**{submission.phone}",
        f"**主导类型：**{logic.dominant_text(tops)}",
        f"**四色分数：**D {submission.d} / I {submission.i} / S {submission.s} / C {submission.c}",
        f"**用时：**{logic.format_duration(submission.duration_ms)}",
        f"**提交时间：**{beijing_fmt(submission.created_at)}",
    ]
    elements: list[dict] = [
        {"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}}
    ]
    if url:
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "type": "primary",
                        "text": {"tag": "plain_text", "content": "查看完整报告"},
                        "url": url,
                    }
                ],
            }
        )
    return {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": "新的四色性格测评提交"},
                "template": "blue",
            },
            "elements": elements,
        },
    }


def feishu_sign(secret: str, timestamp: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    code = hmac.new(
        key=string_to_sign.encode("utf-8"), msg=b"", digestmod=hashlib.sha256
    ).digest()
    return base64.b64encode(code).decode("utf-8")


def send_card(payload: dict, attempt: int, submission_id: str) -> tuple[bool, str]:
    """向飞书群 webhook 发卡片。返回 (是否成功, 错误码)。"""
    t0 = time.perf_counter()
    url = (settings.personality_feishu_webhook_url or "").strip()
    if not url:
        log_outbound(
            target="feishu_webhook",
            method="POST",
            path="/open-apis/bot/v2/hook",
            status=None,
            duration_ms=0.0,
            attempt=attempt,
            error="not_configured",
        )
        return False, "FEISHU_NOT_CONFIGURED"
    body = dict(payload)
    if settings.personality_feishu_webhook_secret:
        ts = str(int(time.time()))
        body["timestamp"] = ts
        body["sign"] = feishu_sign(settings.personality_feishu_webhook_secret, ts)
    status: int | None = None
    err = ""
    try:
        try:
            resp = httpx.post(url, json=body, timeout=OUTBOUND_TIMEOUT_S)
        except httpx.TimeoutException:
            err = "FEISHU_TIMEOUT"
            return False, err
        except httpx.HTTPError:
            err = "FEISHU_NETWORK"
            return False, err
        status = resp.status_code
        if status == 200:
            try:
                data = resp.json()
            except Exception:
                data = {}
            code = data.get("code", data.get("StatusCode", -1)) if isinstance(data, dict) else -1
            if code == 0:
                return True, ""
            err = "FEISHU_REJECTED"
            return False, err
        err = f"FEISHU_HTTP_{status}"
        return False, err
    finally:
        log_outbound(
            target="feishu_webhook",
            method="POST",
            path="/open-apis/bot/v2/hook",
            status=status,
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            attempt=attempt,
            error=err or None,
        )
        logger.info(
            "personality outbox send submission_id=%s attempt=%s status=%s error=%s",
            submission_id,
            attempt,
            "ok" if not err else "fail",
            err or "-",
        )


def enqueue_feishu(
    session: Session, submission: PersonalitySubmission, now: datetime | None = None
) -> PersonalityOutbox:
    now = now or utc_now()
    url = report_url(submission.id)
    payload = build_card_payload(submission, url)
    event = PersonalityOutbox(
        event_id="evt_" + uuid.uuid4().hex[:16],
        submission_id=submission.id,
        event_type="feishu_card",
        payload=__import__("json").dumps(payload, ensure_ascii=False),
        status="pending",
        attempts=0,
        last_error="",
        next_attempt_at=None,
        created_at=now,
        sent_at=None,
    )
    session.add(event)
    return event


def _retry_delay(attempts: int) -> int:
    idx = min(max(attempts - 2, 0), len(RETRY_DELAYS_S) - 1)
    return RETRY_DELAYS_S[idx]


def deliver_event(
    session: Session, event: PersonalityOutbox, now: datetime | None = None
) -> str:
    now = now or utc_now()
    if event.status != "pending":
        return event.status
    if event.attempts >= MAX_ATTEMPTS:
        event.status = "dead"
        event.next_attempt_at = None
        session.commit()
        return event.status
    event.attempts += 1
    import json

    payload = json.loads(event.payload)
    ok, err = send_card(payload, event.attempts, event.submission_id)
    if ok:
        event.status = "sent"
        event.sent_at = now
        event.last_error = ""
        event.next_attempt_at = None
    else:
        event.last_error = err
        event.next_attempt_at = now + timedelta(seconds=_retry_delay(event.attempts))
    session.commit()
    logger.info(
        "personality outbox delivered event_id=%s submission_id=%s status=%s attempt=%s",
        event.event_id,
        event.submission_id,
        event.status,
        event.attempts,
    )
    return event.status


def process_due(session: Session, now: datetime | None = None) -> int:
    now = now or utc_now()
    due = (
        session.scalars(
            select(PersonalityOutbox)
            .where(
                PersonalityOutbox.status == "pending",
                PersonalityOutbox.next_attempt_at.is_not(None),
                PersonalityOutbox.next_attempt_at <= now,
            )
            .order_by(PersonalityOutbox.id)
            .limit(BATCH_LIMIT)
        )
        .all()
    )
    for ev in due:
        deliver_event(session, ev, now)
    return len(due)
