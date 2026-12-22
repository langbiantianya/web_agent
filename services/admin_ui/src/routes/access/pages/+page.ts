import type { PageLoad } from './$types';
import { loadAccessPages } from '#lib/api';
import { pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => ({
	payload: await pageData(() => loadAccessPages()),
	editing: url.searchParams.get('edit') ?? ''
});
