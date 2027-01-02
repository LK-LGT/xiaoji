"""飞书端小绩「查员工考勤」（2026-12-27）。

覆盖：
1. 意图路由：查询（只读）与异议（写）互不抢；
2. 月份解析：默认本月 / M月 / ISO / 上个月 / 跨年；
3. 面向对象解析：本人 / 唯一姓名 / 重名 + 部门消歧 / 长名优先 / 查不到；
4. 可见范围：HR 全员、主管汇报线、普通员工本人；看不到与不存在同一话术；
5. 端到端回卡：月度汇总 + 异常日期明细；无数据提示。
"""

from __future__ import annotations

import asyncio
import io
import json
from datetime import date

import pytest

from backend.app.domain.models import (
    AttendanceRecord,
    Department,
    Employee,
    FeishuIdentity,
    HrDepartmentConfig,
)
from backend.app.routes import feishu_bot as feishu_bot_routes
from backend.app.services import feishu_attendance_query as faq
from backend.app.services import feishu_intent

# ===========================================================================
# 1. 意图路由
# ===========================================================================


@pytest.mark.parametrize(
    "text",
    [
        "查一下谢楚华 11 月考勤",
        "帮我查谢楚华本月的考勤记录",
        "调取李凯 2026年11月的考勤",
        "看下张三的考勤情况",
        "导出我上个月的打卡记录",
        # 2026-12-27 18:12 生产真实提问：没有动词
        "谢楚华 2026年12月考勤",
        "谢楚华 12月考勤",
        "谢楚华的考勤",
    ],
)
def test_query_texts_route_to_attendance_query(text):
    assert feishu_intent.detect_intent(text) == feishu_intent.INTENT_ATTENDANCE_QUERY


@pytest.mark.parametrize(
    "text",
    [
        "我这个月考勤好像不对",
        "11月1号和7号我是休息，不是缺卡",
        "查一下我11月考勤，我有异议",
        "11月20号我请假了，帮我复核一下考勤",
    ],
)
def test_dispute_texts_stay_attendance_dispute(text):
    assert feishu_intent.detect_intent(text) == feishu_intent.INTENT_ATTENDANCE


def test_non_attendance_text_is_unaffected():
    assert feishu_intent.detect_intent("你好") == feishu_intent.INTENT_NONE


@pytest.mark.parametrize(
    "text",
    [
        "考勤规则是什么",
        "公司考勤制度怎么算",
        "12月考勤规则是怎么样的",
        "我的考勤",
        "我12月考勤有错误",
        "11月1号缺卡了",
        "12月缺卡了",
    ],
)
def test_rule_questions_and_self_claims_are_not_query(text):
    assert feishu_intent.detect_intent(text) != feishu_intent.INTENT_ATTENDANCE_QUERY


# ===========================================================================
# 2. 月份解析
# ===========================================================================


@pytest.mark.parametrize(
    ("text", "today", "year", "month", "explicit"),
    [
        ("查张三考勤", date(2026, 12, 27), 2026, 12, False),
        ("查张三 11月考勤", date(2026, 12, 27), 2026, 11, True),
        ("查张三 2026年11月考勤", date(2026, 12, 27), 2026, 11, True),
        ("查张三 2026-11 考勤", date(2026, 12, 27), 2026, 11, True),
        ("查张三 2026/11 考勤", date(2026, 12, 27), 2026, 11, True),
        ("查张三上个月考勤", date(2026, 12, 27), 2026, 11, True),
        ("查张三月考勤", date(2026, 12, 27), 2026, 12, False),
        ("查张三 12月考勤", date(2027, 1, 5), 2026, 12, True),
        ("查张三本月考勤", date(2026, 12, 27), 2026, 12, True),
    ],
)
def test_parse_query_month(text, today, year, month, explicit):
    draft = faq.parse_query(text, today=today)
    assert (draft.year, draft.month, draft.explicit_month) == (year, month, explicit)
    assert draft.period == f"{year}-{month:02d}"


