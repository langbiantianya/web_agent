<script lang="ts">
	/**
	 * 技能页（V4.25）。
	 *
	 * 列表 + 两条新建路径 + 一个编辑区：
	 *
	 * - **上传技能包（zip）**：先解析预览（不落库）→ 看过内容与风险提示 → 导入；
	 *   撞码时要显式勾选覆盖。导入后直接进编辑区，导入默认是草稿 + 停用。
	 * - **手动创建**：与编辑共用同一个 SkillForm。
	 * - **编辑**：改 SKILL.md 的字段 / 正文 / 运行档 / 状态，并管理 resources
	 *   （scripts/ references/ assets/ 下的文件：上传、覆盖、删除）。
	 *
	 * 校验全部在后端（字段上限、运行档组合、资源路径与大小），这里只负责收集
	 * 与回显 fieldErrors。
	 */
	import { goto } from '$app/navigation';
	import Button from '../../lib/components/Button.svelte';
	import Field from '../../lib/components/Field.svelte';
	import Panel from '../../lib/components/Panel.svelte';
	import Toolbar from '../../lib/components/Toolbar.svelte';
	import SkillForm from './SkillForm.svelte';
	import SkillImport from './SkillImport.svelte';
	import { t, type Locale } from '#lib/i18n';
	import { askConfirm } from '#lib/confirm.svelte';
	import { pushToast } from '#lib/toast.svelte';
	import { isDirty, setDirty, trackFormDirty } from '#lib/dirty.svelte';
	import {
		archiveSkill,
		createSkill,
		deleteSkillResource,
		updateSkill,
		uploadSkillResource
	} from '#lib/api';
	import { actionName, fieldOn, fieldText, formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import type { SkillInput } from '#lib/types';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);
	const editing = $derived(data.detail);
	const resources = $derived(editing?.resources ?? []);

	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	let editForm = $state<HTMLFormElement | null>(null);
	let createForm = $state<HTMLFormElement | null>(null);
	/** 新建成功后自增：用 {#key} 重建新建表单，清掉上一次填的值。 */
	let createEpoch = $state(0);
	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);
	const sorts = $derived([
		{ value: '', label: t(locale, 'skills.sort.default') },
		{ value: 'name', label: t(locale, 'skills.sort.name') },
		{ value: 'code', label: t(locale, 'skills.sort.code') },
		{ value: 'created', label: t(locale, 'skills.sort.created') }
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

	/** 表单 → 技能写入载荷；所有校验（字段上限、运行档组合、code 规则）由后端做。 */
	function readInput(fd: FormData): SkillInput {
		return {
			description: fieldText(fd, 'description'),
			license: fieldText(fd, 'license'),
			compatibility: fieldText(fd, 'compatibility'),
			allowedTools: fieldText(fd, 'allowedTools'),
			body: fieldText(fd, 'body'),
			status: fieldText(fd, 'status'),
			enabled: fieldOn(fd, 'enabled'),
			runtimeProfile: fieldText(fd, 'runtimeProfile'),
			runtimeImage: fieldText(fd, 'runtimeImage'),
			runtimeTimeoutMs: fieldText(fd, 'runtimeTimeoutMs'),
			cliEntry: fieldText(fd, 'cliEntry')
		};
	}

	/** 来源徽标：导入 / 手工。 */
	function originLabel(origin: string): string {
		return origin === 'import'
			? t(locale, 'skills.origin.import')
			: t(locale, 'skills.origin.manual');
	}

	/** 回编辑区（刷新详情：版本号变了表单要跟着重建）。 */
	async function reloadEdit(code: string): Promise<void> {
		await goto(`${appPath('/skills')}?edit=${encodeURIComponent(code)}`, {
			invalidateAll: true
		});
	}

	async function onSubmit(event: SubmitEvent) {
		const form = event.target;
		if (!(form instanceof HTMLFormElement)) return;
		// GET 表单（搜索/排序/分页）交给浏览器正常导航。
		if ((form.getAttribute('method') ?? 'get').toUpperCase() === 'GET') return;
		event.preventDefault();
		if (busy) return;
		const action = actionName(event, form);
		const fd = new FormData(form);
		// 行内归档 / 资源操作成功后会重载页面、清掉编辑区的未保存草稿，先确认。
		if (isDirty() && form !== editForm && form !== createForm) {
			const go = await askConfirm({
				title: t(locale, 'skills.confirm.discardTitle'),
				description: t(locale, 'skills.confirm.discardDesc'),
				confirmLabel: t(locale, 'skills.confirm.discardLabel'),
				danger: true
			});
			if (!go) return;
		}
		const code = fieldText(fd, 'code').trim();
		if (action === 'archive') {
			const ok = await askConfirm({
				title: t(locale, 'skills.confirm.archiveTitle', { code }),
				description: t(locale, 'skills.confirm.archiveDesc'),
				confirmLabel: t(locale, 'skills.confirm.archiveLabel'),
				danger: true
			});
			if (!ok) return;
			if (busy) return;
		}
		if (action === 'deleteResource') {
			const path = fieldText(fd, 'path');
			const ok = await askConfirm({
				title: t(locale, 'skills.resources.deleteTitle', { path }),
				description: t(locale, 'skills.resources.deleteDesc'),
				confirmLabel: t(locale, 'common.delete'),
				danger: true
			});
			if (!ok) return;
			if (busy) return;
		}
		busy = true;
		formState = null;
		try {
			if (action === 'create') {
				await createSkill({ ...readInput(fd), name: fieldText(fd, 'name').trim() });
				pushToast({ kind: 'success', message: t(locale, 'toast.created') });
				setDirty(false);
				createEpoch += 1;
				await goto(appPath('/skills'), { invalidateAll: true });
			} else if (action === 'update') {
				const saved = await updateSkill(code, readInput(fd));
				pushToast({ kind: 'success', message: t(locale, 'toast.saved') });
				setDirty(false);
				await reloadEdit(saved.code);
			} else if (action === 'archive') {
				await archiveSkill(code);
				pushToast({ kind: 'success', message: t(locale, 'toast.toggled') });
				setDirty(false);
				await goto(appPath('/skills'), { invalidateAll: true });
			} else if (action === 'uploadResource') {
				const picked = fd.get('file');
				// 没选文件也照样提交：后端返回「必填」的字段级错误，前端不复制这条规则。
				const file = picked instanceof File ? picked : new File([], '');
				await uploadSkillResource(code, fieldText(fd, 'path').trim(), file);
				pushToast({ kind: 'success', message: t(locale, 'toast.saved') });
				setDirty(false);
				await reloadEdit(code);
			} else if (action === 'deleteResource') {
				await deleteSkillResource(code, fieldText(fd, 'path'));
				pushToast({ kind: 'success', message: t(locale, 'toast.deleted') });
				setDirty(false);
				await reloadEdit(code);
			}
		} catch (cause) {
			formState = await formFailure(cause, locale);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'skills.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4" onsubmit={onSubmit}>
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'skills.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'skills.description')}</p>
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
				<table class="w-full min-w-[760px] text-left text-sm">
					<thead class="text-xs uppercase tracking-wider text-ink-muted">
						<tr>
							<th class="pb-2 pr-4">{t(locale, 'common.code')}</th>
							<th class="pb-2 pr-4">{t(locale, 'skills.field.description')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.status')}</th>
							<th class="pb-2 pr-4">{t(locale, 'skills.column.origin')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.usedBy')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.actions')}</th>
						</tr>
					</thead>
					<tbody>
						{#each payload.items as item (item.code)}
							<tr class="border-t border-line">
								<td class="py-2 pr-4 font-mono text-xs">{item.code}</td>
								<td class="py-2 pr-4">{item.description}</td>
								<td class="py-2 pr-4">
									{t(locale, `skills.status.${item.status}` as 'skills.status.published')}
								</td>
								<td class="py-2 pr-4 text-xs text-ink-muted">{originLabel(item.origin)}</td>
								<td class="py-2 pr-4 text-xs text-ink-muted">
									{item.usedBy.join(', ') || '—'}
								</td>
								<td class="py-2 pr-4">
									<div class="flex items-center gap-2">
										<a
											class="rounded-card border border-line px-2 py-1 text-xs"
											href="?edit={encodeURIComponent(item.code)}"
										>
											{t(locale, 'common.edit')}
										</a>
										<form method="POST" action="?/archive">
											<input type="hidden" name="code" value={item.code} />
											<button class="rounded-card border border-line px-2 py-1 text-xs" type="submit" disabled={busy}>
												{t(locale, 'common.archive')}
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
			<form class="flex flex-col gap-4" method="POST" action="?/update" bind:this={editForm}>
				<input type="hidden" name="code" value={editing.code} />
				{#key `${editing.code}:${editing.version}`}
					<SkillForm {locale} mode="edit" values={editing} errors={fieldErrors} />
				{/key}
				<div class="flex gap-2">
					<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
						{t(locale, 'common.save')}
					</Button>
					<a class="rounded-card border border-line px-3 py-2 text-sm" href={appPath('/skills')}>
						{t(locale, 'common.cancel')}
					</a>
				</div>
			</form>

			<div class="mt-6 flex flex-col gap-2 border-t border-line pt-4">
				<h3 class="text-sm font-semibold">{t(locale, 'skills.section.resources')}</h3>
				<p class="text-xs text-ink-muted">{t(locale, 'skills.section.resourcesHint')}</p>
				{#if resources.length === 0}
					<p class="text-xs text-ink-muted">{t(locale, 'skills.resources.empty')}</p>
				{:else}
					<div class="overflow-x-auto">
						<table class="w-full min-w-[520px] text-left text-xs">
							<thead class="text-ink-muted">
								<tr>
									<th class="pb-1 pr-3">{t(locale, 'skills.resources.path')}</th>
									<th class="pb-1 pr-3">{t(locale, 'skills.resources.file')}</th>
									<th class="pb-1 pr-3"></th>
								</tr>
							</thead>
							<tbody>
								{#each resources as item (item.path)}
									<tr class="border-t border-line">
										<td class="py-1.5 pr-3 font-mono">{item.path}</td>
										<td class="py-1.5 pr-3 text-ink-muted">
											{item.isText
												? t(locale, 'skills.resources.text')
												: t(locale, 'skills.resources.binary')}
											· {item.sizeBytes} B
										</td>
										<td class="py-1.5 text-right">
											<form method="POST" action="?/deleteResource">
												<input type="hidden" name="code" value={editing.code} />
												<input type="hidden" name="path" value={item.path} />
												<button
													class="rounded-card border border-danger px-2 py-0.5 text-xs text-danger"
													type="submit"
													disabled={busy}
												>
													{t(locale, 'common.delete')}
												</button>
											</form>
										</td>
									</tr>
								{/each}
							</tbody>
						</table>
					</div>
				{/if}
				<form
					class="mt-2 flex flex-wrap items-end gap-3"
					method="POST"
					action="?/uploadResource"
				>
					<input type="hidden" name="code" value={editing.code} />
					<Field
						label={t(locale, 'skills.resources.path')}
						name="path"
						placeholder={t(locale, 'skills.resources.pathExample')}
						help={t(locale, 'skills.resources.pathHelp')}
						example={t(locale, 'skills.resources.pathExample')}
						error={fieldErrors.path}
					/>
					<label class="flex flex-col gap-1 text-sm">
						<span class="font-medium">{t(locale, 'skills.resources.file')}</span>
						<input class="text-sm" type="file" name="file" />
						{#if fieldErrors.file}
							<span class="text-xs text-danger">{fieldErrors.file}</span>
						{/if}
					</label>
					<Button variant="secondary" type="submit" busy={busy}>
						{t(locale, 'skills.resources.upload')}
					</Button>
				</form>
			</div>
		</Panel>
	{:else}
		<Panel title={t(locale, 'skills.import.title')}>
			<SkillImport {locale} />
		</Panel>
		<Panel title={t(locale, 'common.create')}>
			<form class="flex flex-col gap-4" method="POST" action="?/create" bind:this={createForm}>
				{#key createEpoch}
					<SkillForm {locale} mode="create" errors={fieldErrors} />
				{/key}
				<div class="flex gap-2">
					<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
						{t(locale, 'common.create')}
					</Button>
				</div>
			</form>
		</Panel>
	{/if}
</section>
