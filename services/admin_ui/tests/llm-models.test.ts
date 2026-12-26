import { describe, expect, it } from 'vitest';
import { defaultModelAfterFetch, mergeProbeModels, modelOptions } from '#lib/llm-models';

describe('默认模型选项', () => {
	it('下拉选项 = 获取到的模型（去重排序）', () => {
		expect(modelOptions(['b', ' a ', 'b', ''], '')).toEqual(['a', 'b']);
	});

	it('当前值不在列表里时补在最前面，不丢管理员手填的模型名', () => {
		expect(modelOptions(['a', 'b'], 'custom-model')).toEqual(['custom-model', 'a', 'b']);
		expect(modelOptions(['a', 'b'], 'a')).toEqual(['a', 'b']);
	});

	it('获取列表后：空的默认选第一个，已填的保持不动', () => {
		expect(defaultModelAfterFetch(['a', 'b'], '')).toBe('a');
		expect(defaultModelAfterFetch(['a', 'b'], '  ')).toBe('a');
		expect(defaultModelAfterFetch(['a', 'b'], 'b')).toBe('b');
		expect(defaultModelAfterFetch(['a', 'b'], 'custom-model')).toBe('custom-model');
		expect(defaultModelAfterFetch([], '')).toBe('');
	});

	it('探测失败时：models 模式清空旧列表，test 模式保留', () => {
		expect(mergeProbeModels('models', ['old'], [])).toEqual([]);
		expect(mergeProbeModels('models', ['old'], ['new'])).toEqual(['new']);
		expect(mergeProbeModels('test', ['old'], [])).toEqual(['old']);
		expect(mergeProbeModels('test', ['old'], ['new'])).toEqual(['new']);
	});
});
