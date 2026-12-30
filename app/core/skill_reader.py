"""读技能资源（设计文档 §22.7）。

路径是**查表的键**，不是路径解析的结果——所以这里没有 ``resolve()``、没有
``is_relative_to``、没有符号链接。``../../etc/passwd`` 查不到行，就什么也读不到。
"""

from __future__ import annotations

import html

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.skill_paths import SkillPathError, validate_resource_path


async def read_skill_resource(
    db: AsyncSession,
    code: str,
    path: str,
    allowed_codes: set[str] | None,
    max_chars: int,
) -> tuple[bool, str]:
    """读一个技能资源。

    Args:
        db: 数据库会话。
        code: 技能 code。
        path: 资源相对路径。
        allowed_codes: 该 Agent 绑定的技能 code 集合；``None`` 表示不限制。
        max_chars: 返回文本的字符上限。

    Returns:
        ``(ok, text)``。``ok`` 为 False 时 ``text`` 是给模型看的错误说明。
    """
    from app.repo.skill_repo import skill_repo

    # 先看授权再看存在性：不该读的技能，连「它在不在」都不该告诉模型。
    if allowed_codes is not None and code not in allowed_codes:
        return False, f"技能「{code}」不在本 Agent 的授权列表里，不能读取。"
    try:
        cleaned = validate_resource_path(path)
    except SkillPathError as exc:
        return False, f"错误：{exc}"

    skill = await skill_repo.get_by_code(db, code)
    if skill is None or not bool(skill.enabled):
        # 审查 M6：与 read_skill_body 同一口径——停用的技能连资源也不能读。
        return False, f"技能「{code}」不存在或已停用。"

    row = await skill_repo.get_resource(db, skill.id, cleaned)
    if row is None:
        return False, f"技能「{code}」里没有资源「{cleaned}」。"

    if not row.is_text:
        # 二进制资源不把字节塞进上下文——模型读不懂一坨 zip，反而会把它当成
        # 文本乱解读。只给元信息，让模型知道「有这个文件、内容拿不到」。
        return True, (
            f"资源「{cleaned}」是二进制文件（{row.mime_type}，{row.size_bytes} 字节）。"
            "本通道只传文本，无法直接读取它的内容。"
        )
    text = row.content.decode("utf-8", errors="replace")
    if len(text) > max_chars:
        text = text[:max_chars] + f"…（内容过长，已截断到 {max_chars} 字符）"
    return True, text


#: 激活结果里最多列多少个随包文件。列太多会把上下文撑满，模型一次也读不完；
#: 多出来的只报总数（规范建议：「For large skill directories, consider capping
#: the listing and noting that it may be incomplete」）。
MAX_RESOURCE_LISTING = 50


def format_skill_content(
    code: str,
    body: str,
    paths: list[str],
    *,
    max_paths: int = MAX_RESOURCE_LISTING,
) -> str:
    """把 SKILL.md 正文与资源清单包成规范的「激活结果」。

    Agent Skills 规范的推荐做法（adding-skills-support.md 的 Structured
    wrapping 与 Listing bundled resources）：激活时返回 ``<skill_content>``
    包裹的正文 + **列出**随包资源（不预先读取）。模型据此知道有哪些
    ``scripts/`` 可执行、哪些 ``references/`` 可查，再用 ``skill_exec`` /
    ``skill_resource`` 按需取用——「跑哪个脚本」也在这一步从 SKILL.md 正文
    里读到，不需要任何自定义 frontmatter 字段。

    Args:
        code: 技能 code（= frontmatter 的 name），同时是技能根目录的名字。
        body: SKILL.md 正文。
        paths: 随包资源的相对路径清单（已排序）。
        max_paths: 清单里最多列几个文件。

    Returns:
        给模型看的激活结果文本。
    """
    lines = [f'<skill_content name="{html.escape(code, quote=True)}">']
    if body:
        lines.append(body.rstrip())
        lines.append("")
    lines.append(
        f"技能根目录：{code}（本技能里的相对路径都相对它，例如 SKILL.md 正文里写的 "
        "scripts/extract.py）。scripts/ 下的脚本用 skill_exec 执行，"
        "其他文件用 skill_resource 读取。"
    )
    if paths:
        lines.append("<skill_resources>")
        for path in paths[:max_paths]:
            lines.append(f"  <file>{html.escape(path, quote=False)}</file>")
        if len(paths) > max_paths:
            lines.append(
                f"  <!-- 共 {len(paths)} 个文件，只列出前 {max_paths} 个 -->"
            )
        lines.append("</skill_resources>")
    lines.append("</skill_content>")
    return "\n".join(lines)


async def read_skill_body(
    db: AsyncSession,
    code: str,
    allowed_codes: set[str] | None,
    max_chars: int,
) -> tuple[bool, str]:
    """按需读取一个已绑定技能的 SKILL.md 正文与资源清单（V4.15 渐进披露）。

    与 :func:`read_skill_resource` 同样的授权顺序：先看白名单再看存在性，
    不向模型泄露未绑定技能是否存在。停用的技能同样拒绝——绑定不等于生效。

    Args:
        db: 数据库会话。
        code: 技能 code。
        allowed_codes: 该 Agent 当前允许的技能 code 集合；``None`` 表示不限制。
        max_chars: 返回文本的字符上限。

    Returns:
        ``(ok, text)``。``ok`` 为 False 时 ``text`` 是给模型看的错误说明。
    """
    from app.repo.skill_repo import skill_repo

    if allowed_codes is not None and code not in allowed_codes:
        return False, f"技能「{code}」不在本 Agent 的授权列表里，不能读取。"
    skill = await skill_repo.get_by_code(db, code)
    if skill is None or not bool(skill.enabled):
        return False, f"技能「{code}」不存在或已停用。"
    body = skill.body or ""
    rows = await skill_repo.list_resources(db, skill.id)
    paths = sorted(row.path for row in rows)
    text = format_skill_content(skill.code, body, paths)
    if len(text) > max_chars:
        # 正文太长先裁正文：资源清单是「怎么找到脚本 / 参考文档」的线索，
        # 优先级比正文尾部高。
        overhead = len(format_skill_content(skill.code, "", paths))
        keep = max(0, max_chars - overhead - 20)
        shortened = body[:keep] + "\n…（正文过长，已截断）"
        text = format_skill_content(skill.code, shortened, paths)
        if len(text) > max_chars:
            text = text[:max_chars] + f"…（内容过长，已截断到 {max_chars} 字符）"
    return True, text
