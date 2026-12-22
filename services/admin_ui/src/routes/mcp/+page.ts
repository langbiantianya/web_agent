import type { PageLoad } from './$types';
import { loadMcpServers } from '#lib/api';
import { listQueryFrom, pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => ({
	payload: await pageData(() => loadMcpServers(listQueryFrom(url))),
	editing: url.searchParams.get('edit') ?? '',
	undoId: url.searchParams.get('undo') ?? ''
});
