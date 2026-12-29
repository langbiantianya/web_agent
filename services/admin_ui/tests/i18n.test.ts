import { describe, expect, it } from 'vitest';
import {
	DEFAULT_LOCALE,
	DICTIONARIES,
	LOCALES,
	errorText,
	groupTitle,
	type MessageKey,
	normalizeLocale,
	pageTitle,
	probeErrorText,
	t
} from '#lib/i18n';

describe('normalizeLocale', () => {
	it('把中文的各种写法归一到 zh-CN', () => {
		expect(normalizeLocale('zh')).toBe('zh-CN');
		expect(normalizeLocale('zh-CN')).toBe('zh-CN');
		expect(normalizeLocale('zh-Hans-CN')).toBe('zh-CN');
	});

	it('其它语言落到默认语言', () => {
		expect(normalizeLocale('en-US')).toBe(DEFAULT_LOCALE);
		expect(normalizeLocale(null)).toBe(DEFAULT_LOCALE);
		expect(normalizeLocale('')).toBe(DEFAULT_LOCALE);
	});
});

describe('词典', () => {
	it('每种语言的键集合完全一致', () => {
		// 漏翻在这里就会炸：两种语言各写一遍，少一个键就会对不上。
		const [first, ...rest] = LOCALES;
		const expected = Object.keys(DICTIONARIES[first]).sort();
		for (const locale of rest) {
			expect(Object.keys(DICTIONARIES[locale]).sort()).toEqual(expected);
		}
		expect(expected.length).toBeGreaterThan(0);
	});

	it('中文与英文都能取到文案', () => {
		expect(t('en', 'nav.agents')).toBe('Agents');
		expect(t('zh-CN', 'nav.agents')).toBe('智能体');
	});
});

describe('导航标题', () => {
	it('页面 code 能翻译', () => {
		expect(pageTitle('zh-CN', 'agents', 'Agents')).toBe('智能体');
	});

	it('未登记的 code 退回服务端标题', () => {
		expect(pageTitle('zh-CN', 'unknown_code', 'Fallback')).toBe('Fallback');
	});

	it('分组标题能翻译', () => {
		expect(groupTitle('zh-CN', 'Resources', 'Resources')).toBe('资源');
	});
});

describe('探测错误分类', () => {
	it('已知分类按当前语言给出本地化说明', () => {
		expect(probeErrorText('zh-CN', 'http_401')).toContain('API 密钥被拒绝');
		expect(probeErrorText('en', 'http_401')).toContain('API key was rejected');
		expect(probeErrorText('zh-CN', 'network')).toContain('连不上端点');
	});

	it('未知的 http_<status> 走通用词条并带上状态码', () => {
		expect(probeErrorText('en', 'http_418')).toContain('418');
		expect(probeErrorText('zh-CN', 'http_418')).toContain('HTTP 418');
	});

	it('认不出的分类退回服务端原文，再不行才用「探测失败」', () => {
		expect(probeErrorText('en', 'something_new', 'raw detail')).toBe('raw detail');
		expect(probeErrorText('zh-CN', 'something_new')).toBe('探测失败。');
		expect(probeErrorText('en', undefined)).toBe('The probe failed.');
	});
});

describe('管理面错误词典 errorText', () => {
	it('已知机器码按当前语言出文案，中英不混排', () => {
		expect(errorText('zh-CN', 'duplicate')).toContain('编码');
		expect(errorText('en', 'duplicate')).toContain('code');
		expect(errorText('zh-CN', 'invalid_csrf')).toContain('会话');
		expect(errorText('en', 'invalid_csrf')).not.toMatch(/[\u4e00-\u9fff]/);
	});

	it('字段级码同样命中词典', () => {
		expect(errorText('zh-CN', 'agent_not_enabled')).toContain('智能体');
		expect(errorText('en', 'base_url_required')).toContain('base URL');
		expect(errorText('zh-CN', 'required')).toBe('此字段为必填项。');
	});

	it('未登记的机器码走通用兜底并带上码号（不再贴服务端中文）', () => {
		const text = errorText('en', 'brand_new_code');
		expect(text).toContain('brand new code');
		// 关键：兜底也不能把中文塞进英文界面。
		expect(text).not.toMatch(/[\u4e00-\u9fff]/);
	});

	it('非机器码（旧服务端自然语言）原样返回，可用 fallback 覆盖', () => {
		expect(errorText('zh-CN', '工作流不存在')).toBe('工作流不存在');
		expect(errorText('en', '', 'Server said no')).toBe('Server said no');
	});

	it('每个 API_ERROR 码都能在两种语言渲染（无漏翻）', () => {
		const codes = [
			'unauthorized',
			'invalid_origin',
			'invalid_csrf',
			'not_found',
			'invalid_json',
			'invalid_input',
			'duplicate',
			'missing',
			'forbidden',
			'in_use',
			'agent_in_use',
			'endpoint_in_use',
			'tool_in_use',
			'mcp_tools_in_use',
			'tool_unavailable',
			'workflow_in_use',
			'required',
			'base_url_required',
			'llm_endpoint_required',
			'agent_not_enabled',
			'template_not_found',
			'critical_page_locked',
			'invalid_type',
			'invalid_value',
			'url_required',
			'command_required',
			'timeout_invalid',
			'stdio_start_failed',
			'http_url_invalid',
			'connection_invalid',
			'invalid_llm_endpoint',
			'llm_model_required',
			'invalid_skill_binding',
			'invalid_tool_binding',
			'invalid_response_format',
			'invalid_response_schema',
			'invalid_workflow_binding'
		];
		for (const code of codes) {
			// 命中词典：输出必须等于两种语言的词典条目，而不是通用兜底。
			expect(errorText('en', code)).toBe(DICTIONARIES.en[`err.${code}` as MessageKey]);
			expect(errorText('zh-CN', code)).toBe(DICTIONARIES['zh-CN'][`err.${code}` as MessageKey]);
			// 英文界面不得混入中文。
			expect(errorText('en', code)).not.toMatch(/[\u4e00-\u9fff]/);
		}
	});
});
