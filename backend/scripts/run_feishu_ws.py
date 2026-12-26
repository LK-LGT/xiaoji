"""Run the SDK-authenticated Feishu receiver beside the HTTP backend.

Usage:
  repo layout:      python backend/scripts/run_feishu_ws.py
  container layout: python scripts/run_feishu_ws.py   (cwd=/app)

HTTP source validation is unchanged; only SDK callbacks enter business handlers.
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
_BACKEND_DIR = SCRIPTS_DIR.parent


def _resolve_package() -> str:
    """Return the importable package prefix for the current layout."""
    if (_BACKEND_DIR / "app" / "core").is_dir():
        # Production container: /app/app/... → package ``app``
        if str(_BACKEND_DIR) not in sys.path:
            sys.path.insert(0, str(_BACKEND_DIR))
        os.chdir(_BACKEND_DIR)
        return "app"
    # Repo layout: <repo>/backend/app/... → package ``backend.app``
    repo_root = _BACKEND_DIR.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    try:
        from dotenv import dotenv_values

        app_env = dotenv_values(_BACKEND_DIR / ".env")
        if app_env.get("DATABASE_URL"):
            os.environ["DATABASE_URL"] = app_env["DATABASE_URL"]
    except Exception:  # noqa: BLE001 - env file is optional
        pass
    os.chdir(_BACKEND_DIR)
    return "backend.app"


PKG = _resolve_package()


def _module(name: str):
    return importlib.import_module(f"{PKG}.{name}")


def dispatch(body: dict[str, Any]) -> dict[str, Any]:
    feishu_bot = _module("routes.feishu_bot")
    feishu_approval_sync = _module("services.feishu_approval_sync")
    feishu_event = _module("services.feishu_event")
    org_change_queue = _module("services.org_change_queue")

    extract_event_type = feishu_bot.extract_event_type
    BOT_EVENT_TYPES = feishu_bot.BOT_EVENT_TYPES
    receive_bot_event_body_sync = feishu_bot.receive_bot_event_body_sync
    build_dedup_key = org_change_queue.build_dedup_key
    enqueue_event = org_change_queue.enqueue_event
    parse_contact_event = org_change_queue.parse_contact_event

    get_sessionmaker = _module("core.db").get_sessionmaker

    event_type = extract_event_type(body)
    with get_sessionmaker()() as db:
        if event_type in BOT_EVENT_TYPES:
            # ⚠️ 用**同步版** —— 飞书 SDK 的回调是同步的，
            #   不能直接 await。同步版内部会起自己的事件循环。
            result = receive_bot_event_body_sync(db, body)
        elif event_type.startswith("contact."):
            parsed = parse_contact_event(body)
            if parsed is None:
                return {"code": 0, "message": "Unsupported contact event"}
            kind, resource_type, resource_id, payload = parsed
            event_id = (body.get("header") or {}).get("event_id")
            enqueue_event(
                db,
                kind,
                resource_type,
                resource_id,
                payload,
                dedup_key=build_dedup_key(
                    kind, resource_type, resource_id, event_id=event_id
                ),
            )
            result = {"code": 0}
        elif event_type.startswith("approval.") or event_type == "out_approval":
            event = feishu_event.parse_event(body)
            result = feishu_approval_sync.apply_feishu_approval_event(
                db,
                plan_type=event.plan_type,
                plan_id=event.plan_id,
                feishu_status=event.instance_status,
                instance_id=event.instance_code or event.event_id,
                correlation_key=event.correlation_key,
                approval_code=event.approval_code,
            )
            result = {"code": 0, "data": str(type(result).__name__)}
        else:
            raise ValueError(f"Unsupported event type: {event_type}")
        db.commit()
        logging.info(
            "Processed event type=%s result=%s",
            event_type,
            result.get("message", "ok"),
        )
        return result


def main() -> None:
    import lark_oapi as lark
    from lark_oapi.event.callback.model.p2_card_action_trigger import (
        P2CardActionTriggerResponse,
    )

    settings = _module("core.config").settings

    if not settings.feishu_app_id or not settings.feishu_app_secret:
        raise SystemExit("Missing FEISHU_APP_ID or FEISHU_APP_SECRET")

    def on_event(event):
        dispatch(json.loads(lark.JSON.marshal(event)))

    def on_card(event):
        result = dispatch(json.loads(lark.JSON.marshal(event)))
        return P2CardActionTriggerResponse(
            {"toast": {"type": "info", "content": result.get("message", "已处理")}}
        )

    builder = lark.EventDispatcherHandler.builder("", "")
    for method in (
        "register_p2_im_message_receive_v1",
        "register_p2_contact_user_created_v3",
        "register_p2_contact_user_updated_v3",
        "register_p2_contact_user_deleted_v3",
        "register_p2_contact_department_created_v3",
        "register_p2_contact_department_updated_v3",
        "register_p2_contact_department_deleted_v3",
        # SDK 版本不同，审批事件注册方法名不同；有其一即可。
        "register_p2_approval_instance_status_changed_v4",
        "register_p2_approval_approval_updated_v4",
    ):
        register = getattr(builder, method, None)
        if register is None:
            logging.warning("Event register method not available in this SDK: %s", method)
            continue
        builder = register(on_event)
    # Opening the bot chat is a subscribed notification, not a form request.
    builder = builder.register_p2_im_chat_access_event_bot_p2p_chat_entered_v1(
        lambda event: None
    )
    builder = builder.register_p1_customized_event("out_approval", on_event)
    builder = builder.register_p2_card_action_trigger(on_card)
    client = lark.ws.Client(
        settings.feishu_app_id,
        settings.feishu_app_secret,
        event_handler=builder.build(),
        log_level=lark.LogLevel.INFO,
    )
    # SDK INFO logs contain signed WebSocket URLs. Keep credentials out of logs.
    logging.getLogger("Lark").setLevel(logging.WARNING)
    logging.info("Starting Feishu business receiver (package=%s)", PKG)
    client.start()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    main()
