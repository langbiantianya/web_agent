import type { PageLoad } from './$types';
import { loadWorkflows } from '#lib/api';
import { listQueryFrom, pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => ({
	payload: await pageData(() => loadWorkflows(listQueryFrom(url))),
	undoId: url.searchParams.get('undo') ?? ''
});
