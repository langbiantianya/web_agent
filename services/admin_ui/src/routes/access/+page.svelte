<script lang="ts">
	import { invalidateAll } from '$app/navigation';
	import { untrack } from 'svelte';
	import AccessTree from '../../lib/components/AccessTree.svelte';
	import Field from '../../lib/components/Field.svelte';
	import Panel from '../../lib/components/Panel.svelte';
	import { t, type Locale } from '#lib/i18n';
	import {
		createRole,
		deleteRole,
		saveAccessBindings,
		updateRole,
		updateRoleInheritance
	} from '#lib/api';
	import {
		applyToggle,
		bindingPayload,
		buildBindingTree,
		buildRoleTree,
		selectionFromBindings,
		withToggled,
		type BindingSelection,
		type GroupView,
		type ToggleTarget
	} from '#lib/access-tree';
	import { fieldText, formFailure, type FormState } from '#lib/load';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);
	const session = $derived(data.session);
	const isSuperAdmin = $derived(Boolean(session?.principal.isPlatformSuperAdmin));

	/** 两个视图：给角色授权（角色 × 权限树）/ 配页面与组件的所需权限。 */
	let tab = $state<'roles' | 'bindings'>('roles');
	let search = $state('');
	let domainFilter = $state('');
	let selectedKey = $state('');
	let roleDraft = $state<Set<string>>(new Set());
	let parentsDraft = $state<string[]>([]);
	let createDomain = $state('');
	let createSource = $state('');
	let bindingScope = $state('');
	let bindingSelection = $state<BindingSelection>({});
	let formState = $state<FormState | null>(null);
	let busy = $state(false);

	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);

	function roleKey(role: { code: string; domain: string }): string {
		return `${role.domain}|${role.code}`;
	}

	const filteredRoles = $derived.by(() => {
		const needle = search.trim().toLowerCase();
		return payload.roles.filter(
			(role) =>
				(domainFilter === '' || role.domain === domainFilter) &&
				(needle === '' ||
					role.code.toLowerCase().includes(needle) ||
					role.domain.toLowerCase().includes(needle))
		);
	});

	const selectedRole = $derived(
		payload.roles.find((role) => roleKey(role) === selectedKey) ?? null
	);

	const domainFilterOptions = $derived(payload.domains);

	/** 可选域名：平台超级管理员能写任意域，其余管理员只有本租户域。 */
	const domainOptions = $derived.by(() => {
		if (!isSuperAdmin) return [`tenant:${session?.principal.tenantId ?? ''}`];
		const known = payload.domains;
		const extra = ['tenant:*', '*'].filter((domain) => !known.includes(domain));
		return [...known, ...extra];
	});

	/** 新建角色时「复制权限自」的候选：同一域名下已有的角色。 */
	const createSources = $derived.by(() => {
		const inDomain = payload.roles.filter((role) => role.domain === createDomain);
		return inDomain.length > 0 ? inDomain : payload.roles;
	});

	const parentCandidates = $derived(
		(payload.rolesByDomain[selectedRole?.domain ?? ''] ?? []).filter(
			(code) => code !== selectedRole?.code
		)
	);

	const roleTree = $derived(
		buildRoleTree(
			payload.tree,
			payload.otherPermissions,
			roleDraft,
			t(locale, 'access.workspace.otherPermissions')
		)
	);

	const bindingTree = $derived(buildBindingTree(payload.tree, bindingSelection));

	const scopeOptions = $derived.by(() => {
		const tenants = payload.tenantOptions.map((tenant) => ({
			value: tenant,
			label: tenant
		}));
		return isSuperAdmin
			? [{ value: '', label: t(locale, 'common.globalScope') }, ...tenants]
			: tenants;
	});

	function defaultScope(): string {
		if (isSuperAdmin) return '';
		return session?.principal.tenantId ?? '';
	}

	const bindingCount = $derived(
		Object.values(bindingSelection).reduce((sum, ids) => sum + ids.length, 0)
	);

	/** 角色身上当前账号无权改的权限（不在树上 / 不可绑）：保存时原样带上。 */
	const lockedPermissions = $derived.by(() => {
		if (!selectedRole) return [];
		const editable = collectIds(roleTree);
		return selectedRole.permissions
			.filter((permission) => !editable.has(permission))
			.sort();
	});

	function collectIds(groups: GroupView[]): Set<string> {
		const ids = new Set<string>();
		for (const group of groups) {
			for (const target of group.targets) for (const id of target.ids) ids.add(id);
			for (const page of group.pages) {
				for (const target of page.targets) for (const id of target.ids) ids.add(id);
				for (const component of page.components) {
					for (const target of component.targets) for (const id of target.ids) ids.add(id);
				}
			}
		}
		return ids;
	}

	$effect(() => {
		// 数据刷新（含保存后的 invalidateAll）：保证选中项仍然存在。
		// 用 untrack 读 selectedKey：否则「刚建好的角色还没进 payload 就先被
		// 选中」会在同一次 tick 里被这条 effect 判成失效、又弹回第一个角色。
		const roles = payload.roles;
		const current = untrack(() => selectedKey);
		if (roles.length === 0) {
			selectedKey = '';
			return;
		}
		if (!roles.some((role) => roleKey(role) === current)) {
			selectedKey = roleKey(roles[0]);
		}
	});

	$effect(() => {
		// 切换角色或刷新数据：草稿回到服务端状态。
		const role = selectedRole;
		roleDraft = new Set(role ? role.permissions : []);
		parentsDraft = role ? [...role.parents] : [];
	});

	$effect(() => {
		if (domainOptions.length > 0 && !domainOptions.includes(createDomain)) {
			createDomain = domainOptions[0];
		}
	});

	$effect(() => {
		if (createSources.length === 0) {
			createSource = '';
		} else if (!createSources.some((role) => role.code === createSource)) {
			createSource = createSources[0].code;
		}
	});

	$effect(() => {
		// 「所需权限」草稿：跟随范围切换 / 数据刷新。
		void payload;
		const current = untrack(() => bindingScope);
		const scope = scopeOptions.some((option) => option.value === current)
			? current
			: defaultScope();
		bindingScope = scope;
		bindingSelection = selectionFromBindings(
			payload.tree,
			payload.bindings.pages,
			payload.bindings.components,
			scope === '' ? null : scope
		);
	});

	async function run(action: () => Promise<unknown>): Promise<void> {
		if (busy) return;
		busy = true;
		formState = null;
		try {
			await action();
			await invalidateAll();
		} catch (cause) {
			formState = await formFailure(cause);
		} finally {
			busy = false;
		}
	}

	function selectRole(role: { code: string; domain: string }): void {
		selectedKey = roleKey(role);
		formState = null;
	}

	function onRoleToggle(targets: ToggleTarget[], checked: boolean): void {
		const ids = targets.flatMap((target) => target.ids);
		roleDraft = withToggled(roleDraft, ids, checked);
	}

	function onBindingToggle(targets: ToggleTarget[], checked: boolean): void {
		bindingSelection = applyToggle(bindingSelection, targets, checked);
	}

	function changeScope(value: string): void {
		bindingScope = value;
		bindingSelection = selectionFromBindings(
			payload.tree,
			payload.bindings.pages,
			payload.bindings.components,
			value === '' ? null : value
		);
		formState = null;
	}

	async function savePermissions(): Promise<void> {
		const role = selectedRole;
		if (!role) return;
		await run(() =>
			updateRole(role.code, {
				domain: role.domain,
				permissions: [...roleDraft].sort()
			})
		);
	}

	async function saveInheritance(): Promise<void> {
		const role = selectedRole;
		if (!role) return;
		await run(() =>
			updateRoleInheritance(role.code, {
				domain: role.domain,
				parents: [...parentsDraft].sort()
			})
		);
	}

	async function removeRole(): Promise<void> {
		const role = selectedRole;
		if (!role) return;
		await run(() => deleteRole(role.code, role.domain));
	}

	async function saveBindings(): Promise<void> {
		const body = bindingPayload(payload.tree, bindingSelection);
		await run(() =>
			saveAccessBindings({
				tenantId: bindingScope === '' ? null : bindingScope,
				pages: body.pages,
				components: body.components
			})
		);
	}

	async function onCreateRole(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		const form = event.currentTarget;
		if (!(form instanceof HTMLFormElement)) return;
		const fd = new FormData(form);
		const source = payload.roles.find(
			(role) => role.code === createSource && role.domain === createDomain
		) ?? payload.roles.find((role) => role.code === createSource);
		await run(async () => {
			const created = await createRole({
				code: fieldText(fd, 'code').trim(),
				domain: createDomain,
				permissions: source ? [...source.permissions] : []
			});
			selectedKey = roleKey(created);
			tab = 'roles';
		});
	}
