import asyncio
import sqlalchemy as sa
from app.config.db import engine

SQL = """
select c.relname,
       pg_get_userbyid(c.relowner) as owner,
       coalesce(array_to_string(c.relacl, ' | '), '(null acl)') as acl
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public' and c.relkind = 'r'
  and c.relname in ('super_admin_account', 'super_admin_password_reset',
                    'admin_audit_event', 'conversation_owner_event', 'casbin_rule')
order by c.relname
"""

async def main():
    async with engine.begin() as c:
        for row in (await c.execute(sa.text(SQL))).all():
            print(" | ".join(str(x) for x in row))

asyncio.run(main())