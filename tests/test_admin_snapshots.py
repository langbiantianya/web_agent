"""路由表快照：admin-web 暴露的全部端点（路径、方法、顺序）不得悄悄改变。

**Python 不再渲染任何前端页面**：登录页、业务页面、工作流画布全部由
SvelteKit 渲染。因此这里**不再有页面元素树快照**——Ludic 视图层下线
（V4.10 阶段 E）之后 Python 侧只剩管理面 JSON API、认证动作与 OAuth 回调，
最后残留的画布 island 也在画布迁进 SvelteKit 后退休了。

仍然保留的是**路由表快照**（``tests/snapshots/admin/routes.json``）：它锁住
``admin-web`` 暴露的全部端点（路径、方法、名字、顺序）。页面路由如果哪天
悄悄回到 Python 侧，这张表会立刻变红。

环境变量 ``ADMIN_SNAPSHOT_UPDATE=1``：显式重写基线。默认路径**绝不
写盘**——基线缺失时测试直接失败并给出生成方法。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from admin_snapshot import (
    SNAPSHOT_DIR,
    read_snapshot,
    route_table,
    write_snapshot,
)
from services.admin_web.app import app

# 显式更新基线的开关。只有设置了这个环境变量才会写盘；默认路径绝不写盘。
UPDATE_ENV = "ADMIN_SNAPSHOT_UPDATE"

# 曾经由 Python 渲染、现在必须不存在的页面类端点。
LEGACY_PAGE_PATHS = (
    "/admin/login",
    "/admin/static",
    "/admin/workflows/{code}/canvas",
    "/admin/workflows/validate",
    "/admin/workflows/{code}/update",
)

# 本轮被重写过的基线文件（仅更新模式下非空），运行结束时统一打印。
_REWRITTEN: list[Path] = []


def test_route_table_matches_snapshot() -> None:
    """路由表（method + path + name + 顺序）必须与基线快照一致。"""
    path = SNAPSHOT_DIR / "routes.json"
    actual = route_table(app)
    expected = _baseline(path, actual)
    assert actual == expected, f"路由表变了。差异明细：\n{_diff(expected, actual)}"


def test_python_serves_no_html_pages() -> None:
    """Python 侧的路由表里不能出现任何页面端点。

    这是「Python 不再渲染任何前端页面」的守卫：旧的登录页、画布片段、
    画布校验/保存表单端点与 ``/admin/static`` 静态挂载都不许回来。
    """
    paths = {row["path"] for row in route_table(app)}
    for legacy in LEGACY_PAGE_PATHS:
        assert legacy not in paths, f"{legacy} 是页面端点，不应再挂在 Python 侧"


@pytest.fixture(scope="session", autouse=True)
def _report_rewritten_baselines(pytestconfig: pytest.Config) -> None:
    """注册终端摘要钩子，打印本轮被重写的基线文件清单。

    更新模式会静默改写基线，不打印就看不出这一轮到底动了哪些文件。
    钩子必须等会话结束才触发，所以在 fixture 里动态注册插件——测试模块里
    直接写 ``pytest_terminal_summary`` 不会被 pytest 收集。
    """

    class _RewrittenReporter:
        def pytest_terminal_summary(
            self, terminalreporter: Any, exitstatus: Any, config: Any
        ) -> None:
            if not _REWRITTEN:
                return
            terminalreporter.write_sep("=", "已重写的快照基线")
            for path in _REWRITTEN:
                terminalreporter.write_line(f"  {path}")

    pytestconfig.pluginmanager.register(
        _RewrittenReporter(), "admin-snapshot-rewritten-report"
    )


def _update_requested() -> bool:
    """是否显式要求更新基线。

    默认永远为假——基线是重构前的真实输出，被误删后自动重建会让守卫凭空
    消失，那比重构本身引入的回归还危险。
    """
    return os.environ.get(UPDATE_ENV, "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _baseline(path: Path, actual: Any) -> Any:
    """取基线快照；缺失时默认直接失败，只有显式更新才写盘。

    更新模式下写盘后**回读文件**再返回：比对的是「真实输出」与「文件里
    的内容」两个独立对象，写坏了、写漏了都会当场暴露，而不是自己跟自己
    比一遍恒绿。
    """
    if _update_requested():
        write_snapshot(path, actual)
        _REWRITTEN.append(path)
        return read_snapshot(path)
    if not path.exists():
        pytest.fail(
            f"缺少基线快照：{path}\n"
            f"基线是真实输出的守卫，不应随手重建——自动重建会让守卫凭空"
            f"消失。若确认要重新生成基线，请显式执行：\n"
            f'  $env:{UPDATE_ENV} = "1"\n'
            f"  .venv\\Scripts\\python.exe -m pytest tests/test_admin_snapshots.py "
            f"-q -p pytest_asyncio.plugin -p pytest_timeout"
        )
    return read_snapshot(path)


def _diff(expected: Any, actual: Any) -> str:
    """给出可读的差异摘要：指出第一处不同（dict/list 递归到具体路径）。"""
    detail = _first_difference(expected, actual, "根节点")
    if detail is not None:
        return detail
    return f"（逐项相同，但整体不等价）\n期望 {expected!r}\n实际 {actual!r}"


def _first_difference(expected: Any, actual: Any, path: str) -> str | None:
    """返回第一处差异的描述（含路径），没有差异时返回 None。"""
    if expected == actual:
        return None
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(set(expected) | set(actual)):
            child = f"{path}.{key}"
            if key not in expected:
                return f"{child}：基线里没有这一项，实际为 {actual[key]!r}"
            if key not in actual:
                return f"{child}：基线为 {expected[key]!r}，实际里没有这一项"
            detail = _first_difference(expected[key], actual[key], child)
            if detail is not None:
                return detail
        return None
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            return f"{path}：长度 {len(expected)} → {len(actual)}"
        for index, (left, right) in enumerate(zip(expected, actual)):
            detail = _first_difference(left, right, f"{path}[{index}]")
            if detail is not None:
                return detail
        return None
    return f"{path}：基线 {expected!r}，实际 {actual!r}"
