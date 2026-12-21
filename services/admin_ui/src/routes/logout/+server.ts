import { redirect, type RequestHandler } from '@sveltejs/kit';
import { adminApiBaseUrl } from '#lib/server/config';
import { appPath } from '#lib/paths';

/** 退出登录：由 SvelteKit 带服务端 CSRF 令牌调用 Python，再把清理 Cookie 原样回传。 */
export const POST: RequestHandler = async ({ request, locals }) => {
	if (!locals.session) redirect(303, appPath('/login'));
	const base = adminApiBaseUrl();
	const body = new URLSearchParams({ csrf_token: locals.session.csrfToken });
	const upstream = await fetch(`${base}/admin/logout`, {
		method: 'POST',
		headers: {
			cookie: request.headers.get('cookie') ?? '',
			'content-type': 'application/x-www-form-urlencoded',
			origin: new URL(base).origin
		},
		body,
		redirect: 'manual'
	});
	const headers = new Headers();
	const location = upstream.headers.get('location');
	if (location) headers.set('location', location);
	for (const item of upstream.headers.getSetCookie?.() ?? []) {
		headers.append('set-cookie', item);
	}
	return new Response(null, { status: 303, headers });
};
