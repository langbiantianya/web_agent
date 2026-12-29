/**
 * 未保存徽标的结构契约（纯文本，node 环境无 DOM / 无 $effect 运行时）。
 *
 * 钉死三处约定，任一被改名或删掉都会在 `npm run test` 里直接失败：
 * 1. 根布局挂载 `<UnsavedBadge`（脏状态可见性靠它，读 isDirty()）；
 * 2. 画布页把编辑器 `state.dirty` 包成访问器，并在翻转时调用
 *    `notifyDirtyChange()`——否则徽标 / DirtyGuard 感知不到画布脏；
 * 3. i18n 两种语言都登记了 `common.unsaved` 键。
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const layout = readFileSync(join(root, 'src', 'routes', '+layout.svelte'), 'utf8');
const badge = readFileSync(
	join(root, 'src', 'lib', 'components', 'UnsavedBadge.svelte'),
	'utf8'
);
const canvas = readFileSync(
	join(root, 'src', 'routes', 'workflows', '[code]', '+page.svelte'),
	'utf8'
);
const i18n = readFileSync(join(root, 'src', 'lib', 'i18n.ts'), 'utf8');

describe('未保存徽标接线', () => {
	it('根布局导入并挂载 UnsavedBadge', () => {
		expect(layout).toContain("import UnsavedBadge from '../lib/components/UnsavedBadge.svelte'");
		expect(layout).toMatch(/<UnsavedBadge\b/);
	});

	it('徽标读取 isDirty() 并以 common.unsaved 呈现文案', () => {
		expect(badge).toContain('isDirty');
		expect(badge).toContain('common.unsaved');
		// 未脏时不渲染。
		expect(badge).toMatch(/\{#if\s+dirty\}/);
	});

	it('画布页把 state.dirty 包成访问器并在翻转时通知', () => {
		expect(canvas).toContain('notifyDirtyChange');
		expect(canvas).toMatch(/Object\.defineProperty\(\s*st\s*,\s*'dirty'/);
		// set 里仅在值真正变化时通知（避免每帧无谓 bump）。
		expect(canvas).toMatch(/if\s*\(\s*v\s*!==\s*dirtyValue\s*\)/);
	});

	it('common.unsaved 在中英词典都登记', () => {
		const hits = [...i18n.matchAll(/'common\.unsaved':/g)];
		expect(hits.length).toBeGreaterThanOrEqual(2);
	});
});
