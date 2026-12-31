#!/usr/bin/env python3
"""安装测试用 SSO IdP 的 OAuth 供应商与角色映射（V4.38）。

把「sso-idp」这个 OIDC 供应商（issuer / discovery / client 凭据 / 登录开关）
和「groups=admin → admin 角色」的映射写进管理端数据库，全部走管理面 JSON API，
可重复执行（幂等）：

- 供应商不存在 → 创建；已存在 → 用同样的配置更新（不传 ``code``，密文会被覆盖成新值）；
- 映射不存在 → 创建；已存在 → 若目标角色不同或已停用则更新。

用法::

    python scripts/install_sso_idp_provider.py \
        --admin-url http://127.0.0.1:8001 \
        --password <平台超级管理员密码> \
        [--issuer http://sso-idp:8007] [--client-secret sso-secret]

密码也可以放环境变量 ``ADMIN_PASSWORD``，避免留在命令行历史里。
"""

from __future__ import annotations

import argparse
import asyncio
import os
from typing import Any

import httpx

DEFAULT_CODE = "sso-idp"
DEFAULT_DISPLAY_NAME = "测试 SSO IdP"
DEFAULT_ISSUER = "http://sso-idp:8007"
DEFAULT_CLIENT_ID = "web-agent"
DEFAULT_CLIENT_SECRET = "sso-secret"
DEFAULT_ROLE_CLAIM = "groups"
DEFAULT_EXTERNAL_VALUE = "admin"
DEFAULT_ROLE_CODE = "admin"


class AdminApiError(RuntimeError):
    """管理面接口返回了非预期状态（登录失败 / 校验失败 / 权限不足）。"""


