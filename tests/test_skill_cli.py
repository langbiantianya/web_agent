"""技能 CLI 入口声明（V4.26）。"""

from __future__ import annotations

import pytest

from app.core.skill_cli import (
    SkillCliError,
    cli_entry_from_skill,
    parse_cli_entry,
    safe_cli_entry,
)
from app.core.skill_pack import SkillPackError, parse_skill_md


def test_parse_cli_entry_accepts_canonical_and_alias():
    """规范键 cli-entry 与导入包常见简写 cli 都认。"""
    assert parse_cli_entry({"cli-entry": "scripts/main.py"}) == "scripts/main.py"
    assert parse_cli_entry({"cli": " scripts/cli.sh "}) == "scripts/cli.sh"


def test_parse_cli_entry_empty_means_not_declared():
    """没有声明返回空串，不抛错。"""
    assert parse_cli_entry(None) == ""
    assert parse_cli_entry({"cli": "  "}) == ""
    assert parse_cli_entry({}) == ""


@pytest.mark.parametrize(
    "bad",
    [
        "main.py",
        "references/guide.md",
        "../scripts/x.py",
        "/scripts/x.py",
        "scripts\\x.py",
        "scripts/../x.py",
    ],
)
def test_parse_cli_entry_rejects_bad_paths(bad: str):
    """入口必须在 scripts/ 下，且不能带穿越 / 绝对路径。"""
    with pytest.raises(SkillCliError):
        parse_cli_entry({"cli-entry": bad})


def test_safe_cli_entry_does_not_raise_for_dirty_history():
    """列表接口读历史脏数据时不能 500。"""
    assert safe_cli_entry({"cli-entry": "references/x.py"}) == ""


def test_cli_entry_from_skill_row():
    """从 ORM Skill 的 metadata_ 读取。"""

    class _Row:
        metadata_ = {"cli-entry": "scripts/run.py"}

    assert cli_entry_from_skill(_Row()) == "scripts/run.py"


def test_parse_skill_md_rejects_bad_cli_entry():
    """导入期就拒掉不在 scripts/ 下的 CLI 入口。"""
    text = """---
name: cli-skill
description: demo
metadata:
  cli-entry: references/guide.md
---
body
"""
    with pytest.raises(SkillPackError):
        parse_skill_md(text)
