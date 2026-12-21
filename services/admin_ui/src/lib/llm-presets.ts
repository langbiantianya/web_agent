/**
 * LLM 服务商接入预设。
 *
 * 只收录官方提供 OpenAI 兼容端点（``/v1/chat/completions``）的服务商，地址取
 * 各家文档里的「兼容模式」入口；同一服务商国内/国际站地址不同，这里取国内站，
 * 国际站可在创建后按行编辑修改。
 *
 * ``code`` / ``name`` / ``baseUrl`` 是**无需保密**的默认值，可以写进代码；
 * API Key 不在预设里，否则等于把凭据打进镜像。
 */

/** 一条内置的 OpenAI 兼容接入预设。 */
export interface LlmPreset {
	value: string;
	label: string;
	code: string;
	name: string;
	baseUrl: string;
}

/** 内置预设表。 */
export const LLM_PRESETS: readonly LlmPreset[] = [
	{
		value: 'deepseek',
		label: 'DeepSeek (api.deepseek.com)',
		code: 'deepseek',
		name: 'DeepSeek',
		baseUrl: 'https://api.deepseek.com/v1'
	},
	{
		value: 'bailian',
		label: 'Alibaba Bailian (DashScope)',
		code: 'bailian',
		name: 'Alibaba Bailian',
		baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1'
	}
];

/** 预设会填的三格创建表单字段（**不含** API Key 与模型）。 */
export interface LlmPresetFields {
	code: string;
	name: string;
	baseUrl: string;
}

/** 按 value 找预设；找不到返回 undefined。 */
export function findLlmPreset(value: string): LlmPreset | undefined {
	return LLM_PRESETS.find((item) => item.value === value);
}

/**
 * 把选中的预设写进创建表单的三格字段。
 *
 * 未知/空选项原样返回 ``current``；命中时只覆盖 ``code`` / ``name`` /
 * ``baseUrl``——API Key 与模型**永远不由预设填**。
 */
export function applyLlmPreset(current: LlmPresetFields, value: string): LlmPresetFields {
	const preset = findLlmPreset(value);
	if (!preset) return current;
	return { code: preset.code, name: preset.name, baseUrl: preset.baseUrl };
}
