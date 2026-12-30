"""技能包的导入与导出（设计文档 §22.10、§22.11、V4.25）。

导入是**唯一**一条内容来源不可信的入口（别人写的技能包），所以它有自己的一套
防护。导出则是导入的逆运算——``import(export(x)) == x`` 是不变式。

## 标准布局（V4.25）

Agent Skills 规范把技能定义成一个**目录**：``<skill-name>/SKILL.md`` 加可选的
``scripts/`` ``references/`` ``assets/``。所以导入要能收下两种打包方式：

- **标准目录包**：zip 里有目录，``SKILL.md`` 在目录下（规范要求目录名等于
  frontmatter 的 ``name``）。外层多套几层（例如从仓库整包下载）也可以，
  只要 SKILL.md 只有一个、其余条目都在它所在目录下；
- **平铺包**（本项目历史导出）：``SKILL.md`` 直接在 zip 根目录。

两种都先归一到「SKILL.md 在根、资源是相对路径」再解析
（:func:`_normalize_layout`）。macOS 打 zip 时附带的 ``__MACOSX/``、
``.DS_Store``、``._*`` 不是技能内容，解压时直接忽略。
"""

from __future__ import annotations

import io
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from app.core.skill_pack import (
    MAX_BODY_CHARS,
    MAX_SKILL_RESOURCE_BYTES,
    SkillFrontmatter,
    SkillPackError,
    parse_skill_md,
)
from app.core.skill_paths import SkillPathError, validate_resource_path

# zip 的三道上限。entry 数、单文件大小、解压后总量——防 zip bomb。
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_ENTRY_BYTES = 5 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 50 * 1024 * 1024
# 压缩比上限：正常文本 zip 压缩比也就几十倍，200 足够宽松。
MAX_ZIP_RATIO = 200

# SKILL.md 在包里的固定名字。
SKILL_MD_NAME = "SKILL.md"


class SkillImportError(Exception):
    """导入失败——包结构不合法或超出上限。"""


@dataclass(frozen=True)
class SkillPackage:
    """解开后的技能包。"""

    frontmatter: SkillFrontmatter
    body: str
    # 除 SKILL.md 之外的资源：(path, content)。path 已规整过。
    resources: list[tuple[str, bytes]] = field(default_factory=list)
    # SKILL.md 所在目录的名字（平铺包为空串）。标准目录包要求它等于 name。
    source_dir: str = ""


def _is_junk_entry(name: str) -> bool:
    """判断 zip 条目是不是打包工具附带的垃圾文件。

    macOS 的 Finder 会往 zip 里塞 ``__MACOSX/`` 资源叉与 ``.DS_Store``，Windows
    有时带 ``Thumbs.db``。它们不是技能内容，留着只会变成「资源」或者在
    「技能目录之外的文件」检查里误伤。
    """
    parts = name.split("/")
    if "__MACOSX" in parts:
        return True
    base = parts[-1]
    return base in (".DS_Store", "Thumbs.db") or base.startswith("._")


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    """判断 zip entry 是不是符号链接。

    判据是 unix 文件模式的高位：``stat.S_ISLNK(mode)``。符号链接 entry 能让解压
    出来的文件指向包外的路径——那是 zip slip 的另一种形态。
    """
    mode = info.external_attr >> 16
    return (mode & 0o170000) == 0o120000


