import { beforeEach, describe, expect, it } from 'vitest';
import {
	clearDirty,
	isDirty,
	notifyDirtyChange,
	setDirty,
	setDirtyProbe
} from '../src/lib/dirty.svelte';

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

	it('notifyDirtyChange 只作重算信号，不改变脏判定结果', () => {
		expect(isDirty()).toBe(false);
		notifyDirtyChange();
		expect(isDirty()).toBe(false);
		setDirty(true);
		notifyDirtyChange();
		notifyDirtyChange();
		expect(isDirty()).toBe(true);
		setDirty(false);
		notifyDirtyChange();
		expect(isDirty()).toBe(false);
	});

	it('探针依赖外部可变状态时，通知前后读取都反映当前值', () => {
		// 模拟画布 `state.dirty`：探针是闭包，读的是实时的可变对象字段。
		const editor = { dirty: false };
		setDirtyProbe(() => editor.dirty);
		expect(isDirty()).toBe(false);
		editor.dirty = true;
		notifyDirtyChange(); // 画布翻转脏位后通知订阅者（徽标 / DirtyGuard）重算
		expect(isDirty()).toBe(true);
		editor.dirty = false;
		notifyDirtyChange();
		expect(isDirty()).toBe(false);
	});
});
