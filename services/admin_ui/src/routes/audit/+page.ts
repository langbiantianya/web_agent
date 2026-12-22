import type { PageLoad } from './$types';
import { loadAudit } from '#lib/api';
import { pageData } from '#lib/load';

export const load: PageLoad = async ({ url }) => ({
	payload: await pageData(() =>
		loadAudit({
			runId: url.searchParams.get('runId') ?? '',
			toolName: url.searchParams.get('toolName') ?? '',
			source: url.searchParams.get('source') ?? '',
			ok: url.searchParams.get('ok') ?? '',
			page: Number(url.searchParams.get('page') ?? '1') || 1,
			size: Number(url.searchParams.get('size') ?? '20') || 20
		})
	)
});
