import { redirect } from '@sveltejs/kit';
import type { PageLoad } from './$types';
import { loadLoginProviders, loadSession } from '#lib/api';
import { appPath } from '#lib/paths';

export const load: PageLoad = async ({ url }) => {
	// 已登录时不必再看登录页；登出后回到这里重新走登录表单。
	const session = await loadSession();
	if (session) redirect(303, appPath('/'));
	const providers = await loadLoginProviders();
	return {
		providers,
		error: url.searchParams.get('error') ?? '',
		notice: url.searchParams.get('notice') ?? '',
		back: `${url.pathname}${url.search}`
	};
};
