<script lang="ts">
	import { goto } from '$app/navigation';
	import Field from '../../lib/components/Field.svelte';
	import Panel from '../../lib/components/Panel.svelte';
	import Toolbar from '../../lib/components/Toolbar.svelte';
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
			<form class="flex flex-col gap-3" method="POST" action="?/update">
				<input type="hidden" name="code" value={editing.code} />
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<Field
						label={t(locale, 'agents.field.name')}
						name="name"
						value={editing.name}
						required
						error={fieldErrors.name}
					/>
					<Field
						label={t(locale, 'agents.field.model')}
						name="model"
						value={editing.model}
						error={fieldErrors.model}
					/>
				</div>
				<Field
					label={t(locale, 'agents.field.description')}
					name="description"
					value={editing.description}
					error={fieldErrors.description}
				/>
				<Field
					label={t(locale, 'agents.field.systemPrompt')}
					name="systemPrompt"
					value={editing.systemPrompt}
					textarea
					rows={6}
					required
					error={fieldErrors.systemPrompt}
				/>
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'agents.field.workflow')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						name="workflowCode"
					>
						<option value="" selected={!editing.workflowCode}>
							{t(locale, 'agents.workflow.none')}
						</option>
						{#each payload.options.workflows as workflow (workflow.code)}
							<option value={workflow.code} selected={workflow.code === editing.workflowCode}>
								{workflow.name}（{workflow.code}）
							</option>
						{/each}
					</select>
					<span class="text-xs text-ink-muted">{t(locale, 'agents.workflow.hint')}</span>
					{#if fieldErrors.workflow_code}
						<span class="text-xs text-danger">{fieldErrors.workflow_code}</span>
					{/if}
				</label>
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'agents.field.endpoint')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						name="llmEndpointCode"
					>
						{#each payload.options.llmEndpoints as endpoint (endpoint.code)}
							<option
								value={endpoint.code}
								selected={endpoint.code === editing.llmEndpointCode}
							>
								{endpoint.name}（{endpoint.model}）
							</option>
						{/each}
					</select>
					{#if fieldErrors.llm_endpoint_code}
						<span class="text-xs text-danger">{fieldErrors.llm_endpoint_code}</span>
					{/if}
				</label>
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<Field
						label={t(locale, 'agents.field.temperature')}
						name="temperature"
						type="number"
						step="any"
						value={String(editing.temperature)}
						error={fieldErrors.temperature}
					/>
					<Field
						label={t(locale, 'agents.field.maxTokens')}
						name="maxTokens"
						type="number"
						value={String(editing.maxTokens)}
						error={fieldErrors.max_tokens}
					/>
				</div>
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<Field
						label={t(locale, 'agents.field.maxToolRounds')}
						name="maxToolRounds"
						type="number"
						value={editing.maxToolRounds === null ? '' : String(editing.maxToolRounds)}
						hint={t(locale, 'agents.maxToolRounds.hint')}
						error={fieldErrors.max_tool_rounds}
					/>
					<label class="flex flex-col gap-1 text-sm">
						<span class="font-medium">{t(locale, 'agents.field.skillMode')}</span>
						<select
							class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
							name="skillMode"
						>
							<option value="progressive" selected={editing.skillMode === 'progressive'}>
								{t(locale, 'agents.skillMode.progressive')}
							</option>
							<option value="eager" selected={editing.skillMode === 'eager'}>
								{t(locale, 'agents.skillMode.eager')}
							</option>
						</select>
						<span class="text-xs text-ink-muted">{t(locale, 'agents.skillMode.hint')}</span>
						{#if fieldErrors.skill_mode}
							<span class="text-xs text-danger">{fieldErrors.skill_mode}</span>
						{/if}
					</label>
				</div>
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<label class="flex flex-col gap-1 text-sm">
						<span class="font-medium">{t(locale, 'agents.field.skills')}</span>
						<select
							class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
							name="skills"
							multiple
							size={6}
						>
							{#each payload.options.skills as skill (skill.code)}
								<option value={skill.code} selected={editing.skills.includes(skill.code)}>
									{skill.name}
								</option>
							{/each}
						</select>
						{#if fieldErrors.skills}
							<span class="text-xs text-danger">{fieldErrors.skills}</span>
						{/if}
					</label>
					<label class="flex flex-col gap-1 text-sm">
						<span class="font-medium">{t(locale, 'agents.field.tools')}</span>
						<select
							class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
							name="tools"
							multiple
							size={6}
						>
							{#each payload.options.mcpTools as tool (tool)}
								<option value={tool} selected={editing.tools.includes(tool)}>{tool}</option>
							{/each}
						</select>
						{#if fieldErrors.tools}
							<span class="text-xs text-danger">{fieldErrors.tools}</span>
						{/if}
					</label>
				</div>
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<label class="flex flex-col gap-1 text-sm">
						<span class="font-medium">{t(locale, 'agents.field.responseFormat')}</span>
						<select
							class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
							name="responseFormat"
						>
							<option value="text" selected={editing.responseFormat === 'text'}>
								{t(locale, 'agents.responseFormat.text')}
							</option>
							<option value="json" selected={editing.responseFormat === 'json'}>
								{t(locale, 'agents.responseFormat.json')}
							</option>
						</select>
						{#if fieldErrors.response_format}
							<span class="text-xs text-danger">{fieldErrors.response_format}</span>
						{/if}
					</label>
					<Field
						label={t(locale, 'agents.field.responseSchema')}
						name="responseSchema"
						value={editing.responseSchema ? JSON.stringify(editing.responseSchema, null, 2) : ''}
						textarea
						rows={4}
						hint={t(locale, 'agents.responseSchema.hint')}
						error={fieldErrors.response_schema}
					/>
				</div>
				<label class="flex items-center gap-2 text-sm">
					<input type="checkbox" name="enabled" checked={editing.enabled} />
					<span>{t(locale, 'agents.field.enabled')}</span>
				</label>
				<div class="flex gap-2">
					<button
						class="rounded-card bg-accent px-3 py-2 text-sm text-accent-ink"
						type="submit"
					>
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
			<form class="flex flex-col gap-3" method="POST" action="?/create">
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<Field
						label={t(locale, 'agents.field.name')}
						name="name"
						required
						error={fieldErrors.name}
					/>
					<label class="flex flex-col gap-1 text-sm">
						<span class="font-medium">{t(locale, 'agents.field.endpoint')}</span>
						<select
							class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
							name="llmEndpointCode"
						>
							{#each payload.options.llmEndpoints as endpoint (endpoint.code)}
								<option value={endpoint.code}>{endpoint.name}（{endpoint.model}）</option>
							{/each}
						</select>
						{#if payload.options.llmEndpoints.length === 0}
							<span class="text-xs text-danger">{t(locale, 'agents.endpoint.none')}</span>
						{/if}
						{#if fieldErrors.llm_endpoint_code}
							<span class="text-xs text-danger">{fieldErrors.llm_endpoint_code}</span>
						{/if}
					</label>
				</div>
				<Field
					label={t(locale, 'agents.field.systemPrompt')}
					name="systemPrompt"
					textarea
					rows={6}
					required
					error={fieldErrors.systemPrompt}
				/>
				<details class="rounded-card border border-line px-3 py-2">
					<summary class="cursor-pointer text-sm font-medium">
						{t(locale, 'common.advanced')}
					</summary>
					<div class="mt-3 flex flex-col gap-3">
						<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
							<Field
								label={t(locale, 'agents.field.description')}
								name="description"
								error={fieldErrors.description}
							/>
							<Field
								label={t(locale, 'agents.field.model')}
								name="model"
								hint={t(locale, 'agents.model.autoHint')}
								error={fieldErrors.model}
							/>
						</div>
						<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
							<Field
								label={t(locale, 'agents.field.temperature')}
								name="temperature"
								type="number"
								step="any"
								value="0.7"
								error={fieldErrors.temperature}
							/>
							<Field
								label={t(locale, 'agents.field.maxTokens')}
								name="maxTokens"
								type="number"
								value="2048"
								error={fieldErrors.max_tokens}
							/>
						</div>
						<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
							<Field
								label={t(locale, 'agents.field.maxToolRounds')}
								name="maxToolRounds"
								type="number"
								hint={t(locale, 'agents.maxToolRounds.hint')}
								error={fieldErrors.max_tool_rounds}
							/>
							<label class="flex flex-col gap-1 text-sm">
								<span class="font-medium">{t(locale, 'agents.field.skillMode')}</span>
								<select
									class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
									name="skillMode"
								>
									<option value="progressive" selected>
										{t(locale, 'agents.skillMode.progressive')}
									</option>
									<option value="eager">{t(locale, 'agents.skillMode.eager')}</option>
								</select>
								<span class="text-xs text-ink-muted">{t(locale, 'agents.skillMode.hint')}</span>
								{#if fieldErrors.skill_mode}
									<span class="text-xs text-danger">{fieldErrors.skill_mode}</span>
								{/if}
							</label>
						</div>
						<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
							<label class="flex flex-col gap-1 text-sm">
								<span class="font-medium">{t(locale, 'agents.field.skills')}</span>
								<select
									class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
									name="skills"
									multiple
									size={4}
								>
									{#each payload.options.skills as skill (skill.code)}
										<option value={skill.code}>{skill.name}</option>
									{/each}
								</select>
								{#if fieldErrors.skills}
									<span class="text-xs text-danger">{fieldErrors.skills}</span>
								{/if}
							</label>
							<label class="flex flex-col gap-1 text-sm">
								<span class="font-medium">{t(locale, 'agents.field.tools')}</span>
								<select
									class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
									name="tools"
									multiple
									size={4}
								>
									{#each payload.options.mcpTools as tool (tool)}
										<option value={tool}>{tool}</option>
									{/each}
								</select>
								{#if fieldErrors.tools}
									<span class="text-xs text-danger">{fieldErrors.tools}</span>
								{/if}
							</label>
						</div>
						<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
							<label class="flex flex-col gap-1 text-sm">
								<span class="font-medium">{t(locale, 'agents.field.responseFormat')}</span>
								<select
									class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
									name="responseFormat"
								>
									<option value="text" selected>{t(locale, 'agents.responseFormat.text')}</option>
									<option value="json">{t(locale, 'agents.responseFormat.json')}</option>
								</select>
								{#if fieldErrors.response_format}
									<span class="text-xs text-danger">{fieldErrors.response_format}</span>
								{/if}
							</label>
							<Field
								label={t(locale, 'agents.field.responseSchema')}
								name="responseSchema"
								textarea
								rows={3}
								hint={t(locale, 'agents.responseSchema.hint')}
								error={fieldErrors.response_schema}
							/>
						</div>
						<label class="flex flex-col gap-1 text-sm">
							<span class="font-medium">{t(locale, 'agents.field.workflow')}</span>
							<select
								class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
								name="workflowCode"
							>
								<option value="">{t(locale, 'agents.workflow.none')}</option>
								{#each payload.options.workflows as workflow (workflow.code)}
									<option value={workflow.code}>{workflow.name}（{workflow.code}）</option>
								{/each}
							</select>
							<span class="text-xs text-ink-muted">{t(locale, 'agents.workflow.hint')}</span>
							{#if fieldErrors.workflow_code}
								<span class="text-xs text-danger">{fieldErrors.workflow_code}</span>
							{/if}
						</label>
						<label class="flex items-center gap-2 text-sm">
							<input type="checkbox" name="enabled" checked />
							<span>{t(locale, 'agents.field.enabled')}</span>
						</label>
					</div>
				</details>
				<div class="flex gap-2">
					<button
						class="rounded-card bg-accent px-3 py-2 text-sm text-accent-ink"
						type="submit"
					>
						{t(locale, 'common.create')}
					</button>
				</div>
			</form>
		</Panel>
	{/if}
</section>
