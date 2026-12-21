/**
 * 请求入口。
 *
 * 这个文件是**新旧两套后台共存的仲裁点**。迁移分阶段进行（SvelteKit 页面与
 * Python 渲染的 Ludic 页面同时在线），所以每一个 `/admin/*` 请求都要先回答
 * 一个问题：**这个路径归谁处理？**
 *
 * 归属顺序（先匹配先生效）：
 *
 * 1. **Python 认证动作**（`/login/super-admin`、`/login/oauth`、`/auth`、
 *    `/super-admin/forgot-password`）：反向代理。会话 Cookie、CSRF、
 *    Argon2 校验和审计都在那边，代理时把 `Set-Cookie` 原样带回浏览器。
 * 2. **公开路径**（`/admin/health`、`/admin/login`）：不装载会话、不跳转。
 *    `/admin/health` 由 `routes/health/+server.ts` 回答；`/admin/login` 由
 *    SvelteKit 的登录页渲染。
 * 3. **其余路径**：只由 SvelteKit 处理。**Python 不再渲染任何页面**，所以
 *    这里不再把未匹配路径回退给 Python——未知路径渲染 SvelteKit 的 404。
 * 4. **需要登录的 SvelteKit 路由**：先装载会话，没登录就 303 到登录页。
 *    登出由本服务的 `routes/logout/+server.ts` 带服务端 CSRF 调用 Python。
 */

import { redirect } from '@sveltejs/kit';
import type { Handle } from '@sveltejs/kit/hooks';
import { loadOriginPolicy, loadSession } from '#lib/server/admin-api';
import { adminApiBaseUrl } from '#lib/server/config';
import { forwardOrigin, isOriginAllowed, pythonOrigin } from '#lib/server/origin';
import { PYTHON_OWNED_PATHS, pythonPath } from '#lib/paths';

/** 仍由 Python 独占的路径前缀（相对 base）。 */
const PYTHON_OWNED = PYTHON_OWNED_PATHS.map((path) => pythonPath(path));

/** 无需登录即可访问的路径（相对 base）。 */
const PUBLIC_PATHS = [pythonPath('/health'), pythonPath('/login')];

export const handle: Handle = async ({ event, resolve }) => {
	const path = event.url.pathname;

	// 1) Python 独占路径：直接转发
	if (PYTHON_OWNED.some((prefix) => path === prefix || path.startsWith(`${prefix}/`))) {
		return await proxy(event);
	}

	// 2) 公开路径：不装载会话，也不跳转
	if (PUBLIC_PATHS.some((item) => item === path)) {
		return await resolve(event);
	}

	// 3) 装载会话
	const cookie = event.request.headers.get('cookie') ?? '';
	event.locals.session = await loadSession(cookie);

	// 4) 未登录：页面请求回登录页
	if (!event.locals.session && event.request.method === 'GET') {
		redirect(303, pythonPath('/login'));
	}

	return await resolve(event);
};

/** 把请求转发给 Python 管理端，并把响应原样带回。 */
async function proxy(event: Parameters<Handle>[0]['event']): Promise<Response> {
	const headers = new Headers();
	const cookie = event.request.headers.get('cookie');
	if (cookie) headers.set('cookie', cookie);
	const contentType = event.request.headers.get('content-type');
	if (contentType) headers.set('content-type', contentType);
	// Accept 必须转发：Python 侧有一批端点按它分流——同一个提交，
	// `Accept: application/json` 返回 JSON（画布 island 靠这个读错误），
	// 不带就返回 303 跳转。少了这个头，岛会拿到 HTML 却按 JSON 解析，
	// 于是把一次**成功**的保存报成「保存失败」。
	const accept = event.request.headers.get('accept');
	if (accept) headers.set('accept', accept);

	// Origin 处理：浏览器发的是公网地址，Python 看到的是内部地址。
	// 先在这里校验浏览器的 Origin（不通过就 403），再按管理端当前的校验
	// 策略决定转发时带哪个 Origin——两种策略的改写方向相反，见 origin.ts。
	const origin = event.request.headers.get('origin');
	if (origin) {
		if (!isOriginAllowed(origin, event.url.origin)) {
			return new Response('请求来源无效', { status: 403 });
		}
		const policy = await loadOriginPolicy();
		const forward = forwardOrigin(
			origin,
			policy,
			pythonOrigin(adminApiBaseUrl())
		);
		if (forward) headers.set('origin', forward);
	}

	const body =
		event.request.method === 'GET' || event.request.method === 'HEAD'
			? undefined
			: await event.request.arrayBuffer();

	const response = await fetch(`${adminApiBaseUrl()}${event.url.pathname}${event.url.search}`, {
		method: event.request.method,
		headers,
		body,
		redirect: 'manual',
		// 认证动作里有 OAuth 回调（最多等 IdP 10 秒），给 30 秒上限：
		// 没有超时的话 Python 挂起时这里的请求会一直挂着。
		signal: AbortSignal.timeout(30_000)
	});

	const outHeaders = new Headers();
	for (const name of [
		'content-type',
		'location',
		'cache-control',
		'x-frame-options',
		'referrer-policy'
	]) {
		const value = response.headers.get(name);
		if (value) outHeaders.set(name, value);
	}
	// Set-Cookie 必须逐条透传：它带 Expires 属性，用逗号拼起来会被误解析。
	for (const cookie of response.headers.getSetCookie?.() ?? []) {
		outHeaders.append('set-cookie', cookie);
	}
	return new Response(response.body, { status: response.status, headers: outHeaders });
}