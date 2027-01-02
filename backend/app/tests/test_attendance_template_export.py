"""模板版月度考勤记录导出（2027-01-02）。

对标公司现行模板 `exports/模板/考勤记录模板-31天.xlsx`：
- sheet「考勤」：1~31 号符号 + 人事列序（员工状态/本月天数/现月休/节假日/请假调整/调休/实际出勤/应出勤/实际算薪/实际余休/上月余未/本月调休/本月余休/备注）；
- sheet「飞书打卡明细」：基本信息/考勤组信息/异常统计/出勤统计/每日考勤结果；
- 月报 & 核对卡发送后追加 xlsx 附件；周报不附件；附件失败不影响卡片状态。
"""
from __future__ import annotations

import io
import json
import logging
from datetime import date, datetime, timedelta, timezone

from openpyxl import load_workbook

from backend.app.domain.models import AttendanceRecord, Employee
from backend.app.domain.shift_models import EmployeeShiftDay
from backend.app.domain.workday_models import (
    RULE_STATUS_ENABLED,
    RULE_TYPE_HOLIDAY,
    WorkdayRule,
)
from backend.app.services import attendance_period_notice as apn
from backend.app.services import attendance_template_export as bat
from backend.app.services.attendance_template_export import (
    build_template_export,
    template_export_filename,
)
from backend.app.tests.attendance_notice_test_utils import add_employee

LOCAL_TZ = timezone(timedelta(hours=8))


def _epoch(day: date, hour: int, minute: int) -> int:
    return int(
        datetime(day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TZ).timestamp()
    )


def _add_schedule(db, employee_id: str, work_date: date, *, is_workday: bool) -> None:
    db.add(
        EmployeeShiftDay(
            employee_id=employee_id,
            work_date=work_date,
            shift_id="7433807226931970052" if is_workday else "0",
            is_workday=is_workday,
            group_id="grp_1",
            source="feishu",
            synced_at=datetime(2026, 12, 16, 9, 0),
        )
    )


def _add_normal_day(
    db,
    employee_id: str,
    work_date: date,
    *,
    check_in: tuple[int, int],
    check_out: tuple[int, int],
) -> None:
    """固定班次 10:00~19:00（9h），实际打卡 ``check_in`` ~ ``check_out``。"""
    db.add(
        AttendanceRecord(
            id=f"{employee_id}-{work_date.isoformat()}-0",
            employee_id=employee_id,
            work_date=work_date,
            shift_seq=0,
            check_in_result="Normal",
            check_out_result="Normal",
            check_in_shift_time=_epoch(work_date, 10, 0),
            check_out_shift_time=_epoch(work_date, 19, 0),
            check_in_time=_epoch(work_date, *check_in),
            check_out_time=_epoch(work_date, *check_out),
            anomaly_types=[],
        )
    )


def _add_rest_day(db, employee_id: str, work_date: date) -> None:
    db.add(
        AttendanceRecord(
            id=f"{employee_id}-{work_date.isoformat()}-0",
            employee_id=employee_id,
            work_date=work_date,
            shift_seq=0,
            check_in_result="NoNeedCheck",
            check_out_result="NoNeedCheck",
            anomaly_types=["leave"],
        )
    )


def _seed_half_month(db) -> Employee:
    """李凯式样本：12-01~12-15，12-06 休息，其余 14 天 10:00 上班 19:30 下班。"""
    employee = add_employee(db, id="E_LK", name="李凯", open_id="ou_lk")
    employee.position = "FDE"
    db.commit()
    for offset in range(15):
        work_date = date(2026, 12, 1 + offset)
        if work_date == date(2026, 12, 6):
            _add_schedule(db, employee.id, work_date, is_workday=False)
            _add_rest_day(db, employee.id, work_date)
        else:
            _add_schedule(db, employee.id, work_date, is_workday=True)
            _add_normal_day(
                db, employee.id, work_date, check_in=(10, 0), check_out=(19, 30)
            )
    db.commit()
    return employee


def _period(db, employee: Employee, start: date, end: date):
    return apn.build_employee_period(db, employee, start, end, no_shift=False)


