# 测试用 SSO IdP 镜像（V4.38）。
#
# 独立服务：提供 OIDC discovery / authorize / token / jwks，给 admin 与 client
# 的 SSO 登录做真实 OIDC 验证。只依赖 FastAPI + PyJWT（cryptography），不装
# web_agent 的编排、数据库与 studio 依赖。
#
# 与其它镜像一致：运行时锁定 Python 3.14、非 root、不把凭据打进镜像
# （issuer / client secret / 回调白名单都由 compose 的 environment 注入）。
FROM python:3.14-slim-bookworm

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=UTC

WORKDIR /app

COPY services/sso_idp/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -i "${PIP_INDEX_URL}" -r requirements.txt

RUN groupadd --system --gid 10001 ssoidp \
    && useradd --system --uid 10001 --gid ssoidp --home-dir /app ssoidp

COPY services/__init__.py ./services/__init__.py
COPY services/sso_idp/ ./services/sso_idp/

USER 10001:10001

EXPOSE 8007

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8007/health', timeout=4).status == 200 else 1)"]

CMD ["uvicorn", "services.sso_idp.app:app", "--host", "0.0.0.0", "--port", "8007"]
