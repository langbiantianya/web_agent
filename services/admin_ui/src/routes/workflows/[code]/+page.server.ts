import { error } from '@sveltejs/kit';
import type { PageServerLoad } from './$types';
import { AdminApiError, loadWorkflowDetail } from '#lib/server/admin-api';

/** 工作流画布页：数据全部由 Python 管理面 JSON API 提供。 */
export const load: PageServerLoad = async ({ locals, params, request, url }) => {
	const session = locals.session;
	if (!session) error(401, '请先登录管理后台');
	try {
		const detail = await loadWorkflowDetail(request.headers.get('cookie') ?? '', params.code);
		return {
			workflow: detail.workflow,
			agents: detail.agents,
			canWrite: detail.canWrite,
			notice: url.searchParams.get('notice') ?? ''
		};
	} catch (cause) {
		if (cause instanceof AdminApiError) error(cause.status, cause.message);
		throw cause;
	}
};
