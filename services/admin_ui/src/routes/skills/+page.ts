import type { PageLoad } from './$types';
import { loadSkill, loadSkills } from '#lib/api';
import { listQueryFrom, pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => {
	const editing = url.searchParams.get('edit') ?? '';
	const payload = await pageData(() => loadSkills(listQueryFrom(url)));
	// 编辑态要带资源清单（列表接口不带），详情单独取一份。
	// 404 走错误页：URL 里写了一个不存在的 code，不该静默当成「新建」。
	const detail = editing ? await pageData(() => loadSkill(editing)) : null;
	return { payload, editing, detail };
};
