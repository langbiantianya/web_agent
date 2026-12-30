"""技能脚本的执行（设计文档 §22.8.3、§22.8.4）。

## 三道必须在 **web_agent 侧**做的校验

studio **没有技能的概念**——它收到的是「一段脚本正文 + 一个路径标识」（§22.8.3）。
所以下面这些校验它一个都做不了，只能留在这里：

1. **白名单**：脚本所在的技能必须在**本 Agent 绑定的技能**里——与
   :mod:`app.core.skill_reader` 同一套口径。不在就不执行。
2. **脚本路径格式**：复用 §22.7 的 :func:`~app.core.skill_paths.validate_resource_path`
   （``..`` 段、绝对路径、反斜杠全拒），并要求它在 ``scripts/`` 目录下。
3. **argv 形态**：参数里的 ``..`` 段、绝对路径、空字节全拒。

第 2、3 条必须在**请求发出去之前**做完——studio 收到的永远是已校验过的内容
（§22.13 的验收项：「请求根本没发出去 studio」）。

## 脚本正文随请求走

不共享卷：studio 保持无状态，web_agent 与 studio 之间没有卷依赖，两个容器可以
独立扩缩、独立升级（§22.8.3 的第一个字段决定）。代价是请求体变大——脚本通常
几 KB 到几十 KB，可接受。

## 输出不落库

脚本输出可能含敏感数据（§22.10）。它只作为 ``role=tool`` 的内容回灌给模型，
并截断到 ``tool_result_max_chars``。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import settings
from app.core.skill_cli import SkillCliError, parse_cli_entry
from app.core.skill_paths import SkillPathError, validate_resource_path
from app.core.skill_runtime import (
    REQUIRED_ISOLATED_STUDIO_VERSION,
    SkillRuntimeError,
    runtime_from_skill,
)
from app.core.studio import (
    ExecResult,
    StudioError,
    get_studio_client,
    version_at_least,
)
from app.core.studio_context import current_exec_context, make_request_id

logger = logging.getLogger(__name__)

# 脚本必须放在这个目录下。它是 Agent Skills 的约定（scripts/ 放可执行脚本），
# 也是 §22.8.3 里的示例形状（scripts/extract.py）。
SCRIPT_DIR = "scripts/"

# 扩展名 → 语言。studio 侧的运行时矩阵是 python / bash / node（skill-service §10.1）。
LANGUAGE_BY_SUFFIX: dict[str, str] = {
    ".py": "python",
    ".sh": "bash",
    ".bash": "bash",
    ".js": "node",
    ".mjs": "node",
}

# argv 的上限（skill-service §9.1）：64 项 / 单项 4 KB。
MAX_ARGV_ITEMS = 64
MAX_ARGV_ITEM_CHARS = 4096
# stdin 的上限（skill-service §9.1）：256 KB 文本。
MAX_STDIN_CHARS = 256 * 1024

# 技能 CLI 运行包：入口正文在 content 里，scripts/、assets/ 下的其余资源作为
# 附加文件随请求送到 studio。与 services/sandbox/protocol.py 的上限保持一致。
MAX_BUNDLE_FILES = 64
MAX_BUNDLE_BYTES = 1024 * 1024
BUNDLE_PREFIXES = ("scripts/", "assets/")

# shebang 解释器名 → studio 的运行时白名单。只认固定几种，绝不按 shebang
# 里的任意路径去执行程序。
_SHEBANG_LANGUAGES = {
    "sh": "bash",
    "bash": "bash",
    "node": "node",
    "nodejs": "node",
}
_PYTHON_NAME = re.compile(r"^python[0-9.]*$")


class SkillExecError(Exception):
    """脚本执行前的校验失败——**请求根本没发出去**。"""


def _shebang_language(content: str | None) -> str | None:
    """从脚本首行的 ``#!`` 推断白名单内的运行时。"""
    if not content:
        return None
    lines = content.splitlines()
    if not lines:
        return None
    first = lines[0].strip()
    if not first.startswith("#!"):
        return None
    tokens = first[2:].strip().split()
    if not tokens:
        return None
    interpreter = tokens[0].rsplit("/", 1)[-1].lower()
    candidates = tokens[1:] if interpreter == "env" else [interpreter]
    for token in candidates:
        if token.startswith("-") or "=" in token:
            continue
        name = token.rsplit("/", 1)[-1].lower()
        if _PYTHON_NAME.fullmatch(name):
            return "python"
        return _SHEBANG_LANGUAGES.get(name)
    return None


