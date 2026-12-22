import type { PageLoad } from './$types';
import { loadOAuthProviders } from '#lib/api';
import { pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => ({
	payload: await pageData(() => loadOAuthProviders()),
	editing: url.searchParams.get('edit') ?? ''
});
