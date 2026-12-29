import { beforeEach, describe, expect, it } from 'vitest';
import { dismissToast, pushToast, toasts } from '../src/lib/toast.svelte';

describe('toast 栈', () => {
	beforeEach(() => {
		for (const item of [...toasts.items]) dismissToast(item.id);
	});

	it('push 后进入列表，dismiss 后移除', () => {
		const id = pushToast({ kind: 'success', message: '已保存' });
		expect(toasts.items.map((t) => t.id)).toContain(id);
		dismissToast(id);
		expect(toasts.items.map((t) => t.id)).not.toContain(id);
	});

	it('默认 kind 为 info、timeout 为 6000', () => {
		pushToast({ message: '提示' });
		const last = toasts.items.at(-1)!;
		expect(last.kind).toBe('info');
		expect(last.timeout).toBe(6000);
	});

	it('timeout 为 0 时不自动消失', () => {
		const id = pushToast({ message: '常驻', timeout: 0 });
		expect(toasts.items.find((t) => t.id === id)?.timeout).toBe(0);
	});
});
