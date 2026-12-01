"""演练管理领域服务：人工登记的演练记录照常流转，排班导入与占用联见 training_schedule。"""
from __future__ import annotations

from typing import Any

from app.services import training_schedule as schedule
from app.services.base import BaseModuleService
from app.store import store


class TrainingService(BaseModuleService):
    MODULE = "training"
    ENTITY = "演练记录"
    OPERATION_TERM = "反馈总结"
    LIST_FIELDS = ["演练主题", "参演单位", "演练日期", "演练内容", "评估得分", "改进要求", "演练状态", "备注说明"]
    REQUIRED_FIELDS = ["演练主题", "参演单位", "演练日期"]
    STATUS_ORDER = ["草稿", "待反馈", "已总结", "已改进"]
    ACTION_RULES = {"反馈总结": "已总结", "补充演练": "待反馈", "落实改进": "已改进"}
    NEGATIVE_ACTIONS = []

    def domain_snapshot(self) -> dict[str, Any]:
        """演练记录照常统计，另带排班导入与生效占用联，供其它模块读取。"""
        snapshot = super().domain_snapshot()
        snapshot["排班导入"] = schedule.snapshot()
        snapshot["演练占用联"] = [
            booking for booking in store.rows(schedule.BOOKING_TABLE)
            if booking.get("占用状态") == "已生效"
        ]
        return snapshot
