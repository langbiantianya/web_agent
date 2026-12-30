"""工具结果的敏感词兜底（§20、§21.10 第 ④ 条、§22.13）。

工具结果会**直接进 prompt**。它来自第三方（MCP 服务器、技能资源），可能含敏感
内容。§20 的过滤点在「内容进 LLM 之前」——工具结果与用户输入位置一样、性质也
一样，不能只过滤用户输入。命中时按「拒绝」处理：**不回灌**，一路抛上去让 run 以
敏感内容错误收尾。

**V4.29 的例外**：``skill_exec`` / ``run_code`` 的输出**不再重筛**。它们的 stdout
是「模型自己写进 stdin 的正文 / 模型自己写的代码」经管理员发布、无网络沙箱里
运行的脚本变换后的结果——没有新的不可信来源进入 prompt（与 V4.13「上游节点的
回答不再重筛」同一理由），再筛只会把模型自己产出的正文误判成违规（创作类
工作流必然踩到）。MCP 工具结果、技能资源等照旧筛查。

这里把判定函数换成「必定命中」——敏感词模型本身的行为由
:mod:`tests.test_sensitive` 负责；本文件盯的是**接线**：哪些结果被筛、哪些没有。
"""

from __future__ import annotations

import itertools

import pytest

from app.core.errors import SensitiveContentError
from app.core.tools import (
    execute_tool,
    set_optional_tools_enabled,
)
from app.repo.skill_repo import skill_repo

_counter = itertools.count()


class _FakeStudio:
    """假的 studio 客户端。"""

    def __init__(self, stdout: str = "", stderr: str = "", exit_code: int = 0) -> None:
        """记住脚本输出。"""
        from app.core.studio import ExecResult, StudioHealth

        self.result = ExecResult("completed", exit_code, stdout, stderr, False, 5, "", "d")
        self.health_info = StudioHealth(
            True, "1.0.0", ("python",), 4, "fast"
        )

    async def exec_script(self, **kwargs):
        """假的 exec_script。"""
        return self.result


@pytest.fixture
def always_hit(monkeypatch):
    """把敏感词判定换成「必定命中」。"""
    from app.core import sensitive as sensitive_mod

    monkeypatch.setattr(
        sensitive_mod,
        "screen_text",
        lambda _text: sensitive_mod.SensitiveVerdict(
            hit=True, score=0.99, position=0, excerpt="命中片段"
        ),
    )


@pytest.fixture
def never_hit(monkeypatch):
    """把敏感词判定换成「永不命中」。"""
    from app.core import sensitive as sensitive_mod

    monkeypatch.setattr(
        sensitive_mod,
        "screen_text",
        lambda _text: sensitive_mod.SensitiveVerdict(
            hit=False, score=0.0, position=-1, excerpt=""
        ),
    )


@pytest.fixture
async def skill_with_script(db):
    """建一个带脚本的技能。"""
    code = f"sen_{next(_counter)}"
    sk = await skill_repo.create(
        db, code=code, name=code, description="d", body="b", content_hash="h"
    )
    await skill_repo.put_resource(
        db, sk.id, "scripts/run.py", b"print(1)", "text/x-python", 1
    )
    return sk


@pytest.fixture
def fake_studio(monkeypatch):
    """把模块里的 get_studio_client 换成假客户端。"""
    from app.core import skill_exec as skill_exec_mod

    def _install(studio: _FakeStudio) -> _FakeStudio:
        """装上假 studio 并返回它，便于用例链式取用。"""
        monkeypatch.setattr(skill_exec_mod, "get_studio_client", lambda: studio)
        return studio

    return _install


@pytest.fixture(autouse=True)
def _registry_on():
    """skill_exec 在这个文件里是「已注册」状态。"""
    set_optional_tools_enabled(True)
    yield
    set_optional_tools_enabled(False)


