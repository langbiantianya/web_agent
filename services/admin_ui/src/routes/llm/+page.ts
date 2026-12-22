import type { PageLoad } from './$types';
import { loadLlmEndpoints } from '#lib/api';
import { listQueryFrom, pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => ({
	payload: await pageData(() => loadLlmEndpoints(listQueryFrom(url))),
	editing: url.searchParams.get('edit') ?? '',
	undoId: url.searchParams.get('undo') ?? ''
});