def test_template_export_matches_company_template_layout(db):
    employee = _seed_half_month(db)
    period = _period(db, employee, date(2026, 12, 1), date(2026, 12, 15))

    export = build_template_export(
        db, period, employee_name="李凯", department_name="AI技术部", position="FDE"
    )

    assert export.filename == "李凯_2026年12月_考勤记录.xlsx"
    assert export.file_type == "xlsx"
    assert export.content[:2] == b"PK"

    workbook = load_workbook(io.BytesIO(export.content))
    assert workbook.sheetnames == ["考勤", "飞书打卡明细"]

    sheet = workbook["考勤"]
    # 表头：1~31 号 + 统计列
    assert sheet["B1"].value == "姓名"
    assert sheet["C1"].value == "1\n号"
    assert sheet["AG1"].value == "31\n号"
    assert sheet["AH1"].value == "员工状态"
    assert sheet["AI1"].value == "本月"
    assert sheet["AI2"].value == "天数"
    assert sheet["AJ1"].value == "现月休"
    assert sheet["AK1"].value == "节假日"
    assert sheet["AL1"].value == "请假调整\n(手工)"
    assert sheet["AM1"].value == "调休"
    assert sheet["AN1"].value == "实际出勤"
    assert sheet["AO1"].value == "应出勤"
    assert sheet["AP1"].value == "实际算薪"
    assert sheet["AQ1"].value == "本月实际\n余休/超休"
    assert sheet["AR1"].value == "上月余未"
    assert sheet["AS1"].value == "本月调休\n(手写)"
    assert sheet["AT1"].value == "本月余休\n/超休"
    assert sheet["AU1"].value == "备注"
    assert sheet["C2"].value == "星期二"
    # 数据行
    assert sheet["A3"].value == "AI技术部"
    assert sheet["B3"].value == "李凯"
    assert sheet["C3"].value == "√"
    assert sheet["H3"].value == "休"  # 12-06 星期日
    assert sheet["R3"].value is None  # 区间外的 12-16 留空
    # 人事工资表列序：员工状态/本月天数/现月休/节假日/请假调整/调休/实际出勤/应出勤/实际算薪
    assert [sheet[f"{col}3"].value for col in ("AH", "AI", "AJ", "AK", "AL", "AM", "AN")] == [
        "在职",
        15,
        1,
        0,
        0,
        0,
        14,
    ]
    # 应出勤 = 本月天数 − 现月休 − 节假日；实际算薪 = 实际出勤 + 请假调整 + 调休
    assert sheet["AO3"].value == "=AI3-AJ3-AK3"
    assert sheet["AP3"].value == "=AN3+AL3+AM3"
    # 本月实际余休/超休 = 现月休 + 节假日 −（本月天数 − 实际出勤 − 请假调整）
    assert sheet["AQ3"].value == "=AJ3+AK3-(AI3-AN3-AL3)"
    assert sheet["AR3"].value == 0  # 上月余未
    assert sheet["AS3"].value == 0  # 本月调休（手工）
    assert sheet["AT3"].value == "=AQ3+AR3-AS3"
    assert (
        sheet["AU3"].value
        == "2026-12-01~12-15 上半月；数据来源：飞书考勤同步"
    )

    detail = workbook["飞书打卡明细"]
    assert detail["A1"].value == "姓名"
    assert detail["B2"].value == "部门"
    assert detail["C2"].value == "职务"
    assert detail["D2"].value == "入职日期"
    assert detail["E2"].value == "班次"
    assert detail["F2"].value == "应出勤天数"
    assert detail["G2"].value == "应出勤时长(小时)"
    assert detail["P2"].value == "缺勤时长(小时)"
    assert detail["V2"].value == "补卡次数"
    assert detail["W1"].value == "每日考勤结果"
    assert detail["W2"].value == "2026-12-01 星期二"

    assert detail["A3"].value == "李凯"
    assert detail["B3"].value == "AI技术部"
    assert detail["C3"].value == "FDE"
    assert detail["E3"].value == "10:00-19:00"
    assert float(detail["F3"].value) == 14
    assert float(detail["G3"].value) == 126.0  # 14 天 × 9h
    assert float(detail["H3"].value) == 133.0  # 14 天 × 9.5h
    assert float(detail["I3"].value) == 14
    assert float(detail["P3"].value) == 0.0
    assert float(detail["T3"].value) == 1  # 休息或未排班天数
    assert float(detail["U3"].value) == 126.0  # Σ min(9.5, 9) = 14 × 9
    assert detail["W3"].value == "正常(10:00),正常(19:30)"
    assert detail["AB3"].value == "休息(-,-)"  # 12-06
    assert detail["AC3"].value == "正常(10:00),正常(19:30)"  # 12-07
    assert detail["AL3"].value is None  # 12-16 区间外


