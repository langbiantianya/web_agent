import type { LayoutServerLoad } from './$types';
import { normalizeLocale } from '#lib/i18n';

/** 语言 Cookie 名。 */
const LOCALE_COOKIE = 'admin_locale';

export const load: LayoutServerLoad = async ({ locals, cookies, url }) => {
	const locale = normalizeLocale(cookies.get(LOCALE_COOKIE));
	const session = locals.session;
	// **只下发页面渲染需要的部分**：CSRF 令牌留在服务端（写操作由
	// ``+page.server.ts`` / ``+server.ts`` 从 ``locals.session`` 里取），
	// 不随 layout 数据序列化进页面的 hydration 载荷。
	const publicSession = session
		? {
				principal: session.principal,
				preferences: session.preferences,
				pages: session.pages
			}
		: null;
	return {
		session: publicSession,
		locale,
		bare: url.pathname === '/admin/login' || url.pathname === '/admin/login/'
	};
};
