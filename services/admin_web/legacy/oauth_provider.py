"""退役的旧管理面 API（V4.11）。

供应商管理已经**全部**迁到独立 admin-web：

- ``GET  /admin/api/oauth-providers``
- ``POST /admin/api/oauth-providers``
- ``PUT  /admin/api/oauth-providers/{code}``
- ``POST /admin/api/oauth-providers/{code}/toggle``
- ``DELETE /admin/api/oauth-providers/{code}``

这些接口原本挂在**客户端服务**上（``/api/oauth-providers``），鉴权走的是
后台 Session + Casbin。这有两个问题：

1. **两边不独立**——客户端进程因此要读 ``admin_user`` / ``admin_session`` /
   ``casbin_rule`` / ``oauth_role_mapping`` / ``authz_policy_version`` 这些
   管理域表，于是数据库账号也没法把权限收干净；
2. **入口重复**——同一份能力在两套服务里各有一份，改动容易漏。

所以这里退役旧入口，统一返回 410，并指向 admin-web。管理面的读写能力
本身没有减少，只是换了入口。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.errors import GoneError

router = APIRouter(prefix="/api/oauth-providers", tags=["oauth-providers"])


def _gone() -> None:
    """统一返回稳定 410，提示改用独立 admin-web。"""
    raise GoneError(
        "供应商管理已迁到独立后台，请使用 /admin/api/oauth-providers"
    )


@router.api_route("", methods=["GET", "POST"])
async def retired_oauth_providers_root() -> None:
    """旧供应商列表与创建入口。"""
    _gone()


@router.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
)
async def retired_oauth_providers_path(path: str) -> None:
    """旧供应商详情、更新、启停与删除入口。"""
    _gone()