def test_template_export_counts_holiday_and_rest_workday(db):
    employee = _seed_half_month(db)
    # 12-08 没有排班行 + 全局节假日规则 → 节假日
    db.query(EmployeeShiftDay).filter_by(
        employee_id=employee.id, work_date=date(2026, 12, 8)
    ).delete()
    db.query(AttendanceRecord).filter_by(
        employee_id=employee.id, work_date=date(2026, 12, 8)
    ).delete()
    db.add(
        WorkdayRule(
            rule_date=date(2026, 12, 8),
            rule_type=RULE_TYPE_HOLIDAY,
            employee_id=None,
            force_report=False,
            description="测试假日",
            status=RULE_STATUS_ENABLED,
            version_no=1,
        )
    )
    db.commit()

    period = _period(db, employee, date(2026, 12, 1), date(2026, 12, 15))
    export = build_template_export(db, period, employee_name="李凯")
    workbook = load_workbook(io.BytesIO(export.content))
    sheet = workbook["考勤"]

    assert sheet["J3"].value == "休"  # 12-08 节假日符号
    # 本月天数 15、现月休 1、节假日 1、实际出勤 13、应出勤 13、实际算薪 13、实际余休 0
    assert [sheet[f"{col}3"].value for col in ("AH", "AI", "AJ", "AK", "AL", "AM", "AN")] == [
        "在职",
        15,
        1,
        1,
        0,
        0,
        13,
    ]
    assert sheet["AO3"].value == "=AI3-AJ3-AK3"
    assert sheet["AP3"].value == "=AN3+AL3+AM3"
    assert sheet["AQ3"].value == "=AJ3+AK3-(AI3-AN3-AL3)"
    assert sheet["AT3"].value == "=AQ3+AR3-AS3"
    detail = workbook["飞书打卡明细"]
    assert detail["J2"].value is not None  # 表头完整
    assert detail["AB3"].value == "休息(-,-)"


def test_template_export_filename_strips_illegal_chars():
    assert template_export_filename('张/三:*?"', 2026, 12) == "张三_2026年12月_考勤记录.xlsx"
    assert template_export_filename("", 2026, 12) == "员工_2026年12月_考勤记录.xlsx"


# ---------------------------------------------------------------------------
# notify_period 附件
# ---------------------------------------------------------------------------


class FakeAttachClient:
    def __init__(self, *, upload_error: Exception | None = None) -> None:
        self.upload_error = upload_error
        self.sent: list[tuple[str, dict]] = []
        self.uploads: list[tuple[str, bytes, str]] = []
        self.file_messages: list[dict] = []

    def send_card_message(self, receive_id: str, card: dict, **kwargs):
        self.sent.append((receive_id, card))
        return {"message_id": f"m{len(self.sent)}"}

    def upload_file(self, filename: str, content: bytes, *, file_type: str = "xlsx"):
        if self.upload_error is not None:
            raise self.upload_error
        self.uploads.append((filename, content, file_type))
        return f"file_key_{len(self.uploads)}"

    def send_file_message(self, receive_id: str, file_key: str, *, title: str = ""):
        self.file_messages.append(
            {"receive_id": receive_id, "file_key": file_key, "title": title}
        )
        return {"message_id": f"f{len(self.file_messages)}"}


def _seed_december(db) -> Employee:
    employee = add_employee(db, id="E_M1", name="张三", open_id="ou_m1")
    for day in (date(2026, 12, 10), date(2026, 12, 11)):
        _add_normal_day(db, employee.id, day, check_in=(10, 0), check_out=(19, 0))
    db.commit()
    return employee