def guess_language(script: str, content: str | None = None) -> str:
    """按扩展名推断脚本语言；无扩展名时可从 shebang 推断。

    Args:
        script: 脚本相对路径。
        content: 脚本正文（可选）；用于读取 ``#!``。

    Returns:
        ``python`` / ``bash`` / ``node``。

    Raises:
        SkillExecError: 扩展名与 shebang 都认不出来。
    """
    name = script.rsplit("/", 1)[-1]
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    language = LANGUAGE_BY_SUFFIX.get(f".{suffix}" if suffix else "")
    if language is None:
        language = _shebang_language(content)
    if language is None:
        known = "、".join(sorted(LANGUAGE_BY_SUFFIX))
        raise SkillExecError(
            f"无法判断脚本「{script}」的语言"
            f"（支持的扩展名：{known}；无扩展名脚本请加 python/bash/node shebang）"
        )
    return language


def validate_script_path(script: str) -> str:
    """校验脚本路径。

    Args:
        script: 脚本相对路径。

    Returns:
        规整后的路径。

    Raises:
        SkillExecError: 路径不合法，或不在 ``scripts/`` 目录下。
    """
    try:
        cleaned = validate_resource_path(script)
    except SkillPathError as exc:
        raise SkillExecError(str(exc)) from exc
    if not cleaned.startswith(SCRIPT_DIR):
        raise SkillExecError(f"脚本必须放在 {SCRIPT_DIR} 目录下")
    return cleaned


def validate_argv(argv: list[str] | None) -> list[str]:
    """校验传给脚本的参数。

    **参数绝不拼成 shell 字符串**——直接传给进程，参数里的 ``;`` ``|`` 就是普通
    字符（skill-service §9.1）。所以这里校验的不是「shell 安全」，而是**路径
    形态**：``..`` 段与绝对路径都不该出现在参数里。

    Args:
        argv: 模型给的参数数组。

    Returns:
        规整后的参数数组。

    Raises:
        SkillExecError: 参数形态不合法。
    """
    if argv is None:
        return []
    if not isinstance(argv, list):
        raise SkillExecError("args 必须是字符串数组")
    if len(argv) > MAX_ARGV_ITEMS:
        raise SkillExecError(f"参数超过 {MAX_ARGV_ITEMS} 项")
    out: list[str] = []
    for item in argv:
        if not isinstance(item, str):
            raise SkillExecError("args 里只能放字符串")
        if len(item) > MAX_ARGV_ITEM_CHARS:
            raise SkillExecError(f"单个参数超过 {MAX_ARGV_ITEM_CHARS} 字符")
        if "\x00" in item:
            raise SkillExecError("参数不能包含空字节")
        if "\\" in item:
            raise SkillExecError("参数不能包含反斜杠")
        # --flag=value 这种形态只看值那一段。
        _, sep, tail = item.partition("=")
        candidate = tail if sep else item
        if candidate.startswith("/"):
            raise SkillExecError("参数里的路径必须是相对路径，不能以 / 开头")
        if any(seg == ".." for seg in candidate.split("/")):
            raise SkillExecError("参数里的路径不能包含 ..")
        out.append(item)
    return out


async def _load_script(
    db: AsyncSession, code: str, path: str, max_chars: int
) -> tuple[str, Any]:
    """从数据库里读出脚本正文与技能行。

    返回技能行是为了顺带拿到它的运行档声明（``metadata`` 里的
    ``runtime-profile`` / ``runtime-image``），不必再查一次库。

    Args:
        db: 数据库会话。
        code: 技能 code。
        path: 脚本相对路径（已规整）。
        max_chars: 正文字符上限。

    Returns:
        ``(脚本正文, 技能行)``。

    Raises:
        SkillExecError: 技能不存在、没有这个资源、资源不是文本、超长。
    """
    from app.repo.skill_repo import skill_repo

    skill = await skill_repo.get_by_code(db, code)
    if skill is None or not bool(skill.enabled):
        # 审查 M6：停用的技能与 read_skill_body / read_skill_resource 同口径，
        # 脚本也不允许执行。
        raise SkillExecError(f"技能「{code}」不存在或已停用。")
    row = await skill_repo.get_resource(db, skill.id, path)
    if row is None:
        raise SkillExecError(f"技能「{code}」里没有资源「{path}」。")
    if not row.is_text:
        raise SkillExecError(
            f"资源「{path}」是二进制文件（{row.mime_type}），不能当脚本执行。"
        )
    content = row.content.decode("utf-8", errors="replace")
    if len(content) > max_chars:
        raise SkillExecError(
            f"脚本正文超过 {max_chars} 字符上限（当前 {len(content)} 字符）。"
        )
    return content, skill


