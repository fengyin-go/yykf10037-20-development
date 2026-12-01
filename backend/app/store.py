"""内存数据仓库：给每个业务模块准备一份可筛选、可流转的示例数据。

真实项目里这里会换成数据库访问层；当前实现只依赖标准库，保证克隆下来就能起。
支持跨模块数据关联查询。
"""
from __future__ import annotations

from typing import Any

from app.seed import SEED_ROWS

# 演练排班导入的内部表：不是独立业务模块，不参与概览的模块数量统计。
INTERNAL_MODULES = {
    "training_import_batch",
    "training_import_row",
    "training_booking",
    "training_notice",
    "training_booking_change",
    "training_team",
}

class Store:
    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {
            name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
        }

    def module_names(self) -> list[str]:
        return sorted(name for name in self._tables if name not in INTERNAL_MODULES)

    def internal_rows(self, module: str) -> list[dict[str, Any]]:
        """内部表的读写入口，语义上不进入业务模块清单。"""
        return self.rows(module)

    def rows(self, module: str) -> list[dict[str, Any]]:
        return self._tables.setdefault(module, [])

    def find(self, module: str, entry_id: int) -> dict[str, Any] | None:
        for row in self.rows(module):
            if int(row.get("id", 0)) == entry_id:
                return row
        return None

    def summarize(self, module: str) -> dict[str, Any]:
        """返回模块的一个快速摘要，含按状态的分布。"""
        rows = self.rows(module)
        by_status: dict[str, int] = {}
        for row in rows:
            s = row.get("status", "未知")
            by_status[s] = by_status.get(s, 0) + 1
        return {
            "module": module,
            "total": len(rows),
            "pending": sum(1 for r in rows if r.get("pending")),
            "abnormal": sum(1 for r in rows if r.get("abnormal")),
            "by_status": by_status,
        }

    def find_by_ref(self, module: str, ref_field: str, ref_id: int) -> list[dict[str, Any]]:
        """按外部引用字段查找关联记录。

        例如 find_by_ref("team_deploy", "disaster_event_id", 1)
        返回所有关联到灾害事件1的队伍调度记录。
        """
        if module not in self._tables:
            return []
        return [r for r in self._tables[module] if r.get(ref_field) == ref_id]

    def overview(self) -> dict[str, object]:
        modules: list[dict[str, object]] = []
        for name in self.module_names():
            rows = self.rows(name)
            modules.append({
                "name": name,
                "created": len(rows),
                "pending": sum(1 for row in rows if row.get("pending")),
                "abnormal": sum(1 for row in rows if row.get("abnormal")),
            })
        cards = [
            {"label": "业务模块", "value": len(modules)},
            {"label": "记录总数", "value": sum(int(item["created"]) for item in modules)},
            {"label": "待处理", "value": sum(int(item["pending"]) for item in modules)},
            {"label": "异常记录", "value": sum(int(item["abnormal"]) for item in modules)},
            {"label": "活跃灾害事件", "value": sum(
                1 for r in self.rows("disaster_event") if r.get("status") == "处置中")},
            {"label": "跨模块关联", "value": self._count_cross_refs()},
        ]
        return {"cards": cards, "modules": modules}

    def _count_cross_refs(self) -> int:
        """统计跨模块引用字段的总数。"""
        ref_fields = ["disaster_event_id", "team_deploy_id", "damage_id",
                      "warning_id", "supply_station_id"]
        count = 0
        for module in self.module_names():
            for row in self.rows(module):
                for ref in ref_fields:
                    if ref in row and row[ref] is not None:
                        count += 1
        return count


store = Store()