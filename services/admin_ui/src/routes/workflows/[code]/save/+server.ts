import { json, type RequestHandler } from '@sveltejs/kit';
import { AdminApiError, saveWorkflowDefinition } from '#lib/server/admin-api';
import { isOriginAllowed } from '#lib/server/origin';

/** 保存工作流：接收画布表单，在服务端带上会话 CSRF 后调用 Python JSON API。 */
export const POST: RequestHandler<{ code: string }> = async ({
	request,
	locals,
	params,
	url
}) => {
	if (!locals.session) {
		return json({ ok: false, errors: [{ message: 'unauthorized' }] }, { status: 401 });
	}
	const origin = request.headers.get('origin');
	if (!isOriginAllowed(origin, url.origin)) {
		return json({ ok: false, errors: [{ message: 'invalid_origin' }] }, { status: 403 });
	}
	const form = await request.formData();
	let definition: unknown;
	try {
		definition = JSON.parse(String(form.get('definition') ?? '{}'));
	} catch {
		return json({ ok: false, errors: [{ message: 'definition_required' }] }, { status: 400 });
	}
	if (!definition || typeof definition !== 'object' || Array.isArray(definition)) {
		return json({ ok: false, errors: [{ message: 'definition_shape_invalid' }] }, { status: 400 });
	}
	const rawEnabled = String(form.get('enabled') ?? '');
	try {
		const item = await saveWorkflowDefinition(
			request.headers.get('cookie') ?? '',
			locals.session.csrfToken,
			params.code,
			{
				name: String(form.get('name') ?? ''),
				description: String(form.get('description') ?? ''),
				enabled: rawEnabled === '1' || rawEnabled === 'true' || rawEnabled === 'on',
				definition: definition as Record<string, unknown>,
				locale: String(form.get('locale') ?? 'zh-CN')
			}
		);
		return json({ ok: true, item });
	} catch (cause) {
		if (cause instanceof AdminApiError) {
			const errors = cause.errors.length > 0 ? cause.errors : [{ message: cause.code || 'invalid_input' }];
			return json({ ok: false, errors }, { status: cause.status });
		}
		throw cause;
	}
};
