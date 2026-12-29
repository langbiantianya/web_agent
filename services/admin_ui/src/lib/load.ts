/**
 * 页面加载与表单提交的公共辅助。
 *
 * SSG 之后没有 SvelteKit 服务端动作：页面数据由浏览器在 `+page.ts` 里拉取，
 * 表单由浏览器直接提交给 admin-web。这里统一把后端错误翻译成 SvelteKit 的
 * 错误页 / 登录跳转 / 表单错误状态，页面代码不必各写一遍。
 */

import { error, redirect } from '@sveltejs/kit';
import { goto } from '$app/navigation';
import { AdminApiError } from '#lib/api';
import { errorText, type Locale } from '#lib/i18n';
import { appPath } from '#lib/paths';

/** 页面表单错误状态。 */
export interface FormState {
	/** 顶部横幅提示（空串不显示）。 */
	message: string;
	/** 字段级错误：字段名 → 文案（后端给机器码，这里已按词典渲染）。 */
	fieldErrors: Record<string, string>;
}

/**
 * 包装一次页面数据加载。
 *
 * - 401：会话过期，跳登录页；
 * - 其余后端错误：渲染 SvelteKit 错误页（保留状态码与文案）。
 */
export async function pageData<T>(run: () => Promise<T>): Promise<T> {
	try {
		return await run();
	} catch (cause) {
		if (cause instanceof AdminApiError) {
			if (cause.status === 401) throw redirect(303, appPath('/login'));
			throw error(cause.status, cause.message);
		}
		throw cause;
	}
}

/**
 * 把一次写操作的失败翻译成表单错误；401 直接跳登录页并返回 null。
 *
 * 文案按「机器码 + 前端词典」（P2）渲染：顶部横幅与字段级说明都用
 * `errorText(locale, code)` 出当前语言，不再把服务端中文贴到英文界面。
 * 有字段级错误时，横幅只给通用「请检查下方标出的字段」，避免和字段文案重复；
 * 无字段错误时才按顶层码渲染，认不出的码退回服务端 `detail`。
 */
export async function formFailure(cause: unknown, locale: Locale): Promise<FormState | null> {
	if (cause instanceof AdminApiError) {
		if (cause.status === 401) {
			await goto(appPath('/login'), { invalidateAll: true });
			return null;
		}
		const fieldErrors: Record<string, string> = {};
		for (const [field, code] of Object.entries(cause.fieldErrors)) {
			fieldErrors[field] = errorText(locale, code);
		}
		const message = Object.keys(fieldErrors).length
			? errorText(locale, 'invalid_input')
			: errorText(locale, cause.code, cause.message);
		return { message, fieldErrors };
	}
	return { message: errorText(locale, 'operation_failed'), fieldErrors: {} };
}

/** 从表单提交事件里取出动作名：优先取 submitter 的 formaction，其次 form action。 */
export function actionName(event: SubmitEvent, form: HTMLFormElement): string {
	const raw = event.submitter?.getAttribute('formaction') ?? form.getAttribute('action') ?? '';
	return raw.replace(/^\?\/?/, '');
}

/** 表单字段读字符串（缺省为空串）。 */
export function fieldText(form: FormData, name: string): string {
	return String(form.get(name) ?? '');
}

/** 表单复选框是否勾选（HTML 默认值 on）。 */
export function fieldOn(form: FormData, name: string): boolean {
	return form.get(name) === 'on';
}

/** 表单多值字段读成字符串数组。 */
export function fieldList(form: FormData, name: string): string[] {
	return form.getAll(name).map((value) => String(value));
}

export function listQueryFrom(url: URL): { q: string; sort: string; page: number; size: number } {
	return {
		q: url.searchParams.get('q') ?? '',
		sort: url.searchParams.get('sort') ?? '',
		page: Number(url.searchParams.get('page') ?? '1') || 1,
		size: Number(url.searchParams.get('size') ?? '20') || 20
	};
}