def test_query_month_range_full_vs_month_to_date():
    today = date(2026, 12, 27)
    prev = faq.parse_query("查张三 2026年11月考勤", today=today)
    assert faq.query_month_range(prev, today=today) == (
        date(2026, 11, 1),
        date(2026, 11, 30),
    )
    cur = faq.parse_query("查张三本月考勤", today=today)
    assert faq.query_month_range(cur, today=today) == (
        date(2026, 12, 1),
        date(2026, 12, 27),
    )


# ===========================================================================
# 3. 面向对象解析
# ===========================================================================


def _emp(eid: str, name: str, dept: str, **kw) -> Employee:
    return Employee(
        id=eid,
        name=name,
        department_id=dept,
        employment_status="active",
        account_status="enabled",
        **kw,
    )


def test_resolve_target_self_and_not_found():
    viewer = _emp("E1", "王五", "D_OPS")
    assert faq.resolve_target([viewer], "查我考勤", viewer=viewer).kind == "found"
    assert faq.resolve_target([viewer], "查张三考勤", viewer=viewer).kind == "not_found"
    # 没传 viewer 时「我」不指向任何人
    assert faq.resolve_target([viewer], "查我考勤").kind == "not_found"


def test_resolve_target_longer_name_wins():
    a = _emp("E1", "张三", "D1")
    b = _emp("E2", "张三丰", "D1")
    res = faq.resolve_target([a, b], "查张三丰考勤")
    assert res.kind == "found"
    assert res.target.id == "E2"


def test_resolve_target_duplicate_name_disambiguated_by_department():
    a = _emp("E1", "李艳梅", "D_HR")
    b = _emp("E2", "李艳梅", "D_OPS")
    names = {"D_HR": "人事行政部", "D_OPS": "运营部"}

    ambiguous = faq.resolve_target([a, b], "查李艳梅 12月考勤", department_names=names)
    assert ambiguous.kind == "ambiguous"
    assert {c.id for c in ambiguous.candidates} == {"E1", "E2"}

    found = faq.resolve_target(
        [a, b], "查李艳梅 运营部 12月考勤", department_names=names
    )
    assert found.kind == "found"
    assert found.target.id == "E2"


# ===========================================================================
# 4 & 5. 端到端：可见范围 + 回卡
# ===========================================================================


def _message_event(
    text: str, *, open_id: str = "ou_hr", message_id: str = "om_q_1"
) -> dict:
    return {
        "schema": "2.0",
        "header": {
            "event_id": f"evt_{message_id}",
            "event_type": "im.message.receive_v1",
            "token": "tok",
        },
        "event": {
            "sender": {
                "sender_id": {"open_id": open_id, "user_id": "u_test"},
                "sender_type": "user",
            },
            "message": {
                "message_id": message_id,
                "chat_id": "oc_test",
                "chat_type": "p2p",
                "message_type": "text",
                "content": json.dumps({"text": text}, ensure_ascii=False),
            },
        },
    }


class _Client:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.uploads: list[tuple[str, bytes, str]] = []
        self.file_messages: list[dict] = []

    def send_card_message(self, receive_id, card, **kwargs):
        self.calls.append((receive_id, card))
        return {}

    def upload_file(self, filename, content, *, file_type="xlsx"):
        self.uploads.append((filename, content, file_type))
        return f"file_key_{len(self.uploads)}"

    def send_file_message(
        self, receive_id, file_key, *, receive_id_type="open_id", title=""
    ):
        self.file_messages.append(
            {
                "receive_id": receive_id,
                "file_key": file_key,
                "receive_id_type": receive_id_type,
                "title": title,
            }
        )
        return {}


def _run_with_client(
    db, text: str, *, open_id: str, message_id: str
) -> tuple[dict, _Client]:
    client = _Client()
    body = _message_event(text, open_id=open_id, message_id=message_id)
    result = asyncio.run(
        feishu_bot_routes._handle_message_event(db, client, body)
    )
    return result, client


def _run(db, text: str, *, open_id: str, message_id: str) -> tuple[dict, list]:
    client = _Client()
    body = _message_event(text, open_id=open_id, message_id=message_id)
    result = asyncio.run(
        feishu_bot_routes._handle_message_event(db, client, body)
    )
    return result, client.calls


