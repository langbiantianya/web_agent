"""资源 code 的自动生成（V4.18）。

新建 Agent / 工作流 / LLM 端点 / 技能 / MCP 服务器时，管理员不必再手填
``code``：给一个名字（或者模型、地址），后端按规则生成一个合法且唯一的
slug（小写字母 / 数字 / 连字符）。显式传了 ``code`` 的调用方保持原样——
校验规则一个字都没变，老客户端与测试不受影响。

生成规则：

- 名字里的非字母数字压成 ``-``，转小写，去首尾 ``-``，最长 48 字符；
- 名字压完是空串（例如纯中文名字）就用 ``<prefix>-<随机 4 位 hex>``；
- 撞了已有 code 就依次试 ``-2``、``-3``……最多 20 次，再不行加随机后缀。

生成的形状对得上所有资源的 code 正则：``^[A-Za-z0-9_\\-]+$``（Agent /
工作流 / LLM 端点）与 ``^[a-z0-9]+(-[a-z0-9]+)*$``（技能 / MCP / 角色）。
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Awaitable, Callable

_SLUG_RE = re.compile(r"[^a-z0-9]+")

#: 生成出来的 code 上限：各 schema 的 ``max_length`` 是 64，这里给后缀留余量。
MAX_CODE_LENGTH = 48

#: 撞名时最多试多少个数字后缀，再往后就加随机串。
_MAX_SUFFIX_TRIES = 20


def slugify(text: str) -> str:
    """把任意文本压成 ``[a-z0-9]+(-[a-z0-9]+)*`` 形状的 slug；压不出东西返回空串。"""
    compact = _SLUG_RE.sub("-", (text or "").strip().lower()).strip("-")
    return compact[:MAX_CODE_LENGTH].strip("-")


async def generate_code(
    source: str,
    *,
    prefix: str,
    exists: Callable[[str], Awaitable[bool]],
) -> str:
    """按 ``source`` 生成一个当前不存在的 code。

    Args:
        source: 用来派生 code 的文本（名字、模型名……）。
        prefix: slug 为空时的兜底前缀（``agent`` / ``workflow`` / ``llm`` …）。
        exists: 判断某个 code 是否已被占用的异步回调。
    """
    base = slugify(source) or f"{prefix}-{secrets.token_hex(2)}"
    candidate = base
    for suffix in range(2, _MAX_SUFFIX_TRIES + 2):
        if not await exists(candidate):
            return candidate
        tail = f"-{suffix}"
        candidate = f"{base[: MAX_CODE_LENGTH - len(tail)]}{tail}"
    tail = f"-{secrets.token_hex(2)}"
    return f"{base[: MAX_CODE_LENGTH - len(tail)]}{tail}"