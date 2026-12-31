"""测试用 SSO IdP 服务（V4.38）。

独立进程：``uvicorn services.sso_idp.app:app --host 0.0.0.0 --port 8007``。
只用于验证 admin 与 client 的 OIDC SSO 登录（账户 ``user01`` / ``admin``，
口令均为 ``666666``）。详见 :mod:`services.sso_idp.app`。
"""
