"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

路由注册顺序很重要：经费迁移/恢复核销的专用路径（含 /api/fund_expend、
/api/rehab_plan 下的兼容别名）必须先于通用资源路由的
``/api/{module}/{entry_id}`` 匹配，避免 ``migration`` 之类的路径段被
当成 entry_id 校验。
"""
from __future__ import annotations

from app.routers import dashboard, fund_migration, resource

ROUTERS = [
    dashboard.router,
    fund_migration.router,
    fund_migration.alias_router,
    resource.router,
]
