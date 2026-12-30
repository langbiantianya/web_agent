"""SKILL.md 的解析 / 拼装 / 指纹（设计文档 §22.4、§22.5）。

``SKILL.md`` 是 Agent Skills 开放格式里的**导出格式**：frontmatter + Markdown 正文。
本项目把它拆成「DB 的若干列 + 一段 body」，于是需要一对互逆的函数：

- :func:`parse_skill_md` —— 导出物 → 结构化字段（导入时用）；
- :func:`render_skill_md` —— 结构化字段 → 导出物（导出时用）。

两者**必须互逆**（``test_render_roundtrip`` 钉住这件事）：导出后能原样导回去，
才叫「可移植」。
"""

from __future__ import annotations

import hashlib
import mimetypes
import unicodedata
from dataclasses import dataclass, field

import yaml

# frontmatter 里必须有的字段。
_REQUIRED_FIELDS = ("name", "description")
# 规范原文（https://agentskills.io/specification）允许的 frontmatter 字段全集。
# 规范之外的顶层字段一律拒：它们会被静默丢掉、导出时导不回去，不如导入时就报错。
ALLOWED_FIELDS = frozenset(
    {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
)
# name 的约束（规范原文）：1–64 字符，小写字母/数字/连字符（Unicode 字母数字，
# 先做 NFKC 规整），不以连字符开头结尾，不连续连字符。
_NAME_MAX = 64
_DESCRIPTION_MAX = 1024
_COMPATIBILITY_MAX = 500
# license 规范没有长度上限；库里是 VARCHAR(128)，超了会在写库时炸，这里提前拒。
_LICENSE_MAX = 128

# 领域层的硬上限（V4，§22.10）。
#
# - 正文 20000 字符：正文会整段进提示词，超了就是白烧 token；
# - 单资源 5 MB：一个技能包里放张图或一个数据集就到这个量级；
# - 单技能资源总量 20 MB：防止一个技能把库的存储吃光。
#
# 注意这些是**领域上限**，与传输层无关：HTTP 上传还要过请求体上限中间件
# （见 ``settings.skill_upload_max_bytes``），那一条更严。
MAX_BODY_CHARS = 20_000
MAX_RESOURCE_BYTES = 5 * 1024 * 1024
MAX_SKILL_RESOURCE_BYTES = 20 * 1024 * 1024

# 自己维护的「扩展名 → mime / 是不是文本」表。
#
# 刻意不只靠 ``mimetypes``：那张表随平台而变（Windows 会把注册表里的映射合进来），
# 而「这个资源是不是文本」决定它能不能进提示词、能不能参与回滚——这个判断必须在
# 任何机器上给同一个答案。
_TEXT_MIME: dict[str, str] = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".text": "text/plain",
    ".rst": "text/x-rst",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".json": "application/json",
    ".jsonl": "application/json",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".toml": "application/toml",
    ".ini": "text/plain",
    ".cfg": "text/plain",
    ".conf": "text/plain",
    ".xml": "application/xml",
    ".html": "text/html",
    ".htm": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".ts": "text/plain",
    ".py": "text/x-python",
    ".sh": "text/x-shellscript",
    ".bash": "text/x-shellscript",
    ".sql": "application/sql",
    ".env": "text/plain",
}


class SkillPackError(Exception):
    """SKILL.md 解析失败——格式不对或缺必填字段。"""


@dataclass(frozen=True)
class SkillFrontmatter:
    """SKILL.md 的 frontmatter 字段。"""

    name: str
    description: str
    license: str = ""
    compatibility: str = ""
    metadata: dict = field(default_factory=dict)
    allowed_tools: str = ""


@dataclass(frozen=True)
class ParsedSkill:
    """一个技能包解析后的结果。"""

    frontmatter: SkillFrontmatter
    body: str


def _split_frontmatter(text: str) -> tuple[dict, str]:
    """拆出 frontmatter 的 dict 与正文。

    按**行**切，而不是按 ``"\\n---"`` 切：后者会把正文里的 ``----``（四级连字符）
    也当成闭合标记，而且 CRLF 文件会切出带 ``\\r`` 的行。

    Args:
        text: SKILL.md 原文。

    Returns:
        ``(frontmatter_dict, body)``。

    Raises:
        SkillPackError: 没有 frontmatter，或 YAML 解析失败。
    """
    if not isinstance(text, str):
        raise SkillPackError("SKILL.md 内容必须是字符串")
    # 统一换行：Windows 上编辑过的文件是 CRLF。
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        raise SkillPackError("SKILL.md 缺少 YAML frontmatter")
    end: int | None = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        raise SkillPackError("SKILL.md 的 frontmatter 没有闭合")
    raw = "\n".join(lines[1:end])
    body = "\n".join(lines[end + 1 :])
    try:
        data = yaml.safe_load(raw) or {}
    except yaml.YAMLError as exc:
        raise SkillPackError(f"frontmatter 不是合法 YAML：{exc}") from exc
    if not isinstance(data, dict):
        raise SkillPackError("frontmatter 必须是键值映射")
    return data, body


