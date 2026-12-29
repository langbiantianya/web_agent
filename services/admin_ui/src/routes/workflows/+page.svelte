<script lang="ts">
	import { goto, invalidateAll } from '$app/navigation';
	import Button from '../../lib/components/Button.svelte';
	import Field from '../../lib/components/Field.svelte';
	import Panel from '../../lib/components/Panel.svelte';
	import Toolbar from '../../lib/components/Toolbar.svelte';
	import { t, type Locale } from '#lib/i18n';
	import { askConfirm } from '#lib/confirm.svelte';
	import { pushToast } from '#lib/toast.svelte';
	import { isDirty, setDirty, trackFormDirty } from '#lib/dirty.svelte';
	import { createWorkflow, deleteWorkflow, toggleWorkflow, undoDelete } from '#lib/api';
	import { actionName, fieldOn, fieldText, formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import type { WorkflowInput } from '#lib/types';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);

	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	let templateId = $state('single');
	const templates = $derived(payload.options.templates ?? []);
	const selectedTemplate = $derived(templates.find((item) => item.id === templateId) ?? templates[0] ?? null);

	function templateLabel(template: { name: string; nameEn: string }): string {
		return locale === 'zh-CN' ? template.name : template.nameEn;
	}

	function templateDescription(template: { description: string; descriptionEn: string }): string {
		return locale === 'zh-CN' ? template.description : template.descriptionEn;
	}
	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);
	const sorts = $derived([
		{ value: '', label: t(locale, 'workflows.sort.default') },
		{ value: 'name', label: t(locale, 'workflows.sort.name') },
		{ value: 'code', label: t(locale, 'workflows.sort.code') }
	]);

	$effect(() => {
		void data.payload;
		formState = null;
	});

	let createForm = $state<HTMLFormElement | null>(null);

	$effect(() => {
		if (!createForm) return;
		setDirty(false);
		const stop = trackFormDirty(createForm);
		return () => {
			stop();
			setDirty(false);
		};
	});

	/** 表单 → 工作流创建载荷；名称与初始 Agent 合法性由后端校验。 */
	function readInput(fd: FormData): WorkflowInput {
		const input: WorkflowInput = {
			name: fieldText(fd, 'name'),
			description: fieldText(fd, 'description'),
			agentCode: fieldText(fd, 'agentCode'),
			enabled: fieldOn(fd, 'enabled')
		};
		const selected = fieldText(fd, 'templateId').trim();
		if (selected) input.templateId = selected;
		return input;
	}

	async function onSubmit(event: SubmitEvent) {
		const form = event.target;
		if (!(form instanceof HTMLFormElement)) return;
		// GET 表单（搜索/排序/分页/审计筛选）交给浏览器正常导航。
		if ((form.getAttribute('method') ?? 'get').toUpperCase() === 'GET') return;
		event.preventDefault();
		if (busy) return;
		const action = actionName(event, form);
		const fd = new FormData(form);
		// 评审盲区③：行内启停/删除成功后会清掉新建区的未保存草稿，先确认再执行。
		if (isDirty() && form !== createForm) {
			const go = await askConfirm({
				title: '丢弃未保存的编辑？',
				description: '当前编辑/新建表单里有未保存的修改，继续这个操作会把它们丢弃。',
				confirmLabel: '继续',
				danger: true
			});
			if (!go) return;
		}
		let deleteCode = '';
		if (action === 'delete') {
			deleteCode = fieldText(fd, 'code');
			const ok = await askConfirm({
				title: `删除工作流「${deleteCode}」`,
				description: '绑定它的 Agent 会失去编排，运行时按单 Agent 兜底。',
				confirmLabel: '删除',
				danger: true
			});
			if (!ok) return;
			if (busy) return;
		}
		busy = true;
		formState = null;
		try {
			if (action === 'create') {
				await createWorkflow(readInput(fd));
			} else if (action === 'toggle') {
				await toggleWorkflow(fieldText(fd, 'code'), fd.get('enabled') === 'on');
			} else if (action === 'delete') {
				const undoId = await deleteWorkflow(deleteCode);
				pushToast({
					kind: 'success',
					message: t(locale, 'toast.deleted'),
					timeout: 0,
					action: undoId
						? {
								label: t(locale, 'common.undo'),
								failedMessage: t(locale, 'toast.actionFailed'),
								run: async () => {
									await undoDelete(undoId);
									await invalidateAll();
								}
							}
						: undefined
				});
				setDirty(false);
				await invalidateAll();
				return;
			}
			const successKey =
				action === 'create'
					? 'toast.created'
					: action === 'toggle'
						? 'toast.toggled'
						: 'toast.saved';
			pushToast({ kind: 'success', message: t(locale, successKey) });
			setDirty(false);
			await goto(appPath('/workflows'), { invalidateAll: true });
		} catch (cause) {
			formState = await formFailure(cause, locale);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'workflows.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4" onsubmit={onSubmit}>
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'workflows.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'workflows.description')}</p>
	</header>

	{#if formState?.message}
		<p class="rounded-card border border-danger bg-surface px-3 py-2 text-sm text-danger">
			{formState.message}
		</p>
	{/if}

	<Panel>
		<Toolbar
			q={payload.page.q}
			sort={payload.page.sort}
			page={payload.page.page}
			total={payload.total}
			size={payload.page.size}
			{sorts}
			searchLabel={t(locale, 'common.search')}
			sortLabel={t(locale, 'common.sort')}
			applyLabel={t(locale, 'common.apply')}
			summary={t(locale, 'common.total', { count: payload.total })}
			prevLabel={t(locale, 'common.prev')}
			nextLabel={t(locale, 'common.next')}
		/>
	</Panel>

	<Panel>
		{#if payload.items.length === 0}
			<p class="text-sm text-ink-muted">{t(locale, 'common.empty')}</p>
		{:else}
			<div class="overflow-x-auto">
				<table class="w-full min-w-[720px] text-left text-sm">
					<thead class="text-xs uppercase tracking-wider text-ink-muted">
						<tr>
							<th class="pb-2 pr-4">{t(locale, 'common.code')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.name')}</th>
							<th class="pb-2 pr-4">{t(locale, 'workflows.column.nodes')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.actions')}</th>
						</tr>
					</thead>
					<tbody>
						{#each payload.items as item (item.code)}
							<tr class="border-t border-line">
								<td class="py-2 pr-4 font-mono text-xs">{item.code}</td>
								<td class="py-2 pr-4">{item.name}</td>
								<td class="py-2 pr-4">{item.nodeCount}</td>
								<td class="py-2 pr-4">
									<div class="flex items-center gap-2">
										<a
											class="rounded-card border border-line px-2 py-1 text-xs"
											href={appPath(`/workflows/${encodeURIComponent(item.code)}`)}
										>
											{t(locale, 'common.edit')}
										</a>
										<form method="POST" action="?/toggle">
											<input type="hidden" name="code" value={item.code} />
											<input type="hidden" name="enabled" value={item.enabled ? 'off' : 'on'} />
											<button class="rounded-card border border-line px-2 py-1 text-xs" type="submit" disabled={busy}>
												{item.enabled
													? t(locale, 'common.enabled')
													: t(locale, 'common.disabled')}
											</button>
										</form>
										<form method="POST" action="?/delete">
											<input type="hidden" name="code" value={item.code} />
											<button
												class="rounded-card border border-danger px-2 py-1 text-xs text-danger"
												type="submit"
												disabled={busy}
											>
												{t(locale, 'common.delete')}
											</button>
										</form>
									</div>
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	</Panel>

	<Panel title={t(locale, 'common.create')}>
		<form class="flex flex-col gap-3" method="POST" action="?/create" bind:this={createForm}>
			<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'workflows.field.agent')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						name="agentCode"
					>
						{#each payload.options.agents as agent (agent.code)}
							<option value={agent.code}>{agent.name}</option>
						{/each}
					</select>
					{#if fieldErrors.agentCode}
						<span class="text-xs text-danger">{fieldErrors.agentCode}</span>
					{/if}
				</label>
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'workflows.field.template')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						name="templateId"
						bind:value={templateId}
					>
						{#each templates as template (template.id)}
							<option value={template.id}>{templateLabel(template)}</option>
						{/each}
					</select>
					<span class="text-xs text-ink-muted">{t(locale, 'workflows.template.hint')}</span>
					{#if selectedTemplate}
						<span
							class="rounded-card border border-line bg-surface px-3 py-2 text-xs text-ink-muted"
						>
							{templateDescription(selectedTemplate)}
						</span>
					{/if}
					{#if fieldErrors.templateId}
						<span class="text-xs text-danger">{fieldErrors.templateId}</span>
					{/if}
				</label>
			</div>
			<Field
				label={t(locale, 'workflows.field.name')}
				name="name"
				hint={t(locale, 'workflows.field.nameHint')}
				error={fieldErrors.name}
			/>
			<details class="rounded-card border border-line px-3 py-2">
				<summary class="cursor-pointer text-sm font-medium">
					{t(locale, 'common.advanced')}
				</summary>
				<div class="mt-3 flex flex-col gap-3">
					<Field
						label={t(locale, 'workflows.field.description')}
						name="description"
						error={fieldErrors.description}
					/>
					<label class="flex items-center gap-2 text-sm">
						<input type="checkbox" name="enabled" checked />
						<span>{t(locale, 'workflows.field.enabled')}</span>
					</label>
				</div>
			</details>
			<div class="flex gap-2">
				<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
					{t(locale, 'common.create')}
				</Button>
			</div>
		</form>
	</Panel>
</section>
