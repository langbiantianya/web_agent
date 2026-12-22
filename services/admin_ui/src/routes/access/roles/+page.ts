import type { PageLoad } from './$types';
import { loadRoles } from '#lib/api';
import { listQueryFrom, pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => ({
	payload: await pageData(() => loadRoles(listQueryFrom(url))),
	editing: url.searchParams.get('edit') ?? '',
	editingDomain: url.searchParams.get('domain') ?? ''
});