def test_monthly_notice_sends_template_xlsx_after_card(db):
    _seed_december(db)
    client = FakeAttachClient()
    result = apn.notify_period(
        db,
        "monthly",
        "2026-12",
        date(2026, 12, 1),
        date(2026, 12, 27),
        now=datetime(2026, 12, 28, 10, 0),
        client=client,
    )

    assert result["sent"] == 1
    assert result["attachment_sent"] == 1
    assert result["attachment_failed"] == 0
    assert len(client.sent) == 1
    assert len(client.uploads) == 1
    filename, content, file_type = client.uploads[0]
    assert filename == "张三_2026年12月_考勤记录.xlsx"
    assert file_type == "xlsx"
    assert content[:2] == b"PK"
    assert client.file_messages == [
        {"receive_id": "ou_m1", "file_key": "file_key_1", "title": filename}
    ]
    workbook = load_workbook(io.BytesIO(content))
    assert workbook.sheetnames == ["考勤", "飞书打卡明细"]
    assert workbook["飞书打卡明细"]["A3"].value == "张三"


def test_weekly_notice_has_no_attachment(db):
    _seed_december(db)
    client = FakeAttachClient()
    result = apn.notify_period(
        db,
        "weekly",
        "2026-W50",
        date(2026, 12, 7),
        date(2026, 12, 13),
        now=datetime(2026, 12, 14, 10, 0),
        client=client,
    )

    assert result["sent"] == 1
    assert client.uploads == []
    assert result["attachment_sent"] == 0


def test_reconcile_attachment_failure_keeps_card_sent(db, caplog):
    _seed_december(db)
    client = FakeAttachClient(upload_error=RuntimeError("feishu upload failed: token=secret"))
    with caplog.at_level(logging.WARNING):
        result = apn.notify_period(
            db,
            "reconcile",
            "2026-12",
            date(2026, 12, 1),
            date(2026, 12, 31),
            now=datetime(2027, 1, 2, 10, 0),
            client=client,
        )

    assert result["sent"] == 1
    assert result["attachment_sent"] == 0
    assert result["attachment_failed"] == 1
    assert len(client.sent) == 1
    assert client.file_messages == []
    log = caplog.text
    assert "考勤周期提醒附件发送失败" in log
    assert "secret" not in log
    assert "张三" not in log
    assert "ou_m1" not in log


def _col_contents(column_set) -> list[str]:
    return [col["elements"][0]["content"] for col in column_set["columns"]]


def test_attendance_report_card_matches_template_layout(db):
    employee = _seed_half_month(db)
    period = apn.build_employee_period(
        db, employee, date(2026, 12, 1), date(2026, 12, 15), no_shift=False
    )
    card = bat.build_attendance_report_card(
        db, period, employee_name="李凯", department_name="AI技术部", position="FDE"
    )

    assert card["schema"] == "2.0"
    assert card["header"]["template"] == "orange"
    assert card["header"]["title"]["content"] == "考勤记录 · 李凯 · 12/01 – 12/15"
    elements = card["body"]["elements"]
    markdown = "\n".join(e["content"] for e in elements if e.get("tag") == "markdown")
    assert "**李凯 · AI技术部 · FDE** ｜ 2026年12月1日 — 12月15日（上半月）" in markdown
    assert "**一、考勤统计（2026年12月）**" in markdown
    assert "备注：2026-12-01~12-15 上半月；数据来源：飞书考勤同步" in markdown
    assert "**二、飞书打卡明细**" in markdown
    assert "本月考勤无异常" in markdown
    summary = (
        "应出勤 14 天 · 实际出勤 14 天 · 漏打卡 0 天 · 补卡 0 次 · 请假 0 天 · "
        "旷工 0 天 · 迟到 0 天 · 早退 0 天 · 休息 1 天 · 剩余调休 0 天"
    )
    assert summary in markdown
    # 总结行在统计表头上方
    tags_in_order = [e.get("tag") for e in elements]
    summary_index = next(
        i
        for i, e in enumerate(elements)
        if e.get("tag") == "markdown" and e["content"] == summary
    )
    assert tags_in_order[summary_index + 1] == "table"

    # 飞书单卡最多 5 个 table —— 报告卡用 2 张：统计宽表 + 每日明细
    tables = [e for e in elements if e.get("tag") == "table"]
    assert len(tables) == 2
    grid = tables[0]
    assert grid["freeze_first_column"] is True
    headers = [c["display_name"] for c in grid["columns"]]
    assert headers == [
        "姓名", "部门",
        "1", "2", "3", "4", "5", "6", "7", "8", "9", "10",
        "11", "12", "13", "14", "15",
        "应出勤", "实际出勤", "现月休", "实际休息", "节假日", "本月余休",
    ]
    assert len(grid["rows"]) == 1
    row = grid["rows"][0]
    assert row["col_0"] == "李凯"
    assert row["col_1"] == "AI技术部"
    assert row["col_2"] == "√"
    assert row["col_7"] == "休"
    assert [row[f"col_{index}"] for index in range(17, 23)] == [
        "14", "14", "1", "1", "0", "0",
    ]
    assert "(-,-)" not in json.dumps(card, ensure_ascii=False)

    daily = tables[1]
    assert [c["display_name"] for c in daily["columns"]] == ["日期", "星期", "打卡记录"]
    assert daily["page_size"] == 10
    assert len(daily["rows"]) == 15
    assert daily["rows"][0] == {
        "col_0": "2026-12-01",
        "col_1": "星期二",
        "col_2": "正常(10:00) / 正常(19:30)",
    }
    assert daily["rows"][5]["col_2"] == "休息"

    column_sets = [e for e in elements if e.get("tag") == "column_set"]
    # 只有 2 行 KPI 小卡
    assert len(column_sets) == 2
    assert _col_contents(column_sets[0])[0] == "应出勤天数\n**14 天**"
    assert _col_contents(column_sets[0])[1] == "应出勤时长\n**126.0 h**"
    assert _col_contents(column_sets[1])[1] == "班内工作时长\n**126.0 h**"
    assert _col_contents(column_sets[1])[2] == "休息或未排班\n**1 天**"


