import { json, redirect, type RequestHandler } from '@sveltejs/kit';
import { AdminApiError, saveWorkflowDefinition } from '#lib/server/admin-api';
import { isOriginAllowed } from '#lib/server/origin';
import { appPath, safeAdminBack } from '#lib/paths';

/** 给站内回跳路径追加 notice 查询参数（保留原有 query 与 hash）。 */
function withNotice(path: string, notice: string): string {
	const hashIndex = path.indexOf('#');
	const beforeHash = hashIndex === -1 ? path : path.slice(0, hashIndex);
	const hash = hashIndex === -1 ? '' : path.slice(hashIndex);
	const separator = beforeHash.includes('?') ? '&' : '?';
	return `${beforeHash}${separator}notice=${notice}${hash}`;
}

/**
 * 保存工作流：接收画布表单，在服务端带上会话 CSRF 后调用 Python JSON API。
 *
 * 两种调用方：画布脚本用 ``fetch`` + ``Accept: application/json`` 读逐条
 * 校验错误；**没有 JS** 时浏览器直接提交普通表单，这里回 303 跳回工作流页
 * 并带上 ``notice``，不把 JSON 原样摊给用户看。
 */
export const POST: RequestHandler<{ code: string }> = async ({
	request,
	locals,
	params,
	url
}) => {
	const wantsJson = (request.headers.get('accept') ?? '').includes('application/json');
	const form = await request.formData();
	const next = safeAdminBack(
		String(form.get('next') ?? ''),
		appPath(`/workflows/${encodeURIComponent(params.code)}`)
	);
	const fail = (status: number, errors: unknown[]) => {
		if (!wantsJson) {
			redirect(303, withNotice(next, 'invalid'));
		}
		return json({ ok: false, errors }, { status });
	};

	if (!locals.session) {
		if (!wantsJson) redirect(303, appPath('/login'));
		return json({ ok: false, errors: [{ message: 'unauthorized' }] }, { status: 401 });
	}
	const origin = request.headers.get('origin');
	if (!isOriginAllowed(origin, url.origin)) {
		return fail(403, [{ message: 'invalid_origin' }]);
	}

	let definition: unknown;
	try {
		definition = JSON.parse(String(form.get('definition') ?? '{}'));
	} catch {
		return fail(400, [{ message: 'definition_required' }]);
	}
	if (!definition || typeof definition !== 'object' || Array.isArray(definition)) {
		return fail(400, [{ message: 'definition_required' }]);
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
		if (!wantsJson) {
			redirect(303, withNotice(next, 'updated'));
		}
		return json({ ok: true, item });
	} catch (cause) {
		if (cause instanceof AdminApiError) {
			const errors =
				cause.errors.length > 0 ? cause.errors : [{ message: cause.code || 'invalid_input' }];
			return fail(cause.status, errors);
		}
		throw cause;
	}
};
