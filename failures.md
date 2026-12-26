# CI 失败报告

- run id: 51937458307
- commit: 55cb6209241ebb9640162519d042df6fbb435cf4

========================================================================
FAILED: backend.app.tests.test_attendance_management_dashboard::test_leave_on_formal_schedule_is_exempt_and_excluded
--- message ---
AssertionError: assert '17:00-02:00' == '09:00-18:00'
  
  - 09:00-18:00
  + 17:00-02:00
--- traceback ---
backend/app/tests/test_attendance_management_dashboard.py:601: in test_leave_on_formal_schedule_is_exempt_and_excluded
    assert detail["E_LEAVE"]["shift_time"] == "09:00-18:00"
E   AssertionError: assert '17:00-02:00' == '09:00-18:00'
E     
E     - 09:00-18:00
E     + 17:00-02:00
========================================================================
FAILED: backend.app.tests.test_attendance_management_dashboard::test_detail_records_include_shift_time_column
--- message ---
AssertionError: assert '17:00-02:00' == '09:00-18:00'
  
  - 09:00-18:00
  + 17:00-02:00
--- traceback ---
backend/app/tests/test_attendance_management_dashboard.py:790: in test_detail_records_include_shift_time_column
    assert by_emp["E_HR"]["shift_time"] == "09:00-18:00"
E   AssertionError: assert '17:00-02:00' == '09:00-18:00'
E     
E     - 09:00-18:00
E     + 17:00-02:00
========================================================================
FAILED: backend.app.tests.test_attendance_management_dashboard::test_detail_shift_time_respects_department_filter
--- message ---
AssertionError: assert '17:00-02:00' == '09:00-18:00'
  
  - 09:00-18:00
  + 17:00-02:00
--- traceback ---
backend/app/tests/test_attendance_management_dashboard.py:800: in test_detail_shift_time_respects_department_filter
    assert by_emp["E_SOLO"]["shift_time"] == "09:00-18:00"
E   AssertionError: assert '17:00-02:00' == '09:00-18:00'
E     
E     - 09:00-18:00
E     + 17:00-02:00
========================================================================
FAILED: backend.app.tests.test_attendance_management_dashboard::test_drilldown_rows_include_required_fields_and_anomaly_detail
--- message ---
AssertionError: assert '17:00-02:00' == '09:00-18:00'
  
  - 09:00-18:00
  + 17:00-02:00
--- traceback ---
backend/app/tests/test_attendance_management_dashboard.py:871: in test_drilldown_rows_include_required_fields_and_anomaly_detail
    assert late["shift_time"] == "09:00-18:00"
E   AssertionError: assert '17:00-02:00' == '09:00-18:00'
E     
E     - 09:00-18:00
E     + 17:00-02:00
========================================================================
FAILED: backend.app.tests.test_no_orphan_test_dirs::test_no_test_uses_the_old_app_import_root
--- message ---
AssertionError: 以下测试仍使用旧导入根 `from app.xxx`：
    - backend/app/tests/test_attendance_notification_rules.py: from app.services.feishu_card import build_attendance_hr_daily_card
assert not ['backend/app/tests/test_attendance_notification_rules.py: from app.services.feishu_card import build_attendance_hr_daily_card']
--- traceback ---
backend/app/tests/test_no_orphan_test_dirs.py:198: in test_no_test_uses_the_old_app_import_root
    assert not offenders, (
E   AssertionError: 以下测试仍使用旧导入根 `from app.xxx`：
E       - backend/app/tests/test_attendance_notification_rules.py: from app.services.feishu_card import build_attendance_hr_daily_card
E   assert not ['backend/app/tests/test_attendance_notification_rules.py: from app.services.feishu_card import build_attendance_hr_daily_card']
========================================================================
FAILED: backend.app.tests.test_no_raw_exception_logging::test_源码里没有_exc_info_裸写法
--- message ---
AssertionError: 禁止 logger.exception / exc_info=True，请改用 observability.log_exception(logger, msg, exc=exc)：
  backend/app/services/attendance_anomaly_notice.py:579: logger.exception(
assert not ['backend/app/services/attendance_anomaly_notice.py:579: logger.exception(']
--- traceback ---
backend/app/tests/test_no_raw_exception_logging.py:43: in test_源码里没有_exc_info_裸写法
    assert not offenders, (
E   AssertionError: 禁止 logger.exception / exc_info=True，请改用 observability.log_exception(logger, msg, exc=exc)：
E     backend/app/services/attendance_anomaly_notice.py:579: logger.exception(
E   assert not ['backend/app/services/attendance_anomaly_notice.py:579: logger.exception(']
========================================================================
FAILED: backend.app.tests.test_test_scheduler_isolation::test_every_background_scheduler_switch_is_disabled_in_tests
--- message ---
AssertionError: 以下开关在 config.py 里存在，但根 conftest.py 没有在测试进程里关闭：
    - HR_LEDGER_APPLY_ENABLED
    - HR_LEDGER_SYNC_ENABLED
    - WORK_BITABLE_SYNC_ENABLED
  若它会起后台线程，测试进程会真去调外部 API，导致每个 TestClient 退出时白等 join 超时（本地全量慢 16 倍）。
  请在根 conftest.py 的 _TEST_SCHEDULER_OFF 里补上，或确认它确实不起线程后加入豁免名单。
assert not ['HR_LEDGER_APPLY_ENABLED', 'HR_LEDGER_SYNC_ENABLED', 'WORK_BITABLE_SYNC_ENABLED']
--- traceback ---
backend/app/tests/test_test_scheduler_isolation.py:201: in test_every_background_scheduler_switch_is_disabled_in_tests
    assert not missing, (
E   AssertionError: 以下开关在 config.py 里存在，但根 conftest.py 没有在测试进程里关闭：
E       - HR_LEDGER_APPLY_ENABLED
E       - HR_LEDGER_SYNC_ENABLED
E       - WORK_BITABLE_SYNC_ENABLED
E     若它会起后台线程，测试进程会真去调外部 API，导致每个 TestClient 退出时白等 join 超时（本地全量慢 16 倍）。
E     请在根 conftest.py 的 _TEST_SCHEDULER_OFF 里补上，或确认它确实不起线程后加入豁免名单。
E   assert not ['HR_LEDGER_APPLY_ENABLED', 'HR_LEDGER_SYNC_ENABLED', 'WORK_BITABLE_SYNC_ENABLED']
