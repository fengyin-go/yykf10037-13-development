"""业务路由汇总：复开复工手续路由 + 通用资源路由 + 跨模块协同路由。

reopen 必须排在 resource 之前：resource 的 /{module}/{entry_id} 会按字符串
先匹配 /api/reopen/items 这类两级固定路径再报类型错，固定前缀路由要先注册。
"""
from __future__ import annotations

from app.routers import resource, cross_module, reopen

ROUTERS = [reopen, resource, cross_module]