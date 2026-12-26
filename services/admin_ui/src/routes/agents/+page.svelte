<script lang="ts">
	import { goto } from '$app/navigation';
	import Panel from '../../lib/components/Panel.svelte';
	import Toolbar from '../../lib/components/Toolbar.svelte';
	import AgentForm from './AgentForm.svelte';
	import { t, type Locale } from '#lib/i18n';
	import { createAgent, deleteAgent, toggleAgent, undoDelete, updateAgent } from '#lib/api';
	import type { AgentInput } from '#lib/types';
	import { actionName, fieldList, fieldOn, fieldText, formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);
	const editing = $derived(payload.items.find((item) => item.code === data.editing) ?? null);

	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	/** 新建成功后自增，用来 `{#key}` 重建新建表单、清掉上一次填的值。 */
	let createEpoch = $state(0);
	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);
	/** 工作流 code → 名称，列表里显示人读的名字。 */
	const workflowNames = $derived(
		new Map(payload.options.workflows.map((workflow) => [workflow.code, workflow.name]))
	);
	const sorts = $derived([
		{ value: '', label: t(locale, 'agents.sort.default') },
		{ value: 'name', label: t(locale, 'agents.sort.name') },
		{ value: 'code', label: t(locale, 'agents.sort.code') },
		{ value: 'created', label: t(locale, 'agents.sort.created') }
	]);

	$effect(() => {
		void data.payload;
		formState = null;
	});

	/** 把表单读成 Agent 写入形状；业务校验全部由后端完成（含 responseSchema 解析）。 */
	function readInput(fd: FormData): AgentInput {
		const input: AgentInput = {
			name: fieldText(fd, 'name'),
			description: fieldText(fd, 'description'),
			systemPrompt: fieldText(fd, 'systemPrompt'),
			model: fieldText(fd, 'model'),
			llmEndpointCode: fieldText(fd, 'llmEndpointCode'),
			tools: fieldList(fd, 'tools'),
			skills: fieldList(fd, 'skills'),
			responseFormat: fieldText(fd, 'responseFormat'),
			responseSchema: fieldText(fd, 'responseSchema'),
			workflowCode: fieldText(fd, 'workflowCode'),
			enabled: fieldOn(fd, 'enabled')
		};
		// 数值以**原始字符串**交给后端校验：前端不复制范围规则，也不把非法输入
		// 静默变成 0。留空则不提交，更新时保持原值；maxToolRounds 留空表示清除
		// Agent 级覆盖、回落到全局默认。
		const temperature = fieldText(fd, 'temperature').trim();
		if (temperature) input.temperature = temperature;
		const maxTokens = fieldText(fd, 'maxTokens').trim();
		if (maxTokens) input.maxTokens = maxTokens;
		const maxToolRounds = fieldText(fd, 'maxToolRounds').trim();
		input.maxToolRounds = maxToolRounds || null;
		const skillMode = fieldText(fd, 'skillMode').trim();
		if (skillMode) input.skillMode = skillMode;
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
		busy = true;
		formState = null;
		try {
			if (action === 'create') {
				const code = fieldText(fd, 'code').trim();
				const input = readInput(fd);
				await createAgent(code ? { ...input, code } : input);
				createEpoch += 1;
			} else if (action === 'update') {
				await updateAgent(fieldText(fd, 'code').trim(), readInput(fd));
			} else if (action === 'toggle') {
				await toggleAgent(fieldText(fd, 'code'), fd.get('enabled') === 'on');
			} else if (action === 'delete') {
				const undoId = await deleteAgent(fieldText(fd, 'code'));
				await goto(appPath('/agents') + (undoId ? `?undo=${undoId}` : ''), { invalidateAll: true });
				return;
			} else if (action === 'undo') {
				await undoDelete(Number(fd.get('undoId') ?? '0'));
			}
			await goto(appPath('/agents'), { invalidateAll: true });
		} catch (cause) {
			formState = await formFailure(cause);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'agents.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4" onsubmit={onSubmit}>
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'agents.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'agents.description')}</p>
	</header>

	{#if formState?.message}
		<p class="rounded-card border border-danger bg-surface px-3 py-2 text-sm text-danger">
			{formState.message}
		</p>
	{/if}

	{#if data.undoId}
		<form
			class="flex items-center gap-3 rounded-card border border-line bg-surface px-3 py-2 text-sm"
			method="POST"
			action="?/undo"
		>
			<input type="hidden" name="undoId" value={data.undoId} />
			<span class="text-ink-muted">{t(locale, 'common.undoHint')}</span>
			<button class="rounded-card border border-line px-2 py-1 text-xs" type="submit">
				{t(locale, 'common.undo')}
			</button>
		</form>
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
							<th class="pb-2 pr-4">{t(locale, 'agents.column.endpoint')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.model')}</th>
							<th class="pb-2 pr-4">{t(locale, 'agents.column.response')}</th>
							<th class="pb-2 pr-4">{t(locale, 'agents.column.workflow')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.actions')}</th>
						</tr>
					</thead>
					<tbody>
						{#each payload.items as item (item.code)}
							<tr class="border-t border-line">
								<td class="py-2 pr-4 font-mono text-xs">{item.code}</td>
								<td class="py-2 pr-4">{item.name}</td>
								<td class="py-2 pr-4">{item.llmEndpointCode || '—'}</td>
								<td class="py-2 pr-4">{item.model || '—'}</td>
								<td class="py-2 pr-4">
									{t(locale, `agents.responseFormat.${item.responseFormat}` as 'agents.responseFormat.text')}
								</td>
								<td class="py-2 pr-4">
									{item.workflowCode
										? (workflowNames.get(item.workflowCode) ?? item.workflowCode)
										: '—'}
								</td>
								<td class="py-2 pr-4">
									<div class="flex items-center gap-2">
										<form method="POST" action="?/toggle">
											<input type="hidden" name="code" value={item.code} />
											<input type="hidden" name="enabled" value={item.enabled ? 'off' : 'on'} />
											<button class="rounded-card border border-line px-2 py-1 text-xs" type="submit">
												{item.enabled
													? t(locale, 'common.enabled')
													: t(locale, 'common.disabled')}
											</button>
										</form>
										<a
											class="rounded-card border border-line px-2 py-1 text-xs"
											href="?edit={encodeURIComponent(item.code)}"
										>
											{t(locale, 'common.edit')}
										</a>
										<form method="POST" action="?/delete">
											<input type="hidden" name="code" value={item.code} />
											<button
												class="rounded-card border border-danger px-2 py-1 text-xs text-danger"
												type="submit"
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

	{#if editing}
		<Panel title={t(locale, 'common.edit')}>
			<form class="flex flex-col gap-4" method="POST" action="?/update">
				<input type="hidden" name="code" value={editing.code} />
				{#key editing.code}
					<AgentForm
						{locale}
						mode="edit"
						options={payload.options}
						values={editing}
						errors={fieldErrors}
					/>
				{/key}
				<div class="flex gap-2">
					<button class="rounded-card bg-accent px-3 py-2 text-sm text-accent-ink" type="submit">
						{t(locale, 'common.save')}
					</button>
					<a class="rounded-card border border-line px-3 py-2 text-sm" href="/admin/agents">
						{t(locale, 'common.cancel')}
					</a>
				</div>
			</form>
		</Panel>
	{:else}
		<Panel title={t(locale, 'common.create')}>
			<form class="flex flex-col gap-4" method="POST" action="?/create">
				{#key createEpoch}
					<AgentForm {locale} mode="create" options={payload.options} errors={fieldErrors} />
				{/key}
				<div class="flex gap-2">
					<button class="rounded-card bg-accent px-3 py-2 text-sm text-accent-ink" type="submit">
						{t(locale, 'common.create')}
					</button>
				</div>
			</form>
		</Panel>
	{/if}
</section>
