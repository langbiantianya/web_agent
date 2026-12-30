"""管理面 JSON API —— 标准技能包导入与资源管理（V4.25）。

覆盖三件事：

1. **标准目录包**（<skill-name>/SKILL.md + scripts/ references/ assets/）能
   预览、能导入；预览不落库，导入默认落成草稿 + 停用；
2. **覆盖导入**：先留修订快照、资源整体替换；仍被智能体引用时保留它的
   发布 / 启用状态；
3. **资源上传 / 删除**：走同一套路径校验与大小上限，每次写入都重算指纹、
   自增版本并留快照。
"""

from __future__ import annotations

import io
import uuid
import zipfile

import httpx
import pytest

from app.repo.skill_repo import skill_repo
from services.admin_web.accounts import create_super_admin_session
from services.admin_web.db import AdminSessionLocal
from services.admin_web.notifications import DeliveryResult
from services.admin_web.registry import seed_registry
from services.admin_web.security import super_csrf_cookie_name, super_session_cookie_name

SKILL_MD = (
    "---\n"
    "name: {name}\n"
    "description: 演示技能\n"
    "license: Apache-2.0\n"
    "compatibility: web-agent 4.x\n"
    "metadata:\n"
    "  author: qa\n"
    "---\n"
    "\n"
    "# Demo\n\n按步骤做事。\n"
)


def _password_sender():
    async def send(*, username, email, phone, password):
        return DeliveryResult(email_status="sent", sms_status="skipped")

    return send


async def _client() -> httpx.AsyncClient:
    from services.admin_web.accounts import create_super_admin_account
    from services.admin_web.app import app as admin_asgi_app

    tag = uuid.uuid4().hex[:8]
    async with AdminSessionLocal() as db:
        await seed_registry(db)
        account, _ = await create_super_admin_account(
            db,
            username=f"imp_{tag}",
            email=f"imp-{tag}@example.com",
            phone=None,
            owner=False,
            password_sender=_password_sender(),
        )
        token, csrf = await create_super_admin_session(db, account)
        await db.commit()
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    client.cookies.set(super_session_cookie_name(), token)
    client.cookies.set(super_csrf_cookie_name(), csrf)
    return client


def _headers(client: httpx.AsyncClient) -> dict[str, str]:
    return {"x-csrf-token": client.cookies.get(super_csrf_cookie_name()) or ""}


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _standard_zip(name: str, *, extra: dict[str, bytes] | None = None) -> bytes:
    """一个标准 Agent Skills 目录包：<name>/SKILL.md + 三个可选目录。"""
    entries: dict[str, bytes] = {
        f"{name}/SKILL.md": SKILL_MD.replace("{name}", name).encode("utf-8"),
        f"{name}/references/guide.md": b"# Guide\n",
        f"{name}/scripts/run.py": b"print('hi')\n",
    }
    entries.update(extra or {})
    return _zip(entries)


