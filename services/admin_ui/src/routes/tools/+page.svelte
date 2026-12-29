<script lang="ts">
	/**
	 * 「工具配置」页（V4.22）。
	 *
	 * 只做一件事：决定哪些工具**对智能体可见**。工具本身不在这里定义——内置
	 * 工具来自代码里的注册表（`app.core.tools.TOOL_REGISTRY`），MCP 工具来自
	 * 「MCP 服务器」页刷新出来的目录快照；所以这里只有「启用 / 停用」一个动作，
	 * 没有「新建工具」。（配置里不能写执行逻辑，见 `app.core.tools` 的说明。）
	 *
	 * 停用一条仍被智能体引用的工具时后端会 409 拒绝，页面把原因显示在顶部横幅里。
	 */
	import { invalidateAll } from '$app/navigation';
	import Panel from '../../lib/components/Panel.svelte';
	import HelpTip from '../../lib/components/HelpTip.svelte';
	import { t, type Locale } from '#lib/i18n';
	import { pushToast } from '#lib/toast.svelte';
	import { setDirty } from '#lib/dirty.svelte';
	import { toggleTool } from '#lib/api';
	import { actionName, fieldText, formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import type { ToolCatalogItem } from '#lib/types';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);

	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	let query = $state('');

	const filtered = $derived.by(() => {
		const keyword = query.trim().toLowerCase();
		if (!keyword) return payload.items;
		return payload.items.filter((item) =>
			`${item.name} ${item.description} ${item.serverName ?? ''} ${item.serverCode ?? ''}`
				.toLowerCase()
				.includes(keyword)
		);
	});
	const builtin = $derived(filtered.filter((item) => item.source === 'builtin'));
	const studio = $derived(filtered.filter((item) => item.source === 'studio'));
	const mcp = $derived(filtered.filter((item) => item.source === 'mcp'));
	const hasMcp = $derived(payload.items.some((item) => item.source === 'mcp'));
	/** studio 未就绪时，studio 类工具会以「不可用」出现（V4.23）。 */
	const studioUnavailable = $derived(
		payload.items.some((item) => item.source === 'studio' && !item.available)
	);
	const enabledCount = $derived(
		payload.items.filter((item) => item.enabled && item.available).length
	);

	$effect(() => {
		void data.payload;
		formState = null;
	});

	/** 参数 Schema 里声明了几个属性（0 表示没有可填的参数）。 */
	function paramCount(item: ToolCatalogItem): number {
		const properties = item.parameters?.properties;
		if (!properties || typeof properties !== 'object') return 0;
		return Object.keys(properties as Record<string, unknown>).length;
	}

	/** 来源列：内置 / studio / MCP · 服务器名。 */
	function sourceLabel(item: ToolCatalogItem): string {
		if (item.source === 'builtin') return t(locale, 'tools.source.builtin');
		if (item.source === 'studio') return t(locale, 'tools.source.studio');
		const server = item.serverName ?? item.serverCode ?? 'MCP';
		return t(locale, 'tools.source.mcpServer', { server });
	}

	/** 「启用」按钮在来源不可用（MCP 服务器停用）时不可点。 */
	function enableBlocked(item: ToolCatalogItem): boolean {
		return !item.enabled && !item.available;
	}

	function actionTitle(item: ToolCatalogItem): string | undefined {
		if (enableBlocked(item)) {
			return item.source === 'studio'
				? t(locale, 'tools.action.enableBlockedStudio')
				: t(locale, 'tools.action.enableBlocked');
		}
		if (item.enabled && item.usedBy.length > 0) return t(locale, 'tools.inUseHint');
		return undefined;
	}

	async function onSubmit(event: SubmitEvent) {
		const form = event.target;
		if (!(form instanceof HTMLFormElement)) return;
		if ((form.getAttribute('method') ?? 'get').toUpperCase() === 'GET') return;
		event.preventDefault();
		if (busy) return;
		if (actionName(event, form) !== 'toggle') return;
		const fd = new FormData(form);
		busy = true;
		formState = null;
		try {
			await toggleTool(fieldText(fd, 'name'), fd.get('enabled') === 'on');
			pushToast({ kind: 'success', message: t(locale, 'toast.toggled') });
			setDirty(false);
			await invalidateAll();
		} catch (cause) {
			formState = await formFailure(cause, locale);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'tools.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4" onsubmit={onSubmit}>
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'tools.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'tools.description')}</p>
	</header>

	{#if formState?.message}
		<p class="rounded-card border border-danger bg-surface px-3 py-2 text-sm text-danger">
			{formState.message}
		</p>
	{/if}

	<Panel>
		<div class="flex flex-wrap items-center justify-between gap-3">
			<input
				class="min-w-64 rounded-card border border-line bg-surface px-3 py-2 text-sm"
				placeholder={t(locale, 'tools.filter.placeholder')}
				aria-label={t(locale, 'tools.filter.placeholder')}
				bind:value={query}
			/>
			<p class="text-sm text-ink-muted">
				{t(locale, 'tools.summary', { enabled: enabledCount, total: payload.total })}
			</p>
		</div>
	</Panel>

	{#snippet catalogTable(rows: ToolCatalogItem[])}
		<div class="overflow-x-auto">
			<table class="w-full min-w-[760px] text-left text-sm">
				<thead class="text-xs uppercase tracking-wider text-ink-muted">
					<tr>
						<th class="pb-2 pr-4">{t(locale, 'tools.column.tool')}</th>
						<th class="pb-2 pr-4">{t(locale, 'tools.column.source')}</th>
						<th class="pb-2 pr-4">{t(locale, 'tools.column.usedBy')}</th>
						<th class="pb-2 pr-4">
							<span class="inline-flex items-center gap-1">
								{t(locale, 'tools.column.availability')}
								<HelpTip text={t(locale, 'tools.help.availability')} />
							</span>
						</th>
						<th class="pb-2 pr-4">{t(locale, 'common.actions')}</th>
					</tr>
				</thead>
				<tbody>
					{#each rows as item (item.name)}
						<tr class="border-t border-line align-top">
							<td class="py-2 pr-4">
								<div class="font-mono text-xs">{item.name}</div>
								{#if item.description}
									<div class="mt-0.5 text-xs text-ink-muted">{item.description}</div>
								{/if}
								<details class="mt-1 text-xs text-ink-muted">
									<summary class="cursor-pointer">
										{paramCount(item) > 0
											? t(locale, 'tools.params.count', { count: paramCount(item) })
											: t(locale, 'tools.params.none')}
									</summary>
									<pre
										class="mt-1 max-h-40 overflow-auto rounded-card bg-surface-2 p-2 text-[11px]">{JSON.stringify(
											item.parameters,
											null,
											2
										)}</pre>
								</details>
							</td>
							<td class="py-2 pr-4 text-xs">
								<span class="rounded-full border border-line px-2 py-0.5">
									{sourceLabel(item)}
								</span>
							</td>
							<td class="py-2 pr-4 font-mono text-xs">
								{item.usedBy.length ? item.usedBy.join(', ') : '—'}
							</td>
							<td class="py-2 pr-4 text-xs">
								{#if !item.available}
									<span class="text-danger">
										{item.source === 'studio'
											? t(locale, 'tools.state.studioUnavailable')
											: t(locale, 'tools.state.serverDisabled')}
									</span>
								{:else if item.enabled}
									<span>{t(locale, 'tools.state.available')}</span>
								{:else}
									<span class="text-ink-muted">{t(locale, 'tools.state.disabled')}</span>
								{/if}
							</td>
							<td class="py-2 pr-4">
								<form method="POST" action="?/toggle">
									<input type="hidden" name="name" value={item.name} />
									<input type="hidden" name="enabled" value={item.enabled ? 'off' : 'on'} />
									<button
										class={[
											'rounded-card border px-2 py-1 text-xs',
											item.enabled ? 'border-line' : 'border-accent text-accent'
										]}
										type="submit"
										disabled={busy || enableBlocked(item)}
										title={actionTitle(item)}
									>
										{item.enabled
											? t(locale, 'tools.action.disable')
											: t(locale, 'tools.action.enable')}
									</button>
								</form>
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/snippet}

	<Panel title={t(locale, 'tools.group.builtin')}>
		{#if builtin.length === 0}
			<p class="text-sm text-ink-muted">
				{query.trim() ? t(locale, 'tools.noMatch') : t(locale, 'common.empty')}
			</p>
		{:else}
			{@render catalogTable(builtin)}
		{/if}
	</Panel>

	<Panel title={t(locale, 'tools.group.studio')}>
		<p class="mb-3 text-xs text-ink-muted">{t(locale, 'tools.studio.hint')}</p>
		{#if studioUnavailable}
			<p
				class="mb-3 rounded-card border border-danger bg-surface px-3 py-2 text-sm text-danger"
			>
				{t(locale, 'tools.studio.unavailable')}
			</p>
		{/if}
		{#if studio.length === 0}
			<p class="text-sm text-ink-muted">{t(locale, 'tools.noMatch')}</p>
		{:else}
			{@render catalogTable(studio)}
		{/if}
	</Panel>

	<Panel title={t(locale, 'tools.group.mcp')}>
		{#if mcp.length > 0}
			{@render catalogTable(mcp)}
		{:else if !hasMcp}
			<p class="text-sm text-ink-muted">{t(locale, 'tools.mcp.empty')}</p>
			<a
				class="mt-2 inline-block text-sm text-accent underline underline-offset-2"
				href={appPath('/mcp')}
			>
				{t(locale, 'tools.link.mcp')}
			</a>
		{:else}
			<p class="text-sm text-ink-muted">{t(locale, 'tools.noMatch')}</p>
		{/if}
	</Panel>
</section>
