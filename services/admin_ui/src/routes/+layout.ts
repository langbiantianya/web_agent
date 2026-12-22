import { browser } from '$app/env';
import { redirect } from '@sveltejs/kit';
import type { LayoutLoad } from './$types';
import { AdminApiError, loadSession, setCsrfToken } from '#lib/api';
import { LOCALE_COOKIE, normalizeLocale } from '#lib/i18n';
import { appPath } from '#lib/paths';

/** 静态站点：页面在构建期预渲染成 HTML 壳，渲染与数据加载都在浏览器完成。 */
export const ssr = false;
export const prerender = true;

/** 读一个非 HttpOnly 的 Cookie 值。 */
function readCookie(name: string): string | null {
	if (!browser) return null;
	for (const part of document.cookie.split(';')) {
		const [key, ...rest] = part.trim().split('=');
		if (key === name) return decodeURIComponent(rest.join('='));
	}
	return null;
}

export const load: LayoutLoad = async ({ url }) => {
	const locale = normalizeLocale(readCookie(LOCALE_COOKIE));
	const bare = url.pathname === '/admin/login' || url.pathname === '/admin/login/';
	if (!browser) {
		return { session: null, locale, bare };
	}
	// 登录页自己会在 +page.ts 里检查会话（已登录则跳回后台），这里不再多问一次。
	if (bare) {
		setCsrfToken('');
		return { session: null, locale, bare };
	}
	let session = null;
	try {
		session = await loadSession();
	} catch (cause) {
		if (cause instanceof AdminApiError) {
			throw Error(cause.message);
		}
		throw cause;
	}
	if (!session) redirect(303, appPath('/login'));
	setCsrfToken(session.csrfToken);
	return { session, locale, bare };
};
