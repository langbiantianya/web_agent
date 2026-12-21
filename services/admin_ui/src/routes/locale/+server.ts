import { redirect, type RequestHandler } from '@sveltejs/kit';
import { ADMIN_BASE, safeAdminBack } from '#lib/paths';
import { normalizeLocale } from '#lib/i18n';

/** 语言 Cookie 名。 */
const LOCALE_COOKIE = 'admin_locale';

/** 切换界面语言：写 Cookie 后回到来源页。 */
export const POST: RequestHandler = async ({ request, cookies }) => {
	const form = await request.formData();
	const locale = normalizeLocale(String(form.get('locale') ?? ''));
	cookies.set(LOCALE_COOKIE, locale, { path: ADMIN_BASE, httpOnly: false, sameSite: 'lax' });
	// 不信任表单里的任意字符串：只接受 /admin 内部的路径（同 Python safe_next）。
	const back = safeAdminBack(String(form.get('back') ?? ''), `${ADMIN_BASE}/`);
	redirect(303, back);
};
