<script lang="ts">
	import { page } from '$app/state';
	import { appPath } from '#lib/paths';
	import { normalizeLocale, t, type Locale, type MessageKey } from '#lib/i18n';
	import type { ErrorProps } from './$types';

	let { error }: ErrorProps = $props();

	const locale = $derived(normalizeLocale(String(page.data?.locale ?? '')) as Locale);
	const titleKey = $derived(
		page.status === 404
			? ('error.notFound' as MessageKey)
			: page.status === 401
				? ('error.unauthorized' as MessageKey)
				: page.status === 403
					? ('error.forbidden' as MessageKey)
					: ('error.title' as MessageKey)
	);
	const detail = $derived(
		page.status === 500 || !error.message ? t(locale, 'error.generic') : error.message
	);
</script>

<svelte:head>
	<title>{t(locale, titleKey)} · web_agent Admin</title>
</svelte:head>

<div class="flex min-h-[70vh] items-center justify-center p-6">
	<section class="w-full max-w-xl rounded-card border border-line bg-surface p-7">
		<p class="text-xs font-semibold uppercase tracking-[0.18em] text-danger">HTTP {page.status}</p>
		<h1 class="mt-2 text-2xl font-semibold">{t(locale, titleKey)}</h1>
		<p class="mt-3 text-sm leading-6 text-ink-muted">{t(locale, 'error.description')}</p>
		<p class="mt-2 text-sm text-ink">{detail}</p>
		<div class="mt-6 flex flex-wrap gap-2">
			{#if page.status === 401}
				<a
					class="rounded-card border border-accent bg-accent px-4 py-2 text-sm font-medium text-accent-ink"
					href={appPath('/login')}
				>
					{t(locale, 'error.signIn')}
				</a>
			{:else}
				<a
					class="rounded-card border border-line px-4 py-2 text-sm font-medium hover:bg-surface-2"
					href={appPath('/')}
				>
					{t(locale, 'error.home')}
				</a>
				<a
					class="rounded-card border border-line px-4 py-2 text-sm font-medium hover:bg-surface-2"
					href={appPath('/login')}
				>
					{t(locale, 'error.signIn')}
				</a>
			{/if}
		</div>
	</section>
</div>