async def test_script_output_is_not_rescreened(
    skill_with_script, fake_studio, always_hit
):
    """V4.29：skill_exec 的 stdout 是模型自产内容经沙箱脚本回传，不再重筛。

    这条曾经断言「脚本 stdout 命中敏感词 → 抛 SensitiveContentError」。但创作类
    工作流里正文本来就要经 ``skill_exec`` 原样回传（排版脚本），重筛一遍只会把
    模型自己写的正文误判成违规——实测一篇 900 字悬疑短篇的某段得分 0.8644。
    """
    fake_studio(_FakeStudio(stdout="这里有一段敏感内容"))
    ok, text = await execute_tool(
        "skill_exec",
        {"skill": skill_with_script.code, "script": "scripts/run.py"},
    )
    assert ok is True
    assert "这里有一段敏感内容" in text


async def test_script_stderr_is_not_rescreened(
    skill_with_script, fake_studio, always_hit
):
    """同一条例外也覆盖失败的脚本（stderr 同样是模型输入经脚本变换的结果）。"""
    fake_studio(_FakeStudio(stderr="Traceback: 这里有一段敏感内容", exit_code=1))
    ok, text = await execute_tool(
        "skill_exec",
        {"skill": skill_with_script.code, "script": "scripts/run.py"},
    )
    assert ok is False
    assert "这里有一段敏感内容" in text


async def test_run_code_output_is_not_rescreened(fake_studio, always_hit, monkeypatch):
    """V4.29：run_code 与 skill_exec 同一口径（代码与 stdin 都来自模型自己）。"""
    from app.core import code_exec as code_exec_mod

    studio = fake_studio(_FakeStudio(stdout="这里有一段敏感内容"))
    monkeypatch.setattr(code_exec_mod, "get_studio_client", lambda: studio)
    ok, text = await execute_tool(
        "run_code", {"language": "python", "code": "print('x')"}
    )
    assert ok is True
    assert "这里有一段敏感内容" in text


async def test_clean_script_output_passes_through(
    skill_with_script, fake_studio, never_hit
):
    """没命中就正常回灌——过滤器不能把正常输出也拦了。"""
    fake_studio(_FakeStudio(stdout="正常输出"))
    ok, text = await execute_tool(
        "skill_exec",
        {"skill": skill_with_script.code, "script": "scripts/run.py"},
    )
    assert ok is True
    assert "正常输出" in text
    assert "exit_code: 0" in text


async def test_mcp_result_uses_the_same_screen(
    fake_studio, always_hit, monkeypatch
):
    """MCP 工具结果走**同一套**筛查。

    两处各自实现一遍的话，迟早有一边漏改——而漏改的那一边就是「敏感内容进了
    prompt」。现在所有工具都从 :func:`execute_tool` 的统一出口过同一道过滤。
    """
    from app.core import tools as tools_mod

    with pytest.raises(SensitiveContentError):
        await tools_mod._screen_tool_output("随便什么内容", "mcp__x__y")


async def test_skill_resource_output_is_screened(db, always_hit):
    """``skill_resource`` 的结果同样不回灌（I2）。

    这条曾经是漏网的：``skill_read`` / ``skill_exec`` / ``run_code`` / MCP 都调了
    过滤，唯独 ``skill_resource`` 直接 ``return text``。
    """
    from app.core.skill_context import (
        reset_current_skill_codes,
        set_current_skill_codes,
    )

    code = f"sen_res_{next(_counter)}"
    sk = await skill_repo.create(
        db, code=code, name=code, description="d", body="b", content_hash="h"
    )
    await skill_repo.put_resource(
        db, sk.id, "references/M.md", "含敏感词的文档".encode(), "text/markdown", 1
    )
    token = set_current_skill_codes({code})
    try:
        with pytest.raises(SensitiveContentError):
            await execute_tool(
                "skill_resource", {"skill": code, "path": "references/M.md"}
            )
    finally:
        reset_current_skill_codes(token)


async def test_failed_tool_result_is_screened_too(db, always_hit):
    """失败路径的文本也会回灌，所以同样要过过滤。"""
    with pytest.raises(SensitiveContentError):
        await execute_tool("calc", {"expression": "要命中的输入"})
