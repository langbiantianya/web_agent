"""admin_ui 安全网结构守卫：破坏性操作必须确认、表单必须接脏状态。

阶段 1 给管理端前端定下的几条约定，在 pytest 里用纯文本检查钉住
（不导入项目代码，速度快）：

- 有破坏性操作（表单 ``action="?/delete"`` / ``archive`` / ``reset`` /
  ``remove`` / ``revoke``——单双引号都识别；或 ``deleteXxx(`` /
  ``archiveXxx(`` 等破坏性函数调用与 ``onDeleteXxx`` 风格处理器名、
  ``removeRole``）的路由页面必须含 ``askConfirm(``；
- 页面里不允许原生 ``confirm(``（``askConfirm(`` 与 ``resolveConfirm(``
  先替换掉再检查，避免误报）；
- 带破坏性 ``action`` 表单的页面必须有 ``onSubmit`` 拦截（纯静态
  POST 会绕过确认直接提交）；
- 根布局必须挂载 ``<ToastHost``、``<ConfirmHost``、``<DirtyGuard``；
- 有数据录入写表单（``method="POST"`` 且 ``action="?/..."`` 中至少
  一个不是即时动作）的页面必须含 ``trackFormDirty(``；只有即时动作
  表单（如 tools 页的 ``?/toggle``）跳过。

新增这类页面时若这里失败，按提示接入对应安全网即可。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "services" / "admin_ui" / "src"
ROUTES = sorted((SRC / "routes").rglob("*.svelte"))
# 破坏性动作识别（阶段 1 评审盲区④：只认字面量会漏单引号写法与改名处理器）。
DESTRUCTIVE = (
    # 表单 action 标记：单双引号，delete/archive/reset/remove/revoke 全收。
    re.compile(r"""action=["']\?/(?:delete|archive|reset|remove|revoke)\b"""),
    # 破坏性 API 调用 / 处理器名（含 onDeleteRole 一类改名；`\b` 防
    # `undoDelete(` 误报；`delete xxx;` 语句不带括号，天然不命中）。
    re.compile(r"""\b(?:on)?[Dd]elete[A-Z]\w*\s*\("""),
    re.compile(r"""\b(?:on)?[Aa]rchive[A-Z]\w*\s*\("""),
    re.compile(r"""\b(?:on)?[Rr]evoke[A-Z]\w*\s*\("""),
    re.compile(r"""\b(?:on)?[Rr]eset[A-Z]\w*\s*\("""),
    # 阶段 1 账面上明确按破坏性对待的具名函数。
    re.compile(r"""\bremoveRole\b"""),
)
IMMEDIATE_ACTIONS = {"toggle", "delete", "archive", "refresh", "reset", "undo"}
WRITE_ACTION = re.compile(r'action="\?/([a-z]+)"')


def _read(path: Path) -> str:
    """读取 UTF-8 源码文本（纯文本检查，不解析 Svelte）。"""

    return path.read_text(encoding="utf-8")


def _is_destructive(text: str) -> bool:
    """命中任一破坏性动作标记（字面 action 属性或 delete/archive/reset 类调用）。"""

    return any(pattern.search(text) for pattern in DESTRUCTIVE)


def _page_id(path: Path) -> str:
    """用相对 ``src`` 的路径做参数化 id，避免多个 ``+page.svelte`` 同名。"""

    return str(path.relative_to(SRC))


@pytest.mark.parametrize("path", ROUTES, ids=_page_id)
def test_destructive_actions_ask_confirm(path: Path) -> None:
    """命中破坏性操作标记的页面必须走 ``askConfirm(`` 二次确认。"""

    text = _read(path)
    if not _is_destructive(text):
        pytest.skip("该页面没有破坏性操作")
    assert "askConfirm(" in text, f"{path.name} 有破坏性操作但没有 askConfirm"


@pytest.mark.parametrize("path", ROUTES, ids=_page_id)
def test_destructive_forms_not_static_submit(path: Path) -> None:
    """破坏性表单必须由 JS 接管确认：不允许「POST + 破坏性 action」却无 onSubmit 拦截。

    纯静态 `<form method="POST" action="?/delete">` 点下即删，绕过 askConfirm；
    阶段 1 已把这类表单改成 onSubmit 直调 API。守卫盲区④顺带把这一面钉住：
    命中破坏性 action 属性的页面，其脚本里必须出现 onSubmit（或对应拦截）。
    """

    text = _read(path)
    if not re.search(r"""action=["']\?/(?:delete|archive|reset|remove|revoke)\b""", text):
        pytest.skip("该页面没有破坏性 action 表单")
    assert ("onSubmit" in text or "onsubmit" in text), (
        f"{path.name} 有 POST 破坏性 action 表单却没有 onSubmit 拦截"
    )


@pytest.mark.parametrize("path", ROUTES, ids=_page_id)
def test_no_native_confirm(path: Path) -> None:
    """页面里不得使用原生 ``confirm(``。"""

    resolved = (
        _read(path)
        .replace("askConfirm(", "")
        .replace("resolveConfirm(", "")
    )
    assert "confirm(" not in resolved, f"{path.name} 使用了原生 confirm("


def test_layout_mounts_hosts() -> None:
    """根布局必须挂载 Toast / Confirm / DirtyGuard 三个宿主。"""

    layout = _read(SRC / "routes" / "+layout.svelte")
    for host in ("<ToastHost", "<ConfirmHost", "<DirtyGuard"):
        assert host in layout, f"根布局缺少 {host}"


@pytest.mark.parametrize("path", ROUTES, ids=_page_id)
def test_forms_are_tracked_dirty(path: Path) -> None:
    """有数据录入写表单的页面必须接 ``trackFormDirty(``。"""

    text = _read(path)
    if 'method="POST"' not in text:
        pytest.skip("该页面没有写表单")
    actions = set(WRITE_ACTION.findall(text))
    if not actions:
        pytest.skip("该页面没有 action=\"?/...\" 写表单")
    if actions <= IMMEDIATE_ACTIONS:
        pytest.skip("该页面只有即时动作表单，无录入草稿")
    assert "trackFormDirty(" in text, f"{path.name} 有写表单但没有接脏状态"
