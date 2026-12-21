import { redirect } from '@sveltejs/kit';
import type { PageServerLoad } from './$types';
import { loadLoginProviders, loadSession } from '#lib/server/admin-api';
import { appPath } from '#lib/paths';

/** 登录页：页面本身由 SvelteKit 渲染，供应商列表由 Python JSON API 提供。 */
export const load: PageServerLoad = async ({ request, url }) => {
	const cookie = request.headers.get('cookie') ?? '';
	const session = await loadSession(cookie);
	if (session) {
		redirect(303, appPath('/'));
	}
	const providers = await loadLoginProviders();
	return {
		providers,
		error: url.searchParams.get('error') ?? '',
		notice: url.searchParams.get('notice') ?? '',
		back: `${url.pathname}${url.search}`
	};
};
