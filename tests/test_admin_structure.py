"""管理端包结构契约（Python 侧只做 API 与静态分发，不渲染任何页面）。

V4.10 阶段 E 下线 Ludic 视图层，画布 island 随后也迁进 SvelteKit；
**Python 不再渲染任何前端页面**——登录页、业务页、工作流画布全部由
SvelteKit 预渲染成静态壳（SSG），由 ``routes/admin_ui.py`` 同源分发。
这个测试把下面几条钉住：

- 没有视图层：``services/admin_web/views`` 与 ``services/admin_web/static``
  都不存在（既不渲染页面，也不分发页面静态资源）；
- 路由包按业务域拆模块，每个模块暴露 ``register(app)``，且不反向 import
  ``services.admin_web.app``；
- 单文件行数上限（350 行）。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ADMIN = ROOT / "services" / "admin_web"
ADMIN_UI = ROOT / "services" / "admin_ui"

#: 路由模块：管理面 JSON API + 必须留在 Python 侧的认证动作
#: （登录/登出/OAuth 回调 + 忘记密码）。
ROUTE_MODULES = (
    "auth",
    "auth_password",
    "api",
    "api_agents",
    "api_agents_write",
    "api_llm",
    "api_llm_probe",
    "api_skills",
    "api_tools",
    "api_mcp",
    "api_mcp_write",
    "api_workflows",
    "api_oauth_providers",
    "api_access",
    "api_access_components",
    "api_access_roles",
    "api_access_roles_write",
    "api_access_workspace",
    "api_access_mappings",
    "api_platform_admins",
    "api_preferences",
    "api_audit",
    "api_undo",
    "admin_ui",
)

# 单文件行数上限。设计文档的目标是「任何单文件不超过 350 行」。
MAX_MODULE_LINES = 350
MAX_APP_LINES = 200

#: common.py 必须提供的跨域辅助（页面层专用的 flash/redirect 辅助已随
#: 页面一起下线，不再要求存在）。
COMMON_HELPERS = (
    "origin_ok",
    "safe_next",
    "callback_uri",
    "append_query",
    "principal_of",
    "preference_of",
    "require_csrf",
    "login_redirect",
    "unauthorized",
    "tenant_id_of",
    "as_bool",
    "csv_list",
    "json_object",
    "can_edit_resource",
)

#: 已经退休的页面模块：它们的存在就等于「Python 又在渲染页面」。
RETIRED_PAGE_PATHS = (
    ADMIN / "views",
    ADMIN / "views_legacy.py",
    ADMIN / "static",
    ADMIN / "routes" / "workflow_canvas.py",
)


@pytest.mark.parametrize("path", RETIRED_PAGE_PATHS, ids=lambda p: str(p.name))
def test_page_layer_is_gone(path: Path) -> None:
    """视图包、静态资源与画布 island 路由都必须被删掉。"""
    assert not path.exists(), f"{path} 是页面层的残留，应随迁移删除"


def test_no_python_module_renders_html() -> None:
    """Python 侧不许再 import/使用 HTML 响应或模板引擎。

    页面渲染整体交给 SvelteKit 之后，``HTMLResponse`` 与 Ludic 的页面
    组件（``ludic.html``）都不应再出现在 ``services/admin_web`` 里。
    """
    offenders: list[str] = []
    for path in sorted(ADMIN.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        source = path.read_text(encoding="utf-8")
        for needle in ("HTMLResponse", "ludic.html", "TemplateResponse"):
            if needle in source:
                offenders.append(f"{path.relative_to(ADMIN)}:{needle}")
    assert not offenders, "Python 侧仍有页面渲染痕迹：" + "、".join(offenders)


@pytest.mark.parametrize("name", ROUTE_MODULES)
def test_route_module_exists(name: str) -> None:
    """路由包下每个业务域都要有独立模块。"""
    assert (ADMIN / "routes" / f"{name}.py").is_file()


@pytest.mark.parametrize("name", ROUTE_MODULES)
def test_module_stays_small(name: str) -> None:
    """任何单文件不得超过行数上限。"""
    path = ADMIN / "routes" / f"{name}.py"
    lines = len(path.read_text(encoding="utf-8").splitlines())
    assert lines <= MAX_MODULE_LINES, f"{path.name} 有 {lines} 行，超出上限"


def test_app_module_is_small() -> None:
    """app.py 只剩应用装配。"""
    lines = len((ADMIN / "app.py").read_text(encoding="utf-8").splitlines())
    assert lines <= MAX_APP_LINES, f"app.py 有 {lines} 行，超出上限"


def test_routes_expose_register() -> None:
    """每个路由模块都要暴露 register(app)。"""
    for name in ROUTE_MODULES:
        module = __import__(
            f"services.admin_web.routes.{name}", fromlist=["register"]
        )
        assert callable(getattr(module, "register", None)), name


def test_register_all_is_callable() -> None:
    """routes 包导出 register_all。"""
    module = __import__("services.admin_web.routes", fromlist=["register_all"])
    assert callable(getattr(module, "register_all", None))


def test_common_module_exposes_shared_helpers() -> None:
    """跨域辅助集中在 common.py，且不再带下划线前缀。"""
    module = __import__("services.admin_web.common", fromlist=["origin_ok"])
    for name in COMMON_HELPERS:
        assert callable(getattr(module, name, None)), name


def test_route_modules_never_import_the_parent_app() -> None:
    """域模块不许反向 import 应用模块——那会形成循环导入。"""
    pattern = re.compile(r"^\s*(?:from|import)\s+services\.admin_web\.app\b", re.M)
    for path in sorted((ADMIN / "routes").glob("*.py")):
        source = path.read_text(encoding="utf-8")
        assert not pattern.search(source), path.name


def test_app_module_has_no_inline_route_handlers() -> None:
    """app.py 只做装配：路由一律由 routes 包注册。"""
    source = (ADMIN / "app.py").read_text(encoding="utf-8")
    assert "@app.get(" not in source
    assert "@app.post(" not in source


@pytest.mark.parametrize(
    "path",
    sorted((ADMIN / "routes").glob("*.py")),
    ids=lambda path: path.name,
)
def test_every_route_file_stays_small(path: Path) -> None:
    """路由包下的**每个** .py 都受行数上限约束，``__init__.py`` 也包含在内。

    用 glob 枚举而不是逐名列举，以后新增模块自动纳入，不用再补名单。
    """
    lines = len(path.read_text(encoding="utf-8").splitlines())
    assert lines <= MAX_MODULE_LINES, f"{path.name} 有 {lines} 行，超出上限"


def test_every_route_domain_module_exposes_register() -> None:
    """除 ``__init__.py`` 外，路由包下每个模块都要暴露 ``register(app)``。"""
    paths = sorted(
        path
        for path in (ADMIN / "routes").glob("*.py")
        if path.name != "__init__.py"
    )
    assert paths, "路由包下没有找到任何域模块"
    for path in paths:
        module = __import__(
            f"services.admin_web.routes.{path.stem}", fromlist=["register"]
        )
        assert callable(getattr(module, "register", None)), path.name


def test_sveltekit_tables_scroll_inside_their_own_container() -> None:
    """窄屏表格应只在自身容器横滚，不能撑宽整页和表单。

    页面迁到 SvelteKit 之后，这条约束落在各业务页的 ``overflow-x-auto``
    容器上：每个 ``<table>`` 都必须被它包住。
    """
    pages = sorted((ADMIN_UI / "src" / "routes").rglob("*.svelte"))
    assert pages, "找不到任何 SvelteKit 页面"
    offenders: list[str] = []
    for path in pages:
        source = path.read_text(encoding="utf-8")
        tables = source.count("<table")
        if tables == 0:
            continue
        wrappers = source.count("overflow-x-auto")
        if wrappers < tables:
            offenders.append(f"{path.relative_to(ADMIN_UI)}：{tables} 张表 / {wrappers} 个横滚容器")
    assert not offenders, "这些页面里的表格没有横滚容器：" + "、".join(offenders)


def _parent_app_imports(path: Path) -> list[str]:
    """列出 ``path`` 中直接依赖 ``services.admin_web.app`` 的 import 位置。

    用 AST 而不是正则，是为了覆盖正则漏掉的等价写法：
    ``from services.admin_web import app``（含 ``as`` 别名）、
    ``import services.admin_web.app`` 与
    ``from services.admin_web.app import ...``。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level != 0:
                continue
            if node.module == "services.admin_web":
                if any(alias.name == "app" for alias in node.names):
                    hits.append(f"{path.name}:{node.lineno}")
            elif node.module == "services.admin_web.app":
                hits.append(f"{path.name}:{node.lineno}")
        elif isinstance(node, ast.Import):
            if any(alias.name == "services.admin_web.app" for alias in node.names):
                hits.append(f"{path.name}:{node.lineno}")
    return hits


def test_route_modules_never_import_the_parent_app_via_ast() -> None:
    """用 AST 复核反向 import 守卫：正则漏掉的等价写法也拦得住。"""
    offenders = [
        hit
        for path in sorted((ADMIN / "routes").glob("*.py"))
        for hit in _parent_app_imports(path)
    ]
    assert not offenders, "域模块反向依赖了应用模块：" + "、".join(offenders)
