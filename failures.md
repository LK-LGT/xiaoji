# CI 失败报告

- run id: 53289964427
- commit: 6437a021253af842d3dd22c8c200fb754cf9ec36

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
FAILED: backend.app.tests.test_feishu_sync_transaction_boundary::test_single_employee_failure_does_not_wipe_departments
--- message ---
assert 0 == 1
--- traceback ---
backend/app/tests/test_feishu_sync_transaction_boundary.py:168: in test_single_employee_failure_does_not_wipe_departments
    assert result["employees_failed"] == 1
E   assert 0 == 1
========================================================================
FAILED: backend.app.tests.test_feishu_sync_transaction_boundary::test_department_rows_survive_when_employee_insert_fails
--- message ---
assert 0 >= 1
--- traceback ---
backend/app/tests/test_feishu_sync_transaction_boundary.py:183: in test_department_rows_survive_when_employee_insert_fails
    assert result["employees_failed"] >= 1
E   assert 0 >= 1
========================================================================
FAILED: backend.app.tests.test_feishu_sync_transaction_boundary::test_batch_is_marked_partial_failed_not_failed
--- message ---
AssertionError: assert 'ok' == 'partial_failed'
  
  - partial_failed
  + ok
--- traceback ---
backend/app/tests/test_feishu_sync_transaction_boundary.py:232: in test_batch_is_marked_partial_failed_not_failed
    assert batch.status == "partial_failed"
E   AssertionError: assert 'ok' == 'partial_failed'
E     
E     - partial_failed
E     + ok
========================================================================
FAILED: backend.app.tests.test_feishu_sync_transaction_boundary::test_failed_item_is_recorded_with_category
--- message ---
AssertionError: 失败应被记录
assert []
--- traceback ---
backend/app/tests/test_feishu_sync_transaction_boundary.py:247: in test_failed_item_is_recorded_with_category
    assert errors, "失败应被记录"
