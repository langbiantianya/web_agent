#!/usr/bin/env python3
"""把短篇小说定稿排版为规范的 Markdown 文件内容。

技能 ``short-story-typesetter`` 的脚本：由 ``skill_exec`` 在 studio 沙箱里执行。
标准输入是审校后的定稿正文，标准输出是排版好的 Markdown 文件全文：

- 顶部是 YAML frontmatter（title / author / date / word_count / summary）；
- 一级标题（``# 标题``）下面是一行字数与日期信息，随后是正文；
- 传 ``--toc`` 且正文有多个 ``##`` 小节时，在标题后插入「目录」。

只依赖标准库——sandbox 是干净容器，装不了第三方包。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)*")
_FENCE_RE = re.compile(r"^```[A-Za-z0-9_+-]*\s*$")
_HEADING_RE = re.compile(r"^#{1,6}\s")
_H1_RE = re.compile(r"^#\s+(.+?)\s*#*\s*$")
_H2_RE = re.compile(r"^##\s+(.+?)\s*#*\s*$")
_MARKUP_RE = re.compile(r"[*_`>#|]+")

_DEFAULT_TITLE = "未命名短篇"
_DEFAULT_AUTHOR = "短篇小说工作流"


def strip_code_fence(text: str) -> str:
    """去掉模型有时包在整篇正文最外层的 ``` 代码围栏。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and _FENCE_RE.match(lines[0].strip()):
        lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
    return "\n".join(lines)


def normalize_lines(text: str) -> list[str]:
    """去掉行尾空白，并把连续空行压成一个空行。"""
    lines: list[str] = []
    pending_blank = False
    for raw in text.split("\n"):
        line = raw.rstrip()
        if not line.strip():
            pending_blank = bool(lines)
            continue
        if pending_blank:
            lines.append("")
            pending_blank = False
        lines.append(line)
    return lines


def find_heading(lines: list[str], pattern: re.Pattern[str]) -> tuple[str, int]:
    """返回第一个匹配标题的文本与行号；没有标题时返回 ("", -1)。"""
    for index, line in enumerate(lines):
        match = pattern.match(line.strip())
        if match:
            return match.group(1).strip(), index
    return "", -1


def section_titles(lines: list[str]) -> list[str]:
    """列出正文里的二级标题文本（生成目录用）。"""
    titles: list[str] = []
    for line in lines:
        match = _H2_RE.match(line.strip())
        if not match:
            continue
        title = match.group(1).strip()
        if title and title != "目录":
            titles.append(title)
    return titles


def count_words(text: str) -> int:
    """统计字数：一个 CJK 字算一个字，连续拉丁字母/数字算一个词。"""
    return len(_CJK_RE.findall(text)) + len(_LATIN_WORD_RE.findall(text))


def build_summary(lines: list[str], limit: int = 60) -> str:
    """没有显式摘要时，取正文第一段的前 ``limit`` 个字。"""
    for line in lines:
        text = line.strip()
        if not text or text.startswith(("#", ">", "|", "-", "*", "```")):
            continue
        plain = " ".join(_MARKUP_RE.sub("", text).split()).strip()
        if not plain:
            continue
        if len(plain) <= limit:
            return plain
        return plain[:limit].rstrip() + "…"
    return ""


def _yaml_text(value: str) -> str:
    """把字符串写成 YAML 双引号标量（JSON 字符串是合法的 YAML）。"""
    return json.dumps(value, ensure_ascii=False)


def build_markdown(
    raw: str,
    *,
    title: str = "",
    author: str = _DEFAULT_AUTHOR,
    summary: str = "",
    date: str = "",
    toc: bool = False,
) -> str:
    """把定稿正文组装成带 YAML frontmatter 的 Markdown 文件内容。"""
    lines = normalize_lines(strip_code_fence(raw))
    heading_title, heading_index = find_heading(lines, _H1_RE)
    final_title = (title or "").strip() or heading_title or _DEFAULT_TITLE
    if heading_index >= 0:
        lines[heading_index] = f"# {final_title}"
        h1_index = heading_index
    else:
        lines = [f"# {final_title}", "", *lines]
        h1_index = 0

    rest = lines[h1_index + 1 :]
    while rest and not rest[0].strip():
        rest = rest[1:]

    sections = section_titles(rest)
    extras: list[str] = []
    if toc and len(sections) >= 2:
        extras += ["", "## 目录", ""]
        extras += [f"{index}. {name}" for index, name in enumerate(sections, 1)]

    date_text = (date or "").strip() or dt.date.today().isoformat()
    plain = "\n".join(line for line in rest if not _HEADING_RE.match(line.strip()))
    words = count_words(plain)
    summary_text = (summary or "").strip() or build_summary(rest)

    body = [lines[h1_index], "", f"> 字数 {words} · {date_text}", *extras]
    if rest:
        body += ["", *rest]

    front = ["---", f"title: {_yaml_text(final_title)}"]
    if author.strip():
        front.append(f"author: {_yaml_text(author.strip())}")
    front.append(f"date: {_yaml_text(date_text)}")
    front.append(f"word_count: {words}")
    if summary_text:
        front.append(f"summary: {_yaml_text(summary_text)}")
    front.append("---")
    return "\n".join(front) + "\n\n" + "\n".join(body) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        prog="format_markdown.py",
        description="把 stdin 里的短篇小说定稿排版为带 YAML frontmatter 的 Markdown。",
    )
    parser.add_argument("--title", default="", help="小说标题")
    parser.add_argument("--author", default=_DEFAULT_AUTHOR, help="作者署名")
    parser.add_argument("--summary", default="", help="一句话摘要")
    parser.add_argument("--date", default="", help="日期（YYYY-MM-DD），默认当天")
    parser.add_argument("--toc", action="store_true", help="有多个 ## 小节时生成目录")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """入口：从 stdin 读定稿正文，把 Markdown 写到 stdout。"""
    args = parse_args(argv)
    raw = sys.stdin.read()
    if not raw.strip():
        print("错误：stdin 为空，请把定稿正文通过 stdin 传入。", file=sys.stderr)
        return 2
    output = build_markdown(
        raw,
        title=args.title,
        author=args.author,
        summary=args.summary,
        date=args.date,
        toc=args.toc,
    )
    sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
