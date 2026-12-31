"""客户端与独立后台共用的 Casbin 策略加载和权限判断。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import sqlalchemy as sa
from casbin import Enforcer, Model
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.admin_control import AuthzPolicyVersion, CasbinRule

CASBIN_MODEL = """
[request_definition]
r = sub, obj, act

[policy_definition]
p = sub, obj, act

[role_definition]
g = _, _

[policy_effect]
e = some(where (p.eft == allow))

[matchers]
m = g(r.sub, p.sub) && (p.obj == "*" || keyMatch2(r.obj, p.obj)) && (p.act == "*" || r.act == p.act)
"""

#: 内置角色的最小权限集，每条是 ``(角色, 对象, 操作)``。
#:
#: 策略**不分域名**了：``p`` 规则只有三段（主体、对象、操作），没有域这一维，
#: 所以内置角色对全体管理员一律生效。
DEFAULT_POLICIES: tuple[tuple[str, str, str], ...] = (
    # OAuth 后台角色的最小权限。
    ("role:viewer", "admin", "read"),
    ("role:viewer", "workflow", "read"),
    ("role:viewer", "agent", "read"),
    ("role:viewer", "skill", "read"),
    ("role:viewer", "mcp", "read"),
    ("role:viewer", "llm", "read"),
    ("role:viewer", "audit", "read"),
    ("role:operator", "workflow", "write"),
    ("role:operator", "agent", "write"),
    ("role:operator", "skill", "write"),
    ("role:operator", "mcp", "refresh"),
    ("role:admin", "mcp", "write"),
    ("role:admin", "llm", "write"),
    ("role:admin", "admin_user", "read"),
    ("role:admin", "admin_ui", "read"),
    ("role:admin", "admin_ui", "manage"),
    # 权限管理页里「角色列表」组件（role_list）与「角色权限树」组件
    # （permission_tree）分别要 casbin.role_read / casbin.role_manage。
    # 内置 admin 少了这两条时，SSO 登录的 admin 进得去「权限管理」，
    # 但保存角色权限 / 建删角色 / 改继承全被组件可见性判成 404（V4.41）。
    ("role:admin", "casbin", "role_read"),
    ("role:admin", "casbin", "role_manage"),
    ("role:admin", "casbin", "mapping_manage"),
)

#: 内置角色的**初始**继承关系（子角色 → 父角色）。
#:
#: 继承是运行时数据：它以 Casbin ``g`` 规则（``role:子 → role:父``）落在
#: 数据库里，管理员可以通过 ``PUT /admin/api/access/roles/{code}/inheritance``
#: 随时增删。
#:
#: 这里只是「新库第一次初始化」时的播种清单（见 :meth:`CasbinService.seed_defaults`）。
#: **它不再是判定逻辑**：原先有一张写死的 ``ROLE_IMPLICATION`` 表，登录同步时
#: 把蕴含结果额外补写成用户直接持有的角色，导致管理员撤掉的继承在下一次
#: OAuth 登录时又复活（审查 I11）。现在继承只认数据库里的 ``g`` 规则。
DEFAULT_ROLE_INHERITANCE: tuple[tuple[str, str], ...] = (
    ("operator", "viewer"),
    ("admin", "operator"),
    ("admin", "viewer"),
)


@dataclass(frozen=True)
class RoleMappingRow:
    """Casbin g 规则的可读投影（不再带域名）。"""

    role: str


class CasbinService:
    """进程内内存 Enforcer + 数据库版本刷新。"""

    def __init__(self) -> None:
        """构造不连接同步数据库的 Casbin 模型。"""
        model = Model()
        model.load_model_from_text(CASBIN_MODEL)
        self._enforcer = Enforcer(model)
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
        self, db: AsyncSession, *, user_id: str, object_name: str, action: str
    ) -> bool:
        """检查某个 OAuth 管理员是否被允许对某个对象执行某个操作。"""
        await self.refresh(db)
        return bool(self._enforcer.enforce(f"user:{user_id}", object_name, action))

    async def replace_user_roles(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        role_codes: list[str],
    ) -> None:
        """原子替换用户直接持有的 Casbin 角色。

        只写**用户直接持有**的角色：角色之间的继承是数据库里的
        ``role:x → role:y`` ``g`` 规则（由权限管理接口维护），Casbin
        判定时会自己沿继承链展开。这里再补写父角色就等于用一份写死的
        继承表覆盖运行时的配置——管理员撤掉的继承会在下一次 OAuth 登录
        时复活（审查 I11）。
        """
        subject = f"user:{user_id}"
        direct_roles = set(role_codes)
        await db.execute(
            sa.delete(CasbinRule).where(
                CasbinRule.ptype == "g",
                CasbinRule.v0 == subject,
            )
        )
        for role in sorted(direct_roles):
            db.add(
                CasbinRule(
                    ptype="g",
                    v0=subject,
                    v1=f"role:{role}",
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
        self, db: AsyncSession, *, user_id: str
    ) -> list[RoleMappingRow]:
        """列出用户直接持有的 Casbin 角色。"""
        subject = f"user:{user_id}"
        rows = await db.scalars(
            sa.select(CasbinRule).where(
                CasbinRule.ptype == "g",
                CasbinRule.v0 == subject,
            )
        )
        return [
            RoleMappingRow(role=(row.v1 or "").removeprefix("role:")) for row in rows
        ]

    async def role_permissions(
        self, db: AsyncSession, *, role_code: str
    ) -> list[tuple[str, str]]:
        """列出某角色的权限（对象, 操作）。"""
        rows = await db.scalars(
            sa.select(CasbinRule).where(
                CasbinRule.ptype == "p",
                CasbinRule.v0 == f"role:{role_code}",
            )
        )
        return [(row.v1 or "", row.v2 or "") for row in rows]

    async def list_policies(self, db: AsyncSession) -> list[CasbinRule]:
        """返回全部 Casbin 规则（策略不再分域名，没有按域过滤这回事）。"""
        return list(
            await db.scalars(
                sa.select(CasbinRule).order_by(CasbinRule.ptype, CasbinRule.id)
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
        for subject, object_name, action in DEFAULT_POLICIES:
            db.add(
                CasbinRule(
                    ptype="p",
                    v0=subject,
                    v1=object_name,
                    v2=action,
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
                )
            )
        await db.commit()
        await self.refresh(db, force=True)


casbin_service = CasbinService()
