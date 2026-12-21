import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const APP = 'https://app.example.com';
const PYTHON = 'http://api:8000';

type Policy = { mode: 'allowlist' | 'host'; origins: string[] };

interface Call {
	url: string;
	init?: RequestInit;
}

beforeEach(() => {
	process.env.CLIENT_API_BASE_URL = PYTHON;
	process.env.CLIENT_ALLOWED_ORIGINS = '';
});

afterEach(() => {
	vi.unstubAllGlobals();
	vi.resetModules();
	delete process.env.CLIENT_API_BASE_URL;
	delete process.env.CLIENT_ALLOWED_ORIGINS;
});

/** 每个用例重新加载模块：策略缓存是模块级的，不能跨用例复用。 */
async function loadHandle() {
	vi.resetModules();
	const mod = await import('../src/hooks.server');
	return mod.handle;
}

/** 桩掉 fetch：`/api/auth/origin-policy` 按参数回答，其余当上游。 */
function stubFetch(policy: Policy | 'fail' = { mode: 'host', origins: [] }) {
	const calls: Call[] = [];
	vi.stubGlobal(
		'fetch',
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const url = String(input);
			calls.push({ url, init });
			if (url.endsWith('/api/auth/origin-policy')) {
				if (policy === 'fail') throw new Error('connect ECONNREFUSED');
				return new Response(JSON.stringify(policy), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				});
			}
			if (url.includes('/stream')) {
				return new Response('data: {}\n\n', {
					status: 200,
					headers: {
						'content-type': 'text/event-stream',
						'cache-control': 'no-cache',
						'x-accel-buffering': 'no'
					}
				});
			}
			const headers = new Headers({ 'content-type': 'application/json' });
			headers.append('set-cookie', 'wa_session=a; Path=/; HttpOnly');
			headers.append('set-cookie', 'wa_session=b; Path=/; HttpOnly');
			return new Response(JSON.stringify({ ok: true }), { status: 200, headers });
		})
	);
	return calls;
}

function makeEvent(path: string, init: RequestInit = {}) {
	const url = new URL(`${APP}${path}`);
	return { url, request: new Request(url, init) };
}

