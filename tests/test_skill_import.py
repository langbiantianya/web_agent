"""技能导入的防护（设计文档 §22.10）。"""

from __future__ import annotations

import io
import zipfile

import pytest

from app.core.skill_import import (
    SKILL_MD_NAME,
    SkillImportError,
    build_skill_md_zip,
    extract_zip_safely,
    parse_skill_package,
)


def _zip(entries: dict[str, bytes]) -> bytes:
    """做一个 zip。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_normal_zip_extracted():
    """正常条目原样取出。"""
    got = extract_zip_safely(_zip({"SKILL.md": b"x", "references/a.md": b"y"}))
    assert dict(got) == {"SKILL.md": b"x", "references/a.md": b"y"}


def test_zip_slip_rejected():
    """含 .. 的条目一律拒——这是 zip slip。"""
    with pytest.raises(SkillImportError):
        extract_zip_safely(_zip({"../../etc/passwd": b"x"}))


def test_absolute_path_rejected():
    """绝对路径一律拒。"""
    with pytest.raises(SkillImportError):
        extract_zip_safely(_zip({"/etc/passwd": b"x"}))


def test_symlink_entry_rejected():
    """符号链接条目一律拒。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("link")
        info.external_attr = (0o120777 << 16)  # 符号链接
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(SkillImportError):
        extract_zip_safely(buf.getvalue())


def test_zip_bomb_rejected():
    """解压后总量超限 → 拒。"""
    with pytest.raises(SkillImportError):
        extract_zip_safely(_zip({"big.bin": b"0" * (6 * 1024 * 1024)}))


def test_high_compression_ratio_rejected():
    """压缩比超限 → 在**解压之前**就拒掉。

    十万个相同的零字节压缩后只有几十 KB——不先判压缩比，光是解压就能把内存
    撑爆，那正是 zip bomb 的攻击面。
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb.bin", b"\x00" * (40 * 1024 * 1024))
    with pytest.raises(SkillImportError):
        extract_zip_safely(buf.getvalue())


def test_not_a_zip_rejected():
    """不是 zip → 明确报错，不是别的什么怪异常。"""
    with pytest.raises(SkillImportError):
        extract_zip_safely(b"this is not a zip")


def test_too_many_entries_rejected():
    """条目数超限 → 拒。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(2001):
            zf.writestr(f"f{i}.md", b"x")
    with pytest.raises(SkillImportError):
        extract_zip_safely(buf.getvalue())


def test_unicode_and_space_paths_accepted():
    """规范不限制文件名：中文、空格、括号都能进（V4.27 放开 ASCII 白名单）。"""
    entries = extract_zip_safely(_zip({"references/常见问题 说明 (v2).md": b"x"}))
    assert entries == [("references/常见问题 说明 (v2).md", b"x")]


def test_windows_reserved_chars_rejected():
    """Windows 保留字符、控制字符仍然拒——那是路径安全问题。"""
    for bad in ("references/a:b.md", "references/a?.md", "references/a\x01.md"):
        with pytest.raises(SkillImportError):
            extract_zip_safely(_zip({bad: b"x"}))


# ------------------------------------------------------------- 包组装


def test_parse_skill_package():
    """SKILL.md 在根目录，其余是资源。"""
    entries = extract_zip_safely(
        _zip(
            {
                SKILL_MD_NAME: "---\nname: demo\ndescription: 演示\n---\n正文\n".encode(),
                "references/a.md": "引用".encode(),
            }
        )
    )
    package = parse_skill_package(entries)
    assert package.frontmatter.name == "demo"
    assert package.body.strip() == "正文"
    assert package.resources == [("references/a.md", "引用".encode())]


def test_parse_skill_package_requires_skill_md():
    """缺 SKILL.md → 报错。"""
    with pytest.raises(SkillImportError):
        parse_skill_package([("references/a.md", b"x")])


def test_parse_skill_package_rejects_bad_frontmatter():
    """SKILL.md 坏了 → 报错，不猜。"""
    with pytest.raises(SkillImportError):
        parse_skill_package([(SKILL_MD_NAME, "# 没有 frontmatter\n".encode())])


# ------------------------------------------------------------- 导出


def test_build_zip_roundtrip():
    """导出再导入要能回来——导入导出必须对称。"""
    resources = [("references/a.md", "引用".encode()), ("assets/x.bin", b"\x00\x01")]
    data = build_skill_md_zip("---\nname: demo\ndescription: d\n---\n正文\n", resources)
    entries = extract_zip_safely(data)
    assert dict(entries)[SKILL_MD_NAME].startswith(b"---")
    package = parse_skill_package(entries)
    assert package.frontmatter.name == "demo"
    assert package.resources == resources


def test_build_zip_uses_standard_directory_layout():
    """带 name 导出 = 规范的标准技能目录包：<name>/SKILL.md + <name>/资源。"""
    resources = [("references/a.md", "引用".encode())]
    data = build_skill_md_zip(
        "---\nname: demo\ndescription: d\n---\n正文\n", resources, name="demo"
    )
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = sorted(zf.namelist())
    assert names == ["demo/SKILL.md", "demo/references/a.md"]
    package = parse_skill_package(extract_zip_safely(data))
    assert package.source_dir == "demo"
    assert package.resources == resources


