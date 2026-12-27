"""通用代码执行 ``run_code``（V4.23）。

与 :mod:`tests.test_skill_exec` 的分工：那边钉的是「技能脚本怎么被读出来、
路径怎么校验」；这边钉的是**模型自己写的代码**走同一条 studio 契约时，
web_agent 侧还剩下哪几道闸：

1. **参数校验在 web_agent 侧**——语言白名单、正文长度、stdin 长度。校验不过的
   请求**根本没发出去**（同 §22.13 的验收项）。
2. **studio 不可用 = 工具不注册、配置期也拒**——与 ``skill_exec`` 同一份开关。
3. **失败回灌给模型，不失败节点**（§17.5）。
4. **只走 fast 档**，请求里的 ``skill`` 标签不可能撞上真实技能 code。
"""

from __future__ import annotations

import json
import re

import pytest

from app.config.settings import settings
from app.core.code_exec import (
    INLINE_SKILL_LABEL,
    SUPPORTED_LANGUAGES,
    exec_code,
    normalize_language,
)
from app.core.studio import (
    ExecResult,
    StudioHealth,
    StudioUnavailableError,
)


class _FakeStudio:
    """假的 studio 客户端。"""

    def __init__(
        self,
        *,
        result: ExecResult | None = None,
        error: Exception | None = None,
        languages: tuple[str, ...] = ("python", "bash", "node"),
    ) -> None:
        """记住要返回什么。"""
        self.result = result or ExecResult(
            "completed", 0, "hello\n", "", False, 5, "", "d", profile="fast"
        )
        self.error = error
        self.health_info = StudioHealth(True, "2.0.0", languages, 4, "fast")
        self.calls: list[dict] = []

    async def exec_script(self, **kwargs):
        """假的 exec_script。"""
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.result


@pytest.fixture
def fake_studio(monkeypatch):
    """把 :mod:`app.core.code_exec` 里的 get_studio_client 换成假客户端。"""
    from app.core import code_exec as code_exec_mod

    holder: dict[str, _FakeStudio] = {}

    def _install(studio: _FakeStudio | None) -> _FakeStudio | None:
        """装上假 studio（``None`` = 未配置 studio）并返回它。"""
        holder["studio"] = studio
        monkeypatch.setattr(code_exec_mod, "get_studio_client", lambda: studio)
        return studio

    return _install


@pytest.fixture(autouse=True)
def _reset_optional_tools():
    """每个用例后把可选工具恢复成「未注册」。"""
    yield
    from app.core.tools import set_optional_tools_enabled

    set_optional_tools_enabled(False)


# ------------------------------------------------------------------ 参数校验


def test_normalize_language_accepts_whitelist():
    """语言名做 strip + lower，只认 python / bash / node。"""
    assert normalize_language("python") == "python"
    assert normalize_language(" Bash ") == "bash"
    assert normalize_language("NODE") == "node"
    assert SUPPORTED_LANGUAGES == ("python", "bash", "node")


@pytest.mark.parametrize("bad", ["ruby", "", "  ", None, 3, "python3"])
def test_normalize_language_rejects_other_values(bad):
    """白名单之外一律拒，并列出可用值。"""
    from app.core.code_exec import CodeExecError

    with pytest.raises(CodeExecError) as ei:
        normalize_language(bad)
    assert "python" in str(ei.value)


async def test_exec_code_without_studio_is_refused(fake_studio):
    """studio 没配置 → 直接回错误，不假装执行。"""
    fake_studio(None)
    ok, text = await exec_code(language="python", code="print(1)")
    assert ok is False
    assert "studio" in text


async def test_exec_code_rejects_bad_language_without_calling_studio(fake_studio):
    """语言不在白名单 → 请求根本没发出去。"""
    studio = fake_studio(_FakeStudio())
    ok, text = await exec_code(language="ruby", code="puts 1")
    assert ok is False
    assert "不支持的运行时" in text
    assert studio.calls == []


async def test_exec_code_rejects_empty_code(fake_studio):
    """空代码不发请求。"""
    studio = fake_studio(_FakeStudio())
    ok, text = await exec_code(language="python", code="   \n")
    assert ok is False
    assert "code" in text
    assert studio.calls == []


async def test_exec_code_rejects_oversized_code(fake_studio, monkeypatch):
    """正文超过配置上限 → 请求根本没发出去。"""
    studio = fake_studio(_FakeStudio())
    monkeypatch.setattr(settings, "studio_exec_max_script_chars", 10)
    ok, text = await exec_code(language="python", code="print('0123456789')")
    assert ok is False
    assert "上限" in text
    assert studio.calls == []


