<script lang="ts">
	import { goto } from '$app/navigation';
	import Panel from '../../../lib/components/Panel.svelte';
	import PermissionTree from '../../../lib/components/PermissionTree.svelte';
	import { t, type Locale } from '#lib/i18n';
	import { saveAccessPages } from '#lib/api';
	import { formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import {
		selectedCount,
		selectionFromBindings,
		selectionPayload,
		type TreeSelection
	} from '#lib/permission-tree';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);
	const session = $derived(data.session);
	const isSuperAdmin = $derived(Boolean(session?.principal.isPlatformSuperAdmin));

	/** 当前选中的生效范围；空串代表全局。 */
	let scope = $state('');
	/** 权限树上的选中态：页面 code → 已勾选的权限 id。 */
	let selected = $state<TreeSelection>({});
	let formState = $state<FormState | null>(null);
	let busy = $state(false);

	/** 可选的生效范围：平台超级管理员可以写全局与各租户。 */
	const scopeOptions = $derived.by(() => {
		const tenants = payload.tenantOptions.map((tenant) => ({
			value: tenant,
			label: tenant
		}));
		return isSuperAdmin ? [{ value: '', label: t(locale, 'common.globalScope') }, ...tenants] : tenants;
	});

	/** 某范围内**显式**绑定的权限（租户没有覆盖时是空的，代表回落到全局）。 */
	function bindingsOf(code: string, scopeValue: string): string[] {
		const item = payload.items.find((entry) => entry.code === code);
		const binding = item?.bindings.find(
			(entry) => (entry.tenantId ?? '') === scopeValue
		);
		return binding ? [...binding.permissions] : [];
	}

	/** 默认范围：平台超级管理员落在全局，其余落在自己的租户。 */
	function defaultScope(): string {
		if (isSuperAdmin) return '';
		return session?.principal.tenantId ?? '';
	}

	function applyScope(value: string): void {
		scope = value;
		selected = selectionFromBindings(payload.tree, (code) => bindingsOf(code, value));
	}

	$effect(() => {
		void data.payload;
		formState = null;
		applyScope(defaultScope());
	});

	const count = $derived(selectedCount(payload.tree, selected));
	const isTenantScope = $derived(scope !== '');

	async function onSave(): Promise<void> {
		if (busy) return;
		busy = true;
		formState = null;
		try {
			await saveAccessPages({
				tenantId: scope === '' ? null : scope,
				pages: selectionPayload(payload.tree, selected)
			});
			await goto(appPath('/access/pages'), { invalidateAll: true });
		} catch (cause) {
			formState = await formFailure(cause);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'access.pages.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4">
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'access.pages.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'access.pages.description')}</p>
	</header>

	{#if formState?.message}
		<p class="rounded-card border border-danger bg-surface px-3 py-2 text-sm text-danger">
			{formState.message}
		</p>
	{/if}

	<Panel>
		<div class="flex flex-wrap items-end gap-3">
			<label class="flex flex-col gap-1 text-sm">
				<span class="font-medium">{t(locale, 'access.pages.column.scope')}</span>
				<select
					class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
					name="tenantId"
					value={scope}
					onchange={(event) => applyScope(event.currentTarget.value)}
				>
					{#each scopeOptions as option (option.value)}
						<option value={option.value}>{option.label}</option>
					{/each}
				</select>
			</label>
			<p class="text-xs text-ink-muted">
				{t(locale, 'access.pages.tree.hint')}
			</p>
			{#if isTenantScope}
				<p class="text-xs text-ink-muted">{t(locale, 'access.pages.tree.tenantHint')}</p>
			{/if}
		</div>
	</Panel>

	<Panel>
		<PermissionTree tree={payload.tree} bind:selected disabled={busy} />
		<div class="mt-4 flex flex-wrap items-center gap-3">
			<button
				class="rounded-card bg-accent px-3 py-2 text-sm text-accent-ink disabled:opacity-60"
				type="button"
				disabled={busy}
				onclick={onSave}
			>
				{t(locale, 'common.save')}
			</button>
			<span class="text-xs text-ink-muted">
				{t(locale, 'access.pages.tree.selected', { count })}
			</span>
		</div>
	</Panel>
</section>
