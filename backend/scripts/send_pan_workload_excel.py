"""把「剪辑成果」月度 Excel（短视频部模板格式）推送给对应的人。

用法：
    python backend/scripts/send_pan_workload_excel.py --month 2026-12 [--to 佟瑶 李婵雨] [--summary-to 李凯] [--dry-run]

- 数据来源：本地 SQLite ``backend/data/perf.db``（只读）；
- 每位绑定了网盘目录的剪辑发一份**个人版**：``{姓名}-YYYY年M月剪辑成果.xlsx``
  （4 个 sheet：{M}月汇总 / 每日产出 / 每条明细 / 未计入的文件，只含本人数据）；
- ``--summary-to 姓名``：另发一份**部门汇总版** ``短视频部-YYYY年M月剪辑成果.xlsx``（全部门剪辑）；
- ``--dry-run`` 只生成到 ``backend/data/exports_tmp/``，不上传不发送。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from backend.app.domain.models import Employee  # noqa: E402
from backend.app.domain.pan_workload_models import (  # noqa: E402
    PanAccountBinding,
    PanWorkloadDaily,
)
from backend.app.services.pan_workload_export import (  # noqa: E402
    build_editing_results_export,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--month", default="2026-12", help="YYYY-MM")
    parser.add_argument("--to", nargs="*", default=None, help="只发个人版给指定姓名；默认所有 active 绑定")
    parser.add_argument("--summary-to", nargs="*", default=None, help="另把部门汇总版发给指定姓名（可多个）")
    parser.add_argument("--db", default=str(ROOT / "backend" / "data" / "perf.db"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    year, month = (int(x) for x in args.month.split("-"))

    engine = create_engine(f"sqlite:///{args.db}")
    db = sessionmaker(bind=engine)()
    try:
        bindings = db.scalars(
            select(PanAccountBinding).where(PanAccountBinding.active.is_(True))
        ).all()
        targets: list[Employee] = []
        for binding in bindings:
            emp = db.get(Employee, binding.employee_id)
            if emp is None:
                print(f"跳过未找到员工的绑定：{binding.employee_id}", file=sys.stderr)
                continue
            if args.to and emp.name not in args.to:
                continue
            has_daily = db.scalars(
                select(PanWorkloadDaily.id)
                .where(
                    PanWorkloadDaily.employee_id == emp.id,
                    PanWorkloadDaily.business_date >= f"{year:04d}-{month:02d}-01",
                    PanWorkloadDaily.business_date <= f"{year:04d}-{month:02d}-31",
                )
                .limit(1)
            ).first()
            if not has_daily:
                print(f"跳过当月无记录的员工：{emp.name}")
                continue
            if not emp.feishu_open_id:
                print(f"跳过无飞书 open_id 的员工：{emp.name}", file=sys.stderr)
                continue
            targets.append(emp)

        summary_receivers: list[Employee] = []
        for name in args.summary_to or []:
            receiver = db.scalars(select(Employee).where(Employee.name == name)).first()
            if receiver is None or not receiver.feishu_open_id:
                print(f"汇总接收人未找到或无飞书 open_id：{name}", file=sys.stderr)
                return 2
            summary_receivers.append(receiver)

        if not targets and not summary_receivers:
            print("没有需要发送的对象", file=sys.stderr)
            return 2

        client = None
        if not args.dry_run:
            from backend.app.core.config import settings
            from backend.app.services.feishu_client import FeishuClient

            client = FeishuClient(
                app_id=settings.feishu_app_id,
                app_secret=settings.feishu_app_secret,
                tenant_id=settings.feishu_tenant_id,
            )

        tmp_dir = ROOT / "backend" / "data" / "exports_tmp"
        failed = 0

        def deliver(label: str, receiver: Employee, export) -> None:
            nonlocal failed
            if args.dry_run:
                tmp_dir.mkdir(parents=True, exist_ok=True)
                path = tmp_dir / export.filename
                path.write_bytes(export.content)
                print(f"[dry-run] {label} -> {receiver.name}: {path} ({len(export.content)} bytes)")
                return
            try:
                file_key = client.upload_file(export.filename, export.content, file_type="xlsx")
                resp = client.send_file_message(receiver.feishu_open_id, file_key, title=export.filename)
                print(
                    f"sent {label} -> {receiver.name}: filename={export.filename} "
                    f"size={len(export.content)} message_id={resp.get('message_id')}"
                )
            except Exception as exc:  # noqa: BLE001 - 单份失败不阻塞其他人
                failed += 1
                print(f"failed {label} -> {receiver.name}: {type(exc).__name__}: {exc}", file=sys.stderr)

        try:
            for emp in targets:
                export = build_editing_results_export(
                    db, year=year, month=month, employee_ids=[emp.id]
                )
                deliver("个人版", emp, export)
            if summary_receivers:
                summary_export = build_editing_results_export(db, year=year, month=month)
                for receiver in summary_receivers:
                    deliver("部门汇总版", receiver, summary_export)
        finally:
            if client is not None:
                client.close()
        return 1 if failed else 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
