"""护栏：周报「动态字段」迁移要能吃下**真实老数据**（2026-12-09）。

## 为什么单独写这条

``0054_weekly_report_dynamic_fields`` 除了建表还要**回填**：

- 部门草稿的 ``text_sections``（老结构只有 key/title/placeholder/required）
- 部门发布快照 ``weekly_report_config_version.payload``（老结构没有 ``fields``）
- 存量周报的 ``template_snapshot``（迁移前为 NULL）

回填代码容易踩两个坑，而且**空库跑迁移完全测不出来**：

1. ``sa.JSON`` 列如果传 ``json.dumps(...)`` 字符串进去，会被**二次编码**，
   读回来是字符串不是 dict —— 后续 ``payload.get(...)`` 直接 AttributeError；
2. 用 ``sa.text(...)`` 读 JSON 列拿到的是**原始字符串**，忘了 ``json.loads``
   同样炸。

2026-12-09 在本地真实库副本上就踩了第 1 条：``alembic upgrade head`` 直接
``AttributeError: 'str' object has no attribute 'get'``。所以这里先在
**老版本（0053）** 造一份老形态数据，再升级到 head，逐项断言回填结果。
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"

LEGACY_SECTIONS = [
    {"key": "done", "title": "本周完成", "placeholder": "写清做成了什么", "required": True},
    {"key": "data", "title": "关键数据", "placeholder": "", "required": False},
    {"key": "next", "title": "下周计划", "placeholder": "", "required": True},
    {"key": "help", "title": "问题与需要支持", "placeholder": "", "required": False},
]

LEGACY_PAYLOAD = {
    "extraColumns": ["渠道"],
    "enabled": True,
    "textSections": LEGACY_SECTIONS,
    "metrics": [{"metricKey": "mk_response", "name": "平均响应时长", "target": "≤80"}],
}


def _alembic(db_path: Path, revision: str) -> None:
    posix = db_path.resolve().as_posix()
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{posix}",
        "ALEMBIC_EXPECT_TARGET": f"sqlite:{posix}",
    }
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", revision],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, f"alembic upgrade {revision} 失败：\n{proc.stdout}\n{proc.stderr}"


def test_backfill_handles_legacy_weekly_report_data(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    _alembic(db_path, "0053_weekly_report_publish")

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO weekly_report_dept_config "
            "(department_id, extra_columns, text_sections, enabled, updated_at) "
            "VALUES (?, ?, ?, 1, '2026-12-08 10:00:00')",
            ("D_KEFU", json.dumps(["渠道"]), json.dumps(LEGACY_SECTIONS)),
        )
        conn.execute(
            "INSERT INTO weekly_report_config_version "
            "(department_id, version, payload, published_at) VALUES (?, 1, ?, '2026-12-08 10:00:00')",
            ("D_KEFU", json.dumps(LEGACY_PAYLOAD)),
        )
        conn.execute(
            "INSERT INTO weekly_report "
            "(id, department_id, reporter_id, week_key, form_type, status, text_content,"
            " created_at, updated_at) VALUES ('r1', 'D_KEFU', 'E1', '2026-W49', 'text',"
            " 'SUBMITTED', ?, '2026-12-08 10:00:00', '2026-12-08 10:00:00')",
            (json.dumps({"done": "老周报正文"}),),
        )
        conn.commit()
    finally:
        conn.close()

    _alembic(db_path, "head")

    conn = sqlite3.connect(db_path)
    try:
        # ① 部门草稿：老结构补齐成完整字段（有 type / options / sortOrder）
        raw = conn.execute(
            "SELECT text_sections FROM weekly_report_dept_config WHERE department_id='D_KEFU'"
        ).fetchone()[0]
        fields = json.loads(raw)
        assert isinstance(fields, list), f"草稿被二次编码成字符串：{raw!r}"
        assert [f["title"] for f in fields][:2] == ["本周完成", "关键数据"]
        assert fields[0]["type"] == "text"
        assert fields[0]["required"] is True
        assert "sortOrder" in fields[0]

        # ② 发布快照：补出 fields 键，且 payload 读回来是 dict
        raw = conn.execute(
            "SELECT payload FROM weekly_report_config_version WHERE department_id='D_KEFU'"
        ).fetchone()[0]
        payload = json.loads(raw)
        assert isinstance(payload, dict), f"payload 被二次编码成字符串：{raw!r}"
        assert [f["title"] for f in payload["fields"]][0] == "本周完成"
        assert payload["extraColumns"] == ["渠道"]
        assert payload["metrics"][0]["metricKey"] == "mk_response"

        # ③ 存量周报：模板快照按部门最新已发布版本回填，老正文不受影响
        snapshot, text_content = conn.execute(
            "SELECT template_snapshot, text_content FROM weekly_report WHERE id='r1'"
        ).fetchone()
        snapshot = json.loads(snapshot)
        assert isinstance(snapshot, list), f"快照被二次编码：{snapshot!r}"
        assert [f["title"] for f in snapshot][0] == "本周完成"
        assert json.loads(text_content)["done"] == "老周报正文"

        # ④ 通用模板：内置四段草稿 + v1 发布版本
        general = conn.execute(
            "SELECT fields FROM weekly_report_general_config WHERE id=1"
        ).fetchone()
        assert general is not None, "通用字段草稿没被种出来"
        general_fields = json.loads(general[0])
        assert [f["title"] for f in general_fields][:2] == ["本周完成", "关键数据"]
        versions = conn.execute(
            "SELECT version FROM weekly_report_general_version ORDER BY version"
        ).fetchall()
        assert versions and versions[0][0] == 1
    finally:
        conn.close()
