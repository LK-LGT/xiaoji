"""把原「四色性格测试（招聘版）」独立服务库迁移进喜又人力业务库（幂等）。

用法：
    python backend/scripts/migrate_recruit_personality.py \
        --source "D:/Desktop/性格测试复刻/04-招聘版/server/data/dev.db" --dry-run
    python backend/scripts/migrate_recruit_personality.py --source ... --apply

- 读原库 sqlite 的 positions / submissions / outbox，按主键/唯一键幂等写入
  personality_position / personality_submission / personality_outbox；
- 目标库取 ``settings.database_url``（可用 DATABASE_URL 环境变量覆盖）；
- 时间字符串统一解析为 UTC naive datetime；
  已 sent 的 outbox 保留 sent 状态，其余 pending 的 next_attempt_at 置空
  （避免迁移后立刻补推历史测试卡片，需在管理台手动重试）。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:  # 仓库根运行：backend.app.*；容器内 /app 运行：app.*
    from backend.app.core.db import get_sessionmaker  # noqa: E402
    from backend.app.domain.personality_models import (  # noqa: E402
        PersonalityOutbox,
        PersonalityPosition,
        PersonalitySubmission,
    )
except ModuleNotFoundError:  # pragma: no cover - 容器部署路径
    from app.core.db import get_sessionmaker  # noqa: E402
    from app.domain.personality_models import (  # noqa: E402
        PersonalityOutbox,
        PersonalityPosition,
        PersonalitySubmission,
    )


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    s = str(value).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def migrate(source: Path, *, apply: bool) -> dict[str, dict[str, int]]:
    if not source.exists():
        raise FileNotFoundError(f"source sqlite not found: {source}")
    src = sqlite3.connect(str(source))
    src.row_factory = sqlite3.Row
    db = get_sessionmaker()()
    report = {
        "positions": {"read": 0, "inserted": 0, "existing": 0},
        "submissions": {"read": 0, "inserted": 0, "existing": 0},
        "outbox": {"read": 0, "inserted": 0, "existing": 0},
    }
    try:
        for row in src.execute("SELECT * FROM positions ORDER BY id"):
            report["positions"]["read"] += 1
            exists = db.query(PersonalityPosition).filter_by(code=row["code"]).first()
            if exists:
                report["positions"]["existing"] += 1
                continue
            db.add(
                PersonalityPosition(
                    code=row["code"],
                    name=row["name"],
                    active=bool(row["active"]),
                    created_at=_parse_dt(row["created_at"]),
                )
            )
            report["positions"]["inserted"] += 1
        for row in src.execute("SELECT * FROM submissions ORDER BY created_at"):
            report["submissions"]["read"] += 1
            if db.get(PersonalitySubmission, row["id"]) is not None:
                report["submissions"]["existing"] += 1
                continue
            db.add(
                PersonalitySubmission(
                    id=row["id"],
                    position_code=row["position_code"],
                    position_name=row["position_name"],
                    name=row["name"],
                    phone=row["phone"],
                    d=row["d"],
                    i=row["i"],
                    s=row["s"],
                    c=row["c"],
                    dominant=row["dominant"],
                    answers=row["answers"],
                    duration_ms=row["duration_ms"],
                    created_at=_parse_dt(row["created_at"]),
                )
            )
            report["submissions"]["inserted"] += 1
        for row in src.execute("SELECT * FROM outbox ORDER BY id"):
            report["outbox"]["read"] += 1
            exists = (
                db.query(PersonalityOutbox).filter_by(event_id=row["event_id"]).first()
            )
            if exists:
                report["outbox"]["existing"] += 1
                continue
            status = row["status"] or "pending"
            next_at = _parse_dt(row["next_attempt_at"])
            if status == "pending":
                # 历史待重试事件不自动补推，避免给群里发旧卡片
                next_at = None
            db.add(
                PersonalityOutbox(
                    event_id=row["event_id"],
                    submission_id=row["submission_id"],
                    event_type=row["event_type"] or "feishu_card",
                    payload=row["payload"],
                    status=status,
                    attempts=int(row["attempts"] or 0),
                    last_error=row["last_error"] or "",
                    next_attempt_at=next_at,
                    created_at=_parse_dt(row["created_at"]),
                    sent_at=_parse_dt(row["sent_at"]),
                )
            )
            report["outbox"]["inserted"] += 1
        if apply:
            db.commit()
        else:
            db.rollback()
        return report
    finally:
        db.close()
        src.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="原服务 sqlite 路径")
    parser.add_argument("--apply", action="store_true", help="真正写库；默认 dry-run 回滚")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写库（默认）")
    args = parser.parse_args()
    report = migrate(Path(args.source), apply=bool(args.apply and not args.dry_run))
    mode = "APPLIED" if (args.apply and not args.dry_run) else "DRY-RUN"
    for table, counts in report.items():
        print(f"{mode} {table}: read={counts['read']} inserted={counts['inserted']} existing={counts['existing']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
