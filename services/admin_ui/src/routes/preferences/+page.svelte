<script lang="ts">
	import Panel from '../../lib/components/Panel.svelte';
	import { t, type Locale } from '#lib/i18n';
	import { pushToast } from '#lib/toast.svelte';
	import { savePreferences } from '#lib/api';
	import { fieldText, formFailure, type FormState } from '#lib/load';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);

	/** 外观偏好的三个取值。 */
	interface PrefValues {
		theme: string;
		colorMode: string;
		density: string;
	}

	let theme = $state('');
	let colorMode = $state('');
	let density = $state('');
	/** 最近一次确认落库的取值：保存失败时回滚到它。 */
	let saved = $state<PrefValues>({ theme: 'fluent', colorMode: 'system', density: 'comfortable' });
	let formState = $state<FormState | null>(null);
	let saving = $state(false);
	/** 还没发出去的最新选择：保存在途时的连续改动合并到下一轮。 */
	let pending: PrefValues | null = null;

	$effect(() => {
		theme = payload.theme;
		colorMode = payload.colorMode;
		density = payload.density;
		saved = { theme: payload.theme, colorMode: payload.colorMode, density: payload.density };
	});

	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);
	const themeHint = $derived(
		theme === 'fluent' || theme === 'cloudscape' || theme === 'material'
			? t(locale, `preferences.themeHint.${theme}`)
			: ''
	);

	/** 把一套取值写到 `<html>` 的 dataset 上（主题是纯 CSS，不需要重新渲染）。 */
	function applyDataset(values: PrefValues): void {
		const root = document.documentElement;
		root.dataset.adminTheme = values.theme;
		root.dataset.adminColorMode = values.colorMode;
		root.dataset.adminDensity = values.density;
	}

	/** 从 DOM 表单里读三个取值：不依赖 `bind:value` 的更新时机。 */
	function readForm(form: HTMLFormElement): PrefValues {
		const values = new FormData(form);
		return {
			theme: fieldText(values, 'theme') || 'fluent',
			colorMode: fieldText(values, 'colorMode') || 'system',
			density: fieldText(values, 'density') || 'comfortable'
		};
	}

	/**
	 * 下拉框一改就生效：先把取值写到 dataset 立即预览，再 PUT 给后端。
	 *
	 * 页面没有「保存」按钮，并发要自己处理：同一时刻只发一个 PUT，在途期间
	 * 的改动先记在 `pending`，等当前请求回来再接着存最新的一份，避免先发
	 * 后到的旧响应把新选择覆盖掉。
	 */
	async function onChange(event: Event) {
		const form = (event.currentTarget as HTMLElement | null)?.closest('form');
		if (!form) return;
		const next = readForm(form);
		applyDataset(next);
		formState = null;
		pending = next;
		await flush();
	}

	async function flush(): Promise<void> {
		if (saving) return;
		saving = true;
		try {
			while (pending) {
				const target = pending;
				pending = null;
				try {
					await savePreferences(target);
					saved = target;
					if (!pending) {
						pushToast({ kind: 'success', message: t(locale, 'toast.saved') });
					}
				} catch (cause) {
					pending = null;
					formState = await formFailure(cause, locale);
					rollback();
				}
			}
		} finally {
			saving = false;
		}
	}

	/** 保存失败：界面回到最近一次确认落库的取值。 */
	function rollback(): void {
		theme = saved.theme;
		colorMode = saved.colorMode;
		density = saved.density;
		applyDataset(saved);
	}
</script>

<svelte:head>
	<title>{t(locale, 'preferences.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4">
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
		<form class="flex flex-col gap-3" onsubmit={(event) => event.preventDefault()}>
			<div class="grid grid-cols-1 gap-3 md:grid-cols-3">
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'preferences.field.theme')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						name="theme"
						bind:value={theme}
						onchange={onChange}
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
						onchange={onChange}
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
						onchange={onChange}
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
				<span class="text-xs text-ink-muted">{t(locale, 'preferences.previewHint')}</span>
				{#if saving}
					<span class="text-xs text-ink-muted" role="status">{t(locale, 'preferences.saving')}</span>
				{/if}
			</div>
		</form>
	</Panel>
</section>