@pytest.fixture()
def people(db):
    db.add_all(
        [
            Department(id="D_HR", name="人事行政部", active=True),
            Department(id="D_TECH", name="AI技术部", active=True),
            Department(id="D_OPS", name="运营部", active=True),
        ]
    )
    db.flush()

    hr = _emp("E_HR", "林雅静", "D_HR", position="人事主管", feishu_open_id="ou_hr")
    mgr = _emp("E_MGR", "赵主管", "D_TECH", position="技术主管", feishu_open_id="ou_mgr")
    emp = _emp("E_EMP", "谢楚华", "D_TECH", position="分拣员", manager_id="E_MGR")
    other = _emp("E_OTHER", "李凯", "D_OPS", position="FDE")
    plain = _emp("E_PLAIN", "王五", "D_OPS", position="专员", feishu_open_id="ou_plain")
    ly1 = _emp("E_LY1", "李艳梅", "D_TECH", position="专员")
    ly2 = _emp("E_LY2", "李艳梅", "D_OPS", position="专员")
    db.add_all([hr, mgr, emp, other, plain, ly1, ly2])
    db.flush()
    db.add(HrDepartmentConfig(id="HDC_1", department_id="D_HR", active=True))
    db.add_all(
        [
            FeishuIdentity(
                id="FI_HR",
                employee_id="E_HR",
                identity_type="open_id",
                identity_value="ou_hr",
                active=True,
            ),
            FeishuIdentity(
                id="FI_MGR",
                employee_id="E_MGR",
                identity_type="open_id",
                identity_value="ou_mgr",
                active=True,
            ),
            FeishuIdentity(
                id="FI_PLAIN",
                employee_id="E_PLAIN",
                identity_type="open_id",
                identity_value="ou_plain",
                active=True,
            ),
        ]
    )
    # 谢楚华 2026-12：12-10 缺下班卡、12-11 正常（本地测试库无排班配置 →
    # 按有排班口径，异常由 anomaly_types / check_*_result 给出）
    db.add_all(
        [
            AttendanceRecord(
                employee_id="E_EMP",
                work_date=date(2026, 12, 10),
                shift_seq=0,
                task_shift_type=0,
                check_in_time=1765382400,
                check_in_result="Normal",
                check_out_time=None,
                check_out_result="Lack",
                anomaly_types=["missing_punch"],
            ),
            AttendanceRecord(
                employee_id="E_EMP",
                work_date=date(2026, 12, 11),
                shift_seq=0,
                task_shift_type=0,
                check_in_time=1765468800,
                check_in_result="Normal",
                check_out_time=1765501200,
                check_out_result="Normal",
                anomaly_types=[],
            ),
        ]
    )
    db.flush()
    return {
        "hr": hr,
        "mgr": mgr,
        "emp": emp,
        "other": other,
        "plain": plain,
        "ly1": ly1,
        "ly2": ly2,
    }


def test_hr_queries_employee_gets_month_summary_and_days(db, people):
    result, calls = _run(
        db, "查一下谢楚华 2026年12月考勤", open_id="ou_hr", message_id="om_q_hr"
    )
    assert result["message"] == "已返回考勤查询结果"
    assert calls[0][0] == "ou_hr"
    dumped = json.dumps(calls[0][1], ensure_ascii=False)
    assert "谢楚华" in dumped
    assert "AI技术部" in dumped
    assert "2026 年 12 月" in dumped
    assert "月度汇总" in dumped
    assert "异常日期明细" in dumped
    assert "缺下班卡" in dumped
    assert "12-10" in dumped or "12 月 10 日" in dumped or "12/10" in dumped
    assert "正常 1 天" in dumped
    assert "缺卡 1 天" in dumped


def test_manager_sees_reporting_line_only(db, people):
    result, calls = _run(
        db, "查一下谢楚华 2026年12月考勤", open_id="ou_mgr", message_id="om_q_mgr"
    )
    assert result["message"] == "已返回考勤查询结果"
    assert "谢楚华" in json.dumps(calls[0][1], ensure_ascii=False)


