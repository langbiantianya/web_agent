import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { isRedirect } from '@sveltejs/kit';
import { TEST_SESSION, jsonResponse } from './helpers';

/** 断言处理函数以指定 location 抛出 SvelteKit 重定向。 */
async function expectRedirect(promise: unknown, location: string, status = 303) {
	try {
		await promise;
	} catch (error) {
		expect(isRedirect(error)).toBe(true);
		if (isRedirect(error)) {
			expect(error.status).toBe(status);
			expect(error.location).toBe(location);
		}
		return;
	}
	throw new Error(`期望重定向到 ${location}，但处理函数正常返回了`);
}

const ORIGIN = 'https://admin.example.com';

function jsonRequest(path: string, body: unknown, headers: Record<string, string> = {}) {
	return new Request(`${ORIGIN}${path}`, {
		method: 'POST',
		headers: { origin: ORIGIN, cookie: 'admin_session=abc', 'content-type': 'application/json', ...headers },
		body: JSON.stringify(body)
	});
}

function formRequest(path: string, fields: Record<string, string>, headers: Record<string, string> = {}) {
	return new Request(`${ORIGIN}${path}`, {
		method: 'POST',
		headers: {
			origin: ORIGIN,
			cookie: 'admin_session=abc',
			'content-type': 'application/x-www-form-urlencoded',
			...headers
		},
		body: new URLSearchParams(fields).toString()
	});
}

const originalBase = process.env.ADMIN_API_BASE_URL;

beforeEach(() => {
	process.env.ADMIN_API_BASE_URL = 'http://admin-web:8001';
});

afterEach(() => {
	vi.unstubAllGlobals();
	vi.resetModules();
	if (originalBase === undefined) delete process.env.ADMIN_API_BASE_URL;
	else process.env.ADMIN_API_BASE_URL = originalBase;
});

/* ------------------------------------------------------------------ 登出 */

describe('POST /admin/logout', () => {
	async function loadHandler() {
		vi.resetModules();
		return (await import('../src/routes/logout/+server')).POST;
	}

	function makeEvent(overrides: Record<string, unknown> = {}) {
		return {
			request: new Request(`${ORIGIN}/admin/logout`, {
				method: 'POST',
				headers: { origin: ORIGIN, cookie: 'admin_session=abc' }
			}),
			url: new URL(`${ORIGIN}/admin/logout`),
			locals: { session: TEST_SESSION },
			...overrides
		};
	}

	function stubFetch(policy: { mode: string; origins: string[] }, logoutStatus = 303) {
		const calls: Array<{ url: string; init: RequestInit }> = [];
		vi.stubGlobal(
			'fetch',
			vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
				const url = String(input);
				calls.push({ url, init: init ?? {} });
				if (url.endsWith('/admin/api/origin-policy')) return jsonResponse(policy);
				if (url.endsWith('/admin/logout')) {
					const headers = new Headers();
					if (logoutStatus < 400) headers.set('location', '/admin/login');
					headers.append('set-cookie', 'admin_session=; Max-Age=0; Path=/admin');
					return new Response(null, { status: logoutStatus, headers });
				}
				throw new Error(`unexpected fetch: ${url}`);
			})
		);
		return calls;
	}

	it('白名单模式原样转发浏览器 Origin，并透传 303 与 Set-Cookie', async () => {
		const calls = stubFetch({ mode: 'allowlist', origins: [ORIGIN] });
		const POST = await loadHandler();
		const response = await POST(makeEvent() as never);
		expect(response.status).toBe(303);
		expect(response.headers.get('location')).toBe('/admin/login');
		expect(response.headers.getSetCookie()).toEqual(['admin_session=; Max-Age=0; Path=/admin']);
		const logout = calls.find((call) => call.url.endsWith('/admin/logout'));
		const headers = logout?.init.headers as Record<string, string>;
		expect(headers.origin).toBe(ORIGIN);
		expect(String(logout?.init.body)).toContain('csrf_token=csrf-test-token');
	});

	it('Host 模式把 Origin 改写成管理端自己的 origin', async () => {
		const calls = stubFetch({ mode: 'host', origins: [] });
		const POST = await loadHandler();
		await POST(makeEvent() as never);
		const logout = calls.find((call) => call.url.endsWith('/admin/logout'));
		expect((logout?.init.headers as Record<string, string>).origin).toBe('http://admin-web:8001');
	});

	it('跨源 Origin 直接 403，不调上游', async () => {
		const fetchMock = vi.fn();
		vi.stubGlobal('fetch', fetchMock);
		const POST = await loadHandler();
		const event = makeEvent();
		event.request = new Request(`${ORIGIN}/admin/logout`, {
			method: 'POST',
			headers: { origin: 'https://evil.example.com', cookie: 'admin_session=abc' }
		});
		const response = await POST(event as never);
		expect(response.status).toBe(403);
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it('未登录跳登录页', async () => {
		const POST = await loadHandler();
		await expectRedirect(
			POST(makeEvent({ locals: { session: null } }) as never),
			'/admin/login'
		);
	});

	it('上游不是 3xx 时透传状态码而不是硬编码 303', async () => {
		stubFetch({ mode: 'host', origins: [] }, 500);
		const POST = await loadHandler();
		const response = await POST(makeEvent() as never);
		expect(response.status).toBe(500);
	});
});

