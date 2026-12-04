"""业务路由汇总：领域专用路由先注册，避免被通用 ``/{module}/{entry_id}`` 动态路径抢先匹配。"""
from __future__ import annotations

from app.routers import attachments, resource

ROUTERS = [attachments, resource]
