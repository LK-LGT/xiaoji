"""🔴 **证据目录必须落在后端数据根下**（2026-12-03）。

⚠️ **本文件锁住的缺陷**
------------------------------------------------------------------
``services/result_submission.py`` 的 ``EVIDENCE_DIR`` 原先用

    Path(__file__).resolve().parents[3] / "data" / "evidence"

本地解析成 ``<repo>/data/evidence``，而 ``knowledge_upload_dir`` /
``export_output_dir`` 用的是 ``BACKEND_ROOT/data``（``core/config.py:11,471,485``）。
两套根不一致的第二后果在容器里才致命：

- 镜像 ``WORKDIR /app``、代码在 ``/app/app/services/...``
  ⇒ ``parents[3]`` = ``/`` ⇒ 证据写到 **``/data/evidence``**；
- ``backend/Dockerfile`` 声明 ``VOLUME ["/app/data"]``，
  ``docker-compose.yml`` 挂 ``./backend/data:/app/data``
  ⇒ ``/data`` **不在任何卷里**，容器重建 = 所有证据附件丢失，
  而数据库里的 ``result_evidence.storage_path`` 还在（指向空气）。

⇒ 现在统一到 ``BACKEND_ROOT/data/evidence``，与知识库/导出同根、同卷；
仍可用 ``RESULT_EVIDENCE_DIR`` 覆盖（测试与多机部署用）。
"""

from __future__ import annotations

import os
from pathlib import Path

from backend.app.core.config import BACKEND_ROOT, settings
from backend.app.services import result_submission


def test_证据目录在后端数据根下():
    expected = Path(BACKEND_ROOT) / "data" / "evidence"
    assert result_submission.EVIDENCE_DIR == expected


def test_证据目录与知识库导出库同根():
    """三类用户文件必须共享一个数据根 —— 否则容器卷只会覆盖其中一部分。"""
    data_roots = {
        Path(result_submission.EVIDENCE_DIR).parent,
        Path(settings.knowledge_upload_dir).parent,
        Path(settings.export_output_dir).parent,
    }
    assert len(data_roots) == 1, f"数据根不一致：{sorted(map(str, data_roots))}"


def test_证据目录不会被解析到根分区():
    """容器里 ``parents[3]`` 会解析成 ``/``，这条断言防止回退。"""
    assert Path(result_submission.EVIDENCE_DIR) != Path("/data/evidence")
    assert os.path.isabs(str(result_submission.EVIDENCE_DIR))
