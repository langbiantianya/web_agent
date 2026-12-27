"""客户端与独立后台共用的 Casbin 策略加载和权限判断。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import sqlalchemy as sa
from casbin import Enforcer, Model
from casbin.util import key_match2
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.admin_control import AuthzPolicyVersion, CasbinRule

CASBIN_MODEL = """
[request_definition]
r = sub, dom, obj, act

[policy_definition]
p = sub, dom, obj, act

[role_definition]
g = _, _, _

[policy_effect]
e = some(where (p.eft == allow))

[matchers]
m = g(r.sub, p.sub, r.dom) && (p.dom == "*" || keyMatch2(r.dom, p.dom)) && (p.obj == "*" || keyMatch2(r.obj, p.obj)) && (p.act == "*" || r.act == p.act)
"""

#: 角色定义（Casbin 的 p 规则与角色继承的 g 规则）统一存放的域名。
#: ``tenant:*`` 经 keyMatch2 匹配任意租户——内置角色一直用它，所以它对
#: 全部租户生效。V4.20 起权限管理不再让管理员选域名：**角色不分域名**，
#: 一律是全局角色（按租户划分角色定义的那套选项已删除）。
ROLE_DOMAIN = "tenant:*"


DEFAULT_POLICIES: tuple[tuple[str, ...], ...] = (
    # OAuth 后台角色的最小权限。
    ("role:viewer", "tenant:*", "admin", "read"),
    ("role:viewer", "tenant:*", "workflow", "read"),
    ("role:viewer", "tenant:*", "agent", "read"),
    ("role:viewer", "tenant:*", "skill", "read"),
    ("role:viewer", "tenant:*", "mcp", "read"),
    ("role:viewer", "tenant:*", "llm", "read"),
    ("role:viewer", "tenant:*", "audit", "read"),
    ("role:operator", "tenant:*", "workflow", "write"),
    ("role:operator", "tenant:*", "agent", "write"),
    ("role:operator", "tenant:*", "skill", "write"),
    ("role:operator", "tenant:*", "mcp", "refresh"),
    ("role:tenant_admin", "tenant:*", "mcp", "write"),
    ("role:tenant_admin", "tenant:*", "llm", "write"),
    ("role:tenant_admin", "tenant:*", "admin_user", "read"),
    ("role:tenant_admin", "tenant:*", "admin_ui", "read"),
    ("role:tenant_admin", "tenant:*", "admin_ui", "manage"),
    ("role:tenant_admin", "tenant:*", "casbin", "mapping_manage"),
)

#: 内置角色的**初始**继承关系（子角色 → 父角色）。
#:
#: 继承是运行时数据：它以 Casbin ``g`` 规则（``role:子 → role:父``，
#: 域 ``ROLE_DOMAIN``）落在数据库里，管理员可以通过
#: ``PUT /admin/api/access/roles/{code}/inheritance`` 随时增删。
#:
#: 这里只是「新库第一次初始化」时的播种清单（见 :meth:`CasbinService.seed_defaults`）。
#: **它不再是判定逻辑**：原先有一张写死的 ``ROLE_IMPLICATION`` 表，登录同步时
#: 把蕴含结果额外补写成用户直接持有的角色，导致管理员撤掉的继承在下一次
#: OAuth 登录时又复活（审查 I11）。现在继承只认数据库里的 ``g`` 规则。
DEFAULT_ROLE_INHERITANCE: tuple[tuple[str, str], ...] = (
    ("operator", "viewer"),
    ("tenant_admin", "operator"),
    ("tenant_admin", "viewer"),
)


@dataclass(frozen=True)
class RoleMappingRow:
    """Casbin g 规则的可读投影。"""

    role: str
    domain: str


class CasbinService:
    """进程内内存 Enforcer + 数据库版本刷新。"""

    def __init__(self) -> None:
        """构造不连接同步数据库的 Casbin 模型。"""
        model = Model()
        model.load_model_from_text(CASBIN_MODEL)
        self._enforcer = Enforcer(model)
        # p 规则已支持 tenant:*，角色继承的 g 规则也必须使用相同域名语义；
        # 否则全局角色可以继承父角色，但实际登录到 tenant:acme 时无法匹配。
        self._enforcer.add_named_domain_matching_func("g", key_match2)
        self._version = -1
        self._lock = asyncio.Lock()

    async def _db_version(self, db: AsyncSession) -> int:
        """读取全局 Casbin 策略版本。"""
        value = await db.scalar(
            sa.select(AuthzPolicyVersion.version).where(AuthzPolicyVersion.id == 1)
        )
        return int(value or 1)

    async def refresh(self, db: AsyncSession, *, force: bool = False) -> None:
        """从数据库刷新进程内 p/g 规则。"""
        version = await self._db_version(db)
        if not force and version == self._version:
            return
        async with self._lock:
            version = await self._db_version(db)
            if not force and version == self._version:
                return
            rows = list(
                await db.scalars(
                    sa.select(CasbinRule).order_by(CasbinRule.id.asc())
                )
            )
            self._enforcer.clear_policy()
            for row in rows:
                values = [
                    value
                    for value in (row.v0, row.v1, row.v2, row.v3, row.v4, row.v5)
                    if value is not None
                ]
                if row.ptype == "p":
                    self._enforcer.add_policy(*values)
                elif row.ptype == "g":
                    self._enforcer.add_grouping_policy(*values)
            # ``clear_policy()`` 只清空策略表，**不会重建角色图**——pycasbin 的
            # 角色管理器里还留着上一次载入的继承边。不重建的话，撤掉的继承
            # （删掉 role:x → role:y 的 g 规则后递增版本）在本进程内仍然生效，
            # 直到进程重启（审查 I11 的「立即生效」要求）。
            self._enforcer.build_role_links()
            self._version = version

    async def can(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        tenant_id: str,
        object_name: str,
        action: str,
    ) -> bool:
        """检查租户或全局域是否允许某个 OAuth 管理员操作。"""
        await self.refresh(db)
        subject = f"user:{user_id}"
        local_domain = f"tenant:{tenant_id}"
        if self._enforcer.enforce(subject, local_domain, object_name, action):
            return True
        return bool(
            self._enforcer.enforce(subject, "*", object_name, action)
        )

    async def replace_user_roles(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        tenant_id: str,
        role_codes: list[str],
    ) -> None:
        """原子替换用户在单个租户域的 Casbin g 规则。

        只写**用户直接持有**的角色：角色之间的继承是数据库里的
        ``role:x → role:y`` ``g`` 规则（由权限管理接口维护），Casbin
        判定时会自己沿继承链展开。这里再补写父角色就等于用一份写死的
        继承表覆盖运行时的配置——管理员撤掉的继承会在下一次 OAuth 登录
        时复活（审查 I11）。
        """
        subject = f"user:{user_id}"
        domain = f"tenant:{tenant_id}"
        direct_roles = set(role_codes)
        await db.execute(
            sa.delete(CasbinRule).where(
                CasbinRule.ptype == "g",
                CasbinRule.v0 == subject,
                CasbinRule.v2 == domain,
            )
        )
        for role in sorted(direct_roles):
            db.add(
                CasbinRule(
                    ptype="g",
                    v0=subject,
                    v1=f"role:{role}",
                    v2=domain,
                )
            )
        await self.bump_version(db)
        await db.flush()

    async def bump_version(self, db: AsyncSession) -> int:
        """递增策略版本并返回新版本。"""
        await db.execute(
            sa.update(AuthzPolicyVersion)
            .where(AuthzPolicyVersion.id == 1)
            .values(version=AuthzPolicyVersion.version + 1)
        )
        version = await self._db_version(db)
        await db.flush()
        return version

    async def role_rows(
        self, db: AsyncSession, *, user_id: str, tenant_id: str
    ) -> list[RoleMappingRow]:
        """列出用户在某租户的 Casbin role 与 domain。"""
        subject = f"user:{user_id}"
        rows = await db.scalars(
            sa.select(CasbinRule).where(
                CasbinRule.ptype == "g",
                CasbinRule.v0 == subject,
                sa.or_(
                    CasbinRule.v2 == f"tenant:{tenant_id}",
                    CasbinRule.v2 == "*",
                ),
            )
        )
        return [
            RoleMappingRow(role=(row.v1 or "").removeprefix("role:"), domain=row.v2 or "")
            for row in rows
        ]

    async def role_permissions(
        self, db: AsyncSession, *, role_code: str, tenant_id: str
    ) -> list[tuple[str, str]]:
        """列出某角色在租户或全局域的权限。"""
        rows = await db.scalars(
            sa.select(CasbinRule).where(
                CasbinRule.ptype == "p",
                CasbinRule.v0 == f"role:{role_code}",
                sa.or_(
                    CasbinRule.v1 == f"tenant:{tenant_id}",
                    CasbinRule.v1 == "tenant:*",
                    CasbinRule.v1 == "*",
                ),
            )
        )
        return [(row.v2 or "", row.v3 or "") for row in rows]

    async def list_policies(
        self,
        db: AsyncSession,
        *,
        tenant_id: str | None = None,
    ) -> list[CasbinRule]:
        """返回全部或指定租户可见的 Casbin 规则。"""
        statement = sa.select(CasbinRule)
        if tenant_id:
            domain = f"tenant:{tenant_id}"
            statement = statement.where(
                sa.or_(
                    sa.and_(
                        CasbinRule.ptype == "p",
                        CasbinRule.v1.in_((domain, "tenant:*", "*")),
                    ),
                    sa.and_(
                        CasbinRule.ptype == "g",
                        CasbinRule.v2.in_((domain, "*")),
                    ),
                )
            )
        return list(
            await db.scalars(
                statement.order_by(CasbinRule.ptype, CasbinRule.id)
            )
        )

    async def seed_defaults(self, db: AsyncSession) -> None:
        """初始化版本行、内置角色 policy 与默认角色继承，重复执行安全。"""
        if await db.scalar(sa.select(AuthzPolicyVersion.id)) is None:
            db.add(AuthzPolicyVersion(id=1, version=1))
            await db.flush()
        existing = await db.scalar(sa.select(sa.func.count()).select_from(CasbinRule))
        if existing:
            return
        for index, policy in enumerate(DEFAULT_POLICIES, start=1):
            values = list(policy)
            db.add(
                CasbinRule(
                    ptype="p",
                    v0=values[0],
                    v1=values[1],
                    v2=values[2],
                    v3=values[3],
                )
            )
        # 默认角色继承同样只在新库首次播种时写入；已存在的库里由管理员
        # 通过权限管理接口维护，启动流程不再覆盖（见 DEFAULT_ROLE_INHERITANCE）。
        for child, parent in DEFAULT_ROLE_INHERITANCE:
            db.add(
                CasbinRule(
                    ptype="g",
                    v0=f"role:{child}",
                    v1=f"role:{parent}",
                    v2=ROLE_DOMAIN,
                )
            )
        await db.commit()
        await self.refresh(db, force=True)


casbin_service = CasbinService()