/* ------------------------------------------------------------------ 语言 */

describe('POST /admin/locale', () => {
	it('写 admin_locale Cookie 并跳回 back 指向的站内路径', async () => {
		const { POST } = await import('../src/routes/locale/+server');
		const set = vi.fn();
		const request = formRequest('/admin/locale', { locale: 'en', back: '/admin/agents?q=x' });
		await expectRedirect(
			POST({ request, cookies: { set } } as never),
			'/admin/agents?q=x'
		);
		expect(set).toHaveBeenCalledWith(
			'admin_locale',
			'en',
			expect.objectContaining({ path: '/admin' })
		);
	});

	it('非法的 back（站外 / 越界）退回 /admin/', async () => {
		const { POST } = await import('../src/routes/locale/+server');
		for (const back of ['//evil.example.com', '/admin/../api/x', 'https://evil.example.com']) {
			const set = vi.fn();
			const request = formRequest('/admin/locale', { locale: 'zh-CN', back });
			await expectRedirect(POST({ request, cookies: { set } } as never), '/admin/');
		}
	});
});

/* ------------------------------------------------------------------ 画布校验 */

describe('POST /admin/workflows/validate', () => {
	const url = new URL(`${ORIGIN}/admin/workflows/validate`);

	it('未登录 401', async () => {
		const { POST } = await import('../src/routes/workflows/validate/+server');
		const response = await POST({
			request: jsonRequest('/admin/workflows/validate', { definition: {} }),
			url,
			locals: { session: null }
		} as never);
		expect(response.status).toBe(401);
	});

	it('跨源 403', async () => {
		const { POST } = await import('../src/routes/workflows/validate/+server');
		const request = jsonRequest('/admin/workflows/validate', { definition: {} }, { origin: 'https://evil.example.com' });
		const response = await POST({ request, url, locals: { session: TEST_SESSION } } as never);
		expect(response.status).toBe(403);
	});

	it('带 CSRF 令牌转发给 Python 并回传校验结果', async () => {
		const calls: Array<{ url: string; init: RequestInit }> = [];
		vi.stubGlobal(
			'fetch',
			vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
				calls.push({ url: String(input), init: init ?? {} });
				return jsonResponse({ ok: false, errors: [{ message: 'nodes 必须是数组' }] });
			})
		);
		const { POST } = await import('../src/routes/workflows/validate/+server');
		const request = jsonRequest('/admin/workflows/validate', {
			definition: { nodes: 'x' },
			locale: 'en'
		});
		const response = await POST({
			request,
			url,
			locals: { session: TEST_SESSION }
		} as never);
		expect(response.status).toBe(200);
		expect(await response.json()).toEqual({ ok: false, errors: [{ message: 'nodes 必须是数组' }] });
		const call = calls.find((item) => item.url.endsWith('/admin/api/workflows/validate'));
		const sent = call?.init.headers as Headers;
		expect(sent.get('x-csrf-token')).toBe('csrf-test-token');
		expect(JSON.parse(String(call?.init.body)).locale).toBe('en');
	});
});

/* ------------------------------------------------------------------ 画布保存 */

