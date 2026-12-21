import { json, type RequestHandler } from '@sveltejs/kit';
import { AdminApiError, probeLlmEndpoint } from '#lib/server/admin-api';
import { isOriginAllowed } from '#lib/server/origin';
import type { LlmProbeInput } from '#lib/types';

/**
 * LLM 端点探测：浏览器只调这里，会话 Cookie 与 CSRF 令牌留在服务端。
 *
 * 请求体是 JSON（内置 CSRF 校验只覆盖表单 content-type），所以这里自己
 * 校验浏览器 Origin；失败时 ``errorCode`` 是稳定分类，前端按当前语言本地化
 * （UX-37），不回显上游正文。
 */
export const POST: RequestHandler = async ({ request, locals, url }) => {
	if (!locals.session) {
		return json(
			{ ok: false, errorCode: 'unauthorized', message: 'unauthorized' },
			{ status: 401 }
		);
	}
	if (!isOriginAllowed(request.headers.get('origin'), url.origin)) {
		return json(
			{ ok: false, errorCode: 'invalid_origin', message: 'invalid origin' },
			{ status: 403 }
		);
	}
	let body: Partial<LlmProbeInput>;
	try {
		body = (await request.json()) as Partial<LlmProbeInput>;
	} catch {
		return json(
			{ ok: false, errorCode: 'invalid_json', message: 'invalid json' },
			{ status: 400 }
		);
	}
	const input: LlmProbeInput = {
		mode: body.mode === 'test' ? 'test' : 'models',
		code: typeof body.code === 'string' && body.code ? body.code : undefined,
		baseUrl: typeof body.baseUrl === 'string' ? body.baseUrl : '',
		apiKey: typeof body.apiKey === 'string' ? body.apiKey : '',
		model: typeof body.model === 'string' ? body.model : ''
	};
	try {
		const result = await probeLlmEndpoint(
			request.headers.get('cookie') ?? '',
			locals.session.csrfToken,
			input
		);
		return json(result);
	} catch (cause) {
		if (cause instanceof AdminApiError) {
			// 例如 404（端点不存在）、400（缺 baseUrl）、403（无权限）。
			return json(
				{
					ok: false,
					mode: input.mode,
					models: [],
					errorCode: cause.code || 'error',
					message: cause.message
				},
				{ status: cause.status }
			);
		}
		throw cause;
	}
};