async def _load_bundle(
    db: AsyncSession,
    skill: Any,
    path: str,
    max_chars: int,
    bundle_bytes: int = MAX_BUNDLE_BYTES,
) -> tuple[str, list[tuple[str, bytes]]]:
    """读取入口脚本正文以及随 CLI 一起送 studio 的附加文件。

    附加文件只收集 ``scripts/`` 与 ``assets/`` 下的资源；``references/`` 是
    给人/模型看的说明文档，不必每次执行都传。入口本身已经在 ``content`` 里，
    不重复放进 ``files``。

    Args:
        db: 数据库会话。
        skill: 已确认启用且已授权的技能行。
        path: 入口相对路径（已规整）。
        max_chars: 入口正文字符上限。
        bundle_bytes: 附加文件总字节上限。

    Returns:
        ``(入口正文, [(相对路径, 原始字节), ...])``。

    Raises:
        SkillExecError: 入口不存在、不是文本、超长，或附加文件超过限制。
    """
    from app.repo.skill_repo import skill_repo

    rows = await skill_repo.list_resources(db, skill.id)
    entry = next((row for row in rows if row.path == path), None)
    if entry is None:
        raise SkillExecError(f"技能「{skill.code}」里没有资源「{path}」。")
    if not entry.is_text:
        raise SkillExecError(
            f"资源「{path}」是二进制文件（{entry.mime_type}），不能当脚本执行。"
        )
    content = entry.content.decode("utf-8", errors="replace")
    if len(content) > max_chars:
        raise SkillExecError(
            f"脚本正文超过 {max_chars} 字符上限（当前 {len(content)} 字符）。"
        )
    files: list[tuple[str, bytes]] = []
    total = 0
    for row in rows:
        if row.path == path or not row.path.startswith(BUNDLE_PREFIXES):
            continue
        try:
            validate_resource_path(row.path)
        except SkillPathError as exc:
            raise SkillExecError(f"技能 CLI 附加文件路径不合法：{exc}") from exc
        if len(files) >= MAX_BUNDLE_FILES:
            raise SkillExecError(f"技能 CLI 附加文件超过 {MAX_BUNDLE_FILES} 个上限")
        total += len(row.content)
        if total > bundle_bytes:
            raise SkillExecError(
                f"技能 CLI 附加文件总大小超过 {bundle_bytes} 字节上限"
            )
        files.append((row.path, bytes(row.content)))
    return content, files


async def read_script(
    db: AsyncSession, code: str, path: str, max_chars: int
) -> str:
    """从数据库里读出脚本正文。

    Args:
        db: 数据库会话。
        code: 技能 code。
        path: 脚本相对路径（已规整）。
        max_chars: 正文字符上限。

    Returns:
        脚本正文。

    Raises:
        SkillExecError: 技能不存在、没有这个资源、资源不是文本、超长。
    """
    content, _skill = await _load_script(db, code, path, max_chars)
    return content


def format_exec_result(result: ExecResult) -> str:
    """把执行结果拼成给模型看的文本。

    形状取自 §22.8.4 的例子：模型要能据此判断成功与否——退出码、stdout、stderr
    都要在。

    Args:
        result: 执行结果。

    Returns:
        给模型看的文本。
    """
    lines: list[str] = []
    if result.status != "completed":
        lines.append(f"status: {result.status}")
    if result.profile and result.profile != "fast":
        lines.append(f"profile: {result.profile}")
        lines.append(f"startup_ms: {result.startup_ms}")
    lines.append(f"exit_code: {result.exit_code}")
    if result.error_code:
        lines.append(f"error_code: {result.error_code}")
    if result.error:
        lines.append(f"error: {result.error}")
    lines.append("--- stdout ---")
    lines.append(result.stdout)
    lines.append("--- stderr ---")
    lines.append(result.stderr)
    if result.truncated:
        lines.append("（输出超过上限，已截断）")
    return "\n".join(lines)