def test_out_of_scope_and_nonexistent_share_same_wording(db, people):
    r1, c1 = _run(
        db, "查一下李凯 2026年12月考勤", open_id="ou_mgr", message_id="om_q_scope"
    )
    r2, c2 = _run(
        db, "查一下不存在的人 2026年12月考勤", open_id="ou_mgr", message_id="om_q_none"
    )
    assert r1["message"] == r2["message"] == "未找到可查员工"
    assert json.dumps(c1[0][1], ensure_ascii=False) == json.dumps(c2[0][1], ensure_ascii=False)


def test_plain_employee_can_only_query_self(db, people):
    r1, c1 = _run(
        db, "查一下李凯 2026年12月考勤", open_id="ou_plain", message_id="om_q_plain1"
    )
    assert r1["message"] == "未找到可查员工"

    r2, c2 = _run(
        db, "查我 2026年12月考勤", open_id="ou_plain", message_id="om_q_plain2"
    )
    assert r2["message"] == "已返回考勤查询结果"
    assert "王五" in json.dumps(c2[0][1], ensure_ascii=False)


def test_duplicate_name_asks_for_department(db, people):
    result, calls = _run(
        db, "查李艳梅 2026年12月考勤", open_id="ou_hr", message_id="om_q_dup"
    )
    assert result["message"] == "同名员工，已请补充部门"
    dumped = json.dumps(calls[0][1], ensure_ascii=False)
    assert "AI技术部" in dumped and "运营部" in dumped

    result2, calls2 = _run(
        db, "查李艳梅 运营部 2026年12月考勤", open_id="ou_hr", message_id="om_q_dup2"
    )
    assert result2["message"] == "已返回考勤查询结果"
    assert "运营部" in json.dumps(calls2[0][1], ensure_ascii=False)


def test_employee_without_records_gets_empty_hint(db, people):
    result, calls = _run(
        db, "查李凯 2026年12月考勤", open_id="ou_hr", message_id="om_q_empty"
    )
    assert result["message"] == "已返回考勤查询结果"
    assert "暂无考勤排班或打卡数据" in json.dumps(calls[0][1], ensure_ascii=False)


def test_dispute_phrase_still_routes_to_dispute_in_route(db, people):
    """「我这个月考勤好像不对」仍走异议反问，不会被查询抢走。"""
    result, calls = _run(
        db, "我这个月考勤好像不对", open_id="ou_hr", message_id="om_q_dispute"
    )
    assert result["message"] == "已反问日期"
    assert "需要你补充日期" in json.dumps(calls[0][1], ensure_ascii=False)


# ===========================================================================
# 8. 表格导出（2026-12-27 19:06 李凯：「我要表格的」）
# ===========================================================================


@pytest.mark.parametrize(
    "text",
    ["我要表格的", "导出表格", "发我 excel", "给我一份表格版", "下载明细"],
)
def test_export_request_detected(text):
    assert faq.is_attendance_export_request(text) is True


@pytest.mark.parametrize(
    "text",
    ["考勤表格怎么填", "表格是什么", "考勤表在哪里看", "今天天气不错", "查谢楚华 12月考勤"],
)
def test_export_request_not_detected(text):
    assert faq.is_attendance_export_request(text) is False


def test_query_card_mentions_export_hint(db, people):
    result, calls = _run(
        db, "查谢楚华 2026年12月考勤", open_id="ou_hr", message_id="om_q_hint"
    )
    assert result["message"] == "已返回考勤查询结果"
    assert "我要表格的" in json.dumps(calls[0][1], ensure_ascii=False)


