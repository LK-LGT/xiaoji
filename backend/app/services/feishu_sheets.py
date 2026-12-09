"""飞书电子表格写入客户端（月度考勤在线表的基础能力）。

2026-12-07 实测通过（应用 ``cli_aa7f2e3902385d0e``）：

    ✅ POST   /sheets/v3/spreadsheets                       创建表格
    ✅ GET    /sheets/v3/spreadsheets/{token}/sheets/query  查询 sheet
    ✅ PUT    /sheets/v2/spreadsheets/{token}/values        写单元格
    ✅ POST   /sheets/v2/spreadsheets/{token}/values_batch_update  批量写
    ✅ PATCH  /drive/v1/permissions/{token}/public?type=sheet      链接分享
    ✅ DELETE /drive/v1/files/{token}?type=sheet            删除

权限前提：``sheets:spreadsheet``（或 ``drive:drive``）已进入**线上版本**。
注意 ``sheets:spreadsheet:write_only`` 只覆盖「创建浮动图片/创建筛选」，
**不能写单元格**；``values_batch_update`` 必须用 ``POST``（``PUT`` 会 404）。

⚠️ 应用创建的表格默认在应用自己的空间里，需要调用
``set_link_share`` 设置链接分享，员工才能通过链接打开。
"""

from __future__ import annotations

import logging
from typing import Any

from .feishu_client import FeishuClient

logger = logging.getLogger(__name__)

#: 云文档类型：电子表格。
SHEET_TYPE = "sheet"

#: 链接分享：组织内获得链接的人可阅读（月度考勤默认只读）。
LINK_SHARE_TENANT_READABLE = "tenant_readable"

#: 链接分享：组织内获得链接的人可编辑。
LINK_SHARE_TENANT_EDITABLE = "tenant_editable"

#: 链接分享：关闭。
LINK_SHARE_CLOSED = "closed"


class FeishuSheetsClient:
    """飞书电子表格客户端（封装在 ``FeishuClient`` 之上）。"""

    def __init__(self, client: FeishuClient) -> None:
        self.client = client

    # ─────────────────────────────────────────────────────────────
    # 创建 / 查询 / 删除
    # ─────────────────────────────────────────────────────────────
    def create_spreadsheet(
        self,
        title: str,
        *,
        folder_token: str | None = None,
    ) -> dict[str, Any]:
        """创建电子表格，返回 ``spreadsheet_token`` / ``url`` / ``title``。

        ``folder_token`` 为空时创建在应用自己的空间；如需落到指定文件夹，
        传入云空间文件夹 token（``fldxxxxxxxx``）。
        """
        body: dict[str, Any] = {"title": title}
        if folder_token:
            body["folder_token"] = folder_token

        data = self.client._request("POST", "/sheets/v3/spreadsheets", json=body)
        spreadsheet = data.get("spreadsheet") or {}
        return {
            "spreadsheet_token": spreadsheet.get("spreadsheet_token"),
            "url": spreadsheet.get("url"),
            "title": spreadsheet.get("title") or title,
            "folder_token": spreadsheet.get("folder_token") or folder_token,
        }

    def list_sheets(self, spreadsheet_token: str) -> list[dict[str, Any]]:
        """列出表格内的所有 sheet（默认第一个是 Sheet1）。"""
        data = self.client._request(
            "GET", f"/sheets/v3/spreadsheets/{spreadsheet_token}/sheets/query"
        )
        return data.get("sheets") or []

    def delete_spreadsheet(self, spreadsheet_token: str) -> dict[str, Any]:
        """删除表格（进入回收站）。删除后不可再读取。"""
        return self.client._request(
            "DELETE",
            f"/drive/v1/files/{spreadsheet_token}",
            params={"type": SHEET_TYPE},
        )

    # ─────────────────────────────────────────────────────────────
    # 写入
    # ─────────────────────────────────────────────────────────────
    def write_values(
        self,
        spreadsheet_token: str,
        range_: str,
        values: list[list[Any]],
    ) -> dict[str, Any]:
        """向单个范围写值（``range_`` 形如 ``"sheet1!A1:D3"``）。"""
        return self.client._request(
            "PUT",
            f"/sheets/v2/spreadsheets/{spreadsheet_token}/values",
            json={"valueRange": {"range": range_, "values": values}},
        )

    def batch_update(
        self,
        spreadsheet_token: str,
        value_ranges: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """批量写多个范围。

        ``value_ranges`` 形如 ``[{"range": "sheet1!A1:B2", "values": [[...]]}]``。
        ⚠️ 飞书这个接口是 **POST**；用 PUT 会 404。
        """
        return self.client._request(
            "POST",
            f"/sheets/v2/spreadsheets/{spreadsheet_token}/values_batch_update",
            json={"valueRanges": value_ranges},
        )

    # ─────────────────────────────────────────────────────────────
    # 读取
    # ─────────────────────────────────────────────────────────────
    def read_values(
        self,
        spreadsheet_token: str,
        range_: str,
    ) -> list[list[Any]]:
        """读取一个范围的值（``range_`` 形如 ``"sheet1!A1:Z200"``）。

        ⚠️ **返回的是二维数组，缺失的尾部单元格不会补齐** ——
        解析时必须按列下标取值并对短行做兜底（``_cell``），
        不能假设每行列数一致。

        ⚠️ 权限前提不是「有链接」而是「应用是文档协作者或所有者」：
        应用自己创建的表格天然满足；主管手工建的表格需要**加应用为协作者**，
        否则这里会 403（``permission denied``）。
        """
        data = self.client._request(
            "GET",
            f"/sheets/v2/spreadsheets/{spreadsheet_token}/values/{range_}",
        )
        value_range = data.get("valueRange") or {}
        values = value_range.get("values") or []
        return [list(row) if isinstance(row, list) else [] for row in values]

    # ─────────────────────────────────────────────────────────────
    # 权限
    # ─────────────────────────────────────────────────────────────
    def set_link_share(
        self,
        spreadsheet_token: str,
        link_share_entity: str = LINK_SHARE_TENANT_READABLE,
    ) -> dict[str, Any]:
        """设置链接分享范围（默认组织内可阅读）。

        ⚠️ 需要应用是表格的所有者或有管理权限；应用自己创建的表天然满足。
        """
        return self.client._request(
            "PATCH",
            f"/drive/v1/permissions/{spreadsheet_token}/public",
            params={"type": SHEET_TYPE},
            json={"link_share_entity": link_share_entity},
        )