class AdminClient:
    """管理面 JSON API 的薄客户端：登录拿 CSRF、带令牌读写、把错误体带出来。"""

    def __init__(self, client: httpx.AsyncClient, *, base_url: str = "") -> None:
        """包住一个 httpx 异步客户端。"""
        self._client = client
        self._base_url = (base_url or str(client.base_url)).rstrip("/")

    async def login(self, username: str, password: str) -> None:
        """用平台超级管理员账号登录，并把 CSRF 令牌放进请求头。"""
        response = await self._client.post(
            "/admin/login/super-admin",
            data={"username": username, "password": password},
            headers={
                "Origin": self._base_url,
                "Referer": f"{self._base_url}/admin/login",
            },
        )
        if response.status_code not in (200, 303):
            raise AdminApiError(
                f"登录失败：HTTP {response.status_code} {response.text[:200]}"
            )
        for cookie in self._client.cookies.jar:
            if cookie.name.endswith(("super_admin_csrf", "admin_csrf")):
                self._client.headers["X-CSRF-Token"] = cookie.value
                self._client.headers["Origin"] = self._base_url
                self._client.headers["Referer"] = f"{self._base_url}/admin/"
                return
        raise AdminApiError("当前会话里没有 CSRF Cookie，无法调用写接口")

    async def get_json(self, path: str) -> dict[str, Any]:
        """GET 一个 JSON 资源；非 2xx 抛错。"""
        response = await self._client.get(path)
        self._ensure_ok(response, "GET", path)
        return response.json()

    async def send_json(
        self, method: str, path: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """发 JSON 写请求；非 2xx 把服务端的错误体（含 fieldErrors）带出来。"""
        response = await self._client.request(method, path, json=payload)
        self._ensure_ok(response, method, path)
        return response.json()

    @staticmethod
    def _ensure_ok(response: httpx.Response, method: str, path: str) -> None:
        """2xx 之外一律抛 :class:`AdminApiError`，并带上服务端错误体。"""
        if 200 <= response.status_code < 300:
            return
        raise AdminApiError(
            f"{method} {path} 失败：HTTP {response.status_code} {response.text[:500]}"
        )


def provider_payload(args: argparse.Namespace) -> dict[str, Any]:
    """按命令行参数拼出 OAuth 供应商的创建/更新请求体（camelCase）。"""
    issuer = args.issuer.rstrip("/")
    return {
        "code": args.code,
        "displayName": args.display_name,
        "issuer": issuer,
        "discoveryUrl": args.discovery_url or f"{issuer}/.well-known/openid-configuration",
        "clientId": args.client_id,
        "clientSecret": args.client_secret,
        "tokenAuthMethod": "client_secret_basic",
        "scopes": ["openid", "profile", "email"],
        "usernameClaim": "preferred_username",
        "roleClaim": args.role_claim,
        "roleClaimRequired": True,
        "roleSyncMaxAgeSeconds": 1800,
        "autoCreate": True,
        "clientLoginEnabled": True,
        "adminLoginEnabled": True,
        "enabled": True,
    }


async def ensure_provider(api: AdminClient, args: argparse.Namespace) -> None:
    """确保供应商存在且配置与参数一致（已存在则整体更新，不动 code）。"""
    listed = await api.get_json("/admin/api/oauth-providers")
    existing = next(
        (item for item in listed.get("items", []) if item.get("code") == args.code),
        None,
    )
    payload = provider_payload(args)
    if existing is None:
        await api.send_json("POST", "/admin/api/oauth-providers", payload)
        print(f"已创建 OAuth 供应商 {args.code}（issuer={args.issuer}）")
        return
    update = {key: value for key, value in payload.items() if key != "code"}
    await api.send_json("PUT", f"/admin/api/oauth-providers/{args.code}", update)
    print(f"已更新 OAuth 供应商 {args.code}（issuer={args.issuer}）")


async def ensure_mapping(api: AdminClient, args: argparse.Namespace) -> None:
    """确保「claim=外部值 → 内置角色」的映射存在且启用。"""
    listed = await api.get_json("/admin/api/access/mappings")
    provider = next(
        (item for item in listed.get("providers", []) if item.get("code") == args.code),
        None,
    )
    if provider is None:
        raise AdminApiError(
            f"供应商 {args.code} 未出现在 /admin/api/access/mappings 的 providers 列表里"
        )
    provider_id = provider["id"]
    existing = next(
        (
            item
            for item in listed.get("items", [])
            if item.get("providerId") == provider_id
            and item.get("claimName") == args.role_claim
            and item.get("externalValue") == args.external_value
        ),
        None,
    )
    if existing is None:
        await api.send_json(
            "POST",
            "/admin/api/access/mappings",
            {
                "providerId": provider_id,
                "claimName": args.role_claim,
                "externalValue": args.external_value,
                "roleCode": args.role_code,
            },
        )
        print(
            f"已创建角色映射 {args.role_claim}={args.external_value} → {args.role_code}"
        )
        return
    if existing.get("roleCode") == args.role_code and existing.get("enabled"):
        print(
            f"角色映射已存在且一致：{args.role_claim}={args.external_value} → {args.role_code}"
        )
        return
    await api.send_json(
        "PUT",
        f"/admin/api/access/mappings/{existing['id']}",
        {"roleCode": args.role_code, "enabled": True},
    )
    print(
        f"已更新角色映射 {args.role_claim}={args.external_value} → {args.role_code}"
    )


async def install(args: argparse.Namespace) -> int:
    """登录管理端 → 写供应商 → 写角色映射。"""
    async with httpx.AsyncClient(base_url=args.admin_url, timeout=30.0) as client:
        api = AdminClient(client, base_url=args.admin_url)
        await api.login(args.username, args.password)
        await ensure_provider(api, args)
        await ensure_mapping(api, args)
    print("完成：admin 与 client 的 SSO 登录现在可以使用 sso-idp 供应商。")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数（密码也可来自环境变量 ADMIN_PASSWORD）。"""
    parser = argparse.ArgumentParser(description="安装测试用 SSO IdP 的 OAuth 供应商与角色映射")
    parser.add_argument("--admin-url", default="http://127.0.0.1:8001")
    parser.add_argument("--username", default=os.environ.get("ADMIN_USERNAME", "superAdmin"))
    parser.add_argument("--password", default=os.environ.get("ADMIN_PASSWORD", ""))
    parser.add_argument("--code", default=DEFAULT_CODE)
    parser.add_argument("--display-name", default=DEFAULT_DISPLAY_NAME)
    parser.add_argument("--issuer", default=DEFAULT_ISSUER)
    parser.add_argument("--discovery-url", default="")
    parser.add_argument("--client-id", default=DEFAULT_CLIENT_ID)
    parser.add_argument("--client-secret", default=DEFAULT_CLIENT_SECRET)
    parser.add_argument("--role-claim", default=DEFAULT_ROLE_CLAIM)
    parser.add_argument("--external-value", default=DEFAULT_EXTERNAL_VALUE)
    parser.add_argument("--role-code", default=DEFAULT_ROLE_CODE)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    args = parse_args(argv)
    if not args.password:
        raise SystemExit("缺少管理员密码：请传 --password 或设置环境变量 ADMIN_PASSWORD")
    try:
        return asyncio.run(install(args))
    except AdminApiError as exc:
        print(f"安装失败：{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
