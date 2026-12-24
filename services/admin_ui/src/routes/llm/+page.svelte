<script lang="ts">
	import { goto } from '$app/navigation';
	import Field from '../../lib/components/Field.svelte';
	import Panel from '../../lib/components/Panel.svelte';
	import Toolbar from '../../lib/components/Toolbar.svelte';
	import { probeErrorText, t, type Locale } from '#lib/i18n';
	import { LLM_PRESETS, applyLlmPreset } from '#lib/llm-presets';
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
	import type { LlmInput, LlmProbeInput } from '#lib/types';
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

	let probe = $state<ProbeState>({
		status: 'idle',
		mode: 'models',
		ok: false,
		models: [],
		model: '',
		latencyMs: 0,
		limited: false,
		errorCode: '',
		message: ''
	});

	const probeText = $derived.by(() => {
		if (probe.status === 'idle') return '';
		if (probe.status === 'busy') return t(locale, 'llm.probe.busy');
		if (probe.ok) {
			return probe.mode === 'test'
				? t(locale, 'llm.probe.passed', { latency: probe.latencyMs, model: probe.model || 'ok' })
				: t(locale, 'llm.probe.modelsFound', { count: probe.models.length });
		}
		const reason = probeErrorText(locale, probe.errorCode, probe.message);
		return probe.limited
			? t(locale, 'llm.probe.limited', { reason })
			: t(locale, 'llm.probe.failed', { reason });
	});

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

	/** 直调 Python 探测 API（带会话 CSRF）；失败分类由后端返回，页面负责本地化。 */
	async function runProbe(
		mode: 'models' | 'test',
		form: HTMLFormElement | undefined,
		existing: boolean
	) {
		const target = readProbeTarget(form, existing);
		if (!target) return;
		probe = { ...probe, status: 'busy', mode, ok: false, errorCode: '', message: '' };
		try {
			const result = await probeLlmEndpoint({ ...target, mode });
			probe = {
				status: 'done',
				mode,
				ok: result.ok === true,
				models: Array.isArray(result.models) ? result.models : [],
				model: String(result.model ?? ''),
				latencyMs: Number(result.latencyMs ?? 0),
				limited: result.limited === true,
				errorCode: String(result.errorCode ?? ''),
				message: String(result.message ?? '')
			};
		} catch (cause) {
			probe = {
				status: 'done',
				mode,
				ok: false,
				models: [],
				model: '',
				latencyMs: 0,
				limited: false,
				errorCode: cause instanceof AdminApiError ? cause.code : 'network',
				message: cause instanceof AdminApiError ? cause.message : ''
			};
		}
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
				await createLlmEndpoint({ ...readInput(fd), code: fieldText(fd, 'code').trim() });
			} else if (action === 'update') {
				await updateLlmEndpoint(fieldText(fd, 'code').trim(), readInput(fd));
			} else if (action === 'toggle') {
				await toggleLlmEndpoint(fieldText(fd, 'code'), fd.get('enabled') === 'on');
			} else if (action === 'delete') {
				const undoId = await deleteLlmEndpoint(fieldText(fd, 'code'));
				await goto(appPath('/llm') + (undoId ? `?undo=${undoId}` : ''), { invalidateAll: true });
				return;
			} else if (action === 'undo') {
				await undoDelete(Number(fd.get('undoId') ?? '0'));
			}
			await goto(appPath('/llm'), { invalidateAll: true });
		} catch (cause) {
			formState = await formFailure(cause);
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
					<Field
						label={t(locale, 'llm.field.model')}
						name="model"
						value={editing.model}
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
					<button
						class="rounded-card border border-line px-3 py-2 text-sm"
						type="button"
						disabled={probe.status === 'busy'}
						onclick={() => runProbe('models', editForm, true)}
					>
						{t(locale, 'llm.probe.models')}
					</button>
					<button
						class="rounded-card border border-line px-3 py-2 text-sm"
						type="button"
						disabled={probe.status === 'busy'}
						onclick={() => runProbe('test', editForm, true)}
					>
						{t(locale, 'llm.probe.test')}
					</button>
					{#if probeText}
						<span
							class={[
								'text-sm',
								{ 'text-danger': probe.status === 'done' && !probe.ok, 'text-ink-muted': probe.status === 'busy' || probe.ok }
							]}
							role="status"
							aria-live="polite">{probeText}</span
						>
					{/if}
				</div>
				<div class="flex gap-2">
					<button
						class="rounded-card bg-accent px-3 py-2 text-sm text-accent-ink"
						type="submit"
					>
						{t(locale, 'common.save')}
					</button>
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
					<Field
						label={t(locale, 'llm.field.model')}
						name="model"
						list="llm-model-options"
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
				<datalist id="llm-model-options">
					{#each probe.models as modelId (modelId)}
						<option value={modelId}></option>
					{/each}
				</datalist>
				<div class="flex flex-wrap items-center gap-2">
					<button
						class="rounded-card border border-line px-3 py-2 text-sm"
						type="button"
						disabled={probe.status === 'busy'}
						onclick={() => runProbe('models', createForm, false)}
					>
						{t(locale, 'llm.probe.models')}
					</button>
					<button
						class="rounded-card border border-line px-3 py-2 text-sm"
						type="button"
						disabled={probe.status === 'busy'}
						onclick={() => runProbe('test', createForm, false)}
					>
						{t(locale, 'llm.probe.test')}
					</button>
					{#if probeText}
						<span
							class={[
								'text-sm',
								{ 'text-danger': probe.status === 'done' && !probe.ok, 'text-ink-muted': probe.status === 'busy' || probe.ok }
							]}
							role="status"
							aria-live="polite">{probeText}</span
						>
					{/if}
				</div>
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