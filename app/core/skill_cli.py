"""技能 CLI 入口声明（V4.26）。

技能包里的 ``scripts/`` 目录可以带一个默认命令行入口。模型不必每次猜脚本
路径：调用 ``skill_exec`` 时省略 ``script``，后端就按 ``SKILL.md`` 的
``metadata.cli-entry``（也接受简写 ``metadata.cli``）执行。

入口必须位于 ``scripts/`` 下，路径格式沿用 :mod:`app.core.skill_paths` 的
同一套规则。入口声明只决定「默认跑哪个文件」，不改变技能授权、运行档或
工具白名单——这些仍由 Agent 绑定与 ``runtime-*`` 配置决定。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.core.skill_paths import SkillPathError, validate_resource_path

#: SKILL.md metadata 里的规范键名。
KEY_CLI_ENTRY = "cli-entry"
#: 兼容简写：导入外部标准技能包时常见的写法。
KEY_CLI_ALIAS = "cli"
CLI_ENTRY_KEYS = (KEY_CLI_ENTRY, KEY_CLI_ALIAS)

#: 入口脚本必须放在 scripts/ 下；与 skill_exec.SCRIPT_DIR 保持一致。
SCRIPT_DIR = "scripts/"


class SkillCliError(ValueError):
    """技能 CLI 入口声明不合法——导入或保存期就拒。"""


def parse_cli_entry(metadata: Mapping[str, Any] | None) -> str:
    """从技能 metadata 读取并校验默认 CLI 入口。

    Args:
        metadata: SKILL.md 的 metadata 映射（值通常已被规整成字符串）。

    Returns:
        规整后的相对路径；没有声明时返回空串。

    Raises:
        SkillCliError: 入口路径非法，或不在 ``scripts/`` 目录下。
    """
    data = metadata or {}
    raw = ""
    for key in CLI_ENTRY_KEYS:
        value = data.get(key)
        if value is not None and str(value).strip():
            raw = str(value).strip()
            break
    if not raw:
        return ""
    try:
        cleaned = validate_resource_path(raw)
    except SkillPathError as exc:
        raise SkillCliError(f"CLI 入口路径不合法：{exc}") from exc
    if not cleaned.startswith(SCRIPT_DIR):
        raise SkillCliError(f"CLI 入口必须放在 {SCRIPT_DIR} 目录下")
    return cleaned


def cli_entry_from_skill(skill: Any) -> str:
    """从 ORM ``Skill`` 行读取默认 CLI 入口。"""
    return parse_cli_entry(getattr(skill, "metadata_", None))


def safe_cli_entry(metadata: Mapping[str, Any] | None) -> str:
    """读路径宽容版：历史脏数据不抛异常，列表接口不因此 500。"""
    try:
        return parse_cli_entry(metadata)
    except SkillCliError:
        return ""
