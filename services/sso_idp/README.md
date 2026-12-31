# sso_idp —— 测试用 SSO IdP 服务（V4.38）

独立的 FastAPI 服务：给 admin 与 client 的 SSO 登录提供一条**真实**的
OpenID Connect 授权码流程（authorization code + PKCE S256），用来验证两边的
OIDC 接入能端到端跑通，而不是只依赖 `MOCK_SSO_ENABLED` 的模拟登录。

> 只用于测试 / 演示环境：口令固定且公开、状态全在内存里、签名密钥每次启动
> 重新生成。不要把它当成生产 IdP，也不要把端口暴露到不可信网络。

## 固定账户

| 账号 | 口令 | 用途 | ID Token 里的 `groups` |
| --- | --- | --- | --- |
| `user01` | `666666` | 客户端 SSO（普通用户） | `[]` |
| `admin` | `666666` | 管理端 SSO（管理员角色映射） | `["admin"]` |

管理端角色映射（`oauth_role_mapping`）需要把 `groups=admin` 映射到内置的
`admin` 角色；生产环境里由管理员在「权限管理 → 角色映射」里配置，测试环境
可用 `scripts/install_sso_idp_provider.py` 一键写入。
`user01` 走管理端登录会因为没有映射被拒（`admin_role_required`），这是预期行为。

## 端点

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 探活（Docker healthcheck） |
| GET | `/.well-known/openid-configuration` | OIDC discovery（issuer、三个端点、能力声明） |
| GET / POST | `/authorize` | 授权端点：登录页 → 校验账号口令 → 303 回跳 `redirect_uri?code=...&state=...` |
| POST | `/token` | 一次性 authorization code + PKCE → RS256 `id_token` |
| GET | `/jwks` | ID Token 验签公钥（JWKS） |

## 配置（环境变量）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `SSO_IDP_ISSUER` | `http://127.0.0.1:8007` | 后端容器访问本服务的地址；discovery 的 `issuer`，必须与 provider 配置的 `issuer` 完全一致 |
| `SSO_IDP_PUBLIC_BASE_URL` | 同 `SSO_IDP_ISSUER` | 浏览器可达的基地址；`authorization_endpoint` = 它 + `/authorize` |
| `SSO_IDP_CLIENT_ID` | `web-agent` | 唯一客户端的 client_id（admin 与 client 共用） |
| `SSO_IDP_CLIENT_SECRET` | `sso-secret` | 客户端密钥（支持 `client_secret_basic` 与 `client_secret_post`） |
| `SSO_IDP_ALLOWED_REDIRECT_URIS` | 空（全部拒绝） | 允许的回调地址，逗号分隔，**精确匹配** |
| `SSO_IDP_CODE_TTL_SECONDS` | `300` | authorization code 有效期 |
| `SSO_IDP_ID_TOKEN_TTL_SECONDS` | `3600` | ID Token 有效期 |

compose 里的形态：`issuer = http://sso-idp:8007`（容器网络），
`public = http://192.168.5.24:8007`（浏览器），回调白名单是
`http://192.168.5.24:8000/api/auth/oauth/sso-idp/callback`（client）与
`http://192.168.5.24:8001/admin/auth/oauth/sso-idp/callback`（admin）。

## 本地运行与测试

```bash
pip install -r services/sso_idp/requirements.txt
uvicorn services.sso_idp.app:app --host 0.0.0.0 --port 8007
python -m pytest tests/test_sso_idp.py -q
```

## 安全边界

- `redirect_uri` 必须命中白名单，**不在白名单时 400 且绝不重定向**；
- 只支持 `response_type=code` 与 PKCE `S256`（缺 nonce / 缺 challenge 直接 400）；
- authorization code 一次性、短 TTL；`code_verifier` 用常量时间比较；
- 客户端凭据错误 401 `invalid_client`；错误口令 401 并重新出表单；
- 不把 `password` 回填进表单；所有 HTML 插值都做转义。