async def exec_skill_script(
    db: AsyncSession,
    *,
    skill: str,
    script: str | None = None,
    argv: list[str] | None = None,
    stdin: str = "",
    timeout_ms: int | None = None,
    allowed_codes: set[str] | None = None,
) -> tuple[bool, str]:
    """执行一个技能脚本。

    Args:
        db: 数据库会话。
        skill: 技能 code。
        script: 脚本相对路径；省略时执行技能 metadata 声明的默认 CLI 入口。
        argv: 传给脚本的参数。
        stdin: 标准输入（文本）。
        timeout_ms: 执行时限（毫秒）；超过上限会被服务端压到上限。
        allowed_codes: 本 Agent 绑定的技能 code 集合；``None`` 表示不限制。

    Returns:
        ``(ok, text)``。``ok`` 为 False 时 ``text`` 是给模型看的错误说明。
    """
    client = get_studio_client()
    if client is None:
        return False, "错误：脚本执行未启用（studio 没有配置）。"

    # 先看授权再看存在性：不该跑的技能，连「它在不在」都不该告诉模型。
    if allowed_codes is not None and skill not in allowed_codes:
        return False, f"错误：技能「{skill}」不在本 Agent 的授权列表里，不能执行。"

    try:
        from app.repo.skill_repo import skill_repo

        skill_row = await skill_repo.get_by_code(db, skill)
        if skill_row is None or not bool(skill_row.enabled):
            raise SkillExecError(f"技能「{skill}」不存在或已停用。")
        chosen = script
        if chosen is None or (isinstance(chosen, str) and not chosen.strip()):
            chosen = parse_cli_entry(skill_row.metadata_)
            if not chosen:
                raise SkillExecError(
                    f"技能「{skill}」没有声明默认 CLI 入口（metadata.cli-entry），"
                    "请指定 script（例如 scripts/main.py）。"
                )
        cleaned_path = validate_script_path(chosen)
        clean_argv = validate_argv(argv)
        if len(stdin) > MAX_STDIN_CHARS:
            raise SkillExecError(f"stdin 超过 {MAX_STDIN_CHARS} 字符上限")
        content, files = await _load_bundle(
            db,
            skill_row,
            cleaned_path,
            settings.studio_exec_max_script_chars,
        )
        language = guess_language(cleaned_path, content)
        runtime = runtime_from_skill(skill_row)
    except (SkillExecError, SkillRuntimeError, SkillCliError) as exc:
        return False, f"错误：{exc}"

    health = client.health_info
    if runtime.is_isolated:
        # 档位能力按 TTL 刷新：studio 滚动升级 / 镜像变化之后，启动时那份
        # 能力快照可能已经过时。
        ensure = getattr(client, "ensure_health", None)
        if ensure is not None:
            health = await ensure()
        if health is None or not health.supports_isolated:
            return False, (
                f"错误：技能「{skill}」声明了强隔离执行（isolated 档），"
                "但 studio 没有可用的沙箱运行时。请让运维部署调度器，"
                "或把该技能的 runtime-profile 改回 fast。"
            )
        if not version_at_least(health.version, REQUIRED_ISOLATED_STUDIO_VERSION):
            return False, (
                f"错误：技能「{skill}」需要 studio >= "
                f"{REQUIRED_ISOLATED_STUDIO_VERSION}（当前 {health.version}）。"
            )
        if runtime.image and health.image(runtime.image) is None:
            return False, (
                f"错误：技能「{skill}」声明的镜像「{runtime.image}」"
                "不在 studio 的镜像目录里。"
            )

    # studio 报出来的运行时才是它真能跑的（skill-service §10.2）。isolated 技能
    # 以目标镜像声明的语言为准——它和 fast 镜像的运行时集可能不同。
    allowed_languages = health.languages if health is not None else ()
    if runtime.is_isolated and health is not None and runtime.image:
        image = health.image(runtime.image)
        if image is not None and image.languages:
            allowed_languages = image.languages
    if health is not None and allowed_languages and language not in allowed_languages:
        return False, (
            f"错误：studio 不支持 {language} 运行时"
            f"（当前支持：{'、'.join(allowed_languages)}）。"
        )

    ctx = current_exec_context()
    request_id = make_request_id(skill, cleaned_path, clean_argv)
    timeout = runtime.timeout_ms if runtime.timeout_ms is not None else timeout_ms

    try:
        result = await client.exec_script(
            skill=skill,
            script=cleaned_path,
            language=language,
            content=content,
            files=files,
            argv=clean_argv,
            stdin=stdin,
            timeout_ms=timeout,
            profile=runtime.profile,
            image=runtime.image,
            run_id=ctx.run_id if ctx else "",
            node_id=ctx.node_id if ctx else "",
            request_id=request_id,
        )
    except StudioError as exc:
        # studio 不可用 / 超时 / 参数被拒——都是**服务级**问题，回灌给模型，
        # 不失败节点（§17.5）。
        logger.warning("studio 执行失败：%s", exc)
        # 能力类失败说明启动时那份快照可能已经过时（studio 滚动升级、镜像变化）。
        # 把时间戳清掉，下一次 isolated 调用会强制重新探活。
        if exc.code in ("capability_missing", "image_unknown"):
            try:
                client.health_fetched_at = None
            except AttributeError:
                pass
        return False, f"错误：{exc}"

    # 最后一道对账：请求了 isolated，结果却不是 isolated。真正的 StudioClient
    # 已经在响应处拦过（StudioDowngradeError）；这里再拦一次，是为了让
    # 「不管客户端怎么实现，降级结果都不会被当成成功」这件事留在消费点上。
    if runtime.is_isolated and result.profile != "isolated":
        return False, (
            f"错误：studio 实际以 {result.profile or '未知'} 档执行了要求 isolated "
            "档的脚本，已拒绝该结果。"
        )

    return result.ok, format_exec_result(result)
