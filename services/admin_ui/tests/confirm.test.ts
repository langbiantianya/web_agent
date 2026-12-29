import { afterEach, describe, expect, it } from 'vitest';
import {
	askConfirm,
	handleDialogClose,
	markProgrammaticClose,
	pendingConfirm,
	resolveConfirm
} from '../src/lib/confirm.svelte';

afterEach(() => {
	// 清理遗留的待确认请求，避免单个用例失败影响后续用例。
	while (pendingConfirm.current) resolveConfirm(false);
});

describe('askConfirm', () => {
	it('resolveConfirm(true) 让 Promise 兑现为 true', async () => {
		const pending = askConfirm({ title: '删除 Agent', description: '不可撤销', confirmLabel: '删除' });
		expect(pendingConfirm.current?.title).toBe('删除 Agent');
		resolveConfirm(true);
		await expect(pending).resolves.toBe(true);
		expect(pendingConfirm.current).toBeNull();
	});

	it('resolveConfirm(false) 让 Promise 兑现为 false', async () => {
		const pending = askConfirm({
			title: '归档技能',
			description: '被引用的智能体会失效',
			confirmLabel: '归档'
		});
		resolveConfirm(false);
		await expect(pending).resolves.toBe(false);
		expect(pendingConfirm.current).toBeNull();
	});

	it('同时只保留一个待确认请求，排队请求依次得到兑现', async () => {
		const first = askConfirm({ title: 'A', description: 'a', confirmLabel: 'a' });
		const second = askConfirm({ title: 'B', description: 'b', confirmLabel: 'b' });
		expect(pendingConfirm.current?.title).toBe('A');

		resolveConfirm(true);
		expect(pendingConfirm.current?.title).toBe('B');
		await expect(first).resolves.toBe(true);

		resolveConfirm(false);
		await expect(second).resolves.toBe(false);
		expect(pendingConfirm.current).toBeNull();
	});

	it('程序化关闭 dialog 不会误取消队列里的下一个请求', async () => {
		const first = askConfirm({ title: 'A', description: 'a', confirmLabel: 'a' });
		const second = askConfirm({ title: 'B', description: 'b', confirmLabel: 'b' });

		resolveConfirm(true);
		expect(pendingConfirm.current?.title).toBe('B');

		// 模拟宿主 effect 主动 close() 后触发的 onclose：应被忽略，不取消 B。
		markProgrammaticClose();
		handleDialogClose();
		expect(pendingConfirm.current?.title).toBe('B');

		await expect(first).resolves.toBe(true);

		// 用户按 Esc 触发的 onclose：应取消当前请求 B。
		handleDialogClose();
		await expect(second).resolves.toBe(false);
		expect(pendingConfirm.current).toBeNull();
	});
});
