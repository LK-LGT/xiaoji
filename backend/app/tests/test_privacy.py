"""脱敏工具测试（2026-12-10，Task 8 review）。

飞书 ``open_id`` / ``union_id`` 属于平台身份，不能出现在日志、异常文本或
业务记录里；这里锁定 ``redact_text`` 的替换行为，防止后续改动回退。
"""

from __future__ import annotations

from backend.app.core.observability import safe_exception_text
from backend.app.services.privacy import redact_text


def test_redact_text_masks_feishu_open_id_and_union_id():
    text = "send to ou_7d8a9b0c1d2e and on_abc123XYZ failed"

    redacted = redact_text(text)

    assert "ou_7d8a9b0c1d2e" not in redacted
    assert "on_abc123XYZ" not in redacted
    assert "open_id:***" in redacted
    assert "union_id:***" in redacted


def test_redact_text_does_not_mangle_similar_words():
    text = "output_value union_id_field should stay"

    assert redact_text(text) == text


def test_safe_exception_text_applies_open_id_redaction():
    exc = RuntimeError("feishu rejected open_id=ou_deadbeef99")

    text = safe_exception_text(exc)

    assert "ou_deadbeef99" not in text
    assert "open_id:***" in text