async def test_exec_code_rejects_oversized_stdin(fake_studio):
    """stdin 超过上限 → 请求根本没发出去。"""
    studio = fake_studio(_FakeStudio())
    ok, text = await exec_code(
        language="python", code="print(input())", stdin="x" * (256 * 1024 + 1)
    )
    assert ok is False
    assert "stdin" in text
    assert studio.calls == []


async def test_exec_code_rejects_language_studio_cannot_run(fake_studio):
    """studio 的 Health 没报这个运行时 → 拒，且不发请求。"""
    studio = fake_studio(_FakeStudio(languages=("python",)))
    ok, text = await exec_code(language="node", code="console.log(1)")
    assert ok is False
    assert "node" in text
    assert studio.calls == []


# ------------------------------------------------------------------ 调 studio


async def test_exec_code_sends_body_through_studio(fake_studio):
    """happy path：正文、语言、stdin、超时都原样进 studio 的 Exec 请求。"""
    studio = fake_studio(_FakeStudio())
    ok, text = await exec_code(
        language="python",
        code="print('hi')",
        stdin="in",
        timeout_ms=1234,
    )
    assert ok is True
    assert "hello" in text and "exit_code: 0" in text
    assert len(studio.calls) == 1
    call = studio.calls[0]
    assert call["language"] == "python"
    assert call["content"] == "print('hi')"
    assert call["stdin"] == "in"
    assert call["timeout_ms"] == 1234
    assert call["argv"] == []
    # 只走 fast 档；请求里的 skill 标签不会撞上真实技能 code 正则
    assert call["profile"] == "fast"
    assert call["skill"] == INLINE_SKILL_LABEL
    # 这个标签必须**不是**合法的技能 code（否则会被 isolated_skill_codes 误升级）
    assert not re.match(r"^[a-z0-9]+(-[a-z0-9]+)*$", INLINE_SKILL_LABEL)
    assert call["script"] == "code.py"
    assert call["request_id"]


@pytest.mark.parametrize(
    "language,script_name",
    [("python", "code.py"), ("bash", "code.sh"), ("node", "code.js")],
)
async def test_exec_code_maps_language_to_script_name(fake_studio, language, script_name):
    """每种语言给 studio 的审计路径标识不同（studio 按 language 选解释器）。"""
    studio = fake_studio(_FakeStudio())
    ok, _ = await exec_code(language=language, code="x = 1")
    assert ok is True
    assert studio.calls[0]["script"] == script_name
    assert studio.calls[0]["language"] == language


async def test_exec_code_nonzero_exit_is_returned_not_raised(fake_studio):
    """脚本自己失败（exit 3）不是服务错误：照样把退出码与 stderr 回灌。"""
    studio = fake_studio(
        _FakeStudio(
            result=ExecResult(
                "completed", 3, "", "boom\n", False, 7, "", "d", profile="fast"
            )
        )
    )
    ok, text = await exec_code(language="python", code="raise SystemExit(3)")
    assert ok is False
    assert "exit_code: 3" in text
    assert "boom" in text
    assert len(studio.calls) == 1


async def test_exec_code_studio_failure_is_fed_back(fake_studio):
    """studio 挂了 → 工具失败，但返回给模型一句能看懂的话（不抛）。"""
    studio = fake_studio(_FakeStudio(error=StudioUnavailableError("拒绝连接")))
    ok, text = await exec_code(language="python", code="print(1)")
    assert ok is False
    assert "错误" in text
    assert "拒绝连接" in text
    assert len(studio.calls) == 1


# ------------------------------------------------------------- 注册表与工具闭环


def test_run_code_registered_only_when_studio_available():
    """studio 不可用 → 不注册；可用 → 与 skill_exec 一起注册。"""
    from app.core.tools import get_tool, set_optional_tools_enabled, tool_names, normalize_tool_names
    from app.core.tools import ToolConfigError

    try:
        set_optional_tools_enabled(False)
        assert get_tool("run_code") is None
        assert "run_code" not in tool_names()
        with pytest.raises(ToolConfigError) as ei:
            normalize_tool_names(["run_code"])
        assert "studio" in str(ei.value)

        set_optional_tools_enabled(True)
        spec = get_tool("run_code")
        assert spec is not None
        assert spec.parameters["required"] == ["language", "code"]
        assert spec.parameters["additionalProperties"] is False
        assert set(spec.parameters["properties"]["language"]["enum"]) == {
            "python",
            "bash",
            "node",
        }
        assert normalize_tool_names(["run_code", "calc"]) == ["run_code", "calc"]
        assert "skill_exec" in tool_names()
    finally:
        set_optional_tools_enabled(False)


