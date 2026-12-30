---
name: short-story-typesetter
description: 把短篇小说定稿排版为规范的 Markdown 文件：生成 YAML frontmatter（标题、作者、日期、字数、摘要）、一级标题、可选目录与统一段落格式。当审校后的定稿需要输出成 Markdown 文件时使用。
license: MIT
compatibility: web-agent 4.x
metadata:
  version: "1.0.0"
  runtime-profile: fast
allowed-tools: Read Bash(python3:*)
---

# 短篇小说 Markdown 排版

把审校后的定稿正文排版成一份**规范的 Markdown 文件内容**：YAML frontmatter + 一级标题 + 正文（+ 可选目录）。

## 何时使用

上游已经给出审校定稿（`final_story`），需要把定稿整理成可直接保存的 `.md` 文件内容时。

## 用法

1. 把**定稿正文**通过 `stdin` 传给脚本（不要把正文塞进 `args`）。
2. 用 `args` 传可选的元信息：

| 参数 | 说明 |
| --- | --- |
| `--title` | 小说标题；省略时取正文里第一个 `# 标题`，都没有则用「未命名短篇」 |
| `--author` | 作者署名，默认「短篇小说工作流」；传空串表示不写署名 |
| `--summary` | 一句话摘要；省略时取正文第一段的前 60 个字 |
| `--toc` | 正文有多个 `##` 小节时，在标题后生成「目录」 |
| `--date` | 文件日期（`YYYY-MM-DD`），默认当天 |

脚本相对路径是 `scripts/format_markdown.py`，用 `skill_exec` 调用，例如：

```json
{
  "skill": "short-story-typesetter",
  "script": "scripts/format_markdown.py",
  "args": ["--title", "夜航", "--author", "短篇小说工作流", "--toc"],
  "stdin": "<审校后的定稿正文>"
}
```

## 输出

`stdout` 就是排版好的 Markdown 文件全文（含 `---` frontmatter 围栏）。把它**原样**作为最终回答输出，不要再改写、摘要或省略内容。
