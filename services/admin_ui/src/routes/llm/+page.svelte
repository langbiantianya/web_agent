<script lang="ts">
	import { enhance } from '$app/forms';
	import Field from '../../lib/components/Field.svelte';
	import Panel from '../../lib/components/Panel.svelte';
	import Toolbar from '../../lib/components/Toolbar.svelte';
	import { probeErrorText, t, type Locale } from '#lib/i18n';
	import { LLM_PRESETS, applyLlmPreset } from '#lib/llm-presets';
	import { appPath } from '#lib/paths';
	import type { LlmProbeInput } from '#lib/types';
	import type { PageProps } from './$types';

	let { data, form }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);
	const editing = $derived(
		payload.items.find((item) => item.code === data.editing) ?? null
	);

	const fieldErrors = $derived((form?.fieldErrors ?? {}) as Record<string, string>);
	const sorts = $derived([
		{ value: '', label: t(locale, 'llm.sort.default') },
		{ value: 'name', label: t(locale, 'llm.sort.name') },
		{ value: 'code', label: t(locale, 'llm.sort.code') },
		{ value: 'priority', label: t(locale, 'llm.sort.priority') },
		{ value: 'created', label: t(locale, 'llm.sort.created') }
	]);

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

	/** 从表单读当前输入的探测目标（编辑态 apiKey 留空 = 沿用库里已存密钥）。 */
	function readProbeTarget(form: HTMLFormElement | undefined): LlmProbeInput | null {
		if (!form) return null;
		const data = new FormData(form);
		return {
			mode: 'models',
			code: String(data.get('code') ?? '') || undefined,
			baseUrl: String(data.get('baseUrl') ?? ''),
			apiKey: String(data.get('apiKey') ?? ''),
			model: String(data.get('model') ?? '')
		};
	}

	/** 调 /admin/llm/probe（浏览器只调 SvelteKit 端点，CSRF 令牌留在服务端）。 */
	async function runProbe(mode: 'models' | 'test', form: HTMLFormElement | undefined) {
		const target = readProbeTarget(form);
		if (!target) return;
		probe = { ...probe, status: 'busy', mode, ok: false, errorCode: '', message: '' };
		try {
			const response = await fetch(appPath('/llm/probe'), {
				method: 'POST',
				headers: { 'content-type': 'application/json' },
				credentials: 'same-origin',
				body: JSON.stringify({ ...target, mode })
			});
			const payload = (await response.json().catch(() => null)) as
				| (Partial<ProbeState> & { ok?: boolean; models?: string[] })
				| null;
			if (!payload) {
				probe = { ...probe, status: 'done', ok: false, errorCode: 'unknown', message: '' };
				return;
			}
			probe = {
				status: 'done',
				mode,
				ok: payload.ok === true,
				models: Array.isArray(payload.models) ? payload.models : [],
				model: String(payload.model ?? ''),
				latencyMs: Number(payload.latencyMs ?? 0),
				limited: payload.limited === true,
				errorCode: String(payload.errorCode ?? ''),
				message: String(payload.message ?? '')
			};
		} catch {
			probe = { ...probe, status: 'done', ok: false, errorCode: 'network', message: '' };
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'llm.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4">
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'llm.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'llm.description')}</p>
	</header>

	{#if form?.message}
		<p class="rounded-card border border-danger bg-surface px-3 py-2 text-sm text-danger">
			{form.message}
		</p>
	{/if}

	{#if data.undoId}
		<form
			class="flex items-center gap-3 rounded-card border border-line bg-surface px-3 py-2 text-sm"
			method="POST"
			action="?/undo"
			use:enhance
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
										<form method="POST" action="?/toggle" use:enhance>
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
										<form method="POST" action="?/delete" use:enhance>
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
				use:enhance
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
						onclick={() => runProbe('models', editForm)}
					>
						{t(locale, 'llm.probe.models')}
					</button>
					<button
						class="rounded-card border border-line px-3 py-2 text-sm"
						type="button"
						disabled={probe.status === 'busy'}
						onclick={() => runProbe('test', editForm)}
					>
						{t(locale, 'llm.probe.test')}
					</button>
					{#if probeText}
						<span
							class="text-sm"
							class:text-danger={probe.status === 'done' && !probe.ok}
							class:text-ink-muted={probe.status === 'busy' || probe.ok}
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
				use:enhance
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
				<div class="grid grid-cols-1 gap-3 md:grid-cols-3">
					<Field
						label={t(locale, 'llm.field.code')}
						name="code"
						required
						bind:value={createCode}
						error={fieldErrors.code}
					/>
					<Field
						label={t(locale, 'llm.field.name')}
						name="name"
						bind:value={createName}
						error={fieldErrors.name}
					/>
					<Field
						label={t(locale, 'llm.field.priority')}
						name="priority"
						type="number"
						value="100"
						error={fieldErrors.priority}
					/>
				</div>
				<Field
					label={t(locale, 'llm.field.baseUrl')}
					name="baseUrl"
					required
					bind:value={createBaseUrl}
					error={fieldErrors.baseUrl}
				/>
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
				<label class="flex items-center gap-2 text-sm">
					<input type="checkbox" name="enabled" checked />
					<span>{t(locale, 'llm.field.enabled')}</span>
				</label>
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
						onclick={() => runProbe('models', createForm)}
					>
						{t(locale, 'llm.probe.models')}
					</button>
					<button
						class="rounded-card border border-line px-3 py-2 text-sm"
						type="button"
						disabled={probe.status === 'busy'}
						onclick={() => runProbe('test', createForm)}
					>
						{t(locale, 'llm.probe.test')}
					</button>
					{#if probeText}
						<span
							class="text-sm"
							class:text-danger={probe.status === 'done' && !probe.ok}
							class:text-ink-muted={probe.status === 'busy' || probe.ok}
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