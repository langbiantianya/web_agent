import type { PageLoad } from './$types';
import { loadDashboard } from '#lib/api';
import { pageData } from '#lib/load';

export const load: PageLoad = async () => ({
	payload: await pageData(() => loadDashboard())
});
