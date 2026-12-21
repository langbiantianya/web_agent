/**
 * 请求入口：客户端验证台的同源网关。
 *
 * 浏览器只访问本服务（SvelteKit）。`/api/*`、`/api` 与 `/auth/*` 在服务端
 * 反向代理给 Python 客户端服务，其余路径由 SvelteKit 渲染。
 *
 * **Origin 是这里最容易做错的一件事**：浏览器发的是公网地址，Python 看到的
 * 是内部地址。所以代理不是「把请求原样转过去」：
 *
 * 1. 先在这里校验浏览器 Origin（同源或 `CLIENT_ALLOWED_ORIGINS`），不通过
 *    直接 403，不碰上游；
 * 2. 再按 Python 当前的同源校验策略（`GET /api/auth/origin-policy`，缓存
 *    5 分钟）决定转发哪个 Origin——白名单模式原样转发、Host 模式改写成
 *    Python 自己的地址。两种模式的改写方向相反，见 `$lib/server/origin`。
 */

import type { Handle } from '@sveltejs/kit/hooks';
import { clientApiBaseUrl } from '#lib/server/config';
import {
	forwardOrigin,
	isOriginAllowed,
	loadOriginPolicy,
	pythonOrigin
} from '#lib/server/origin';

/** 普通 API 的上限；SSE 长连接不设上限。 */
const API_TIMEOUT_MS = 30_000;

function isBackendPath(pathname: string): boolean {
	return pathname.startsWith('/api/') || pathname === '/api' || pathname.startsWith('/auth/');
}

/** SSE 是长连接：不能被普通 API 的超时切断。 */
function isEventStream(pathname: string, accept: string | null): boolean {
	if (pathname.endsWith('/stream')) return true;
	return (accept ?? '').includes('text/event-stream');
}

/** 同源浏览器只访问 SvelteKit；API/认证/SSE 由服务端转发给 Python。 */
export const handle: Handle = async ({ event, resolve }) => {
	if (isBackendPath(event.url.pathname)) {
		return await proxy(event);
	}
	return await resolve(event);
};

async function proxy(event: Parameters<Handle>[0]['event']): Promise<Response> {
	const headers = new Headers();
	const cookie = event.request.headers.get('cookie');
	if (cookie) headers.set('cookie', cookie);
	const contentType = event.request.headers.get('content-type');
	if (contentType) headers.set('content-type', contentType);
	const accept = event.request.headers.get('accept');
	if (accept) headers.set('accept', accept);
	const csrf = event.request.headers.get('x-csrf-token');
	if (csrf) headers.set('x-csrf-token', csrf);
	// SSE 断线续传靠 Last-Event-ID 告诉服务端从哪条之后接着发；它是 EventSource
	// 自动带的头，代理漏了就会每次重连都从头来一遍。
	const lastEventId = event.request.headers.get('last-event-id');
	if (lastEventId) headers.set('last-event-id', lastEventId);

	const origin = event.request.headers.get('origin');
	if (origin) {
		if (!isOriginAllowed(origin, event.url.origin)) {
			return new Response('请求来源无效', { status: 403 });
		}
		const policy = await loadOriginPolicy();
		const forward = forwardOrigin(origin, policy, pythonOrigin(clientApiBaseUrl()));
		if (forward) headers.set('origin', forward);
	}

	const method = event.request.method;
	const body = method === 'GET' || method === 'HEAD' ? undefined : await event.request.arrayBuffer();
	const upstream = await fetch(`${clientApiBaseUrl()}${event.url.pathname}${event.url.search}`, {
		method,
		headers,
		body,
		redirect: 'manual',
		signal: isEventStream(event.url.pathname, accept) ? undefined : AbortSignal.timeout(API_TIMEOUT_MS)
	});
	const outHeaders = new Headers();
	for (const name of [
		'content-type',
		'cache-control',
		'location',
		'x-accel-buffering',
		'content-disposition'
	]) {
		const value = upstream.headers.get(name);
		if (value) outHeaders.set(name, value);
	}
	for (const item of upstream.headers.getSetCookie?.() ?? []) {
		outHeaders.append('set-cookie', item);
	}
	return new Response(upstream.body, { status: upstream.status, headers: outHeaders });
}
