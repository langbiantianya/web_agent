/**
 * 画布脚本 ↔ Svelte 模板的 DOM 契约。
 *
 * `static/workflow-editor.js` 是一个不经过 Svelte 编译的普通脚本：它靠
 * `document.getElementById(...)` 和几个类选择器去抓模板里的元素。模板改名或
 * 删元素时，脚本不会在构建期报错，而是运行时 `null.xxx` 静默炸掉——所以这
 * 里把两边的约定钉死：脚本查的每个 id / 选择器，模板里都必须有。
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const script = readFileSync(join(root, 'static', 'workflow-editor.js'), 'utf8');
const page = readFileSync(
	join(root, 'src', 'routes', 'workflows', '[code]', '+page.svelte'),
	'utf8'
);

/** 脚本里所有字面量 getElementById('...') 的 id。 */
function scriptIds(): string[] {
	const ids = new Set<string>();
	for (const match of script.matchAll(/getElementById\(\s*['"`]([^'"`]+)['"`]\s*\)/g)) {
		ids.add(match[1]);
	}
	return [...ids].sort();
}

/** 模板里所有静态 id="..."。 */
function templateIds(): Set<string> {
	return new Set([...page.matchAll(/\bid="([^"]+)"/g)].map((match) => match[1]));
}

describe('workflow-editor.js ↔ workflows/[code]/+page.svelte', () => {
	it('脚本 getElementById 的每个 id 在模板里都存在', () => {
		const ids = scriptIds();
		const present = templateIds();
		// 兜底：正则失效时别让这条断言变成空转。
		expect(ids.length).toBeGreaterThanOrEqual(10);
		const missing = ids.filter((id) => !present.has(id));
		expect(missing).toEqual([]);
	});

	it('脚本依赖的类选择器在模板里存在', () => {
		for (const selector of ['.workflow-editor-save-form', '.workflow-palette-item']) {
			expect(script).toContain(selector);
			// 模板里 class="... workflow-palette-item" / class="workflow-editor-save-form ..."
			expect(page).toContain(selector.slice(1));
		}
	});

	it('保存表单与隐藏 definition 字段仍在模板里（无 JS 回退也靠它们提交）', () => {
		expect(page).toMatch(/<form[^>]*class="workflow-editor-save-form"/);
		expect(page).toMatch(/<input[^>]*id="workflow-editor-definition"/s);
		// 脚本不再引用已经删除的 Python 页面写入路由。
		expect(script).not.toContain('workflows_write');
	});
});
