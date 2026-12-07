"""飞书电子表格客户端测试（不发真实请求）。"""

from __future__ import annotations

import json

import httpx
import pytest

from backend.app.services.feishu_client import FeishuClient, FeishuError
from backend.app.services.feishu_sheets import (
    LINK_SHARE_TENANT_EDITABLE,
    FeishuSheetsClient,
)


def _client(*responses: dict):
    """构造带假 transport 的 sheets 客户端；token 请求自动返回假 token。"""
    captured: list[httpx.Request] = []
    queue = list(responses)

    class _Transport:
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            captured.append(request)
            if "tenant_access_token" in request.url.path:
                return httpx.Response(
                    200,
                    json={"code": 0, "tenant_access_token": "tok-1", "expire": 7200},
                )
            if not queue:
                return httpx.Response(500, json={"code": 500, "msg": "no mock"})
            return httpx.Response(200, json=queue.pop(0))

    client = FeishuClient(
        app_id="a", app_secret="s", transport=_Transport(), max_retries=0,
        sleep=lambda _: None,
    )
    return FeishuSheetsClient(client), captured


def _body(request: httpx.Request) -> dict:
    return json.loads(request.content)


def test_create_spreadsheet_sends_title_and_folder():
    sheets, calls = _client(
        {
            "code": 0,
            "data": {
                "spreadsheet": {
                    "title": "考勤-2026-12",
                    "url": "https://x.feishu.cn/sheets/sst-1",
                    "spreadsheet_token": "sst-1",
                    "folder_token": "fld-1",
                }
            },
        }
    )

    result = sheets.create_spreadsheet("考勤-2026-12", folder_token="fld-1")

    assert result == {
        "spreadsheet_token": "sst-1",
        "url": "https://x.feishu.cn/sheets/sst-1",
        "title": "考勤-2026-12",
        "folder_token": "fld-1",
    }
    req = calls[-1]
    assert req.method == "POST"
    assert req.url.path == "/open-apis/sheets/v3/spreadsheets"
    assert _body(req) == {"title": "考勤-2026-12", "folder_token": "fld-1"}


def test_create_spreadsheet_omits_empty_folder():
    sheets, calls = _client(
        {"code": 0, "data": {"spreadsheet": {"spreadsheet_token": "sst-2", "url": "u"}}}
    )

    result = sheets.create_spreadsheet("t")

    assert result["title"] == "t"
    assert result["folder_token"] is None
    assert _body(calls[-1]) == {"title": "t"}


def test_list_sheets_returns_sheets():
    sheets, calls = _client(
        {"code": 0, "data": {"sheets": [{"sheet_id": "s1", "title": "Sheet1"}]}}
    )

    assert sheets.list_sheets("sst-1") == [{"sheet_id": "s1", "title": "Sheet1"}]
    req = calls[-1]
    assert req.method == "GET"
    assert req.url.path == "/open-apis/sheets/v3/spreadsheets/sst-1/sheets/query"


def test_write_values_uses_put_and_value_range():
    sheets, calls = _client({"code": 0, "data": {"updatedCells": 4}})

    sheets.write_values("sst-1", "s1!A1:B2", [["a", "b"], ["c", "d"]])

    req = calls[-1]
    assert req.method == "PUT"
    assert req.url.path == "/open-apis/sheets/v2/spreadsheets/sst-1/values"
    assert _body(req) == {
        "valueRange": {"range": "s1!A1:B2", "values": [["a", "b"], ["c", "d"]]}
    }


def test_batch_update_uses_post():
    sheets, calls = _client({"code": 0, "data": {}})

    value_ranges = [{"range": "s1!A1:B1", "values": [["a", "b"]]}]
    sheets.batch_update("sst-1", value_ranges)

    req = calls[-1]
    assert req.method == "POST"  # ⚠️ PUT 会 404
    assert req.url.path == "/open-apis/sheets/v2/spreadsheets/sst-1/values_batch_update"
    assert _body(req) == {"valueRanges": value_ranges}


def test_set_link_share_defaults_to_tenant_readable():
    sheets, calls = _client({"code": 0, "data": {"permission_public": {}}})

    sheets.set_link_share("sst-1")

    req = calls[-1]
    assert req.method == "PATCH"
    assert req.url.path == "/open-apis/drive/v1/permissions/sst-1/public"
    assert req.url.params["type"] == "sheet"
    assert _body(req) == {"link_share_entity": "tenant_readable"}


def test_set_link_share_accepts_editable():
    sheets, calls = _client({"code": 0, "data": {}})

    sheets.set_link_share("sst-1", LINK_SHARE_TENANT_EDITABLE)

    assert _body(calls[-1]) == {"link_share_entity": "tenant_editable"}


def test_delete_spreadsheet_uses_sheet_type():
    sheets, calls = _client({"code": 0, "data": {}})

    sheets.delete_spreadsheet("sst-1")

    req = calls[-1]
    assert req.method == "DELETE"
    assert req.url.path == "/open-apis/drive/v1/files/sst-1"
    assert req.url.params["type"] == "sheet"


def test_permission_error_is_raised():
    sheets, _ = _client({"code": 99991672, "msg": "Access denied"})

    with pytest.raises(FeishuError) as exc_info:
        sheets.create_spreadsheet("t")

    assert exc_info.value.code == 99991672
