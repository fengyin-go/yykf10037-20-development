"""业务路由汇总：固定路径的协同路由在前，通用资源路由在后。

`resource` 含 `/api/{module}/{entry_id}` 这类动态路径，必须最后注册，
否则 `/api/training/imports` 之类的固定路径会被它抢走。
"""
from __future__ import annotations

from app.routers import cross_module, resource, training_schedule

ROUTERS = [cross_module, training_schedule, resource]