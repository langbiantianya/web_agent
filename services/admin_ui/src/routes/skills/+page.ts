import type { PageLoad } from './$types';
import { loadSkills } from '#lib/api';
import { listQueryFrom, pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => ({
	payload: await pageData(() => loadSkills(listQueryFrom(url))),
	editing: url.searchParams.get('edit') ?? ''
});
