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
	import {
		createMcpServer,
		deleteMcpServer,
		refreshMcpCatalog,
		toggleMcpServer,
		undoDelete,
		updateMcpServer
	} from '#lib/api';
	import { actionName, fieldOn, fieldText, formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import type { McpInput } from '#lib/types';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);
	const editing = $derived(payload.items.find((item) => item.code === data.editing) ?? null);

	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	let editForm = $state<HTMLFormElement | null>(null);
	let createForm = $state<HTMLFormElement | null>(null);
	/** 创建表单的传输方式：只显示对应那一个连接字段（URL / 命令）。 */
	let createTransport = $state<'http' | 'stdio'>('http');
	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);
	const sorts = $derived([
		{ value: '', label: t(locale, 'mcp.sort.default') },
		{ value: 'name', label: t(locale, 'mcp.sort.name') },
		{ value: 'code', label: t(locale, 'mcp.sort.code') },
		{ value: 'created', label: t(locale, 'mcp.sort.created') }
	]);

	$effect(() => {
		void data.payload;
		formState = null;
	});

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

	/** 多行文本 → 参数数组：每行一个参数，空行忽略。 */
	function argLines(text: string): string[] {
		return text
			.split(/\r?\n/)
			.map((line) => line.trim())
			.filter((line) => line.length > 0);
	}

	/** 表单 → MCP 写入载荷；传输方式、地址/命令与超时由后端校验。 */
	function readInput(fd: FormData): McpInput {
		return {
			name: fieldText(fd, 'name'),
			transport: fieldText(fd, 'transport') === 'stdio' ? 'stdio' : 'http',
			url: fieldText(fd, 'url'),
			command: fieldText(fd, 'command'),
			args: argLines(fieldText(fd, 'args')),
			timeoutSec: fieldText(fd, 'timeoutSec'),
			enabled: fieldOn(fd, 'enabled')
		};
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
				title: `删除 MCP 服务器「${deleteCode}」`,
				description: '它提供的工具会从工具目录消失，已引用这些工具的 Agent 将无法调用。',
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
				const code = fieldText(fd, 'code').trim();
				const input = readInput(fd);
				await createMcpServer(code ? { ...input, code } : input);
			} else if (action === 'update') {
				await updateMcpServer(fieldText(fd, 'code').trim(), readInput(fd));
			} else if (action === 'toggle') {
				await toggleMcpServer(fieldText(fd, 'code'), fd.get('enabled') === 'on');
			} else if (action === 'refresh') {
				await refreshMcpCatalog(fieldText(fd, 'code'));
			} else if (action === 'delete') {
				const undoId = await deleteMcpServer(deleteCode);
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
					: action === 'toggle' || action === 'refresh'
						? 'toast.toggled'
						: 'toast.saved';
			pushToast({ kind: 'success', message: t(locale, successKey) });
			setDirty(false);
			await goto(appPath('/mcp'), { invalidateAll: true });
		} catch (cause) {
			formState = await formFailure(cause, locale);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'mcp.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4" onsubmit={onSubmit}>
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'mcp.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'mcp.description')}</p>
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
				<table class="w-full min-w-[820px] text-left text-sm">
					<thead class="text-xs uppercase tracking-wider text-ink-muted">
						<tr>
							<th class="pb-2 pr-4">{t(locale, 'common.code')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.name')}</th>
							<th class="pb-2 pr-4">{t(locale, 'mcp.column.transport')}</th>
							<th class="pb-2 pr-4">{t(locale, 'mcp.column.tools')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.usedBy')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.actions')}</th>
						</tr>
					</thead>
					<tbody>
						{#each payload.items as item (item.code)}
							<tr class="border-t border-line">
								<td class="py-2 pr-4 font-mono text-xs">{item.code}</td>
								<td class="py-2 pr-4">{item.name}</td>
								<td class="py-2 pr-4">{t(locale, `mcp.transport.${item.transport}` as 'mcp.transport.http')}</td>
								<td class="py-2 pr-4">{item.toolCount}</td>
								<td class="py-2 pr-4 text-xs text-ink-muted">
									{item.usedBy.join(', ') || '—'}
								</td>
								<td class="py-2 pr-4">
									<div class="flex flex-wrap items-center gap-2">
										<form method="POST" action="?/toggle">
											<input type="hidden" name="code" value={item.code} />
											<input type="hidden" name="enabled" value={item.enabled ? 'off' : 'on'} />
											<button class="rounded-card border border-line px-2 py-1 text-xs" type="submit" disabled={busy}>
												{item.enabled
													? t(locale, 'common.enabled')
													: t(locale, 'common.disabled')}
											</button>
										</form>
										<form method="POST" action="?/refresh">
											<input type="hidden" name="code" value={item.code} />
											<button class="rounded-card border border-line px-2 py-1 text-xs" type="submit" disabled={busy}>
												{t(locale, 'common.refresh')}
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
			<form class="flex flex-col gap-3" method="POST" action="?/update" bind:this={editForm}>
				<input type="hidden" name="code" value={editing.code} />
				<div class="grid grid-cols-1 gap-3 md:grid-cols-3">
					<Field
						label={t(locale, 'mcp.field.name')}
						name="name"
						value={editing.name}
						error={fieldErrors.name}
					/>
					<label class="flex flex-col gap-1 text-sm">
						<span class="font-medium">{t(locale, 'mcp.field.transport')}</span>
						<select
							class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
							name="transport"
						>
							<option value="http" selected={editing.transport === 'http'}>
								{t(locale, 'mcp.transport.http')}
							</option>
							<option value="stdio" selected={editing.transport === 'stdio'}>
								{t(locale, 'mcp.transport.stdio')}
							</option>
						</select>
					</label>
					<Field
						label={t(locale, 'mcp.field.timeout')}
						name="timeoutSec"
						type="number"
						value={String(editing.timeoutSec)}
						error={fieldErrors.timeout_sec}
					/>
				</div>
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<Field
						label={t(locale, 'mcp.field.url')}
						name="url"
						value={editing.url}
						error={fieldErrors.url}
						help={t(locale, 'mcp.help.url')}
						example={t(locale, 'mcp.example.url')}
					/>
					<Field
						label={t(locale, 'mcp.field.command')}
						name="command"
						value={editing.command}
						error={fieldErrors.command}
						help={t(locale, 'mcp.help.command')}
						example={t(locale, 'mcp.example.command')}
					/>
				</div>
				<Field
					label={t(locale, 'mcp.field.args')}
					name="args"
					textarea
					rows={3}
					value={editing.args.join('\n')}
					error={fieldErrors.args}
					help={t(locale, 'mcp.help.args')}
					example={t(locale, 'mcp.example.args')}
				/>
				<label class="flex items-center gap-2 text-sm">
					<input type="checkbox" name="enabled" checked={editing.enabled} />
					<span>{t(locale, 'mcp.field.enabled')}</span>
				</label>
				<div class="flex gap-2">
					<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
						{t(locale, 'common.save')}
					</Button>
					<a class="rounded-card border border-line px-3 py-2 text-sm" href="/admin/mcp">
						{t(locale, 'common.cancel')}
					</a>
				</div>
			</form>
		</Panel>
	{:else}
		<Panel title={t(locale, 'common.create')}>
			<form class="flex flex-col gap-3" method="POST" action="?/create" bind:this={createForm}>
				<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
					<Field
						label={t(locale, 'mcp.field.name')}
						name="name"
						required
						error={fieldErrors.name ?? fieldErrors.code}
					/>
					<label class="flex flex-col gap-1 text-sm">
						<span class="font-medium">{t(locale, 'mcp.field.transport')}</span>
						<select
							class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
							name="transport"
							bind:value={createTransport}
						>
							<option value="http">{t(locale, 'mcp.transport.http')}</option>
							<option value="stdio">{t(locale, 'mcp.transport.stdio')}</option>
						</select>
					</label>
				</div>
				{#if createTransport === 'http'}
					<Field
						label={t(locale, 'mcp.field.url')}
						name="url"
						required
						error={fieldErrors.url}
						help={t(locale, 'mcp.help.url')}
						example={t(locale, 'mcp.example.url')}
					/>
				{:else}
					<Field
						label={t(locale, 'mcp.field.command')}
						name="command"
						required
						error={fieldErrors.command}
						help={t(locale, 'mcp.help.command')}
						example={t(locale, 'mcp.example.command')}
					/>
					<Field
						label={t(locale, 'mcp.field.args')}
						name="args"
						textarea
						rows={3}
						error={fieldErrors.args}
						help={t(locale, 'mcp.help.args')}
						example={t(locale, 'mcp.example.args')}
					/>
				{/if}
				<details class="rounded-card border border-line px-3 py-2">
					<summary class="cursor-pointer text-sm font-medium">
						{t(locale, 'common.advanced')}
					</summary>
					<div class="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
						<Field
							label={t(locale, 'mcp.field.timeout')}
							name="timeoutSec"
							type="number"
							value="30"
							error={fieldErrors.timeout_sec}
						/>
						<label class="flex items-end gap-2 text-sm">
							<input type="checkbox" name="enabled" checked />
							<span>{t(locale, 'mcp.field.enabled')}</span>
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
	{/if}
</section>
