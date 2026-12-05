"""业务路由汇总：所有模块共用一套资源路由，外加跨模块API路由。"""
from __future__ import annotations

from app.routers import resource
from app.routers import cross_module
from app.routers import reprint

# reprint 含 /api/reprint/... 固定路径，必须先于 resource 的 /api/{module} 动态路由注册
ROUTERS = [reprint, resource, cross_module]

# Export resource router for backward compatibility
router = resource.router