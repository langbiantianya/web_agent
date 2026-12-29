<script lang="ts">
	import { invalidateAll } from '$app/navigation';
	import { untrack } from 'svelte';
	import AccessTree from '../../lib/components/AccessTree.svelte';
	import Button from '../../lib/components/Button.svelte';
	import Field from '../../lib/components/Field.svelte';
	import Panel from '../../lib/components/Panel.svelte';
	import { t, type Locale, type MessageKey } from '#lib/i18n';
	import { askConfirm } from '#lib/confirm.svelte';
	import { pushToast } from '#lib/toast.svelte';
	import { setDirty, trackFormDirty } from '#lib/dirty.svelte';
	import { shouldResetBindingDraft, shouldResetRoleDraft } from '#lib/access-draft';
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

	/** 两个视图：给角色授权（角色 × 权限树）/ 配页面与组件的所需权限。 */
	let tab = $state<'roles' | 'bindings'>('roles');
	let search = $state('');
	let selectedCode = $state('');
	let roleDraft = $state<Set<string>>(new Set());
	let parentsDraft = $state<string[]>([]);
	let createSource = $state('');
	let bindingSelection = $state<BindingSelection>({});
	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	let createForm = $state<HTMLFormElement | null>(null);
	/** 上一次把草稿同步成服务端状态时的角色 code / 数据版本。 */
	let lastCode = $state('');
	let payloadVersion = $state(0);
	let lastVersion = $state(0);
	let bindingsLoaded = $state(false);

	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);

	const filteredRoles = $derived.by(() => {
		const needle = search.trim().toLowerCase();
		return payload.roles.filter(
			(role) => needle === '' || role.code.toLowerCase().includes(needle)
		);
	});

	const selectedRole = $derived(
		payload.roles.find((role) => role.code === selectedCode) ?? null
	);

	/** 新建角色时「复制权限自」的候选：全部现有角色（角色不分域名）。 */
	const createSources = $derived(payload.roles);

	/** 继承候选：除自己以外的全部角色。 */
	const parentCandidates = $derived(
		payload.roles
			.map((role) => role.code)
			.filter((code) => code !== selectedRole?.code)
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
		// 用 untrack 读 selectedCode：否则「刚建好的角色还没进 payload 就先被
		// 选中」会在同一次 tick 里被这条 effect 判成失效、又弹回第一个角色。
		const roles = payload.roles;
		const current = untrack(() => selectedCode);
		if (roles.length === 0) {
			selectedCode = '';
			return;
		}
		if (!roles.some((role) => role.code === current)) {
			selectedCode = roles[0].code;
		}
	});

	$effect(() => {
		// 只在「角色」标签下选中角色变化时重置草稿；切标签、保存绑定引发的数据刷新不覆盖。
		const role = selectedRole;
		const code = role?.code ?? '';
		if (!shouldResetRoleDraft({ tab, selectedCode: code, lastCode })) return;
		roleDraft = new Set(role ? role.permissions : []);
		parentsDraft = role ? [...role.parents] : [];
		lastCode = code;
	});

	$effect(() => {
		if (createSources.length === 0) {
			createSource = '';
		} else if (!createSources.some((role) => role.code === createSource)) {
			createSource = createSources[0].code;
		}
	});

	$effect(() => {
		// 「所需权限」草稿：首次加载同步一次；之后只在 bindings 标签下、版本前进（自己保存成功）时重置。
		// 在 roles 标签下数据刷新只同步基线版本，不动草稿；切回 bindings 时不会因此覆盖草稿。
		const version = payloadVersion;
		if (!bindingsLoaded) {
			bindingSelection = selectionFromBindings(
				payload.tree,
				payload.bindings.pages,
				payload.bindings.components
			);
			bindingsLoaded = true;
			lastVersion = version;
			return;
		}
		if (shouldResetBindingDraft({ tab, payloadVersion: version, lastVersion })) {
			bindingSelection = selectionFromBindings(
				payload.tree,
				payload.bindings.pages,
				payload.bindings.components
			);
			lastVersion = version;
		} else if (tab !== 'bindings') {
			lastVersion = version;
		}
	});

	$effect(() => {
		if (!createForm) return;
		setDirty(false);
		const stop = trackFormDirty(createForm);
		return () => {
			stop();
			setDirty(false);
		};
	});

	async function run(action: () => Promise<unknown>, successKey: MessageKey): Promise<void> {
		if (busy) return;
		busy = true;
		formState = null;
		try {
			await action();
			await invalidateAll();
			payloadVersion += 1;
			pushToast({ kind: 'success', message: t(locale, successKey) });
			setDirty(false);
		} catch (cause) {
			formState = await formFailure(cause, locale);
		} finally {
			busy = false;
		}
	}

	function selectRole(role: { code: string }): void {
		selectedCode = role.code;
		formState = null;
	}

	function selectTab(next: 'roles' | 'bindings'): void {
		if (tab === next) return;
		tab = next;
	}

	function onRoleToggle(targets: ToggleTarget[], checked: boolean): void {
		const ids = targets.flatMap((target) => target.ids);
		roleDraft = withToggled(roleDraft, ids, checked);
		setDirty(true);
	}

	function onBindingToggle(targets: ToggleTarget[], checked: boolean): void {
		bindingSelection = applyToggle(bindingSelection, targets, checked);
		setDirty(true);
	}

	async function savePermissions(): Promise<void> {
		const role = selectedRole;
		if (!role) return;
		await run(() => updateRole(role.code, { permissions: [...roleDraft].sort() }), 'toast.saved');
	}

	async function saveInheritance(): Promise<void> {
		const role = selectedRole;
		if (!role) return;
		await run(
			() => updateRoleInheritance(role.code, { parents: [...parentsDraft].sort() }),
			'toast.saved'
		);
	}

	async function removeRole(): Promise<void> {
		const role = selectedRole;
		if (!role) return;
		const ok = await askConfirm({
			title: `删除角色「${role.code}」`,
			description: '该角色的用户会立刻失去对应权限；角色继承关系一并删除。不可撤销。',
			confirmLabel: '删除',
			danger: true
		});
		if (!ok) return;
		await run(() => deleteRole(role.code), 'toast.deleted');
	}

	async function saveBindings(): Promise<void> {
		const body = bindingPayload(payload.tree, bindingSelection);
		await run(
			() =>
				saveAccessBindings({
					pages: body.pages,
					components: body.components
				}),
			'toast.saved'
		);
	}

	async function onCreateRole(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		const form = event.currentTarget;
		if (!(form instanceof HTMLFormElement)) return;
		const fd = new FormData(form);
		const source = payload.roles.find((role) => role.code === createSource);
		await run(async () => {
			const created = await createRole({
				code: fieldText(fd, 'code').trim(),
				permissions: source ? [...source.permissions] : []
			});
			selectedCode = created.code;
			tab = 'roles';
		}, 'toast.created');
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
			onclick={() => selectTab('roles')}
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
			onclick={() => selectTab('bindings')}
		>
			{t(locale, 'access.workspace.tab.bindings')}
		</button>
	</div>

	{#if tab === 'roles'}
		<div class="grid grid-cols-1 gap-4 xl:grid-cols-[340px_minmax(0,1fr)]">
			<div class="flex flex-col gap-4">
				<Panel title={t(locale, 'access.workspace.roles.heading')}>
					<div class="flex flex-col gap-3">
						<input
							class="min-w-0 rounded-card border border-line bg-surface px-3 py-2 text-sm"
							type="search"
							placeholder={t(locale, 'access.workspace.roles.search')}
							aria-label={t(locale, 'access.workspace.roles.search')}
							bind:value={search}
						/>

						<ul class="flex max-h-[420px] flex-col gap-1 overflow-y-auto" data-testid="role-list">
							{#each filteredRoles as role (role.code)}
								<li>
									<button
										type="button"
										class="w-full rounded-card border px-3 py-2 text-left text-sm {role.code ===
										selectedCode
											? 'border-accent bg-surface-2'
											: 'border-line bg-surface'}"
										aria-pressed={role.code === selectedCode}
										onclick={() => selectRole(role)}
									>
										<span class="flex flex-wrap items-center gap-2">
											<span class="font-mono text-xs font-semibold">{role.code}</span>
											{#if role.builtin}
												<span
													class="rounded-card border border-line px-1.5 text-[10px] uppercase tracking-wide text-ink-muted"
												>
													{t(locale, 'common.builtin')}
												</span>
											{/if}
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
					<form class="flex flex-col gap-3" onsubmit={onCreateRole} bind:this={createForm}>
						<Field
							label={t(locale, 'access.workspace.roles.code')}
							name="code"
							required
							error={fieldErrors.code}
						/>
						<label class="flex flex-col gap-1 text-sm">
							<span class="font-medium">{t(locale, 'access.workspace.roles.copyFrom')}</span>
							<select
								class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
								bind:value={createSource}
							>
								{#each createSources as role (role.code)}
									<option value={role.code}>{role.code}</option>
								{/each}
							</select>
						</label>
						<Button
							variant="primary"
							type="submit"
							class="self-start"
							busy={busy}
							disabled={busy || createSources.length === 0}
						>
							{t(locale, 'access.workspace.roles.createSubmit')}
						</Button>
					</form>
				</Panel>
			</div>

			<Panel>
				{#if selectedRole}
					<div class="flex flex-col gap-4">
						<header class="flex flex-wrap items-center gap-2">
							<h2 class="font-mono text-lg font-semibold">{selectedRole.code}</h2>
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
								<Button
									variant="primary"
									type="button"
									busy={busy}
									disabled={busy}
									onclick={savePermissions}
								>
									{t(locale, 'access.workspace.editor.save')}
								</Button>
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
										<input
											type="checkbox"
											value={candidate}
											bind:group={parentsDraft}
											onchange={() => setDirty(true)}
										/>
										<span class="font-mono text-xs">{candidate}</span>
									</label>
								{:else}
									<p class="text-sm text-ink-muted">
										{t(locale, 'access.workspace.editor.noParents')}
									</p>
								{/each}
							</div>
							<div class="flex flex-wrap items-center gap-3">
								<Button
									type="button"
									busy={busy}
									disabled={busy || parentCandidates.length === 0}
									onclick={saveInheritance}
								>
									{t(locale, 'access.workspace.editor.saveInheritance')}
								</Button>
								{#if selectedRole.canDelete}
									<Button
										variant="danger"
										type="button"
										disabled={busy}
										onclick={removeRole}
									>
										{t(locale, 'access.workspace.editor.delete')}
									</Button>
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
			<div class="flex max-w-2xl flex-col gap-1 text-xs text-ink-muted">
				<p>{t(locale, 'access.workspace.bindings.hint')}</p>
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
				<Button
					variant="primary"
					type="button"
					busy={busy}
					disabled={busy}
					onclick={saveBindings}
				>
					{t(locale, 'access.workspace.bindings.save')}
				</Button>
				<span class="text-xs text-ink-muted">
					{t(locale, 'access.workspace.bindings.selected', { count: bindingCount })}
				</span>
			</div>
		</Panel>
	{/if}
</section>