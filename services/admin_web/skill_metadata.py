"""技能 metadata 的表单合并与校验（V4.25 / V4.26）。

技能管理表单里只有两类 metadata 字段需要管理员填写：运行档三项（映射到
``runtime-profile`` / ``runtime-image`` / ``runtime-timeout-ms``）与默认 CLI
入口（映射到 ``cli-entry``，导入包也接受 ``cli`` 简写）。所有逻辑与路径/范围
校验都在这里，路由层只负责调用并落库。
"""

from __future__ import annotations

from typing import Any

from app.core.skill_cli import KEY_CLI_ALIAS, KEY_CLI_ENTRY, SkillCliError, parse_cli_entry
from app.core.skill_runtime import (
    KEY_IMAGE,
    KEY_PROFILE,
    KEY_TIMEOUT,
    SkillRuntimeError,
    parse_skill_runtime,
)
from services.admin_web.api_support import ApiError

#: 表单里运行档三项对应的 metadata 键。
_RUNTIME_KEYS = (KEY_PROFILE, KEY_IMAGE, KEY_TIMEOUT)


def runtime_metadata(body: dict[str, Any], existing: dict | None) -> dict | None:
    """读表单里的运行档三项与默认 CLI 入口，校验后并回 metadata。

    值本身没有逻辑可写：档位只有 fast / isolated，image 只对 isolated 有意义，
    timeout 是毫秒整数且在 skill_runtime 给的范围里；``cliEntry`` 映射到
    ``metadata.cli-entry``，入口必须在 scripts/ 下。任何一项都没传时返回 None
    （= 不动 metadata）。

    Args:
        body: 管理端 JSON 请求体。
        existing: 数据库里的旧 metadata。

    Returns:
        合并后的 metadata；本次没有提交任何相关字段时返回 None。

    Raises:
        ApiError: 字段值不合法（带字段级错误码）。
    """
    runtime_keys = ("runtimeProfile", "runtimeImage", "runtimeTimeoutMs")
    has_runtime = any(key in body for key in runtime_keys)
    has_cli = "cliEntry" in body
    if not has_runtime and not has_cli:
        return None
    errors: dict[str, str] = {}
    profile = "fast"
    image = ""
    timeout_ms: int | None = None
    if has_runtime:
        profile = str(body.get("runtimeProfile") or "fast").strip().lower()
        image = str(body.get("runtimeImage") or "").strip()
        raw_timeout = str(body.get("runtimeTimeoutMs") or "").strip()
        if profile not in ("fast", "isolated"):
            errors["runtimeProfile"] = "invalid_value"
        if image and profile != "isolated":
            errors["runtimeImage"] = "invalid_value"
        if raw_timeout:
            try:
                timeout_ms = int(raw_timeout)
            except ValueError:
                errors["runtimeTimeoutMs"] = "int_parsing"
    cli_raw = str(body.get("cliEntry") or "").strip() if has_cli else ""
    if has_cli and cli_raw:
        try:
            parse_cli_entry({KEY_CLI_ENTRY: cli_raw})
        except SkillCliError:
            errors["cliEntry"] = "invalid_value"
    if errors:
        raise ApiError(
            "invalid_input",
            "运行档或 CLI 入口声明不合法",
            status_code=400,
            field_errors=errors,
        )
    if has_runtime:
        merged = {k: v for k, v in (existing or {}).items() if k not in _RUNTIME_KEYS}
        merged[KEY_PROFILE] = profile
        if image:
            merged[KEY_IMAGE] = image
        if timeout_ms is not None:
            merged[KEY_TIMEOUT] = str(timeout_ms)
    else:
        merged = dict(existing or {})
    if has_cli:
        # 表单提交了 cliEntry 就按它整体覆盖：清空会把规范键与兼容简写一起删掉。
        merged.pop(KEY_CLI_ENTRY, None)
        merged.pop(KEY_CLI_ALIAS, None)
        if cli_raw:
            merged[KEY_CLI_ENTRY] = cli_raw
    try:
        parse_skill_runtime(merged)
        parse_cli_entry(merged)
    except SkillRuntimeError as exc:
        raise ApiError(
            "invalid_input",
            f"运行档声明不合法：{exc}",
            status_code=400,
            field_errors={"runtimeTimeoutMs": "invalid_value"},
        ) from exc
    except SkillCliError as exc:
        raise ApiError(
            "invalid_input",
            f"CLI 入口声明不合法：{exc}",
            status_code=400,
            field_errors={"cliEntry": "invalid_value"},
        ) from exc
    return merged
