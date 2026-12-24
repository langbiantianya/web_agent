import type { PageLoad } from './$types';
import { loadAccessWorkspace } from '#lib/api';
import { pageData } from '#lib/load';

export const load: PageLoad = async () => ({
	payload: await pageData(() => loadAccessWorkspace())
});