async def test_run_code_tool_executes_through_studio(fake_studio):
    """execute_tool("run_code", ...) → handler → code_exec → 假 studio。"""
    from app.core.tools import execute_tool, set_optional_tools_enabled

    studio = fake_studio(_FakeStudio())
    try:
        set_optional_tools_enabled(True)
        ok, text = await execute_tool(
            "run_code",
            json.dumps({"language": "python", "code": "print('hi')"}),
            allowed=["run_code"],
        )
    finally:
        set_optional_tools_enabled(False)
    assert ok is True
    assert "hello" in text
    assert studio.calls[0]["content"] == "print('hi')"


async def test_run_code_tool_reports_missing_arguments(fake_studio):
    """模型少传参数 → 错误说明回灌给模型，不发 studio 请求。"""
    from app.core.tools import execute_tool, set_optional_tools_enabled

    studio = fake_studio(_FakeStudio())
    try:
        set_optional_tools_enabled(True)
        ok, text = await execute_tool(
            "run_code", json.dumps({"language": "python"}), allowed=["run_code"]
        )
    finally:
        set_optional_tools_enabled(False)
    assert ok is False
    assert "code" in text
    assert studio.calls == []


# ------------------------------------------------------------------ 去重键（I4）


async def test_run_code_request_id_includes_code_body(fake_studio):
    """同一次调用上下文里，**不同的代码**必须算出不同的 request_id。

    ``run_code`` 的「脚本」是按语言决定的固定文件名、``argv`` 恒空；正文不在
    键里的话，同一节点第二次调用就会命中 studio 的去重窗口、拿到上一次的 stdout。
    """
    from app.core.studio_context import (
        StudioExecContext,
        reset_exec_context,
        set_exec_context,
    )

    studio = fake_studio(_FakeStudio())
    token = set_exec_context(
        StudioExecContext(run_id="1", node_id="n1", tool_call_id="call_1")
    )
    try:
        await exec_code(language="python", code="print(1)")
        await exec_code(language="python", code="print(2)")
    finally:
        reset_exec_context(token)
    ids = [call["request_id"] for call in studio.calls]
    assert len(ids) == 2
    assert ids[0] != ids[1], "不同代码正文撞上了同一个去重键"


async def test_run_code_same_code_same_call_keeps_request_id(fake_studio):
    """同一次逻辑调用重试（同 id、同正文）仍算同一个 request_id——去重窗口才有意义。"""
    from app.core.studio_context import (
        StudioExecContext,
        reset_exec_context,
        set_exec_context,
    )

    studio = fake_studio(_FakeStudio())
    token = set_exec_context(
        StudioExecContext(run_id="1", node_id="n1", tool_call_id="call_1")
    )
    try:
        await exec_code(language="python", code="print(1)")
        await exec_code(language="python", code="print(1)")
    finally:
        reset_exec_context(token)
    ids = [call["request_id"] for call in studio.calls]
    assert ids[0] == ids[1]


async def test_run_code_without_tool_call_id_gets_fresh_request_id(fake_studio):
    """上游省略 tool_call_id 时每次调用都是新 id（不再必然撞键）。"""
    from app.core.studio_context import (
        StudioExecContext,
        reset_exec_context,
        set_exec_context,
    )

    studio = fake_studio(_FakeStudio())
    token = set_exec_context(StudioExecContext(run_id="1", node_id="n1"))
    try:
        await exec_code(language="python", code="print(1)")
        await exec_code(language="python", code="print(1)")
    finally:
        reset_exec_context(token)
    ids = [call["request_id"] for call in studio.calls]
    assert ids[0] != ids[1]


async def test_run_code_tool_rejects_bad_timeout_type(fake_studio):
    """timeout_ms 不是正整数 → ToolCallError 文本回灌，不发请求。"""
    from app.core.tools import execute_tool, set_optional_tools_enabled

    studio = fake_studio(_FakeStudio())
    try:
        set_optional_tools_enabled(True)
        ok, text = await execute_tool(
            "run_code",
            json.dumps({"language": "python", "code": "print(1)", "timeout_ms": "fast"}),
            allowed=["run_code"],
        )
    finally:
        set_optional_tools_enabled(False)
    assert ok is False
    assert "timeout_ms" in text
    assert studio.calls == []