async def test_preview_standard_package_does_not_persist() -> None:
    """预览返回 frontmatter / 资源清单 / 风险提示，但不落库。"""
    client = await _client()
    name = f"demo-{uuid.uuid4().hex[:8]}"
    try:
        response = await client.post(
            "/admin/api/skills/import/preview",
            headers=_headers(client),
            files={"file": ("demo.zip", _standard_zip(name), "application/zip")},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["package"]["code"] == name
        assert body["package"]["description"] == "演示技能"
        assert body["package"]["license"] == "Apache-2.0"
        assert body["package"]["compatibility"] == "web-agent 4.x"
        assert body["package"]["metadata"] == {"author": "qa"}
        assert body["package"]["sourceDir"] == name
        paths = [item["path"] for item in body["package"]["resources"]]
        assert paths == ["references/guide.md", "scripts/run.py"]
        assert body["conflict"] is None
        async with AdminSessionLocal() as db:
            assert await skill_repo.get_by_code(db, name, include_deleted=True) is None
    finally:
        await client.aclose()


async def test_import_creates_draft_with_resources() -> None:
    """导入默认落草稿 + 停用，资源写进去，留一条修订快照。"""
    client = await _client()
    name = f"imp-{uuid.uuid4().hex[:8]}"
    try:
        response = await client.post(
            "/admin/api/skills/import",
            headers=_headers(client),
            files={"file": ("demo.zip", _standard_zip(name), "application/zip")},
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["created"] is True
        item = body["item"]
        assert item["code"] == name
        assert item["status"] == "draft"
        assert item["enabled"] is False
        assert item["origin"] == "import"
        assert item["license"] == "Apache-2.0"
        assert [r["path"] for r in item["resources"]] == [
            "references/guide.md",
            "scripts/run.py",
        ]
        assert item["contentHash"]
        assert isinstance(body["warnings"], list)
        async with AdminSessionLocal() as db:
            row = await skill_repo.get_by_code(db, name)
            assert row is not None
            revisions = await skill_repo.list_revisions(db, row.id)
            assert len(revisions) == 1
        # 列表里也能看到（详情才带 resources）。
        listed = await client.get(f"/admin/api/skills?q={name}")
        assert listed.status_code == 200
        found = [row for row in listed.json()["items"] if row["code"] == name]
        assert found and "resources" not in found[0]
    finally:
        await client.aclose()


async def test_import_conflict_needs_overwrite_and_replaces_content() -> None:
    """撞码时先 409；带 overwrite=1 再导则整体替换并先留旧快照。"""
    client = await _client()
    name = f"ov-{uuid.uuid4().hex[:8]}"
    try:
        first = await client.post(
            "/admin/api/skills/import",
            headers=_headers(client),
            files={"file": ("demo.zip", _standard_zip(name), "application/zip")},
        )
        assert first.status_code == 201, first.text

        again = await client.post(
            "/admin/api/skills/import",
            headers=_headers(client),
            files={"file": ("demo.zip", _standard_zip(name), "application/zip")},
        )
        assert again.status_code == 409
        assert again.json()["code"] == "duplicate"

        preview = await client.post(
            "/admin/api/skills/import/preview",
            headers=_headers(client),
            files={"file": ("demo.zip", _standard_zip(name), "application/zip")},
        )
        assert preview.status_code == 200
        assert preview.json()["conflict"]["code"] == name

        replaced = await client.post(
            "/admin/api/skills/import",
            headers=_headers(client),
            data={"overwrite": "1"},
            files={
                "file": (
                    "demo.zip",
                    _standard_zip(name, extra={f"{name}/references/new.md": b"new"}),
                    "application/zip",
                )
            },
        )
        assert replaced.status_code == 200, replaced.text
        body = replaced.json()
        assert body["created"] is False
        item = body["item"]
        assert item["version"] == 2
        assert item["status"] == "draft"
        paths = [r["path"] for r in item["resources"]]
        assert "references/new.md" in paths
        async with AdminSessionLocal() as db:
            row = await skill_repo.get_by_code(db, name)
            assert row is not None
            revisions = await skill_repo.list_revisions(db, row.id)
            # 覆盖前的旧内容留在 v1 快照里。
            assert any(rev.version == 1 for rev in revisions)
    finally:
        await client.aclose()


async def test_import_overwrite_keeps_status_when_bound_to_agent() -> None:
    """仍被智能体引用时覆盖导入：内容换掉，但保留发布 / 启用状态。"""
    from app.repo.agent_repo import agent_repo

    client = await _client()
    name = f"bind-{uuid.uuid4().hex[:8]}"
    agent_code = f"agent-{uuid.uuid4().hex[:8]}"
    try:
        created = await client.post(
            "/admin/api/skills/import",
            headers=_headers(client),
            files={"file": ("demo.zip", _standard_zip(name), "application/zip")},
        )
        assert created.status_code == 201, created.text
        published = await client.put(
            f"/admin/api/skills/{name}",
            headers=_headers(client),
            json={
                "description": "演示技能",
                "body": "# Demo",
                "status": "published",
                "enabled": True,
            },
        )
        assert published.status_code == 200, published.text
        async with AdminSessionLocal() as db:
            await agent_repo.create(
                db,
                code=agent_code,
                name="Bound",
                description="",
                system_prompt="hi",
                model="m",
                llm_endpoint_code="",
                base_url="",
                api_key_cipher="",
                tools=[],
                skills=[name],
                enabled=1,
            )
            await db.commit()

        replaced = await client.post(
            "/admin/api/skills/import",
            headers=_headers(client),
            data={"overwrite": "1"},
            files={"file": ("demo.zip", _standard_zip(name), "application/zip")},
        )
        assert replaced.status_code == 200, replaced.text
        item = replaced.json()["item"]
        assert item["status"] == "published"
        assert item["enabled"] is True
    finally:
        async with AdminSessionLocal() as db:
            await agent_repo.delete(db, agent_code)
            await skill_repo.delete(db, name)
            await db.commit()
        await client.aclose()


@pytest.mark.parametrize(
    "blob",
    [
        b"not a zip at all",
        _zip({"references/guide.md": b"# no skill md"}),
        # 标准目录包：目录名必须等于 frontmatter 的 name。
        _zip(
            {
                "wrong-dir/SKILL.md": (
                    b"---\nname: right-name\ndescription: d\n---\nbody\n"
                )
            }
        ),
    ],
)
async def test_import_rejects_bad_package(blob: bytes) -> None:
    """不是 zip / 缺 SKILL.md / frontmatter 不合法 → 400 + invalid_skill_package。"""
    client = await _client()
    try:
        response = await client.post(
            "/admin/api/skills/import/preview",
            headers=_headers(client),
            files={"file": ("bad.zip", blob, "application/zip")},
        )
    finally:
        await client.aclose()
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_skill_package"


async def test_import_requires_csrf_header() -> None:
    """上传是写操作：缺 CSRF 头一律 403。"""
    client = await _client()
    name = f"csrf-{uuid.uuid4().hex[:8]}"
    try:
        response = await client.post(
            "/admin/api/skills/import",
            files={"file": ("demo.zip", _standard_zip(name), "application/zip")},
        )
    finally:
        await client.aclose()
    assert response.status_code == 403
    assert response.json()["code"] == "invalid_csrf"


async def test_upload_and_delete_resource() -> None:
    """资源上传 / 删除：重算指纹、自增版本、留快照。"""
    client = await _client()
    code = f"res-{uuid.uuid4().hex[:8]}"
    try:
        created = await client.post(
            "/admin/api/skills",
            headers=_headers(client),
            json={"code": code, "description": "带资源的技能", "body": "正文"},
        )
        assert created.status_code == 201, created.text
        before = created.json()["item"]

        uploaded = await client.post(
            f"/admin/api/skills/{code}/resources",
            headers=_headers(client),
            data={"path": "references/notes.md"},
            files={"file": ("notes.md", b"# Notes\n", "text/markdown")},
        )
        assert uploaded.status_code == 201, uploaded.text
        item = uploaded.json()["item"]
        assert [r["path"] for r in item["resources"]] == ["references/notes.md"]
        assert item["contentHash"] != before["contentHash"]
        assert item["version"] == before["version"] + 1

        bad_path = await client.post(
            f"/admin/api/skills/{code}/resources",
            headers=_headers(client),
            data={"path": "../etc/passwd"},
            files={"file": ("x", b"x", "text/plain")},
        )
        assert bad_path.status_code == 400
        assert bad_path.json()["code"] == "invalid_input"

        deleted = await client.delete(
            f"/admin/api/skills/{code}/resources?path=references%2Fnotes.md",
            headers=_headers(client),
        )
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["item"]["resources"] == []

        missing = await client.delete(
            f"/admin/api/skills/{code}/resources?path=references%2Fnotes.md",
            headers=_headers(client),
        )
        assert missing.status_code == 404
    finally:
        await client.aclose()


async def test_runtime_fields_round_trip_and_validate() -> None:
    """运行档三项写进 metadata；非法的组合 400 且字段级报错。"""
    client = await _client()
    code = f"rt-{uuid.uuid4().hex[:8]}"
    try:
        created = await client.post(
            "/admin/api/skills",
            headers=_headers(client),
            json={
                "code": code,
                "description": "隔离运行的技能",
                "body": "正文",
                "runtimeProfile": "isolated",
                "runtimeImage": "ml-py311",
                "runtimeTimeoutMs": "60000",
            },
        )
        assert created.status_code == 201, created.text
        item = created.json()["item"]
        assert item["runtime"] == {
            "profile": "isolated",
            "image": "ml-py311",
            "timeoutMs": 60000,
        }
        assert item["metadata"]["runtime-profile"] == "isolated"

        # fast 档不允许带镜像。
        rejected = await client.put(
            f"/admin/api/skills/{code}",
            headers=_headers(client),
            json={
                "description": "隔离运行的技能",
                "body": "正文",
                "status": "published",
                "enabled": True,
                "runtimeProfile": "fast",
                "runtimeImage": "ml-py311",
                "runtimeTimeoutMs": "",
            },
        )
        assert rejected.status_code == 400
        assert rejected.json()["code"] == "invalid_input"
        assert "runtimeImage" in rejected.json()["fieldErrors"]

        # 超时不是整数 → 字段级 int_parsing。
        not_int = await client.put(
            f"/admin/api/skills/{code}",
            headers=_headers(client),
            json={
                "description": "隔离运行的技能",
                "body": "正文",
                "status": "published",
                "enabled": True,
                "runtimeProfile": "isolated",
                "runtimeImage": "ml-py311",
                "runtimeTimeoutMs": "abc",
            },
        )
        assert not_int.status_code == 400
        assert not_int.json()["fieldErrors"].get("runtimeTimeoutMs") == "int_parsing"

        # 改回 fast（清空 image / timeout）：运行档回到默认。
        back = await client.put(
            f"/admin/api/skills/{code}",
            headers=_headers(client),
            json={
                "description": "隔离运行的技能",
                "body": "正文",
                "status": "published",
                "enabled": True,
                "runtimeProfile": "fast",
                "runtimeImage": "",
                "runtimeTimeoutMs": "",
            },
        )
        assert back.status_code == 200, back.text
        assert back.json()["item"]["runtime"] == {
            "profile": "fast",
            "image": "",
            "timeoutMs": None,
        }
        # 运行档的键只留 profile；image / timeout 清掉就是真清掉。
        assert back.json()["item"]["metadata"] == {"runtime-profile": "fast"}
    finally:
        await client.aclose()


async def test_cli_entry_round_trip_and_validate() -> None:
    """CLI 入口映射 metadata.cli-entry；保存校验、清空与运行档互不覆盖。"""
    client = await _client()
    code = f"cli-{uuid.uuid4().hex[:8]}"
    try:
        created = await client.post(
            "/admin/api/skills",
            headers=_headers(client),
            json={
                "code": code,
                "description": "带 CLI 的技能",
                "body": "正文",
                "cliEntry": "scripts/main.py",
            },
        )
        assert created.status_code == 201, created.text
        item = created.json()["item"]
        assert item["cliEntry"] == "scripts/main.py"
        assert item["metadata"] == {"cli-entry": "scripts/main.py"}

        # 只改运行档时保留已声明的 CLI 入口。
        runtime_only = await client.put(
            f"/admin/api/skills/{code}",
            headers=_headers(client),
            json={
                "description": "带 CLI 的技能",
                "body": "正文",
                "status": "published",
                "enabled": True,
                "runtimeProfile": "isolated",
                "runtimeImage": "ml-py311",
                "runtimeTimeoutMs": "60000",
            },
        )
        assert runtime_only.status_code == 200, runtime_only.text
        assert runtime_only.json()["item"]["cliEntry"] == "scripts/main.py"

        bad = await client.put(
            f"/admin/api/skills/{code}",
            headers=_headers(client),
            json={
                "description": "带 CLI 的技能",
                "body": "正文",
                "status": "published",
                "enabled": True,
                "runtimeProfile": "fast",
                "runtimeImage": "",
                "runtimeTimeoutMs": "",
                "cliEntry": "references/guide.md",
            },
        )
        assert bad.status_code == 400
        assert "cliEntry" in bad.json()["fieldErrors"]

        cleared = await client.put(
            f"/admin/api/skills/{code}",
            headers=_headers(client),
            json={
                "description": "带 CLI 的技能",
                "body": "正文",
                "status": "published",
                "enabled": True,
                "runtimeProfile": "fast",
                "runtimeImage": "",
                "runtimeTimeoutMs": "",
                "cliEntry": "",
            },
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["item"]["cliEntry"] == ""
        assert "cli-entry" not in cleared.json()["item"]["metadata"]
    finally:
        await client.aclose()


async def test_create_rejects_archived_code_with_409() -> None:
    """归档技能仍占着 code：再创建要 409，不能撞唯一约束变 500。"""
    client = await _client()
    code = f"arch-{uuid.uuid4().hex[:8]}"
    try:
        created = await client.post(
            "/admin/api/skills",
            headers=_headers(client),
            json={"code": code, "description": "会被归档", "body": "x"},
        )
        assert created.status_code == 201, created.text
        archived = await client.post(
            f"/admin/api/skills/{code}/archive", headers=_headers(client)
        )
        assert archived.status_code == 200, archived.text
        again = await client.post(
            "/admin/api/skills",
            headers=_headers(client),
            json={"code": code, "description": "同名再建", "body": "x"},
        )
        assert again.status_code == 409
        assert again.json()["code"] == "duplicate"
    finally:
        async with AdminSessionLocal() as db:
            await skill_repo.delete(db, code)
            await db.commit()
        await client.aclose()
