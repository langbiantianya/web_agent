import { describe, expect, it } from 'vitest';
import { LLM_PRESETS, applyLlmPreset, findLlmPreset } from '#lib/llm-presets';

describe('LLM 服务商预设', () => {
	it('内置 DeepSeek 与阿里百炼两条 OpenAI 兼容预设', () => {
		expect(LLM_PRESETS.map((item) => item.value)).toEqual(['deepseek', 'bailian']);
		const deepseek = findLlmPreset('deepseek');
		expect(deepseek?.baseUrl).toBe('https://api.deepseek.com/v1');
		const bailian = findLlmPreset('bailian');
		expect(bailian?.baseUrl).toBe('https://dashscope.aliyuncs.com/compatible-mode/v1');
	});

	it('预设里没有 API Key（凭据不能打进镜像）', () => {
		for (const preset of LLM_PRESETS) {
			expect(Object.keys(preset)).not.toContain('apiKey');
			expect(JSON.stringify(preset)).not.toMatch(/sk-/);
		}
	});

	it('applyLlmPreset 只填编码 / 名称 / 接口地址', () => {
		const next = applyLlmPreset(
			{ code: 'old', name: 'Old', baseUrl: 'https://old.example' },
			'deepseek'
		);
		expect(next).toEqual({
			code: 'deepseek',
			name: 'DeepSeek',
			baseUrl: 'https://api.deepseek.com/v1'
		});
	});

	it('未知或空选项原样返回', () => {
		const current = { code: 'c', name: 'n', baseUrl: 'https://x.example' };
		expect(applyLlmPreset(current, '')).toEqual(current);
		expect(applyLlmPreset(current, 'nope')).toEqual(current);
	});
});
