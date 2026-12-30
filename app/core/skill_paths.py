"""技能资源路径的格式校验（设计文档 §22.7、V4.27）。

## 为什么还有校验

技能进了数据库之后**没有任何目录可解析**——``path`` 是一个查表的键，不是一条路径。
``../../etc/passwd`` 查不到任何行就什么也读不到，所以「路径穿越」这一类漏洞
在存储形态改变的同时就消失了（§22.7）。

但格式校验仍然保留，理由有三：

1. **挡脏数据**：不合规的 path 不该进库；
2. **挡无意义的查询**：``../../x`` 这种路径查库必然落空，早拒比跑一趟 SQL 便宜；
3. **写入期与读取期同规则**：写的时候严，读的时候才敢宽。

## 字符集（V4.27 对齐 Agent Skills 规范）

规范只说「技能目录里可以有任何文件」，没有限制名字的字符集——所以这里**不再
用 ASCII 白名单**，中文、空格、括号都能进。下面这些仍然一律拒（是**路径安全**
问题，不是风格问题）：

- 绝对路径、反斜杠、空段、``.`` / ``..`` 段——目录穿越；
- 控制字符、Windows 保留字符 ``< > : " | ? *``——落到别的系统上打不开；
- 以空格或点结尾的路径段——Windows 会把结尾的空格/点悄悄吃掉，导致「存的
  名字」与「落盘的名字」对不上。

这不是「防穿越」了，是**输入规整**。
"""

from __future__ import annotations

# 路径长度上限。与 skill_resource.path 的列宽一致（VARCHAR(255)）。
MAX_PATH_LEN = 255
# 路径段数上限。技能包里的引用通常只有一两层，八段足够，也顺手挡掉畸形输入。
MAX_PATH_DEPTH = 8

# 无论哪个平台都不能出现在落盘路径里的字符：Windows 保留字符 + 反斜杠。
_FORBIDDEN_CHARS = frozenset('<>:"|?*\\')


class SkillPathError(ValueError):
    """资源路径不合规。"""


def validate_resource_path(path: str) -> str:
    """校验资源路径格式，返回规整后的路径。

    Args:
        path: 待校验的相对路径，如 ``references/METRICS.md``。

    Returns:
        去掉首尾空白后的路径。

    Raises:
        SkillPathError: 路径为空、超长、含非法字符或控制字符、含上跳段、以空格
            或点结尾的段，或段数超限。
    """
    if not isinstance(path, str):
        raise SkillPathError("资源路径必须是字符串")
    cleaned = path.strip()
    if not cleaned:
        raise SkillPathError("资源路径不能为空")
    if len(cleaned) > MAX_PATH_LEN:
        raise SkillPathError(f"资源路径超过 {MAX_PATH_LEN} 字符")
    if cleaned.startswith("/"):
        raise SkillPathError("资源路径必须是相对路径，不能以 / 开头")
    if "\\" in cleaned:
        raise SkillPathError("资源路径不能包含反斜杠")
    for ch in cleaned:
        if ord(ch) < 0x20 or ord(ch) == 0x7F:
            raise SkillPathError("资源路径不能包含控制字符")
        if ch in _FORBIDDEN_CHARS:
            raise SkillPathError(f"资源路径不能包含字符 {ch!r}")
    segments = cleaned.split("/")
    if len(segments) > MAX_PATH_DEPTH:
        raise SkillPathError(f"资源路径层数超过 {MAX_PATH_DEPTH}")
    if any(seg == "" for seg in segments):
        raise SkillPathError("资源路径不能有空段")
    if any(seg == ".." for seg in segments):
        raise SkillPathError("资源路径不能包含 ..")
    if any(seg == "." for seg in segments):
        raise SkillPathError("资源路径不能包含 . 段")
    if any(seg.endswith(" ") or seg.endswith(".") for seg in segments):
        raise SkillPathError("资源路径的目录/文件名不能以空格或点结尾")
    return cleaned
