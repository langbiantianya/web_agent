/**
 * 模型配置页「默认模型」的选项逻辑（纯函数，便于单测）。
 *
 * 获取模型列表（``POST /admin/api/llm/probe``，``mode: "models"``）之后，默认模型
 * 从自由文本改成下拉选择：选项 = 获取到的模型 + 当前值。当前值不在列表里时原样
 * 保留成一个「当前」选项，避免把管理员手填的模型名冲掉。
 */

/** 去掉首尾空白与重复项后排序（与后端 ``fetch_models`` 的排序口径一致）。 */
function normalize(models: string[]): string[] {
	return Array.from(new Set(models.map((item) => item.trim()).filter(Boolean))).sort();
}

/** 下拉选项：获取到的模型列表 + 当前已填模型（不在列表里时补在最前面）。 */
export function modelOptions(fetched: string[], current: string): string[] {
	const list = normalize(fetched);
	const value = current.trim();
	if (value && !list.includes(value)) list.unshift(value);
	return list;
}

/**
 * 获取模型列表成功后默认选中哪个模型：已填的保留，空的落到列表第一个。
 * 返回空串表示没有可选项（列表为空且没填过）。
 */
export function defaultModelAfterFetch(fetched: string[], current: string): string {
	const value = current.trim();
	if (value) return value;
	const list = normalize(fetched);
	return list.length > 0 ? list[0] : '';
}

/**
 * 探测结果里的模型列表怎么并进当前列表：``models`` 模式以本次结果为准（失败就
 * 清空，别留着上一次的旧列表）；``test`` 模式拿不到列表时保留上一次的列表。
 */
export function mergeProbeModels(
	mode: 'models' | 'test',
	previous: string[],
	next: string[]
): string[] {
	if (next.length > 0) return next;
	return mode === 'models' ? [] : previous;
}