</script>

<svelte:head>
	<title>{t(locale, 'access.workspace.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4">
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'access.workspace.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'access.workspace.description')}</p>
	</header>

	{#if formState?.message}
		<p
			class="rounded-card border border-danger bg-surface px-3 py-2 text-sm text-danger"
			role="alert"
		>
			{formState.message}
		</p>
	{/if}

	<div class="flex flex-wrap gap-2" role="tablist">
		<button
			type="button"
			role="tab"
			aria-selected={tab === 'roles'}
			class="rounded-card border px-3 py-1.5 text-sm {tab === 'roles'
				? 'border-accent bg-accent text-accent-ink'
				: 'border-line bg-surface'}"
			onclick={() => (tab = 'roles')}
		>
			{t(locale, 'access.workspace.tab.roles')}
		</button>
		<button
			type="button"
			role="tab"
			aria-selected={tab === 'bindings'}
			class="rounded-card border px-3 py-1.5 text-sm {tab === 'bindings'
				? 'border-accent bg-accent text-accent-ink'
				: 'border-line bg-surface'}"
			onclick={() => (tab = 'bindings')}
		>
			{t(locale, 'access.workspace.tab.bindings')}
		</button>
	</div>

	{#if tab === 'roles'}
		<div class="grid grid-cols-1 gap-4 xl:grid-cols-[340px_minmax(0,1fr)]">
			<div class="flex flex-col gap-4">
				<Panel title={t(locale, 'access.workspace.roles.heading')}>
					<div class="flex flex-col gap-3">
						<div class="flex flex-wrap gap-2">
							<input
								class="min-w-0 flex-1 rounded-card border border-line bg-surface px-3 py-2 text-sm"
								type="search"
								placeholder={t(locale, 'access.workspace.roles.search')}
								aria-label={t(locale, 'access.workspace.roles.search')}
								bind:value={search}
							/>
							<select
								class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
								aria-label={t(locale, 'common.domain')}
								bind:value={domainFilter}
							>
								<option value="">{t(locale, 'access.workspace.roles.domainAll')}</option>
								{#each domainFilterOptions as domain (domain)}
									<option value={domain}>{domain}</option>
								{/each}
							</select>
						</div>

						<ul class="flex max-h-[420px] flex-col gap-1 overflow-y-auto" data-testid="role-list">
							{#each filteredRoles as role (roleKey(role))}
								<li>
									<button
										type="button"
										class="w-full rounded-card border px-3 py-2 text-left text-sm {roleKey(role) ===
										selectedKey
											? 'border-accent bg-surface-2'
											: 'border-line bg-surface'}"
										aria-pressed={roleKey(role) === selectedKey}
										onclick={() => selectRole(role)}
									>
										<span class="flex flex-wrap items-center gap-2">
											<span class="font-mono text-xs font-semibold">{role.code}</span>
											<span class="font-mono text-[11px] text-ink-muted">{role.domain}</span>
										</span>
										<span class="mt-1 block text-[11px] text-ink-muted">
											{t(locale, 'access.workspace.roles.members', { count: role.memberCount })} ·
											{t(locale, 'access.workspace.roles.mappings', {
												count: role.mappingCount
											})}
										</span>
									</button>
								</li>
							{:else}
								<li class="text-sm text-ink-muted">{t(locale, 'common.empty')}</li>
							{/each}
						</ul>
					</div>
				</Panel>

				<Panel title={t(locale, 'access.workspace.roles.create')}>
					<form class="flex flex-col gap-3" onsubmit={onCreateRole}>
						<Field
							label={t(locale, 'access.workspace.roles.code')}
							name="code"
							required
							error={fieldErrors.code}
						/>
						<label class="flex flex-col gap-1 text-sm">
							<span class="font-medium">{t(locale, 'access.workspace.roles.domain')}</span>
							<select
								class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
								bind:value={createDomain}
							>
								{#each domainOptions as domain (domain)}
									<option value={domain}>{domain}</option>
								{/each}
							</select>
						</label>
						<label class="flex flex-col gap-1 text-sm">
							<span class="font-medium">{t(locale, 'access.workspace.roles.copyFrom')}</span>
							<select
								class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
								bind:value={createSource}
							>
								{#each createSources as role (roleKey(role))}
									<option value={role.code}>{role.code}</option>
								{/each}
							</select>
						</label>
						<button
							class="self-start rounded-card bg-accent px-3 py-2 text-sm text-accent-ink disabled:opacity-60"
							type="submit"
							disabled={busy || createSources.length === 0}
						>
							{t(locale, 'access.workspace.roles.createSubmit')}
						</button>
					</form>
				</Panel>
			</div>

			<Panel>
				{#if selectedRole}
					<div class="flex flex-col gap-4">
						<header class="flex flex-wrap items-center gap-2">
							<h2 class="font-mono text-lg font-semibold">{selectedRole.code}</h2>
							<span class="rounded-card border border-line px-2 py-0.5 font-mono text-xs text-ink-muted">
								{selectedRole.domain}
							</span>
							{#if selectedRole.builtin}
								<span class="rounded-card border border-line px-2 py-0.5 text-xs text-ink-muted">
									{t(locale, 'common.builtin')}
								</span>
							{/if}
							<span class="text-xs text-ink-muted">
								{t(locale, 'access.workspace.roles.members', {
									count: selectedRole.memberCount
								})} ·
								{t(locale, 'access.workspace.roles.mappings', {
									count: selectedRole.mappingCount
								})}
							</span>
						</header>

						<div class="flex flex-col gap-2">
							<h3 class="text-sm font-medium">{t(locale, 'access.workspace.editor.permissions')}</h3>
							<AccessTree
								groups={roleTree}
								disabled={busy}
								criticalLabel={t(locale, 'access.workspace.critical')}
								onchange={onRoleToggle}
							/>
							{#if lockedPermissions.length > 0}
								<p class="text-xs text-ink-muted">
									{t(locale, 'access.workspace.editor.locked', {
										permissions: lockedPermissions.join(', ')
									})}
								</p>
							{/if}
							<div class="flex flex-wrap items-center gap-3">
								<button
									class="rounded-card bg-accent px-3 py-2 text-sm text-accent-ink disabled:opacity-60"
									type="button"
									disabled={busy}
									onclick={savePermissions}
								>
									{t(locale, 'access.workspace.editor.save')}
								</button>
								<span class="text-xs text-ink-muted">
									{t(locale, 'access.workspace.editor.selected', { count: roleDraft.size })}
								</span>
							</div>
						</div>

						<div class="flex flex-col gap-2 border-t border-line pt-4">
							<h3 class="text-sm font-medium">{t(locale, 'access.workspace.editor.inheritance')}</h3>
							<div class="flex flex-wrap gap-2">
								{#each parentCandidates as candidate (candidate)}
									<label
										class="flex items-center gap-2 rounded-card border border-line px-2 py-1 text-sm"
									>
										<input type="checkbox" value={candidate} bind:group={parentsDraft} />
										<span class="font-mono text-xs">{candidate}</span>
									</label>
								{:else}
									<p class="text-sm text-ink-muted">
										{t(locale, 'access.workspace.editor.noParents')}
									</p>
								{/each}
							</div>
							<div class="flex flex-wrap items-center gap-3">
								<button
									class="rounded-card border border-line px-3 py-2 text-sm disabled:opacity-60"
									type="button"
									disabled={busy || parentCandidates.length === 0}
									onclick={saveInheritance}
								>
									{t(locale, 'access.workspace.editor.saveInheritance')}
								</button>
								{#if selectedRole.canDelete}
									<button
										class="rounded-card border border-danger px-3 py-2 text-sm text-danger disabled:opacity-60"
										type="button"
										disabled={busy}
										onclick={removeRole}
									>
										{t(locale, 'access.workspace.editor.delete')}
									</button>
								{/if}
							</div>
						</div>
					</div>
				{:else}
					<p class="text-sm text-ink-muted">{t(locale, 'access.workspace.editor.select')}</p>
				{/if}
			</Panel>
		</div>
	{:else}
		<Panel>
			<div class="flex flex-wrap items-end gap-3">
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'access.workspace.bindings.scope')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						value={bindingScope}
						onchange={(event) => changeScope(event.currentTarget.value)}
					>
						{#each scopeOptions as option (option.value)}
							<option value={option.value}>{option.label}</option>
						{/each}
					</select>
				</label>
				<div class="flex max-w-2xl flex-col gap-1 text-xs text-ink-muted">
					<p>{t(locale, 'access.workspace.bindings.hint')}</p>
					{#if bindingScope !== ''}
						<p>{t(locale, 'access.workspace.bindings.tenantHint')}</p>
					{/if}
				</div>
			</div>
		</Panel>

		<Panel>
			<AccessTree
				groups={bindingTree}
				disabled={busy}
				criticalLabel={t(locale, 'access.workspace.critical')}
				onchange={onBindingToggle}
			/>
			<div class="mt-4 flex flex-wrap items-center gap-3">
				<button
					class="rounded-card bg-accent px-3 py-2 text-sm text-accent-ink disabled:opacity-60"
					type="button"
					disabled={busy}
					onclick={saveBindings}
				>
					{t(locale, 'access.workspace.bindings.save')}
				</button>
				<span class="text-xs text-ink-muted">
					{t(locale, 'access.workspace.bindings.selected', { count: bindingCount })}
				</span>
			</div>
		</Panel>
	{/if}
</section>