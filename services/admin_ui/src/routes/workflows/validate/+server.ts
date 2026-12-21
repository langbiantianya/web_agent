import { json, type RequestHandler } from '@sveltejs/kit';
import { AdminApiError, validateWorkflowDefinition } from '#lib/server/admin-api';
import { isOriginAllowed } from '#lib/server/origin';

/** 画布实时校验：浏览器只调用本端点，Python API 的 CSRF 令牌留在服务端。 */
export const POST: RequestHandler = async ({ request, locals, url }) => {
	if (!locals.session) {
		return json({ ok: false, errors: [{ message: 'unauthorized' }] }, { status: 401 });
	}
	const origin = request.headers.get('origin');
	if (!isOriginAllowed(origin, url.origin)) {
		return json({ ok: false, errors: [{ message: 'invalid_origin' }] }, { status: 403 });
	}
	let body: { definition?: unknown; locale?: unknown };
	try {
		body = (await request.json()) as { definition?: unknown; locale?: unknown };
	} catch {
		return json({ ok: false, errors: [{ message: 'invalid_json' }] }, { status: 400 });
	}
	if (!body.definition || typeof body.definition !== 'object' || Array.isArray(body.definition)) {
		return json({ ok: false, errors: [{ message: 'definition_required' }] }, { status: 400 });
	}
	const locale = String(body.locale ?? 'zh-CN') === 'en' ? 'en' : 'zh-CN';
	try {
		const result = await validateWorkflowDefinition(
			request.headers.get('cookie') ?? '',
			locals.session.csrfToken,
			body.definition as Record<string, unknown>,
			locale
		);
		return json(result);
	} catch (cause) {
		if (cause instanceof AdminApiError) {
			const errors = cause.errors.length > 0 ? cause.errors : [{ message: cause.code || 'forbidden' }];
			return json({ ok: false, errors }, { status: cause.status });
		}
		throw cause;
	}
};
