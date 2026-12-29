<script lang="ts">
	import { goto, invalidateAll } from '$app/navigation';
	import Button from '../../lib/components/Button.svelte';
	import Field from '../../lib/components/Field.svelte';
	import LlmModelField from '../../lib/components/LlmModelField.svelte';
	import Panel from '../../lib/components/Panel.svelte';
	import Toolbar from '../../lib/components/Toolbar.svelte';
	import { probeErrorText, t, type Locale } from '#lib/i18n';
	import { askConfirm } from '#lib/confirm.svelte';
	import { pushToast } from '#lib/toast.svelte';
	import { isDirty, setDirty, trackFormDirty } from '#lib/dirty.svelte';
	import { LLM_PRESETS, applyLlmPreset } from '#lib/llm-presets';
	import { defaultModelAfterFetch, mergeProbeModels } from '#lib/llm-models';
	import {
		AdminApiError,
		createLlmEndpoint,
		deleteLlmEndpoint,
		probeLlmEndpoint,
		toggleLlmEndpoint,
		undoDelete,
		updateLlmEndpoint
	} from '#lib/api';
	import { actionName, fieldOn, fieldText, formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import type { LlmInput, LlmProbeInput, LlmProbeResult } from '#lib/types';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);
	const editing = $derived(payload.items.find((item) => item.code === data.editing) ?? null);

	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);
	const sorts = $derived([
		{ value: '', label: t(locale, 'llm.sort.default') },
		{ value: 'name', label: t(locale, 'llm.sort.name') },
		{ value: 'code', label: t(locale, 'llm.sort.code') },
		{ value: 'priority', label: t(locale, 'llm.sort.priority') },
		{ value: 'created', label: t(locale, 'llm.sort.created') }
	]);

	$effect(() => {
		void data.payload;
		formState = null;
	});

	/* ---------------------------------------------------------------- 预设 */
	// 创建表单里预设会填的三格（其余字段由 FormData 直接读 DOM）。
	let createCode = $state('');
	let createName = $state('');
	let createBaseUrl = $state('');
	let presetValue = $state('');
	let createForm = $state<HTMLFormElement | undefined>(undefined);
	let editForm = $state<HTMLFormElement | undefined>(undefined);

	$effect(() => {
		if (!editForm) return;
		setDirty(false);
		const stop = trackFormDirty(editForm);
		return () => {
			stop();
			setDirty(false);
		};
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
	/** 默认模型：下拉选择与手动输入共用同一个值。 */
	let createModel = $state('');
	let editModel = $state('');
	/** 手动输入：获取到模型列表后仍要填列表外的模型名时，从下拉切回文本输入。 */
	let createModelManual = $state(false);
	let editModelManual = $state(false);

	/** 选中服务商预设：只填编码 / 名称 / 接口地址，不碰 API Key 与模型。 */
	function onPresetChange(event: Event) {
		presetValue = (event.currentTarget as HTMLSelectElement).value;
		const next = applyLlmPreset(
			{ code: createCode, name: createName, baseUrl: createBaseUrl },
			presetValue
		);
		createCode = next.code;
		createName = next.name;
		createBaseUrl = next.baseUrl;
	}

	/** 表单 → LLM 写入载荷；数值/地址等约束由后端校验。 */
	function readInput(fd: FormData): LlmInput {
		return {
			name: fieldText(fd, 'name'),
			baseUrl: fieldText(fd, 'baseUrl'),
			model: fieldText(fd, 'model'),
			apiKey: fieldText(fd, 'apiKey'),
			priority: fieldText(fd, 'priority'),
			enabled: fieldOn(fd, 'enabled')
		};
	}

	/* ---------------------------------------------------------------- 探测 */
	interface ProbeState {
		status: 'idle' | 'busy' | 'done';
		mode: 'models' | 'test';
		ok: boolean;
		models: string[];
		model: string;
		latencyMs: number;
		limited: boolean;
		errorCode: string;
		message: string;
	}

	function blankProbe(): ProbeState {
		return {
			status: 'idle',
			mode: 'models',
			ok: false,
			models: [],
			model: '',
			latencyMs: 0,
			limited: false,
			errorCode: '',
			message: ''
		};
	}

	// 新建与编辑各存一份探测结果：「获取模型列表」「测试连接」两边互不串台，
	// 拿到模型列表后也只影响正在操作的那张表单的默认模型选项。
	let createProbe = $state<ProbeState>(blankProbe());
	let editProbe = $state<ProbeState>(blankProbe());

	/** 打开 / 切换 / 关闭编辑表单时，重置编辑区的默认模型与探测结果。 */
	$effect(() => {
		const target = editing;
		editProbe = blankProbe();
		editModel = target?.model ?? '';
		editModelManual = false;
	});

	function probeTextFor(state: ProbeState): string {
		if (state.status === 'idle') return '';
		if (state.status === 'busy') return t(locale, 'llm.probe.busy');
		if (state.ok) {
			return state.mode === 'test'
				? t(locale, 'llm.probe.passed', { latency: state.latencyMs, model: state.model || 'ok' })
				: t(locale, 'llm.probe.modelsFound', { count: state.models.length });
		}
		const reason = probeErrorText(locale, state.errorCode, state.message);
		return state.limited
			? t(locale, 'llm.probe.limited', { reason })
			: t(locale, 'llm.probe.failed', { reason });
	}

	const createProbeText = $derived(probeTextFor(createProbe));
	const editProbeText = $derived(probeTextFor(editProbe));

	/**
	 * 从表单读当前输入的探测目标（编辑态 apiKey 留空 = 沿用库里已存密钥）。
	 *
	 * 只有编辑既有端点时才带 ``code``：后端拿它去库里补齐地址/模型/密钥，
	 * 找不到就 404。新建表单的 code 还没入库，传过去会被当成「查已有端点」。
	 */
	function readProbeTarget(form: HTMLFormElement | undefined, existing: boolean): LlmProbeInput | null {
		if (!form) return null;
		const fd = new FormData(form);
		return {
			mode: 'models',
			code: existing ? String(fd.get('code') ?? '').trim() || undefined : undefined,
			baseUrl: String(fd.get('baseUrl') ?? ''),
			apiKey: String(fd.get('apiKey') ?? ''),
			model: String(fd.get('model') ?? '')
		};
	}

	/**
	 * 拿到模型列表后：默认模型为空就落到列表第一个，字段切回下拉选择。
	 * 已经填过的模型名保留不动（不在列表里时由下拉补成「当前」选项）。
	 */
	function applyFetchedModels(kind: 'create' | 'edit', models: string[]) {
		if (kind === 'create') {
			const next = defaultModelAfterFetch(models, createModel);
			// 探测后自动填入默认模型是程序赋值（bind:value 不派发 input 事件），
			// trackFormDirty 感知不到——值确实变了，这里补标脏。
			if (next !== createModel) {
				createModel = next;
				setDirty(true);
			}
			createModelManual = false;
		} else {
			const next = defaultModelAfterFetch(models, editModel);
			if (next !== editModel) {
				editModel = next;
				setDirty(true);
			}
			editModelManual = false;
		}
	}

	/** 直调 Python 探测 API（带会话 CSRF）；失败分类由后端返回，页面负责本地化。 */
	async function runProbe(kind: 'create' | 'edit', mode: 'models' | 'test') {
		const form = kind === 'create' ? createForm : editForm;
		const target = readProbeTarget(form, kind === 'edit');
		if (!target) return;
		const current = kind === 'create' ? createProbe : editProbe;
		const assign = (next: ProbeState) => {
			if (kind === 'create') createProbe = next;
			else editProbe = next;
		};
		assign({ ...current, status: 'busy', mode, ok: false, errorCode: '', message: '' });
		let result: LlmProbeResult;
		try {
			result = await probeLlmEndpoint({ ...target, mode });
		} catch (cause) {
			result = {
				ok: false,
				errorCode: cause instanceof AdminApiError ? cause.code : 'network',
				message: cause instanceof AdminApiError ? cause.message : ''
			};
		}
		const models = mergeProbeModels(
			mode,
			current.models,
			Array.isArray(result.models) ? result.models : []
		);
		assign({
			status: 'done',
			mode,
			ok: result.ok === true,
			models,
			model: String(result.model ?? ''),
			latencyMs: Number(result.latencyMs ?? 0),
			limited: result.limited === true,
			errorCode: String(result.errorCode ?? ''),
			message: String(result.message ?? '')
		});
		if (result.ok === true && models.length > 0) applyFetchedModels(kind, models);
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
		// 评审盲区③：行内启停/删除成功后会清掉编辑/新建区的未保存草稿，先确认再执行。
		if (isDirty() && form !== editForm && form !== createForm) {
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
				title: `删除模型配置「${deleteCode}」`,
				description: '引用它的 Agent 会回落到其它启用端点；没有可用端点时 Agent 无法运行。',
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
				await createLlmEndpoint({ ...readInput(fd), code: fieldText(fd, 'code').trim() });
			} else if (action === 'update') {
				await updateLlmEndpoint(fieldText(fd, 'code').trim(), readInput(fd));
			} else if (action === 'toggle') {
				await toggleLlmEndpoint(fieldText(fd, 'code'), fd.get('enabled') === 'on');
			} else if (action === 'delete') {
				const undoId = await deleteLlmEndpoint(deleteCode);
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
				action === 'create' ? 'toast.created' : action === 'toggle' ? 'toast.toggled' : 'toast.saved';
			pushToast({ kind: 'success', message: t(locale, successKey) });
			setDirty(false);
			await goto(appPath('/llm'), { invalidateAll: true });
		} catch (cause) {
			formState = await formFailure(cause, locale);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'llm.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4" onsubmit={onSubmit}>
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'llm.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'llm.description')}</p>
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
							<th class="pb-2 pr-4">{t(locale, 'llm.column.baseUrl')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.model')}</th>
							<th class="pb-2 pr-4">{t(locale, 'llm.column.priority')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.actions')}</th>
						</tr>
					</thead>
					<tbody>
						{#each payload.items as item (item.code)}
							<tr class="border-t border-line">
								<td class="py-2 pr-4 font-mono text-xs">{item.code}</td>
								<td class="py-2 pr-4">{item.name}</td>
								<td class="py-2 pr-4 font-mono text-xs">{item.baseUrl}</td>
								<td class="py-2 pr-4">{item.model || '—'}</td>
								<td class="py-2 pr-4">{item.priority}</td>
								<td class="py-2 pr-4">
									<div class="flex items-center gap-2">
										<form method="POST" action="?/toggle">
											<input type="hidden" name="code" value={item.code} />
											<input type="hidden" name="enabled" value={item.enabled ? 'off' : 'on'} />
											<button class="rounded-card border border-line px-2 py-1 text-xs" type="submit" disabled={busy}>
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

	{#if editing}
		<Panel title={t(locale, 'common.edit')}>
			<form
				class="flex flex-col gap-3"
				method="POST"
				action="?/update"
				bind:this={editForm}
			>
				<input type="hidden" name="code" value={editing.code} />
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<Field
						label={t(locale, 'llm.field.name')}
						name="name"
						value={editing.name}
						error={fieldErrors.name}
					/>
					<Field
						label={t(locale, 'llm.field.baseUrl')}
						name="baseUrl"
						value={editing.baseUrl}
						required
						error={fieldErrors.baseUrl}
					/>
				</div>
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<LlmModelField
						id="llm-edit-model"
						name="model"
						{locale}
						bind:value={editModel}
						models={editProbe.models}
						bind:manual={editModelManual}
						error={fieldErrors.model}
					/>
					<Field
						label={t(locale, 'llm.field.priority')}
						name="priority"
						type="number"
						value={String(editing.priority)}
						error={fieldErrors.priority}
					/>
				</div>
				<Field
					label={t(locale, 'llm.field.apiKey')}
					name="apiKey"
					type="password"
					hint={t(locale, 'llm.apiKey.hint')}
					error={fieldErrors.apiKey}
				/>
				<label class="flex items-center gap-2 text-sm">
					<input type="checkbox" name="enabled" checked={editing.enabled} />
					<span>{t(locale, 'llm.field.enabled')}</span>
				</label>
				<div class="flex flex-wrap items-center gap-2">
					<Button
						type="button"
						disabled={editProbe.status === 'busy'}
						onclick={() => runProbe('edit', 'models')}
					>
						{t(locale, 'llm.probe.models')}
					</Button>
					<Button
						type="button"
						disabled={editProbe.status === 'busy'}
						onclick={() => runProbe('edit', 'test')}
					>
						{t(locale, 'llm.probe.test')}
					</Button>
					{#if editProbeText}
						<span
							class={[
								'text-sm',
								{
									'text-danger': editProbe.status === 'done' && !editProbe.ok,
									'text-ink-muted': editProbe.status === 'busy' || editProbe.ok
								}
							]}
							role="status"
							aria-live="polite">{editProbeText}</span
						>
					{/if}
				</div>
				<div class="flex gap-2">
					<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
						{t(locale, 'common.save')}
					</Button>
					<a class="rounded-card border border-line px-3 py-2 text-sm" href="/admin/llm">
						{t(locale, 'common.cancel')}
					</a>
				</div>
			</form>
		</Panel>
	{:else}
		<Panel title={t(locale, 'common.create')}>
			<form
				class="flex flex-col gap-3"
				method="POST"
				action="?/create"
				bind:this={createForm}
			>
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'llm.preset.label')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						value={presetValue}
						onchange={onPresetChange}
					>
						<option value="">{t(locale, 'llm.preset.placeholder')}</option>
						{#each LLM_PRESETS as preset (preset.value)}
							<option value={preset.value}>{preset.label}</option>
						{/each}
					</select>
					<span class="text-xs text-ink-muted">{t(locale, 'llm.preset.hint')}</span>
				</label>
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<Field
						label={t(locale, 'llm.field.name')}
						name="name"
						bind:value={createName}
						error={fieldErrors.name}
					/>
					<Field
						label={t(locale, 'llm.field.baseUrl')}
						name="baseUrl"
						required
						bind:value={createBaseUrl}
						error={fieldErrors.baseUrl}
					/>
				</div>
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<LlmModelField
						id="llm-create-model"
						name="model"
						{locale}
						bind:value={createModel}
						models={createProbe.models}
						bind:manual={createModelManual}
						error={fieldErrors.model}
					/>
					<Field
						label={t(locale, 'llm.field.apiKey')}
						name="apiKey"
						type="password"
						error={fieldErrors.apiKey}
					/>
				</div>
				<details class="rounded-card border border-line px-3 py-2">
					<summary class="cursor-pointer text-sm font-medium">
						{t(locale, 'common.advanced')}
					</summary>
					<div class="mt-3 grid grid-cols-1 gap-3 md:grid-cols-3">
						<Field
							label={t(locale, 'llm.field.code')}
							name="code"
							hint={t(locale, 'common.autoGenerated')}
							bind:value={createCode}
							error={fieldErrors.code}
						/>
						<Field
							label={t(locale, 'llm.field.priority')}
							name="priority"
							type="number"
							value="100"
							error={fieldErrors.priority}
						/>
						<label class="flex items-end gap-2 text-sm">
							<input type="checkbox" name="enabled" checked />
							<span>{t(locale, 'llm.field.enabled')}</span>
						</label>
					</div>
				</details>
				<div class="flex flex-wrap items-center gap-2">
					<Button
						type="button"
						disabled={createProbe.status === 'busy'}
						onclick={() => runProbe('create', 'models')}
					>
						{t(locale, 'llm.probe.models')}
					</Button>
					<Button
						type="button"
						disabled={createProbe.status === 'busy'}
						onclick={() => runProbe('create', 'test')}
					>
						{t(locale, 'llm.probe.test')}
					</Button>
					{#if createProbeText}
						<span
							class={[
								'text-sm',
								{
									'text-danger': createProbe.status === 'done' && !createProbe.ok,
									'text-ink-muted': createProbe.status === 'busy' || createProbe.ok
								}
							]}
							role="status"
							aria-live="polite">{createProbeText}</span
						>
					{/if}
				</div>
				<div class="flex gap-2">
					<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
						{t(locale, 'common.create')}
					</Button>
				</div>
			</form>
		</Panel>
	{/if}
</section>