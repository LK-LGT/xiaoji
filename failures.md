# CI 失败报告

- run id: 50450119217
- commit: 5a99fa0ca1a59e814cc83622c37cf299678457c2

========================================================================
FAILED: backend.app.tests.test_attendance_management_dashboard::test_leave_on_formal_schedule_is_exempt_and_excluded
--- message ---
AssertionError: assert '17:00-02:00' == '09:00-18:00'
  
  - 09:00-18:00
  + 17:00-02:00
--- traceback ---
backend/app/tests/test_attendance_management_dashboard.py:564: in test_leave_on_formal_schedule_is_exempt_and_excluded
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
backend/app/tests/test_attendance_management_dashboard.py:743: in test_detail_records_include_shift_time_column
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
backend/app/tests/test_attendance_management_dashboard.py:753: in test_detail_shift_time_respects_department_filter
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
backend/app/tests/test_attendance_management_dashboard.py:824: in test_drilldown_rows_include_required_fields_and_anomaly_detail
    assert late["shift_time"] == "09:00-18:00"
E   AssertionError: assert '17:00-02:00' == '09:00-18:00'
E     
E     - 09:00-18:00
E     + 17:00-02:00
