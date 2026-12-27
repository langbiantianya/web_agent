"""通用代码执行：把模型现场写的代码交给 studio 沙箱跑（V4.23）。

## 与 ``skill_exec`` 的分工

- ``skill_exec``（§22.8.4）跑的是**技能包里**的脚本：正文是管理员上传的
  技能资源，模型只能选「哪个技能的哪个脚本」；
- ``run_code``（本模块）跑的是**模型自己写**的代码：正文随工具参数来，不落库、
  不进技能包。

两条路走的是同一个 studio 契约：``ExecRequest.content`` 本来就是「脚本正文随
请求走」，studio 只认「一段正文 + 语言 + 超时」，并不认识技能。

## 为什么模型能写代码也不能在 web_agent 进程里跑

同 §22.8.1：模型写的代码受提示词注入影响，必须跑在没有凭据、不能出网、只读
rootfs 的 studio 容器里。web_agent 侧只做三件事：

1. **参数校验**（语言白名单、正文长度、stdin 长度、时限形态）——在请求发出去
   之前做完；
2. 调 studio 的 ``fast`` 档执行，超时上限由配置写死（模型改不了）；
3. 失败回灌给模型——**不失败节点**（§17.5）。

## 为什么只有 fast 档

``isolated`` 档来自**技能声明**（``runtime-profile: isolated``），它对应的是
「这个技能的脚本需要更强隔离 / 需要第三方依赖镜像」。模型现场写的一段代码没有
任何技能配置可依，因此固定走 ``fast`` 档：容器里本来也没有凭据、不能出网。
"""

from __future__ import annotations

import hashlib
import logging

from app.config.settings import settings
from app.core.skill_exec import MAX_STDIN_CHARS, format_exec_result
from app.core.studio import StudioError, get_studio_client
from app.core.studio_context import current_exec_context, make_request_id

logger = logging.getLogger(__name__)

#: 支持的运行时（studio fast 档的运行时矩阵）。
SUPPORTED_LANGUAGES: tuple[str, ...] = ("python", "bash", "node")

#: 运行时 → 传给 studio 的脚本路径标识（**审计用**：studio 按 ``language``
#: 选解释器与落盘文件名，这里的 ``script`` 只进日志与审计）。
SCRIPT_NAME_BY_LANGUAGE: dict[str, str] = {
    "python": "code.py",
    "bash": "code.sh",
    "node": "code.js",
}

#: 请求里的 ``skill`` 标签（审计用）。带括号是**刻意**的：技能的 code 正则是
#: ``^[a-z0-9]+(-[a-z0-9]+)*$``，这个标签永远不可能撞上真实技能——撞上就会被
#: studio 的 ``isolated_skill_codes`` 覆盖表误升级成 isolated 档。
INLINE_SKILL_LABEL = "(run_code)"

#: 固定请求的档位：见模块开头「为什么只有 fast 档」。
INLINE_PROFILE = "fast"


class CodeExecError(Exception):
    """代码执行前的校验失败——**请求根本没发出去**。"""


def normalize_language(raw: object) -> str:
    """把模型给的语言名规整成白名单里的一档。

    Args:
        raw: 模型给的 ``language`` 参数。

    Returns:
        规整后的语言名（``python`` / ``bash`` / ``node``）。

    Raises:
        CodeExecError: 不是字符串，或不在白名单里。
    """
    if not isinstance(raw, str) or not raw.strip():
        raise CodeExecError(
            f"缺少 language 参数（只能是：{'、'.join(SUPPORTED_LANGUAGES)}）"
        )
    language = raw.strip().lower()
    if language not in SUPPORTED_LANGUAGES:
        raise CodeExecError(
            f"不支持的运行时「{raw}」；只能是：{'、'.join(SUPPORTED_LANGUAGES)}"
        )
    return language


async def exec_code(
    *,
    language: object,
    code: object,
    stdin: str = "",
    timeout_ms: int | None = None,
) -> tuple[bool, str]:
    """在 studio 沙箱里执行一段模型写的代码。

    Args:
        language: 运行时名（``python`` / ``bash`` / ``node``）。
        code: 代码正文。
        stdin: 标准输入（文本）。
        timeout_ms: 执行时限（毫秒）；``None`` 用配置的默认时限，超过上限会被
            客户端压到上限。

    Returns:
        ``(ok, text)``。``ok`` 为 False 时 ``text`` 是给模型看的错误说明。
    """
    client = get_studio_client()
    if client is None:
        return False, "错误：代码执行未启用（studio 没有配置）。"

    try:
        lang = normalize_language(language)
        if not isinstance(code, str) or not code.strip():
            raise CodeExecError("缺少 code 参数（要执行的代码正文不能为空）")
        if len(code) > settings.studio_exec_max_script_chars:
            raise CodeExecError(
                f"code 超过 {settings.studio_exec_max_script_chars} 字符上限"
            )
        if not isinstance(stdin, str):
            raise CodeExecError("stdin 必须是字符串")
        if len(stdin) > MAX_STDIN_CHARS:
            raise CodeExecError(f"stdin 超过 {MAX_STDIN_CHARS} 字符上限")
    except CodeExecError as exc:
        return False, f"错误：{exc}"

    # studio 报出来的运行时才是它真能跑的（skill-service §10.2）。
    health = client.health_info
    allowed = health.languages if health is not None else ()
    if health is not None and allowed and lang not in allowed:
        return False, (
            f"错误：studio 不支持 {lang} 运行时（当前支持：{'、'.join(allowed)}）。"
        )

    ctx = current_exec_context()
    script_name = SCRIPT_NAME_BY_LANGUAGE[lang]
    # 去重键里必须带上这次调用的**变量部分**：脚本名按语言固定、argv 恒空，
    # 真正决定「跑哪段代码」的是正文（与 stdin）。不带的话，同一节点内第二次
    # run_code（上游省略 tool_call_id、或模型复用同一个 id）会算出同一个
    # request_id，命中 studio 的去重窗口——模型拿到上一次的 stdout，而这次调用
    # 在指标与 exec 日志里查无记录（I4）。
    digest = hashlib.sha256(f"{code}\x00{stdin}".encode("utf-8")).hexdigest()[:16]
    request_id = make_request_id(
        INLINE_SKILL_LABEL, script_name, [], content_digest=digest
    )
    try:
        result = await client.exec_script(
            skill=INLINE_SKILL_LABEL,
            script=script_name,
            language=lang,
            content=code,
            argv=[],
            stdin=stdin,
            timeout_ms=timeout_ms,
            profile=INLINE_PROFILE,
            run_id=ctx.run_id if ctx else "",
            node_id=ctx.node_id if ctx else "",
            request_id=request_id,
            tenant_id=ctx.tenant_id if ctx else "default",
        )
    except StudioError as exc:
        # studio 不可用 / 超时 / 参数被拒——都是**服务级**问题，回灌给模型，
        # 不失败节点（§17.5）。与 ``skill_exec`` 同一口径。
        logger.warning("studio 执行失败（run_code）：%s", exc)
        return False, f"错误：{exc}"

    return result.ok, format_exec_result(result)