describe('POST /admin/workflows/[code]/save', () => {
	const url = new URL(`${ORIGIN}/admin/workflows/wf-1/save`);

	function saveRequest(fields: Record<string, string>, headers: Record<string, string> = {}) {
		return formRequest('/admin/workflows/wf-1/save', fields, headers);
	}

	const validFields = {
		name: 'Flow',
		description: '',
		enabled: '1',
		definition: JSON.stringify({ entry: 'a', nodes: [], edges: [] }),
		next: '/admin/workflows/wf-1',
		locale: 'zh-CN'
	};

	it('JSON 调用方拿到 200 + item', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => jsonResponse({ ok: true, item: { code: 'wf-1' } }))
		);
		const { POST } = await import('../src/routes/workflows/[code]/save/+server');
		const request = saveRequest(validFields, { accept: 'application/json' });
		const response = await POST({
			request,
			url,
			params: { code: 'wf-1' },
			locals: { session: TEST_SESSION }
		} as never);
		expect(response.status).toBe(200);
		expect((await response.json()).ok).toBe(true);
	});

	it('没有 JS 的普通表单提交：303 跳回 next 并带 notice=updated', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => jsonResponse({ ok: true, item: { code: 'wf-1' } }))
		);
		const { POST } = await import('../src/routes/workflows/[code]/save/+server');
		const request = saveRequest(validFields);
		await expectRedirect(
			POST({
				request,
				url,
				params: { code: 'wf-1' },
				locals: { session: TEST_SESSION }
			} as never),
			'/admin/workflows/wf-1?notice=updated'
		);
	});

	it('校验失败：JSON 调用方拿 400 + errors，无 JS 调用方跳回带 notice=invalid', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => jsonResponse({ ok: false, errors: [{ message: 'entry 节点不存在：a' }] }, 400))
		);
		const { POST } = await import('../src/routes/workflows/[code]/save/+server');
		const jsonRes = await POST({
			request: saveRequest(validFields, { accept: 'application/json' }),
			url,
			params: { code: 'wf-1' },
			locals: { session: TEST_SESSION }
		} as never);
		expect(jsonRes.status).toBe(400);
		expect((await jsonRes.json()).errors[0].message).toContain('entry');

		await expectRedirect(
			POST({
				request: saveRequest(validFields),
				url,
				params: { code: 'wf-1' },
				locals: { session: TEST_SESSION }
			} as never),
			'/admin/workflows/wf-1?notice=invalid'
		);
	});

	it('next 指向站外时退回工作流页', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => jsonResponse({ ok: true, item: { code: 'wf-1' } }))
		);
		const { POST } = await import('../src/routes/workflows/[code]/save/+server');
		await expectRedirect(
			POST({
				request: saveRequest({ ...validFields, next: 'https://evil.example.com/' }),
				url,
				params: { code: 'wf-1' },
				locals: { session: TEST_SESSION }
			} as never),
			'/admin/workflows/wf-1?notice=updated'
		);
	});
});

/* ------------------------------------------------------------------ LLM 探测 */

describe('POST /admin/llm/probe', () => {
	const url = new URL(`${ORIGIN}/admin/llm/probe`);

	it('未登录 401、跨源 403', async () => {
		const { POST } = await import('../src/routes/llm/probe/+server');
		const unauth = await POST({
			request: jsonRequest('/admin/llm/probe', { mode: 'models' }),
			url,
			locals: { session: null }
		} as never);
		expect(unauth.status).toBe(401);
		const cross = await POST({
			request: jsonRequest('/admin/llm/probe', { mode: 'models' }, { origin: 'https://evil.example.com' }),
			url,
			locals: { session: TEST_SESSION }
		} as never);
		expect(cross.status).toBe(403);
	});

	it('把探测结果原样回给页面', async () => {
		const calls: Array<{ url: string; init: RequestInit }> = [];
		vi.stubGlobal(
			'fetch',
			vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
				calls.push({ url: String(input), init: init ?? {} });
				return jsonResponse({ ok: true, mode: 'models', models: ['m1', 'm2'] });
			})
		);
		const { POST } = await import('../src/routes/llm/probe/+server');
		const response = await POST({
			request: jsonRequest('/admin/llm/probe', {
				mode: 'models',
				baseUrl: 'https://api.deepseek.com/v1',
				apiKey: 'sk-test'
			}),
			url,
			locals: { session: TEST_SESSION }
		} as never);
		expect(response.status).toBe(200);
		expect(await response.json()).toEqual({ ok: true, mode: 'models', models: ['m1', 'm2'] });
		const call = calls.find((item) => item.url.endsWith('/admin/api/llm/probe'));
		const sent = call?.init.headers as Headers;
		expect(sent.get('x-csrf-token')).toBe('csrf-test-token');
		expect(JSON.parse(String(call?.init.body)).baseUrl).toBe('https://api.deepseek.com/v1');
	});

	it('探测失败是「业务结果」：200 + ok:false + 稳定分类', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () =>
				jsonResponse({ ok: false, errorCode: 'http_401', message: 'rejected', models: [] }, 400)
			)
		);
		const { POST } = await import('../src/routes/llm/probe/+server');
		const response = await POST({
			request: jsonRequest('/admin/llm/probe', { mode: 'models', baseUrl: 'https://x.example/v1' }),
			url,
			locals: { session: TEST_SESSION }
		} as never);
		// Python 探测失败回 400 + {ok:false,errorCode}；网关把它还原成业务结果（200），
		// 页面按 errorCode 本地化，不把 400 当调用失败。
		expect(response.status).toBe(200);
		const body = await response.json();
		expect(body.ok).toBe(false);
		expect(body.errorCode).toBe('http_401');
	});
});