def normalize_skill_name(raw: object) -> str:
    """按 Agent Skills 规范校验并规整 ``name``。

    规范原文（https://agentskills.io/specification#name-field）：1–64 字符；
    只能含（Unicode）小写字母、数字与连字符；不能以连字符开头或结尾；不能有
    连续连字符。先做 NFKC 规整再判——同一个名字的「预组合」与「分解」形式在
    规范眼里是同一个（参考实现 skills-ref 也这么做）。

    Args:
        raw: frontmatter（或 API）里的 name 原值。

    Returns:
        NFKC 规整后的 name。

    Raises:
        SkillPackError: 不是非空字符串，或不满足规范约束。
    """
    if not isinstance(raw, str) or not raw.strip():
        raise SkillPackError("name 必须是非空字符串")
    name = unicodedata.normalize("NFKC", raw.strip())
    if len(name) > _NAME_MAX:
        raise SkillPackError(f"name 超过 {_NAME_MAX} 字符（当前 {len(name)}）")
    if name != name.lower():
        raise SkillPackError(f"name 不能含大写字母：{name!r}")
    if name.startswith("-") or name.endswith("-"):
        raise SkillPackError("name 不能以连字符开头或结尾")
    if "--" in name:
        raise SkillPackError("name 不能有连续连字符")
    if not all(ch.isalnum() or ch == "-" for ch in name):
        raise SkillPackError(f"name 只能包含小写字母、数字与连字符：{name!r}")
    return name


def split_allowed_tools(text: str) -> list[str]:
    """把 ``allowed-tools`` 文本切成工具模式列表。

    规范原文是**空格分隔**的字符串，例如 ``Bash(git:*) Bash(jq:*) Read``。
    工具模式的括号里可以有空格（如 ``Bash(npm run build)``），所以不能直接
    ``str.split()``——按「括号外」的空白与逗号切。逗号也认（本项目旧写法与
    手写习惯），切出来统一按规范的空格分隔形式存与导出。

    Args:
        text: allowed-tools 文本。

    Returns:
        工具模式列表（保序，去掉空白项）。
    """
    tokens: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in text or "":
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif depth == 0 and (ch.isspace() or ch == ","):
            if buf:
                tokens.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        tokens.append("".join(buf))
    return tokens


