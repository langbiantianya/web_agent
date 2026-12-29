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
		createPlatformAdmin,
		deletePlatformAdmin,
		resetPlatformAdminPassword,
		undoDelete
	} from '#lib/api';
	import { actionName, fieldText, formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);

	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	let createForm = $state<HTMLFormElement | null>(null);
	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);

	$effect(() => {
		void data.payload;
		formState = null;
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

	async function onSubmit(event: SubmitEvent) {
		const form = event.target;
		if (!(form instanceof HTMLFormElement)) return;
		// GET 表单（搜索/排序/分页/审计筛选）交给浏览器正常导航。
		if ((form.getAttribute('method') ?? 'get').toUpperCase() === 'GET') return;
		event.preventDefault();
		if (busy) return;
		const action = actionName(event, form);
		const fd = new FormData(form);
		// 评审盲区③：行内删除/重置成功后会清掉新建区的未保存草稿，先确认再执行。
		if (isDirty() && form !== createForm) {
			const go = await askConfirm({
				title: '丢弃未保存的编辑？',
				description: '当前编辑/新建表单里有未保存的修改，继续这个操作会把它们丢弃。',
				confirmLabel: '继续',
				danger: true
			});
			if (!go) return;
		}
		let accountId = 0;
		let username = '';
		if (action === 'delete' || action === 'reset') {
			accountId = Number(fd.get('accountId') ?? '0');
			username = fieldText(fd, 'username').trim() || '该账号';
			const ok = await askConfirm(
				action === 'delete'
					? {
							title: `删除平台管理员「${username}」`,
							description: '该账号立即无法登录管理端。',
							confirmLabel: '删除',
							danger: true
						}
					: {
							title: `重置「${username}」的口令`,
							description: '新口令会发送到其预留联系方式，原口令立即失效。',
							confirmLabel: '重置',
							danger: true
						}
			);
			if (!ok) return;
			if (busy) return;
		}
		busy = true;
		formState = null;
		try {
			if (action === 'create') {
				await createPlatformAdmin({
					username: fieldText(fd, 'username').trim(),
					email: fieldText(fd, 'email').trim(),
					phone: fieldText(fd, 'phone').trim()
				});
			} else if (action === 'delete') {
				const undoId = await deletePlatformAdmin(accountId);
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
			} else if (action === 'reset') {
				await resetPlatformAdminPassword(accountId);
			}
			const successKey = action === 'create' ? 'toast.created' : 'toast.saved';
			pushToast({ kind: 'success', message: t(locale, successKey) });
			setDirty(false);
			await goto(appPath('/platform-admins'), { invalidateAll: true });
		} catch (cause) {
			formState = await formFailure(cause, locale);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'platformAdmins.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4" onsubmit={onSubmit}>
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'platformAdmins.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'platformAdmins.description')}</p>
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
			sorts={[{ value: '', label: t(locale, 'common.sort') }]}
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
							<th class="pb-2 pr-4">{t(locale, 'platformAdmins.column.username')}</th>
							<th class="pb-2 pr-4">{t(locale, 'platformAdmins.column.contact')}</th>
							<th class="pb-2 pr-4">{t(locale, 'platformAdmins.column.status')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.created')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.actions')}</th>
						</tr>
					</thead>
					<tbody>
						{#each payload.items as item (item.id)}
							<tr class="border-t border-line">
								<td class="py-2 pr-4 font-mono text-xs">
									{item.username}
									{#if item.ownerSlot}
										<span class="ml-2 rounded-card bg-surface px-2 py-0.5 text-xs text-ink-muted">
											owner
										</span>
									{/if}
								</td>
								<td class="py-2 pr-4 text-xs text-ink-muted">
									{item.email ?? item.phone ?? '—'}
								</td>
								<td class="py-2 pr-4 text-xs">{item.status}</td>
								<td class="py-2 pr-4 text-xs text-ink-muted">{item.createdAt ?? '—'}</td>
								<td class="py-2 pr-4">
									<div class="flex flex-wrap items-center gap-2">
										<form method="POST" action="?/reset">
											<input type="hidden" name="accountId" value={item.id} />
											<input type="hidden" name="username" value={item.username} />
											<button class="rounded-card border border-line px-2 py-1 text-xs" type="submit" disabled={busy}>
												{t(locale, 'common.resetPassword')}
											</button>
										</form>
										{#if !item.ownerSlot}
											<form method="POST" action="?/delete">
												<input type="hidden" name="accountId" value={item.id} />
												<input type="hidden" name="username" value={item.username} />
												<button
													class="rounded-card border border-danger px-2 py-1 text-xs text-danger"
													type="submit"
													disabled={busy}
												>
													{t(locale, 'common.delete')}
												</button>
											</form>
										{/if}
									</div>
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	</Panel>

	<Panel title={t(locale, 'platformAdmins.create')}>
		<form class="flex flex-col gap-3" method="POST" action="?/create" bind:this={createForm}>
			<div class="grid grid-cols-1 gap-3 md:grid-cols-3">
				<Field
					label={t(locale, 'platformAdmins.field.username')}
					name="username"
					required
					error={fieldErrors.username}
				/>
				<Field
					label={t(locale, 'platformAdmins.field.email')}
					name="email"
					type="email"
					error={fieldErrors.email}
				/>
				<Field
					label={t(locale, 'platformAdmins.field.phone')}
					name="phone"
					error={fieldErrors.phone}
				/>
			</div>
			<div class="flex gap-2">
				<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
					{t(locale, 'platformAdmins.create')}
				</Button>
			</div>
		</form>
	</Panel>
</section>
