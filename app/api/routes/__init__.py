"""客户端侧的路由模块。

管理面路由（Agent / Workflow / LLM / MCP / Skill / 工具审计 / 供应商）自
V4.11 起住在 :mod:`services.admin_web.legacy`——它们要读后台身份与授权表，
放在客户端服务里会让客户端数据库账号被迫保留管理域表的权限，两边就不独立了。
"""

from app.api.routes import auth, catalog, conversation, health, run, selfcheck, tool

__all__ = ["auth", "catalog", "conversation", "health", "run", "selfcheck", "tool"]