def test_report_card_layout_is_locked_snapshot(db):
    """锁定版考勤记录卡片（2027-01-02）：元素顺序与文案不得随意改动。"""
    employee = _seed_half_month(db)
    period = apn.build_employee_period(
        db, employee, date(2026, 12, 1), date(2026, 12, 15), no_shift=False
    )
    card = bat.build_attendance_report_card(
        db, period, employee_name="李凯", department_name="AI技术部", position="FDE"
    )

    assert card["header"]["title"]["content"] == "考勤记录 · 李凯 · 12/01 – 12/15"
    assert card["header"]["template"] == "orange"
    locked = [
        "MD|**李凯 · AI技术部 · FDE** ｜ 2026年12月1日 — 12月15日（上半月）",
        "MD|**一、考勤统计（2026年12月）**",
        "MD|应出勤 14 天 · 实际出勤 14 天 · 漏打卡 0 天 · 补卡 0 次 · 请假 0 天 · "
        "旷工 0 天 · 迟到 0 天 · 早退 0 天 · 休息 1 天 · 剩余调休 0 天",
        "TABLE|['姓名', '部门', '1', '2', '3', '4', '5', '6', '7', '8', '9', "
        "'10', '11', '12', '13', '14', '15', '应出勤', '实际出勤', '现月休', "
        "'实际休息', '节假日', '本月余休'] rows=1 page=1 freeze=True",
        "MD|备注：2026-12-01~12-15 上半月；数据来源：飞书考勤同步",
        "MD|上月余未 0 · 本月调休 0 · 本月剩余调休 0",
        "hr|",
        "MD|**二、飞书打卡明细**",
        "MD|**部门**：AI技术部　**职务**：FDE　**入职日期**：—　**班次**：10:00-19:00",
        "COLSET|['应出勤天数\\n**14 天**', '应出勤时长\\n**126.0 h**', "
        "'实际出勤时长\\n**133.0 h**']",
        "COLSET|['工作日出勤\\n**14 天**', '班内工作时长\\n**126.0 h**', "
        "'休息或未排班\\n**1 天**']",
        "MD|本月考勤无异常。\n次月 2 号会发核对卡，确认后即锁定。",
        "hr|",
        "MD|**每日考勤结果**",
        "TABLE|['日期', '星期', '打卡记录'] rows=15 page=10 freeze=None",
    ]
    actual = []
    for element in card["body"]["elements"]:
        tag = element["tag"]
        if tag == "markdown":
            actual.append("MD|" + element["content"])
        elif tag == "table":
            actual.append(
                "TABLE|"
                + str([c["display_name"] for c in element["columns"]])
                + f" rows={len(element['rows'])} page={element.get('page_size')}"
                + f" freeze={element.get('freeze_first_column')}"
            )
        elif tag == "column_set":
            actual.append("COLSET|" + str(_col_contents(element)))
        else:
            actual.append(tag + "|")
    assert actual == locked


