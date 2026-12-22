import type { PageLoad } from './$types';
import { loadPlatformAdmins } from '#lib/api';
import { pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => ({
	payload: await pageData(() =>
		loadPlatformAdmins({
			q: url.searchParams.get('q') ?? '',
			page: Number(url.searchParams.get('page') ?? '1') || 1,
			size: Number(url.searchParams.get('size') ?? '20') || 20
		})
	),
	undoId: url.searchParams.get('undo') ?? ''
});
