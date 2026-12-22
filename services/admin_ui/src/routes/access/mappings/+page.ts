import type { PageLoad } from './$types';
import { loadMappings } from '#lib/api';
import { pageData } from '#lib/load';

export const load: PageLoad = async () => ({
	payload: await pageData(() => loadMappings())
});
