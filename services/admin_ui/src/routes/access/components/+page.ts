import type { PageLoad } from './$types';
import { loadAccessComponents } from '#lib/api';
import { pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => ({
	payload: await pageData(() => loadAccessComponents()),
	editing: url.searchParams.get('edit') ?? ''
});
