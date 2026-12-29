"""管理端 ``tool_catalog`` 调用点的回归护栏（Task 5 修复轮）。

Task 5 把 ``services/admin_web/tool_catalog.py`` 的签名从 ``tool_catalog(db, tenant_id)``
改成 ``tool_catalog(db)``，却漏改了 ``services/admin_web/routes/api_agents.py`` 的调用点，
于是 ``GET /admin/api/agents`` 在运行期会抛
``TypeError: tool_catalog() takes 1 positional argument but 2 were given``（→ 500）。

这个缺陷当时测不出来：Task 6 的 ``ImportError: cannot import name
'permission_binding_scope'`` 在 app 导入阶段就挡住了整个管理端测试模块，
用例根本走不到接口层。因此本文件**只做静态解析与反射**，不导入管理端 app，
绕开那道 ImportError。

Task 6 解封后这些断言依然有效——它们守的是「签名与调用点一致」这条不变量，
与 Task 6 的机制无关。
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

#: 仓库根目录（本文件在 ``tests/`` 下）。
REPO_ROOT = Path(__file__).resolve().parents[1]

#: 管理端源码目录。
ADMIN_WEB = REPO_ROOT / "services" / "admin_web"


def test_tool_catalog_call_sites_pass_only_db() -> None:
    """管理端所有 tool_catalog 调用点都只传 db（签名已去掉 tenant_id）。"""
    offenders: list[str] = []
    for path in sorted(ADMIN_WEB.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rel = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name != "tool_catalog":
                continue
            if len(node.args) != 1:
                offenders.append(f"{rel}:{node.lineno} 位置实参 {len(node.args)} 个")
            for kw in node.keywords:
                if kw.arg == "tenant_id":
                    offenders.append(f"{rel}:{node.lineno} 仍传 tenant_id 关键字")
    assert not offenders, offenders


def test_tool_catalog_signature_matches_callers() -> None:
    """tool_catalog 的签名与实际调用点的实参个数一致。"""
    from services.admin_web.tool_catalog import tool_catalog

    assert len(inspect.signature(tool_catalog).parameters) == 1


def test_agents_list_endpoint_no_tenant_of() -> None:
    """Agent 列表接口不再取租户：没有 tenant_of 调用，也没有 tenant_id 局部变量。"""
    path = ADMIN_WEB / "routes" / "api_agents.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    rel = path.relative_to(REPO_ROOT).as_posix()

    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = (
                func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            )
            if name == "tenant_of":
                offenders.append(f"{rel}:{node.lineno} 仍调用 tenant_of")
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "tenant_id":
                    offenders.append(f"{rel}:{node.lineno} 仍绑定 tenant_id 局部变量")
    assert not offenders, offenders