def test_followup_export_after_query_sends_xlsx(db, people):
    from openpyxl import load_workbook

    r1, client = _run_with_client(
        db, "查谢楚华 2026年12月考勤", open_id="ou_hr", message_id="om_e_1"
    )
    assert r1["message"] == "已返回考勤查询结果"
    assert client.uploads == [] and client.file_messages == []

    r2, client = _run_with_client(
        db, "我要表格的", open_id="ou_hr", message_id="om_e_2"
    )
    assert r2["message"] == "已发送考勤表格"
    assert len(client.uploads) == 1
    filename, content, file_type = client.uploads[0]
    assert filename == "谢楚华_2026年12月_考勤记录.xlsx"
    assert file_type == "xlsx"
    assert content[:2] == b"PK"
    assert len(client.file_messages) == 1
    sent = client.file_messages[0]
    assert sent["receive_id"] == "ou_hr"
    assert sent["file_key"] == "file_key_1"
    assert sent["title"] == filename

    # 模板版两 sheet：「考勤」每日符号 +「飞书打卡明细」每日考勤结果
    workbook = load_workbook(io.BytesIO(content))
    assert workbook.sheetnames == ["考勤", "飞书打卡明细"]
    summary = workbook["考勤"]
    assert summary["A3"].value == "AI技术部"
    assert summary["B3"].value == "谢楚华"
    # 12-10 缺卡 → 缺；12-11 正常 → √
    assert summary["L3"].value == "缺"
    assert summary["M3"].value == "√"
    detail = workbook["飞书打卡明细"]
    assert detail["A3"].value == "谢楚华"
    assert detail["C3"].value == "分拣员"
    # 12-10 缺下班卡；12-11 正常上下班（00:00 / 09:00）
    assert detail["AF3"].value == "正常(00:00),缺卡(-)"
    assert detail["AG3"].value == "正常(00:00),正常(09:00)"


def test_followup_export_without_context_gets_hint(db, people):
    result, client = _run_with_client(
        db, "我要表格的", open_id="ou_hr", message_id="om_e_hint"
    )
    assert result["message"] == "表格导出：缺少查询上下文"
    assert client.uploads == [] and client.file_messages == []
    assert "考勤表格" in json.dumps(client.calls[0][1], ensure_ascii=False)


def test_same_message_query_with_export_keyword_sends_file(db, people):
    result, client = _run_with_client(
        db, "查谢楚华 2026年12月考勤 表格", open_id="ou_hr", message_id="om_e_same"
    )
    assert result["message"] == "已发送考勤表格"
    assert len(client.uploads) == 1 and len(client.file_messages) == 1
    assert client.calls == []


def test_followup_context_is_per_viewer(db, people):
    _r1, _c1 = _run_with_client(
        db, "查谢楚华 2026年12月考勤", open_id="ou_hr", message_id="om_e_v1"
    )
    r2, client2 = _run_with_client(
        db, "我要表格的", open_id="ou_mgr", message_id="om_e_v2"
    )
    assert r2["message"] == "表格导出：缺少查询上下文"
    assert client2.uploads == []


def test_followup_export_rechecks_visibility(db, people):
    _r1, _c1 = _run_with_client(
        db, "查谢楚华 2026年12月考勤", open_id="ou_hr", message_id="om_e_r1"
    )
    people["emp"].employment_status = "inactive"
    db.flush()
    r2, client2 = _run_with_client(
        db, "我要表格的", open_id="ou_hr", message_id="om_e_r2"
    )
    assert r2["message"] == "未找到可查员工"
    assert client2.uploads == [] and client2.file_messages == []
    assert "没有找到这位员工" in json.dumps(client2.calls[0][1], ensure_ascii=False)


def test_query_context_ttl(db, people):
    session = feishu_bot_routes.feishu_bot.get_or_create_session(
        db, open_id="ou_hr", app_id="app_test", user_id=""
    )
    faq.remember_query_context(
        session, viewer_id="E_HR", target_id="E_EMP", year=2026, month=12, now=1000.0
    )
    ctx = faq.load_query_context(session, viewer_id="E_HR", now=1000.0 + 60)
    assert ctx is not None and ctx.target_id == "E_EMP" and ctx.month == 12
    assert faq.load_query_context(session, viewer_id="E_HR", now=1000.0 + 1801) is None
    assert faq.load_query_context(session, viewer_id="E_OTHER", now=1000.0 + 60) is None