# ------------------------------------------------- 标准目录包（V4.25）


def _skill_md(name: str, body: str = "正文", extra: str = "") -> bytes:
    return f"---\nname: {name}\ndescription: 演示\n{extra}---\n{body}\n".encode()


def test_standard_directory_package_normalized():
    """标准 Agent Skills 目录包：<name>/SKILL.md + scripts/ references/ assets/。"""
    entries = extract_zip_safely(
        _zip(
            {
                "pdf-tools/SKILL.md": _skill_md("pdf-tools"),
                "pdf-tools/scripts/run.py": b"print(1)",
                "pdf-tools/references/guide.md": b"# G",
                "pdf-tools/assets/logo.bin": b"\x00\x01",
            }
        )
    )
    package = parse_skill_package(entries)
    assert package.frontmatter.name == "pdf-tools"
    assert package.source_dir == "pdf-tools"
    assert package.body.strip() == "正文"
    assert dict(package.resources) == {
        "scripts/run.py": b"print(1)",
        "references/guide.md": b"# G",
        "assets/logo.bin": b"\x00\x01",
    }


def test_nested_directory_package_normalized():
    """整仓下载的 zip 外层还套着几层目录：按 SKILL.md 所在目录剥前缀。"""
    entries = extract_zip_safely(
        _zip(
            {
                "repo-main/skills/pdf-tools/SKILL.md": _skill_md("pdf-tools"),
                "repo-main/skills/pdf-tools/references/a.md": b"x",
            }
        )
    )
    package = parse_skill_package(entries)
    assert package.frontmatter.name == "pdf-tools"
    assert package.source_dir == "pdf-tools"
    assert package.resources == [("references/a.md", b"x")]


def test_directory_name_must_match_frontmatter_name():
    """规范要求目录名等于 name：不一致就拒，而不是悄悄改一个。"""
    entries = [("wrong-dir/SKILL.md", _skill_md("right-name"))]
    with pytest.raises(SkillImportError, match="不一致"):
        parse_skill_package(entries)


def test_multiple_skill_md_rejected():
    """一个包里出现两个 SKILL.md → 说不清哪个是技能，拒。"""
    entries = [("a/SKILL.md", _skill_md("a")), ("b/SKILL.md", _skill_md("b"))]
    with pytest.raises(SkillImportError, match="多个"):
        parse_skill_package(entries)


def test_files_outside_skill_directory_rejected():
    """技能目录之外还混着别的文件 → 拒（不把半个仓库当技能导进来）。"""
    entries = [
        ("pdf-tools/SKILL.md", _skill_md("pdf-tools")),
        ("README.md", b"repo readme"),
    ]
    with pytest.raises(SkillImportError, match="技能目录"):
        parse_skill_package(entries)


def test_macos_junk_ignored():
    """__MACOSX / .DS_Store / ._* 是打包垃圾，跳过而不是当资源。"""
    entries = extract_zip_safely(
        _zip(
            {
                "pdf-tools/SKILL.md": _skill_md("pdf-tools"),
                "pdf-tools/references/a.md": b"x",
                "__MACOSX/pdf-tools/._SKILL.md": b"junk",
                "pdf-tools/.DS_Store": b"junk",
                "pdf-tools/._references": b"junk",
            }
        )
    )
    package = parse_skill_package(entries)
    assert [path for path, _ in package.resources] == ["references/a.md"]


def test_duplicate_paths_rejected():
    """同一个路径出现两次：后一个会悄悄盖掉前一个，直接拒。"""
    entries = [
        ("SKILL.md", _skill_md("demo")),
        ("references/a.md", b"1"),
        ("references/a.md", b"2"),
    ]
    with pytest.raises(SkillImportError, match="重复"):
        parse_skill_package(entries)


def test_body_over_limit_rejected():
    """正文超过领域上限 → 导入期就拒（否则后面编辑保存反而存不回去）。"""
    entries = [("SKILL.md", _skill_md("demo", body="x" * 20_001))]
    with pytest.raises(SkillImportError, match="正文"):
        parse_skill_package(entries)


def test_lowercase_skill_md_accepted():
    """参考实现 find_skill_md 同时认 SKILL.md 与 skill.md（大小写不敏感文件系统）。"""
    entries = extract_zip_safely(
        _zip({"demo/skill.md": _skill_md("demo"), "demo/references/a.md": b"x"})
    )
    package = parse_skill_package(entries)
    assert package.frontmatter.name == "demo"
    assert package.source_dir == "demo"
    assert package.resources == [("references/a.md", b"x")]


def test_flat_package_still_supported():
    """平铺包（本项目导出的形状）继续支持：没有目录可对照，不判目录名。"""
    entries = extract_zip_safely(
        _zip({"SKILL.md": _skill_md("demo"), "references/a.md": b"x"})
    )
    package = parse_skill_package(entries)
    assert package.source_dir == ""
    assert package.resources == [("references/a.md", b"x")]
