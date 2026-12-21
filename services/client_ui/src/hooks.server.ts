import type { Handle } from '@sveltejs/kit/hooks';

/** Python 客户端服务基础地址。 */
function clientApiBaseUrl(): string {
	const raw = process.env.CLIENT_API_BASE_URL ?? 'http://127.0.0.1:8000';
	return raw.replace(/\/+$/, '');
}

/** 是否需要原样转发浏览器 Origin（配置了显式白名单时）。 */
function hasOriginAllowlist(): boolean {
	const raw = (process.env.AUTH_ALLOWED_ORIGINS ?? '').trim();
	return raw.length > 0 && raw !== '[]';
}

function isBackendPath(pathname: string): boolean {
	return pathname.startsWith('/api/') || pathname === '/api' || pathname.startsWith('/auth/');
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

	const origin = event.request.headers.get('origin');
	if (origin && !hasOriginAllowlist()) {
		// Python 默认按请求 Host 校验同源；服务端转发时 Host 是内部地址，
		// 因此与 admin-ui 一样改写成后端自己的 origin。
		try {
			headers.set('origin', new URL(clientApiBaseUrl()).origin);
		} catch {
			headers.set('origin', origin);
		}
	} else if (origin) {
		headers.set('origin', origin);
	}

	const method = event.request.method;
	const body = method === 'GET' || method === 'HEAD' ? undefined : await event.request.arrayBuffer();
	const upstream = await fetch(`${clientApiBaseUrl()}${event.url.pathname}${event.url.search}`, {
		method,
		headers,
		body,
		redirect: 'manual'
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
