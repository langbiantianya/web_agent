"""管理后台 UI 的**静态**主题/几何守门测试。

第五轮 UI 校验在浏览器里量出过 5 个真问题（LAY-01 … LAY-05），当时的
守卫读的是 Python 渲染页面的 ``services/admin_web/static/admin.css``。
**Python 不再渲染任何前端页面**之后，那份样式表随页面一起退休了：
SvelteKit 管理端用 Tailwind + ``--admin-*`` 主题令牌重写，类名与选择器
都换了一套。

这里保留两条**仍然成立**的守卫（其余布局约束改由组件里的 Tailwind
工具类承担，表格横滚另有 ``test_admin_structure`` 的守卫）：

- LAY-01：主题令牌的前景/背景对比度（危险色与弱化文字色）在浅色与
  深色下都要达到 WCAG AA（>= 4.5:1）；
- LAY-05：画布入口标记不能压在输入端口圆圈上（脚本已迁到
  ``services/admin_ui/static/workflow-editor.js``）。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
THEME_CSS_PATH = ROOT / "services" / "admin_ui" / "src" / "app.css"
EDITOR_JS_PATH = ROOT / "services" / "admin_ui" / "static" / "workflow-editor.js"


def _css() -> str:
    return THEME_CSS_PATH.read_text(encoding="utf-8")


def _relative_luminance(hex_color: str) -> float:
    """WCAG 2.x 的相对亮度。"""

    value = hex_color.lstrip("#")
    assert len(value) == 6, f"只支持 #rrggbb：{hex_color}"
    channels = []
    for index in (0, 2, 4):
        raw = int(value[index : index + 2], 16) / 255
        if raw <= 0.03928:
            channels.append(raw / 12.92)
        else:
            channels.append(((raw + 0.055) / 1.055) ** 2.4)
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(first: str, second: str) -> float:
    """两色之间的 WCAG 对比度。"""

    light = _relative_luminance(first)
    dark = _relative_luminance(second)
    if light < dark:
        light, dark = dark, light
    return (light + 0.05) / (dark + 0.05)


def _block_body(css: str, marker: str) -> str:
    """取出包含 ``marker`` 的那条规则块的规则体。

    ``marker`` 只要出现在选择器里即可（例如 ``[data-admin-theme='cloudscape']``
    或 ``:root``），这样不依赖 ``:root, [data-admin-theme='fluent']`` 这类
    组合选择器的书写顺序。
    """

    idx = css.find(marker)
    assert idx != -1, f"找不到选择器 {marker}"
    # 回退到这条规则的起点：上一个 `}` 或 `@media` 之后。
    start = css.index("{", idx)
    depth = 0
    for i in range(start, len(css)):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return css[start + 1 : i]
    raise AssertionError("花括号不配对")


def _variables(css: str, marker: str) -> dict[str, str]:
    """取出某个规则块里声明的自定义属性。"""

    body = _block_body(css, marker)
    return dict(re.findall(r"(--[a-z0-9-]+):\s*([^;]+);", body))


# 浅色三个主题块 + 深色块（``[data-admin-color-mode='dark']``）。
# 前三个主题块只覆盖各自差异化的令牌；深色块覆盖整套前景/背景。
LIGHT_THEMES = (
    "[data-admin-theme='fluent']",
    "[data-admin-theme='cloudscape']",
    "[data-admin-theme='material']",
)
DARK_MARKERS = (
    "[data-admin-color-mode='dark']",
    "[data-admin-color-mode='system']",
)


# ---------------------------------------------------------------- LAY-01


@pytest.mark.parametrize("marker", [*LIGHT_THEMES, *DARK_MARKERS])
def test_danger_color_reaches_wcag_aa_as_text(marker: str) -> None:
    """危险色在 SvelteKit 里是前景色（text-danger / border-danger）。

    因此要算的是 ``--admin-danger`` 与所在面板底色（``--admin-surface``）
    及页面底色（``--admin-bg``）的对比度，两者都要 >= 4.5:1。
    """

    variables = _variables(_css(), marker)
    assert "--admin-danger" in variables, f"{marker} 缺少 --admin-danger"
    surface = variables.get("--admin-surface") or variables.get("--admin-bg")
    assert surface, f"{marker} 缺少底色令牌"
    background = variables.get("--admin-bg", surface)
    for name, background_color in (("surface", surface), ("bg", background)):
        ratio = _contrast(variables["--admin-danger"], background_color)
        assert ratio >= 4.5, (
            f"{marker} 的危险色与 {name}（{background_color}）对比度只有 {ratio:.2f}:1"
        )


@pytest.mark.parametrize("marker", [*LIGHT_THEMES, *DARK_MARKERS])
def test_muted_text_reaches_wcag_aa(marker: str) -> None:
    """弱化文字色（说明、占位、分组标题）也要达到 WCAG AA。"""

    variables = _variables(_css(), marker)
    surface = variables.get("--admin-surface") or variables.get("--admin-bg")
    muted = variables.get("--admin-text-muted")
    assert surface and muted, f"{marker} 缺少 --admin-surface / --admin-text-muted"
    ratio = _contrast(muted, surface)
    assert ratio >= 4.5, (
        f"{marker} 的弱化文字与底色对比度只有 {ratio:.2f}:1"
    )


def test_every_theme_block_declares_its_own_surface_and_text() -> None:
    """每个主题块都要给出完整的底色/文字令牌，不能漏项。"""

    css = _css()
    required = ("--admin-bg", "--admin-surface", "--admin-text", "--admin-text-muted")
    for marker in LIGHT_THEMES:
        variables = _variables(css, marker)
        for name in required:
            assert name in variables, f"{marker} 缺少 {name}"
    for marker in DARK_MARKERS:
        variables = _variables(css, marker)
        for name in required:
            assert name in variables, f"{marker} 缺少 {name}"


# ---------------------------------------------------------------- LAY-05


def test_entry_mark_does_not_sit_on_the_input_port() -> None:
    """入口标记的基线不能落在端口圆心那一行。"""

    source = EDITOR_JS_PATH.read_text(encoding="utf-8")
    match = re.search(
        r'class: "entry-mark",\s*\n\s*x: (-?[\d.]+),\s*\n\s*y: ([-\d.]+),',
        source,
    )
    assert match, "找不到入口标记的定位代码"
    mark_x = float(match.group(1))
    mark_y = float(match.group(2))
    port_y = 72 / 2  # core.NODE_HEIGHT / 2
    assert abs(mark_y - port_y) >= 12, (
        f"入口标记的基线（{mark_y}）离端口圆心（{port_y}）太近，会和圆圈挤在一起"
    )
    assert mark_x <= -7, (
        f"入口标记的右沿（{mark_x}）不能压到端口圆圈的外沿（-7）"
    )