def test_monthly_notice_card_uses_report_layout(db):
    _seed_december(db)
    client = FakeAttachClient()
    apn.notify_period(
        db,
        "monthly",
        "2026-12",
        date(2026, 12, 1),
        date(2026, 12, 27),
        now=datetime(2026, 12, 28, 10, 0),
        client=client,
    )

    assert len(client.sent) == 1
    open_id, card = client.sent[0]
    assert open_id == "ou_m1"
    assert card["header"]["title"]["content"] == "考勤记录 · 张三 · 12/01 – 12/27"
    tags = [e.get("tag") for e in card["body"]["elements"]]
    assert "table" in tags and "column_set" in tags
    markdown = "\n".join(
        e["content"] for e in card["body"]["elements"] if e.get("tag") == "markdown"
    )
    assert "一、考勤统计（2026年12月）" in markdown
    assert "二、飞书打卡明细" in markdown


def test_rest_day_with_leave_anomaly_is_not_shown_as_leave():
    """飞书把排休日记成双端 NoNeedCheck + anomaly leave（无 Leave 补卡）。

    这种日子应按「休息」展示；只有带 Leave 补卡标记的免打卡才是真请假。
    """
    from types import SimpleNamespace

    work_date = date(2026, 12, 27)
    rest_record = AttendanceRecord(
        id="rest-1",
        employee_id="E_GUI",
        work_date=work_date,
        shift_seq=0,
        check_in_result="NoNeedCheck",
        check_out_result="NoNeedCheck",
        anomaly_types=["leave"],
    )
    leave_record = AttendanceRecord(
        id="leave-1",
        employee_id="E_GUI",
        work_date=work_date,
        shift_seq=0,
        check_in_result="NoNeedCheck",
        check_out_result="NoNeedCheck",
        check_in_result_supplement="Leave",
        check_out_result_supplement="Leave",
        anomaly_types=["leave"],
    )
    judgment = SimpleNamespace(status="请假/免打卡")

    rest_day = apn._engine_day_status(work_date, judgment, [rest_record])
    assert rest_day.kind == "rest"
    assert rest_day.abnormal is False
    assert (
        bat._daily_text(
            work_date,
            day=rest_day,
            records=[rest_record],
            rest_dates={work_date},
            holidays=set(),
            expected_dates=set(),
        )
        == "休息(-,-)"
    )

    leave_day = apn._engine_day_status(work_date, judgment, [leave_record])
    assert leave_day.kind == "leave"
    assert bat._daily_text(
        work_date,
        day=leave_day,
        records=[leave_record],
        rest_dates=set(),
        holidays=set(),
        expected_dates={work_date},
    ) == "请假(-)"