describe('client_ui 网关转发', () => {
	it('非 /api、/auth 路径交给 SvelteKit 渲染，不碰上游', async () => {
		const calls = stubFetch();
		const handle = await loadHandle();
		const resolve = vi.fn(async () => new Response('page'));
		const response = await handle({ event: makeEvent('/'), resolve } as never);
		expect(resolve).toHaveBeenCalledTimes(1);
		expect(calls).toHaveLength(0);
		expect(await response.text()).toBe('page');
	});

	it('/api 与 /auth/* 都走代理，保留查询串', async () => {
		const calls = stubFetch();
		const handle = await loadHandle();
		const resolve = vi.fn();
		await handle({ event: makeEvent('/api'), resolve } as never);
		await handle({ event: makeEvent('/auth/oauth/github/callback?code=1'), resolve } as never);
		expect(resolve).not.toHaveBeenCalled();
		expect(calls.map((call) => call.url)).toContain(`${PYTHON}/api`);
		expect(calls.map((call) => call.url)).toContain(`${PYTHON}/auth/oauth/github/callback?code=1`);
	});

	it('Host 模式把 Origin 改写成 Python 自己的 origin，并透传关键请求头', async () => {
		const calls = stubFetch({ mode: 'host', origins: [] });
		const handle = await loadHandle();
		const event = makeEvent('/api/conversations', {
			method: 'POST',
			headers: {
				origin: APP,
				cookie: 'wa_session=abc',
				'content-type': 'application/json',
				accept: 'application/json',
				'x-csrf-token': 'csrf-1',
				'last-event-id': '42'
			},
			body: JSON.stringify({ workflow_code: 'demo' })
		});
		const response = await handle({ event, resolve: vi.fn() } as never);
		expect(response.status).toBe(200);
		const upstream = calls.find((call) => call.url === `${PYTHON}/api/conversations`);
		expect(upstream).toBeTruthy();
		const headers = upstream!.init!.headers as Headers;
		expect(headers.get('origin')).toBe(PYTHON);
		expect(headers.get('cookie')).toBe('wa_session=abc');
		expect(headers.get('content-type')).toBe('application/json');
		expect(headers.get('accept')).toBe('application/json');
		expect(headers.get('x-csrf-token')).toBe('csrf-1');
		expect(headers.get('last-event-id')).toBe('42');
		expect(upstream!.init!.redirect).toBe('manual');
		expect(upstream!.init!.method).toBe('POST');
	});

	it('白名单模式原样转发浏览器的 Origin', async () => {
		const calls = stubFetch({ mode: 'allowlist', origins: [APP] });
		const handle = await loadHandle();
		const event = makeEvent('/api/conversations', {
			method: 'POST',
			headers: { origin: APP, 'content-type': 'application/json' },
			body: '{}'
		});
		await handle({ event, resolve: vi.fn() } as never);
		const upstream = calls.find((call) => call.url === `${PYTHON}/api/conversations`);
		expect((upstream!.init!.headers as Headers).get('origin')).toBe(APP);
	});

	it('跨源 Origin 直接 403，不碰上游', async () => {
		const calls = stubFetch();
		const handle = await loadHandle();
		const event = makeEvent('/api/conversations', {
			method: 'POST',
			headers: { origin: 'https://evil.example.com' },
			body: '{}'
		});
		const response = await handle({ event, resolve: vi.fn() } as never);
		expect(response.status).toBe(403);
		expect(calls).toHaveLength(0);
	});

	it('策略只问一次（缓存 5 分钟）', async () => {
		const calls = stubFetch({ mode: 'host', origins: [] });
		const handle = await loadHandle();
		for (const path of ['/api/a', '/api/b']) {
			await handle({
				event: makeEvent(path, { method: 'POST', headers: { origin: APP }, body: '{}' }),
				resolve: vi.fn()
			} as never);
		}
		expect(calls.filter((call) => call.url.endsWith('/api/auth/origin-policy'))).toHaveLength(1);
	});

	it('拿不到策略时退回 Host 模式', async () => {
		const calls = stubFetch('fail');
		const handle = await loadHandle();
		await handle({
			event: makeEvent('/api/x', { method: 'POST', headers: { origin: APP }, body: '{}' }),
			resolve: vi.fn()
		} as never);
		const upstream = calls.find((call) => call.url === `${PYTHON}/api/x`);
		expect((upstream!.init!.headers as Headers).get('origin')).toBe(PYTHON);
	});

	it('SSE 长连接不带超时；普通 API 与策略请求都带超时', async () => {
		const calls = stubFetch({ mode: 'host', origins: [] });
		const handle = await loadHandle();
		await handle({
			event: makeEvent('/api/runs/7/stream?ticket=t&last_seq=0', {
				headers: { accept: 'text/event-stream' }
			}),
			resolve: vi.fn()
		} as never);
		await handle({
			event: makeEvent('/api/runs/7', { headers: { origin: APP } }),
			resolve: vi.fn()
		} as never);
		const stream = calls.find((call) => call.url.includes('/api/runs/7/stream'));
		const plain = calls.find((call) => call.url === `${PYTHON}/api/runs/7`);
		const policy = calls.find((call) => call.url.endsWith('/api/auth/origin-policy'));
		expect(stream!.init!.signal).toBeUndefined();
		expect(plain!.init!.signal).toBeInstanceOf(AbortSignal);
		expect(policy!.init!.signal).toBeInstanceOf(AbortSignal);
	});

	it('透传上游响应头：多条 Set-Cookie 逐条保留，SSE 头不丢', async () => {
		const handle = await loadHandle();
		stubFetch();
		const response = await handle({
			event: makeEvent('/api/x', { method: 'POST', headers: { origin: APP }, body: '{}' }),
			resolve: vi.fn()
		} as never);
		expect(response.headers.get('content-type')).toBe('application/json');
		expect(response.headers.getSetCookie()).toEqual([
			'wa_session=a; Path=/; HttpOnly',
			'wa_session=b; Path=/; HttpOnly'
		]);

		const streamResponse = await handle({
			event: makeEvent('/api/runs/7/stream', { headers: { accept: 'text/event-stream' } }),
			resolve: vi.fn()
		} as never);
		expect(streamResponse.headers.get('content-type')).toBe('text/event-stream');
		expect(streamResponse.headers.get('cache-control')).toBe('no-cache');
		expect(streamResponse.headers.get('x-accel-buffering')).toBe('no');
	});
});
