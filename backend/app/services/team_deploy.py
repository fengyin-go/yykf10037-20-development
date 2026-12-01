"""队伍调度领域服务：确认实战出动时让同队同时段的演练占用联让行。"""
from __future__ import annotations

from typing import Any

from app.services import training_schedule
from app.services.base import BaseModuleService


class TeamDeployService(BaseModuleService):
    MODULE = "team_deploy"
    ENTITY = "调度单"
    OPERATION_TERM = "确认出动"
    LIST_FIELDS = ["队伍名称", "出动人数", "装备清单", "出动时间", "目标区域", "负责人", "调度状态", "备注说明"]
    REQUIRED_FIELDS = ["队伍名称", "出动人数", "装备清单"]
    STATUS_ORDER = ["草稿", "待确认", "已出动", "已归建"]
    ACTION_RULES = {"确认出动": "已出动", "调整部署": "草稿", "执行归建": "已归建"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is not None and not str(entry.get("调度状态") or "").strip():
            # 手工登记时没填调度状态就按当前状态显示，避免列表出现空值。
            entry["调度状态"] = entry.get("status")
        return entry, missing

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry, message = super().run_action(entry_id, action)
        if entry is None:
            return entry, message
        # 列表里的“调度状态”跟着流转走，避免和 status 不一致。
        entry["调度状态"] = entry.get("status")
        if action == "确认出动":
            released = training_schedule.on_deploy_confirmed(entry_id)
            if released:
                message += (
                    "；同队同时段演练占用联已让行："
                    + "、".join(str(item.get("占用编号")) for item in released)
                )
                entry["演练占用让行"] = [item.get("占用编号") for item in released]
        return entry, message