def _metadata_text(value: object) -> str:
    """把 metadata 的值按规范统一成字符串（规范：string → string 的映射）。

    Args:
        value: YAML 解析出来的值。

    Returns:
        字符串形式；``None`` 是空串，布尔按 YAML 的 ``true`` / ``false`` 写。
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def parse_skill_md(text: str) -> ParsedSkill:
    """按 Agent Skills 规范解析 SKILL.md 原文。

    校验口径对齐规范原文与参考实现 ``skills-ref validate``：frontmatter 只允许
    规范里的六个字段；name / description / compatibility 的约束逐条一致。
    规范：https://agentskills.io/specification

    Args:
        text: SKILL.md 原文。

    Returns:
        :class:`ParsedSkill`。

    Raises:
        SkillPackError: 缺 frontmatter、含规范之外的字段、缺必填字段，或字段值
            不满足规范约束。
    """
    data, body = _split_frontmatter(text)
    unknown = sorted(str(key) for key in set(data) - ALLOWED_FIELDS)
    if unknown:
        raise SkillPackError(
            "frontmatter 含规范之外的字段："
            + "、".join(unknown)
            + "（规范只允许 name、description、license、compatibility、"
            "metadata、allowed-tools；自定义属性请放进 metadata）"
        )
    for key in _REQUIRED_FIELDS:
        if data.get(key) is None:
            raise SkillPackError(f"frontmatter 缺少必填字段 {key}")
    name = normalize_skill_name(data["name"])
    raw_description = data["description"]
    if not isinstance(raw_description, str) or not raw_description.strip():
        raise SkillPackError("description 必须是非空字符串")
    description = raw_description.strip()
    if len(description) > _DESCRIPTION_MAX:
        raise SkillPackError(f"description 超过 {_DESCRIPTION_MAX} 字符")
    raw_license = data.get("license")
    if raw_license is None:
        raw_license = ""
    elif not isinstance(raw_license, str):
        raise SkillPackError("license 必须是字符串")
    license_text = raw_license.strip()
    if len(license_text) > _LICENSE_MAX:
        raise SkillPackError(f"license 超过 {_LICENSE_MAX} 字符")
    raw_compat = data.get("compatibility")
    if raw_compat is None:
        raw_compat = ""
    elif not isinstance(raw_compat, str):
        raise SkillPackError("compatibility 必须是字符串")
    compatibility = raw_compat.strip()
    if len(compatibility) > _COMPATIBILITY_MAX:
        raise SkillPackError(f"compatibility 超过 {_COMPATIBILITY_MAX} 字符")
    raw_metadata = data.get("metadata")
    if raw_metadata is None:
        raw_metadata = {}
    if not isinstance(raw_metadata, dict):
        raise SkillPackError("metadata 必须是「字符串 → 字符串」的映射")
    metadata = {str(k): _metadata_text(v) for k, v in raw_metadata.items()}
    raw_tools = data.get("allowed-tools")
    if raw_tools is None:
        allowed_tools = ""
    elif isinstance(raw_tools, list):
        # 规范是空格分隔的字符串；YAML 列表是常见变体（有的工具这么写），
        # 收下来按规范形（空格分隔）拼回去。
        if not all(isinstance(item, str) for item in raw_tools):
            raise SkillPackError("allowed-tools 列表里只能放字符串")
        allowed_tools = " ".join(split_allowed_tools(" ".join(raw_tools)))
    elif isinstance(raw_tools, str):
        allowed_tools = " ".join(split_allowed_tools(raw_tools))
    else:
        raise SkillPackError(
            "allowed-tools 必须是空格分隔的字符串（例如 Bash(git:*) Read）"
        )
    frontmatter = SkillFrontmatter(
        name=name,
        description=description,
        license=license_text,
        compatibility=compatibility,
        metadata=metadata,
        allowed_tools=allowed_tools,
    )
    # 运行档声明（web_agent 放在 metadata 里的扩展键）也在这里校验：导入是
    # 唯一一条内容不可信的入口，非法声明不该等到模型调用时才炸。没声明
    # runtime-* 的技能不受影响。
    from app.core.skill_runtime import SkillRuntimeError, parse_skill_runtime

    try:
        parse_skill_runtime(frontmatter.metadata)
    except SkillRuntimeError as exc:
        raise SkillPackError(str(exc)) from exc
    return ParsedSkill(frontmatter=frontmatter, body=body.lstrip("\n"))


def render_skill_md(fm: SkillFrontmatter, body: str) -> str:
    """把结构化字段拼回标准 SKILL.md 原文。

    用 ``yaml.safe_dump`` 而不是手拼 ``key: value``：描述里带 ``:`` 或 ``#`` 时手拼
    会产出**解析不回去**的 YAML（``description: 注意: 这里`` 会被截断）。

    Args:
        fm: frontmatter 字段。
        body: Markdown 正文。

    Returns:
        SKILL.md 原文（以换行结尾）。
    """
    data: dict[str, object] = {"name": fm.name, "description": fm.description}
    if fm.license:
        data["license"] = fm.license
    if fm.compatibility:
        data["compatibility"] = fm.compatibility
    if fm.metadata:
        data["metadata"] = dict(fm.metadata)
    if fm.allowed_tools:
        data["allowed-tools"] = fm.allowed_tools
    front = yaml.safe_dump(
        data, allow_unicode=True, sort_keys=False, default_flow_style=False
    )
    return f"---\n{front}---\n\n{body.rstrip()}\n"


def compute_content_hash(body: str, resources: list[tuple[str, bytes]]) -> str:
    """算技能的内容指纹。

    口径：``sha256(body ‖ 各资源按 path 排序后的 (path ‖ sha256(content)))``。
    资源顺序无关，内容变则指纹变。

    Args:
        body: 技能正文。
        resources: ``[(path, content), ...]``。

    Returns:
        64 位十六进制 sha256。
    """
    digest = hashlib.sha256()
    digest.update(body.encode("utf-8"))
    for path, content in sorted(resources, key=lambda item: item[0]):
        digest.update(path.encode("utf-8"))
        digest.update(hashlib.sha256(content).hexdigest().encode("ascii"))
    return digest.hexdigest()


def _extension(path: str) -> str:
    """取小写扩展名（含点）；没有扩展名返回空串。"""
    name = path.rsplit("/", 1)[-1]
    if "." not in name:
        return ""
    return "." + name.rsplit(".", 1)[-1].lower()


def guess_mime_type(path: str) -> str:
    """按扩展名猜 mime 类型；猜不到就给二进制。"""
    ext = _extension(path)
    if ext in _TEXT_MIME:
        return _TEXT_MIME[ext]
    guessed, _ = mimetypes.guess_type(path)
    return guessed or "application/octet-stream"


def is_text_path(path: str) -> bool:
    """判断这个路径下的文件是不是文本。

    决定它能不能进提示词、能不能参与回滚（§22.12 第 7 条）。
    """
    ext = _extension(path)
    if ext in _TEXT_MIME:
        return True
    mime = guess_mime_type(path)
    return mime.startswith("text/")
