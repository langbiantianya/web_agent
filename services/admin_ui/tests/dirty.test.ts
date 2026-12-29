import { beforeEach, describe, expect, it } from 'vitest';
import { clearDirty, isDirty, setDirty, setDirtyProbe } from '../src/lib/dirty.svelte';

describe('脏状态', () => {
	beforeEach(() => {
		setDirty(false);
		setDirtyProbe(null);
	});

	it('默认不脏', () => {
		expect(isDirty()).toBe(false);
	});

	it('setDirty(true) 后为脏', () => {
		setDirty(true);
		expect(isDirty()).toBe(true);
	});

	it('外部探针为真时也为脏', () => {
		setDirtyProbe(() => true);
		expect(isDirty()).toBe(true);
	});

	it('setDirty(false) 且探针为假时恢复干净', () => {
		setDirty(true);
		setDirtyProbe(() => false);
		setDirty(false);
		expect(isDirty()).toBe(false);
	});

	it('clearDirty 会清掉标志与外部探针（确认放弃后不再拦截）', () => {
		setDirty(true);
		setDirtyProbe(() => true);
		expect(isDirty()).toBe(true);
		clearDirty();
		expect(isDirty()).toBe(false);
	});
});