E   AssertionError: 失败应被记录
E   assert []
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
  backend/app/services/hr_onboarding.py:306: logger.exception("hr_onboarding log persist failed record_id=%s", record_id)
  backend/app/services/attendance_anomaly_notice.py:579: logger.exception(
[+1 more line; full report in element text]
--- traceback ---
backend/app/tests/test_no_raw_exception_logging.py:43: in test_源码里没有_exc_info_裸写法
    assert not offenders, (
E   AssertionError: 禁止 logger.exception / exc_info=True，请改用 observability.log_exception(logger, msg, exc=exc)：
E     backend/app/services/hr_onboarding.py:306: logger.exception("hr_onboarding log persist failed record_id=%s", record_id)
E     backend/app/services/attendance_anomaly_notice.py:579: logger.exception(
E   assert not ['backend/app/services/hr_onboarding.py:306: logger.exception("hr_onboarding log persist failed record_id=%s", record_id)', 'backend/app/services/attendance_anomaly_notice.py:579: logger.exception(']
========================================================================
FAILED: backend.app.tests.test_personality_recruit::test_h5_pages_and_report_token
--- message ---
FileNotFoundError: [Errno 2] No such file or directory: '/home/runner/work/xiaoji/xiaoji/backend/app/services/personality/data/questions.json'
--- traceback ---
n3.12/site-packages/fastapi/routing.py:1373: in handle
    await effective_context.app(scope, receive, send)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:175: in app
    await wrap_app_handling_exceptions(app, request)(scope, receive, send)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/starlette/_exception_handler.py:53: in wrapped_app
    raise exc
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/starlette/_exception_handler.py:42: in wrapped_app
    await app(scope, receive, sender)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:161: in app
    response = await f(request)
               ^^^^^^^^^^^^^^^^
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:762: in app
    raw_response = await run_endpoint_function(
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:383: in run_endpoint_function
    return await run_in_threadpool(
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/starlette/concurrency.py:34: in run_in_threadpool
    return await anyio.to_thread.run_sync(func)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/anyio/to_thread.py:65: in run_sync
    return await get_async_backend().run_sync_in_worker_thread(
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/anyio/_backends/_asyncio.py:2779: in run_sync_in_worker_thread
    return await future
           ^^^^^^^^^^^^
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/anyio/_backends/_asyncio.py:1124: in run
    result = context.run(func, *args)
             ^^^^^^^^^^^^^^^^^^^^^^^^
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/telemetry/_api.py:244: in _run_sync_endpoint
    return function(**arguments)
           ^^^^^^^^^^^^^^^^^^^^^
backend/app/routes/v1/personality.py:279: in h5_position
    questions=_questions_for(pos.code),
              ^^^^^^^^^^^^^^^^^^^^^^^^
backend/app/routes/v1/personality.py:236: in _questions_for
    return logic.load_questions()
           ^^^^^^^^^^^^^^^^^^^^^^
backend/app/services/personality/logic.py:103: in load_questions
    return json.loads(path.read_text(encoding="utf-8"))
                      ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/pathlib.py:1027: in read_text
    with self.open(mode='r', encoding=encoding, errors=errors) as f:
         ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/pathlib.py:1013: in open
    return io.open(self, mode, buffering, encoding, errors, newline)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   FileNotFoundError: [Errno 2] No such file or directory: '/home/runner/work/xiaoji/xiaoji/backend/app/services/personality/data/questions.json'
========================================================================
FAILED: backend.app.tests.test_personality_recruit::test_admin_permissions_and_management_actions
--- message ---
ModuleNotFoundError: No module named 'segno'
--- traceback ---
scope, receive, send)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:2929: in app
    await route.handle(scope, receive, send)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:1916: in handle
    await self.original_router.handle(scope, receive, send)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:3015: in handle
    await included_router._handle_selected(scope, receive, send)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:1945: in _handle_selected
    await original_route.handle(scope, receive, send)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:1373: in handle
    await effective_context.app(scope, receive, send)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:175: in app
    await wrap_app_handling_exceptions(app, request)(scope, receive, send)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/starlette/_exception_handler.py:53: in wrapped_app
    raise exc
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/starlette/_exception_handler.py:42: in wrapped_app
    await app(scope, receive, sender)
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:161: in app
    response = await f(request)
               ^^^^^^^^^^^^^^^^
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:762: in app
    raw_response = await run_endpoint_function(
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/routing.py:383: in run_endpoint_function
    return await run_in_threadpool(
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/starlette/concurrency.py:34: in run_in_threadpool
    return await anyio.to_thread.run_sync(func)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/anyio/to_thread.py:65: in run_sync
    return await get_async_backend().run_sync_in_worker_thread(
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/anyio/_backends/_asyncio.py:2779: in run_sync_in_worker_thread
    return await future
           ^^^^^^^^^^^^
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/anyio/_backends/_asyncio.py:1124: in run
    result = context.run(func, *args)
             ^^^^^^^^^^^^^^^^^^^^^^^^
/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/fastapi/telemetry/_api.py:244: in _run_sync_endpoint
    return function(**arguments)
           ^^^^^^^^^^^^^^^^^^^^^
backend/app/routes/v1/personality.py:425: in admin_position_qrcode
    return Response(content=core.qr_png(url), media_type="image/png")
                            ^^^^^^^^^^^^^^^^
backend/app/services/personality/core.py:101: in qr_png
    import segno
E   ModuleNotFoundError: No module named 'segno'
========================================================================
FAILED: backend.app.tests.test_script_executability_guard::test_script_bootstrap_points_to_repo_root[preflight_hr_lifecycle.py]
--- message ---
AssertionError: preflight_hr_lifecycle.py 的 sys.path 引导应指向仓库根（Path(__file__).resolve().parents[2]）
assert 'parents[2]' in '"""上线前核对：员工全生命周期工作流（入职—试用—转正—离职）。\n\n只读脚本：不发送消息、不写飞书表格、不改数据库。\n用法（在「喜又人力」目录下执行）：\n\n    python backend/scripts/prefli...\']}"\n    )\n    return 1 if _counters["FAIL"] else 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'
--- traceback ---
backend/app/tests/test_script_executability_guard.py:135: in test_script_bootstrap_points_to_repo_root
    assert "parents[2]" in source, (
E   AssertionError: preflight_hr_lifecycle.py 的 sys.path 引导应指向仓库根（Path(__file__).resolve().parents[2]）
E   assert 'parents[2]' in '"""上线前核对：员工全生命周期工作流（入职—试用—转正—离职）。\n\n只读脚本：不发送消息、不写飞书表格、不改数据库。\n用法（在「喜又人力」目录下执行）：\n\n    python backend/scripts/prefli...\']}"\n    )\n    return 1 if _counters["FAIL"] else 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'
========================================================================
FAILED: backend.app.tests.test_script_executability_guard::test_backend_script_must_not_use_top_level_app_import[migrate_recruit_personality.py]
--- message ---
AssertionError: migrate_recruit_personality.py 用了顶层 ``app.*`` 导入（[(36, 'app.core.db'), (37, 'app.domain.personality_models')]）—— 顶层 ``app`` 会被 agent-service 的 ``app`` 包抢占，从仓库根运行时必然 ModuleNotFoundError。请改用 ``backend.app.*`` 全路径 + 引导到仓库根（parents[2]）。
assert not [(36, 'app.core.db'), (37, 'app.domain.personality_models')]
--- traceback ---
backend/app/tests/test_script_executability_guard.py:418: in test_backend_script_must_not_use_top_level_app_import
    assert not hits, (
E   AssertionError: migrate_recruit_personality.py 用了顶层 ``app.*`` 导入（[(36, 'app.core.db'), (37, 'app.domain.personality_models')]）—— 顶层 ``app`` 会被 agent-service 的 ``app`` 包抢占，从仓库根运行时必然 ModuleNotFoundError。请改用 ``backend.app.*`` 全路径 + 引导到仓库根（parents[2]）。
E   assert not [(36, 'app.core.db'), (37, 'app.domain.personality_models')]
========================================================================
FAILED: backend.app.tests.test_script_executability_guard::test_backend_script_must_not_use_top_level_app_import[preflight_hr_lifecycle.py]
--- message ---
AssertionError: preflight_hr_lifecycle.py 用了顶层 ``app.*`` 导入（[(46, 'app.core.config'), (47, 'app.core.db'), (48, 'app.services'), (49, 'app.services.hr_ledger_apply'), (57, 'app.services.hr_ledger_sync'), (58, 'app.services.hr_onboarding')]）—— 顶层 ``app`` 会被 agent-service 的 ``app`` 包抢占，从仓库根运行时必然 ModuleNotFoundError。请改用 ``backend.app.*`` 全路径 + 引导到仓库根（parents[2]）。
[+1 more line; full report in element text]
--- traceback ---
backend/app/tests/test_script_executability_guard.py:418: in test_backend_script_must_not_use_top_level_app_import
    assert not hits, (
E   AssertionError: preflight_hr_lifecycle.py 用了顶层 ``app.*`` 导入（[(46, 'app.core.config'), (47, 'app.core.db'), (48, 'app.services'), (49, 'app.services.hr_ledger_apply'), (57, 'app.services.hr_ledger_sync'), (58, 'app.services.hr_onboarding')]）—— 顶层 ``app`` 会被 agent-service 的 ``app`` 包抢占，从仓库根运行时必然 ModuleNotFoundError。请改用 ``backend.app.*`` 全路径 + 引导到仓库根（parents[2]）。
E   assert not [(46, 'app.core.config'), (47, 'app.core.db'), (48, 'app.services'), (49, 'app.services.hr_ledger_apply'), (57, 'app.services.hr_ledger_sync'), (58, 'app.services.hr_onboarding')]
========================================================================
FAILED: backend.app.tests.test_test_scheduler_isolation::test_every_background_scheduler_switch_is_disabled_in_tests
--- message ---
AssertionError: 以下开关在 config.py 里存在，但根 conftest.py 没有在测试进程里关闭：
    - HR_LEDGER_APPLY_ENABLED
    - HR_LEDGER_SYNC_ENABLED
    - HR_LIFECYCLE_REMINDER_ENABLED
    - PERSONALITY_OUTBOX_ENABLED
    - WORK_BITABLE_SYNC_ENABLED
  若它会起后台线程，测试进程会真去调外部 API，导致每个 TestClient 退出时白等 join 超时（本地全量慢 16 倍）。
  请在根 conftest.py 的 _TEST_SCHEDULER_OFF 里补上，或确认它确实不起线程后加入豁免名单。
[+1 more line; full report in element text]
--- traceback ---
backend/app/tests/test_test_scheduler_isolation.py:201: in test_every_background_scheduler_switch_is_disabled_in_tests
    assert not missing, (
E   AssertionError: 以下开关在 config.py 里存在，但根 conftest.py 没有在测试进程里关闭：
E       - HR_LEDGER_APPLY_ENABLED
E       - HR_LEDGER_SYNC_ENABLED
E       - HR_LIFECYCLE_REMINDER_ENABLED
E       - PERSONALITY_OUTBOX_ENABLED
E       - WORK_BITABLE_SYNC_ENABLED
E     若它会起后台线程，测试进程会真去调外部 API，导致每个 TestClient 退出时白等 join 超时（本地全量慢 16 倍）。
E     请在根 conftest.py 的 _TEST_SCHEDULER_OFF 里补上，或确认它确实不起线程后加入豁免名单。
E   assert not ['HR_LEDGER_APPLY_ENABLED', 'HR_LEDGER_SYNC_ENABLED', 'HR_LIFECYCLE_REMINDER_ENABLED', 'PERSONALITY_OUTBOX_ENABLED', 'WORK_BITABLE_SYNC_ENABLED']
