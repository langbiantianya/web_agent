import { json, redirect, type RequestHandler } from '@sveltejs/kit';
import { loadOriginPolicy } from '#lib/server/admin-api';
import { adminApiBaseUrl } from '#lib/server/config';
import { forwardOrigin, isOriginAllowed, pythonOrigin } from '#lib/server/origin';
import { appPath } from '#lib/paths';

/**
 * 退出登录：由 SvelteKit 带服务端 CSRF 令牌调用 Python，再把清理 Cookie 原样回传。
 *
 * Origin 的带法与 ``hooks.server.ts`` 代理 Python 独占路径完全一致
 * （``forwardOrigin``）：白名单模式下原样转发浏览器 Origin，Host 模式下改写
 * 成管理端自己的 origin。写死成内部地址的话，Python 的 ``origin_ok()`` 在
 * 白名单模式下会拒绝——而且那条分支**不清 Cookie、不吊销会话**，表现为
 * 「点了退出又弹回后台」。
 */
export const POST: RequestHandler = async ({ request, locals, url }) => {
	if (!locals.session) {
		redirect(303, appPath('/login'));
	}
	const origin = request.headers.get('origin');
	if (!isOriginAllowed(origin, url.origin)) {
		return json({ ok: false, errors: [{ message: 'invalid_origin' }] }, { status: 403 });
	}
	const base = adminApiBaseUrl();
	const policy = await loadOriginPolicy();
	const forward = forwardOrigin(origin, policy, pythonOrigin(base));
	const headers: Record<string, string> = {
		cookie: request.headers.get('cookie') ?? '',
		'content-type': 'application/x-www-form-urlencoded'
	};
	if (forward) headers.origin = forward;
	const upstream = await fetch(`${base}/admin/logout`, {
		method: 'POST',
		headers,
		body: new URLSearchParams({ csrf_token: locals.session.csrfToken }),
		redirect: 'manual',
		signal: AbortSignal.timeout(15_000)
	});
	const outHeaders = new Headers();
	const location = upstream.headers.get('location');
	if (location) outHeaders.set('location', location);
	for (const item of upstream.headers.getSetCookie?.() ?? []) {
		outHeaders.append('set-cookie', item);
	}
	if (upstream.status >= 300 && upstream.status < 400) {
		return new Response(null, { status: 303, headers: outHeaders });
	}
	// 上游没按预期回 3xx：不吞状态码（原来是固定回 303）。
	return new Response(null, { status: upstream.status, headers: outHeaders });
};