def test_actual_rest_excludes_leave_and_flags_schedule_mismatch(db):
    """请假不计入实际休息（余休不为负）；排班与飞书不一致写进备注。"""
    from types import SimpleNamespace

    employee = add_employee(db, id="E_NEW", name="小王", open_id="ou_x")
    days = [date(2026, 12, 1) + timedelta(days=offset) for offset in range(7)]

    def _status(day, kind, label, abnormal=False):
        return apn.DayStatus(
            work_date=day,
            weekday_label=apn._WEEKDAY_LABELS[day.weekday()],
            abnormal=abnormal,
            label=label,
            kind=kind,
        )

    statuses = []
    for idx, day in enumerate(days):
        if idx in (0, 1, 4):
            _add_schedule(db, employee.id, day, is_workday=True)
            _add_normal_day(db, employee.id, day, check_in=(10, 0), check_out=(19, 0))
            statuses.append(_status(day, "normal", "正常"))
        elif idx == 2:
            # 排班是工作日，飞书是免打卡休息（无 Leave 标记）
            _add_schedule(db, employee.id, day, is_workday=True)
            db.add(
                AttendanceRecord(
                    id="E_NEW-1203-0",
                    employee_id=employee.id,
                    work_date=day,
                    shift_seq=0,
                    check_in_result="NoNeedCheck",
                    check_out_result="NoNeedCheck",
                    anomaly_types=["leave"],
                )
            )
            statuses.append(_status(day, "rest", "休息（免打卡）"))
        elif idx == 3:
            # 真请假（带 Leave 补卡标记）
            _add_schedule(db, employee.id, day, is_workday=True)
            db.add(
                AttendanceRecord(
                    id="E_NEW-1204-0",
                    employee_id=employee.id,
                    work_date=day,
                    shift_seq=0,
                    check_in_result="NoNeedCheck",
                    check_out_result="NoNeedCheck",
                    check_in_result_supplement="Leave",
                    check_out_result_supplement="Leave",
                    anomaly_types=["leave"],
                )
            )
            statuses.append(_status(day, "leave", "请假/免打卡"))
        elif idx == 5:
            # 排班休息日来上班
            _add_schedule(db, employee.id, day, is_workday=False)
            _add_normal_day(db, employee.id, day, check_in=(10, 0), check_out=(19, 0))
            statuses.append(_status(day, "normal", "正常"))
        else:
            _add_schedule(db, employee.id, day, is_workday=False)
            statuses.append(_status(day, "rest", "休息（免打卡）"))
    db.commit()

    period = SimpleNamespace(
        employee=employee,
        start=days[0],
        end=days[-1],
        no_shift=False,
        days=tuple(statuses),
    )
    report = bat.collect_template_report(db, period, employee_name="小王")

    assert report.expected_count == 5
    assert report.attended_count == 4
    assert report.scheduled_rest_count == 2
    # 未出勤 3 天（12-03 休息、12-04 请假、12-07 休息）− 请假 1 天 = 实际休息 2 天
    assert report.actual_rest == 2
    assert report.remaining_rest == 0
    assert "排班与飞书不一致" in report.remark
    assert "12-03（排班上·实际休息）" in report.remark
    assert "12-06（排班休·实际出勤）" in report.remark

    export = build_template_export(db, period, employee_name="小王")
    workbook = load_workbook(io.BytesIO(export.content))
    sheet = workbook["考勤"]
    assert sheet["AJ3"].value == 2  # 现月休
    assert sheet["AK3"].value == 0  # 节假日
    assert sheet["AL3"].value == 1  # 请假调整（请假 1 天）
    assert sheet["AN3"].value == 4  # 实际出勤
    assert sheet["AO3"].value == "=AI3-AJ3-AK3"
    assert sheet["AP3"].value == "=AN3+AL3+AM3"  # 实际算薪 = 4 + 1 + 0
    assert sheet["AQ3"].value == "=AJ3+AK3-(AI3-AN3-AL3)"  # 2 + 0 − (7 − 4 − 1) = 0
    assert sheet["AT3"].value == "=AQ3+AR3-AS3"
    assert "排班与飞书不一致" in sheet["AU3"].value


def test_current_month_rest_is_entitled_weekday_count_for_full_month(db):
    """现月休 = 本月应休天数（单休按星期）：整月数当月周休日出现次数，不按排班休息班次数。"""
    employee = add_employee(db, id="E_DEC", name="李凯", open_id="ou_dec")
    employee.position = "FDE"
    db.commit()
    # 12 月排班只标了 3 天休息（6/25/31），其中 2 个周日 → 周休日为周日，12 月有 4 个周日
    rest_days = {date(2026, 12, 6), date(2026, 12, 25), date(2026, 12, 31)}
    for offset in range(31):
        day = date(2026, 12, 1 + offset)
        if day in rest_days:
            _add_schedule(db, employee.id, day, is_workday=False)
            _add_rest_day(db, employee.id, day)
        else:
            _add_schedule(db, employee.id, day, is_workday=True)
            _add_normal_day(db, employee.id, day, check_in=(10, 0), check_out=(19, 0))
    db.commit()
    period = _period(db, employee, date(2026, 12, 1), date(2026, 12, 31))

    report = bat.collect_template_report(db, period, employee_name="李凯")
    # 应休 4 天（12 月有 4 个周日）；本周休了 3 天 → 余休 1 天
    assert report.scheduled_rest_count == 4
    assert report.expected_count == 27
    assert report.actual_rest == 3
    assert report.remaining_rest == 1

    export = build_template_export(db, period, employee_name="李凯")
    sheet = load_workbook(io.BytesIO(export.content))["考勤"]
    assert sheet["AJ3"].value == 4
    assert sheet["AO3"].value == "=AI3-AJ3-AK3"
    assert sheet["AQ3"].value == "=AJ3+AK3-(AI3-AN3-AL3)"
    assert sheet["AT3"].value == "=AQ3+AR3-AS3"