def extract_zip_safely(data: bytes) -> list[tuple[str, bytes]]:
    """安全地解开一个技能包 zip。

    防护顺序是有讲究的：**先看体积，再看内容**。压缩比超限的包在读完之前就被
    拒掉——否则一个几百 KB 的压缩包能撑出几个 GB 的内存，那正是 zip bomb 的
    攻击面。

    Args:
        data: zip 字节。

    Returns:
        ``[(path, content), ...]``。

    Raises:
        SkillImportError: 不是合法 zip、条目数超限、含符号链接、路径非法、
            单文件超限或解压后总量超限。
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise SkillImportError(f"不是合法的 zip：{exc}") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise SkillImportError(f"zip 内条目数超过 {MAX_ZIP_ENTRIES}")

        files = [i for i in infos if not i.is_dir()]
        # 压缩比要在**解压之前**判：解压后再判就晚了，内存已经被撑起来了。
        compressed = sum(i.compress_size for i in files) or 1
        declared = sum(i.file_size for i in files)
        if declared / compressed > MAX_ZIP_RATIO:
            raise SkillImportError(
                f"zip 压缩比超过 {MAX_ZIP_RATIO}（声明解压后 {declared} 字节）"
            )

        out: list[tuple[str, bytes]] = []
        total = 0
        for info in files:
            if _is_symlink(info):
                raise SkillImportError(f"zip 内含符号链接条目：{info.filename}")
            name = info.filename
            if name.startswith("/") or ".." in name.split("/"):
                raise SkillImportError(f"zip 内含非法路径：{name}")
            if name.startswith("./"):
                name = name[2:]
            if _is_junk_entry(name):
                # 打包工具附带的垃圾：跳过，不当资源也不参与「目录之外」检查。
                continue
            try:
                validate_resource_path(name)
            except SkillPathError as exc:
                raise SkillImportError(f"zip 内含非法路径：{name}（{exc}）") from exc
            if info.file_size > MAX_ZIP_ENTRY_BYTES:
                raise SkillImportError(
                    f"zip 内单文件超过 {MAX_ZIP_ENTRY_BYTES} 字节：{name}"
                )
            content = zf.read(info)
            total += len(content)
            if total > MAX_ZIP_TOTAL_BYTES:
                raise SkillImportError(
                    f"zip 解压后总量超过 {MAX_ZIP_TOTAL_BYTES} 字节"
                )
            out.append((name, content))
        return out


def read_zip_safely(path: str) -> list[tuple[str, bytes]]:
    """从磁盘读一个 zip 再解开。

    Args:
        path: zip 文件路径。

    Returns:
        ``[(path, content), ...]``。

    Raises:
        SkillImportError: 文件读不了，或包本身有问题。
    """
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise SkillImportError(f"读不到 zip 文件：{exc}") from exc
    return extract_zip_safely(data)


def _normalize_layout(
    entries: list[tuple[str, bytes]],
) -> tuple[list[tuple[str, bytes]], str]:
    """把技能包归一成「SKILL.md 在根、资源是相对路径」。

    SKILL.md 可以在根目录（平铺包），也可以在某个目录下（标准目录包）。后者
    统一剥掉它所在的目录前缀——外层套了几层目录（整仓下载的 zip）也认，只要
    SKILL.md 是唯一一个、并且所有条目都在它所在的目录里。

    Args:
        entries: ``[(path, content), ...]``。

    Returns:
        ``(entries, root_name)``：归一后的条目，与 SKILL.md 所在目录的名字
        （平铺包是空串——没有目录可对照）。

    Raises:
        SkillImportError: 没有 SKILL.md、有多个 SKILL.md，或技能目录之外还
            混着别的文件。
    """
    # 参考实现 skills-ref 的 find_skill_md 同时认 SKILL.md 与 skill.md
    # （macOS / Windows 上大小写不敏感的文件系统里很常见），这里同样两种都收。
    hits = [
        name
        for name, _ in entries
        if name.rsplit("/", 1)[-1].lower() == SKILL_MD_NAME.lower()
    ]
    if not hits:
        raise SkillImportError(
            f"包里没有 {SKILL_MD_NAME}（标准技能包是 <目录名>/{SKILL_MD_NAME}，"
            f"也可以是平铺在根目录的 {SKILL_MD_NAME}）"
        )
    if len(hits) > 1:
        shown = "、".join(hits[:3])
        raise SkillImportError(f"zip 内有多个 {SKILL_MD_NAME}：{shown}")
    root = hits[0][: -len(SKILL_MD_NAME)].rstrip("/")
    if not root:
        return list(entries), ""
    prefix = root + "/"
    outside = [name for name, _ in entries if not name.startswith(prefix)]
    if outside:
        raise SkillImportError(
            f"zip 内混有技能目录「{root}」之外的文件：{outside[0]}"
        )
    stripped = [(name[len(prefix) :], content) for name, content in entries]
    return stripped, root.rsplit("/", 1)[-1]


def parse_skill_package(entries: list[tuple[str, bytes]]) -> SkillPackage:
    """把解开后的条目组装成一个技能包。

    标准目录包的外层目录会先被剥掉（:func:`_normalize_layout`）；之后
    ``SKILL.md`` 定义技能本身，其余文件都是它的资源。

    这里顺带把三条**内容上限**也判了（正文长度、资源总量、name 与目录名一致）：
    这些是包本身的属性，导入的路由（管理面 / 历史 API）不该各判一遍。

    Args:
        entries: ``[(path, content), ...]``。

    Returns:
        :class:`SkillPackage`。

    Raises:
        SkillImportError: 缺 SKILL.md、SKILL.md 解析失败、目录名与 name 不一致、
            正文或资源超上限、路径重复。
    """
    normalized, root_name = _normalize_layout(entries)
    seen: set[str] = set()
    for name, _ in normalized:
        if name in seen:
            raise SkillImportError(f"zip 内有重复路径：{name}")
        seen.add(name)

    skill_md: bytes | None = None
    resources: list[tuple[str, bytes]] = []
    for name, content in normalized:
        if name.lower() == SKILL_MD_NAME.lower():
            skill_md = content
        else:
            resources.append((name, content))
    if skill_md is None:  # pragma: no cover - _normalize_layout 已保证存在
        raise SkillImportError(f"包里没有 {SKILL_MD_NAME}")
    try:
        parsed = parse_skill_md(skill_md.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise SkillImportError(f"{SKILL_MD_NAME} 不是合法的 UTF-8 文本") from exc
    except SkillPackError as exc:
        raise SkillImportError(f"{SKILL_MD_NAME} 解析失败：{exc}") from exc
    if root_name and unicodedata.normalize("NFKC", root_name) != parsed.frontmatter.name:
        raise SkillImportError(
            f"技能目录名「{root_name}」与 {SKILL_MD_NAME} 的 name"
            f"「{parsed.frontmatter.name}」不一致（Agent Skills 规范要求 name 等于目录名）"
        )
    if len(parsed.body) > MAX_BODY_CHARS:
        raise SkillImportError(
            f"{SKILL_MD_NAME} 正文超过 {MAX_BODY_CHARS} 字符"
        )
    total = sum(len(content) for _, content in resources)
    if total > MAX_SKILL_RESOURCE_BYTES:
        raise SkillImportError(
            f"技能资源总量超过 {MAX_SKILL_RESOURCE_BYTES} 字节上限"
        )
    return SkillPackage(
        frontmatter=parsed.frontmatter,
        body=parsed.body,
        resources=resources,
        source_dir=root_name,
    )


def build_skill_md_zip(
    skill_md: str, resources: list[tuple[str, bytes]], name: str = ""
) -> bytes:
    """把 SKILL.md 与资源打成 zip（导出的逆运算）。

    规范里一个技能是一个**目录**（``<name>/SKILL.md`` + 可选资源），所以导出
    默认按这个标准目录布局打：解压出来就是一个能直接交给别的客户端、也能过
    ``skills-ref validate`` 的技能目录。``name`` 为空时退回平铺布局（历史行为，
    只有测试与旧调用方会用到）。

    Args:
        skill_md: SKILL.md 原文。
        resources: ``[(path, content), ...]``。
        name: 技能名（= 目录名），规范要求它等于 frontmatter 的 name。

    Returns:
        zip 字节。
    """
    prefix = f"{name}/" if name else ""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(prefix + SKILL_MD_NAME, skill_md)
        for path, content in resources:
            zf.writestr(prefix + path, content)
    return buf.getvalue()
