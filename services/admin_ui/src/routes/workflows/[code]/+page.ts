import type { PageLoad } from './$types';
import { loadWorkflowDetail } from '#lib/api';
import { pageData } from '#lib/load';

/** 运行时才知道工作流 code：不预渲染，由 admin-web 的 SPA 回退壳承载。 */
export const prerender = false;

export const load: PageLoad = async ({ params, url }) => {
	const detail = await pageData(() => loadWorkflowDetail(params.code));
	return {
		workflow: detail.workflow,
		agents: detail.agents,
		canWrite: detail.canWrite,
		notice: url.searchParams.get('notice') ?? ''
	};
};
