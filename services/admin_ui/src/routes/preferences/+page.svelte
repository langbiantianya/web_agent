<script lang="ts">
	import { goto } from '$app/navigation';
	import Button from '../../lib/components/Button.svelte';
	import Panel from '../../lib/components/Panel.svelte';
	import { t, type Locale } from '#lib/i18n';
	import { pushToast } from '#lib/toast.svelte';
	import { setDirty, trackFormDirty } from '#lib/dirty.svelte';
	import { savePreferences } from '#lib/api';
	import { fieldText, formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);

	let theme = $state('');
	let colorMode = $state('');
	let density = $state('');
	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	let prefForm = $state<HTMLFormElement | null>(null);

	$effect(() => {
		theme = payload.theme;
		colorMode = payload.colorMode;
		density = payload.density;
	});

	$effect(() => {
		if (!prefForm) return;
		setDirty(false);
		const stop = trackFormDirty(prefForm);
		return () => {
			stop();
			setDirty(false);
		};
	});

	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);
	const themeHint = $derived(
		theme === 'fluent' || theme === 'cloudscape' || theme === 'material'
			? t(locale, `preferences.themeHint.${theme}`)
			: ''
	);

	/**
	 * 下拉框一改就预览：把当前选择写到 `<html>` 的 dataset 上（主题是纯 CSS，
	 * 不需要重新渲染）。只预览、不落库——点了「保存」才写进偏好。
	 *
	 * 值直接从 DOM 表单里读，不依赖 `bind:value` 的更新时机；没保存就离开
	 * 页面时，下一次布局装载会用已保存的偏好把 dataset 覆盖回去。
	 */
	function preview(event: Event) {
		const form = (event.currentTarget as HTMLElement | null)?.closest('form');
		if (!form) return;
		const values = new FormData(form);
		const root = document.documentElement;
		root.dataset.adminTheme = String(values.get('theme') ?? 'fluent');
		root.dataset.adminColorMode = String(values.get('colorMode') ?? 'system');
		root.dataset.adminDensity = String(values.get('density') ?? 'comfortable');
	}

	async function onSubmit(event: SubmitEvent) {
		const form = event.target;
		if (!(form instanceof HTMLFormElement)) return;
		// GET 表单（搜索/排序/分页/审计筛选）交给浏览器正常导航。
		if ((form.getAttribute('method') ?? 'get').toUpperCase() === 'GET') return;
		event.preventDefault();
		if (busy) return;
		busy = true;
		formState = null;
		const fd = new FormData(form);
		try {
			await savePreferences({
				theme: fieldText(fd, 'theme'),
				colorMode: fieldText(fd, 'colorMode'),
				density: fieldText(fd, 'density')
			});
			pushToast({ kind: 'success', message: t(locale, 'toast.saved') });
			setDirty(false);
			await goto(appPath('/preferences'), { invalidateAll: true });
		} catch (cause) {
			formState = await formFailure(cause, locale);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'preferences.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4" onsubmit={onSubmit}>
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'preferences.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'preferences.description')}</p>
	</header>

	{#if formState?.message}
		<p class="rounded-card border border-danger bg-surface px-3 py-2 text-sm text-danger">
			{formState.message}
		</p>
	{/if}

	<Panel>
		<form class="flex flex-col gap-3" method="POST" bind:this={prefForm}>
			<div class="grid grid-cols-1 gap-3 md:grid-cols-3">
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'preferences.field.theme')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						name="theme"
						bind:value={theme}
						onchange={preview}
					>
						{#each payload.options.themes as option (option)}
							<option value={option}>
								{t(locale, `preferences.theme.${option}` as 'preferences.theme.fluent')}
							</option>
						{/each}
					</select>
					{#if themeHint}
						<span class="text-xs text-ink-muted">{themeHint}</span>
					{/if}
				</label>
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'preferences.field.colorMode')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						name="colorMode"
						bind:value={colorMode}
						onchange={preview}
					>
						{#each payload.options.colorModes as option (option)}
							<option value={option}>
								{t(locale, `preferences.colorMode.${option}` as 'preferences.colorMode.light')}
							</option>
						{/each}
					</select>
				</label>
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'preferences.field.density')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						name="density"
						bind:value={density}
						onchange={preview}
					>
						{#each payload.options.densities as option (option)}
							<option value={option}>
								{t(locale, `preferences.density.${option}` as 'preferences.density.compact')}
							</option>
						{/each}
					</select>
				</label>
			</div>
			{#if fieldErrors.theme || fieldErrors.colorMode || fieldErrors.density}
				<p class="text-xs text-danger">
					{fieldErrors.theme ?? fieldErrors.colorMode ?? fieldErrors.density}
				</p>
			{/if}
			<div class="flex flex-wrap items-center gap-3">
				<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
					{t(locale, 'common.save')}
				</Button>
				<span class="text-xs text-ink-muted">{t(locale, 'preferences.previewHint')}</span>
			</div>
		</form>
	</Panel>
</section>
