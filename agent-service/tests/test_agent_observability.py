"""agent-service 可观测性验收测试：入口日志 + LLM 出站日志 + 脱敏。"""

from __future__ import annotations

import logging

import pytest
from app import observability
from app.openai_client import OpenAICompatibleClient
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records]


def test_request_log_has_trace_id_and_does_not_leak_authorization(caplog):
    app = FastAPI()
    app.add_middleware(observability.RequestLogMiddleware)

    @app.get("/ping")
    def ping():
        return {"ok": True}

    caplog.set_level(logging.INFO)
    with TestClient(app) as client:
        resp = client.get(
            "/ping",
            headers={
                "X-Request-Id": "agent-req-1",
                "Authorization": "Bearer AGENT_SERVICE_SECRET",
            },
        )

    assert resp.status_code == 200
    line = next(m for m in _messages(caplog) if m.startswith("agent_request "))
    assert "trace_id=agent-req-1" in line
    assert "method=GET" in line
    assert "path=/ping" in line
    assert "status=200" in line
    assert "duration_ms=" in line
    assert "AGENT_SERVICE_SECRET" not in caplog.text


def test_llm_outbound_logs_attempt_without_api_key(caplog):
    class _Response:
        status_code = 500

    class _Client:
        def post(self, *args, **kwargs):
            return _Response()

    client = OpenAICompatibleClient(
        api_key="AGENT_MODEL_SECRET",
        base_url="https://llm.example/v1",
        model="test-model",
        max_retries=0,
    )
    client._client = _Client()
    caplog.set_level(logging.WARNING)

    data, error = client._post({})

    assert data == {}
    assert error
    line = next(m for m in _messages(caplog) if m.startswith("outbound target=llm"))
    assert "status=500" in line
    assert "duration_ms=" in line
    assert "attempt=0" in line
    assert "retry=0" in line
    assert "AGENT_MODEL_SECRET" not in caplog.text
