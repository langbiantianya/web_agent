import { describe, expect, it } from 'vitest';
import { shouldResetRoleDraft, shouldResetBindingDraft } from '#lib/access-draft';

describe('权限页草稿隔离', () => {
	it('切到 bindings 标签时不重置角色草稿', () => {
		expect(shouldResetRoleDraft({ tab: 'bindings', selectedCode: 'viewer', lastCode: 'viewer' })).toBe(false);
	});

	it('选中角色变化时重置角色草稿', () => {
		expect(shouldResetRoleDraft({ tab: 'roles', selectedCode: 'operator', lastCode: 'viewer' })).toBe(true);
	});

	it('保存角色（数据刷新）不重置 bindings 草稿', () => {
		expect(shouldResetBindingDraft({ tab: 'roles', payloadVersion: 2, lastVersion: 1 })).toBe(false);
	});

	it('在 bindings 标签下数据刷新才重置', () => {
		expect(shouldResetBindingDraft({ tab: 'bindings', payloadVersion: 2, lastVersion: 1 })).toBe(true);
	});
});
