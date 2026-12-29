<script lang="ts">
	import { goto } from '$app/navigation';
	import Button from '../../../lib/components/Button.svelte';
	import Field from '../../../lib/components/Field.svelte';
	import Panel from '../../../lib/components/Panel.svelte';
	import { t, type Locale } from '#lib/i18n';
	import { askConfirm } from '#lib/confirm.svelte';
	import { pushToast } from '#lib/toast.svelte';
	import { isDirty, setDirty, trackFormDirty } from '#lib/dirty.svelte';
	import { createMapping, deleteMapping, updateMapping } from '#lib/api';
	import { actionName, fieldText, formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);

	let providerId = $state('');
	let roleCode = $state('');
	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	let createForm = $state<HTMLFormElement | null>(null);
	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);

	$effect(() => {
		if (!providerId && payload.providers.length > 0) {
			providerId = String(payload.providers[0].id);
		}
		if (!roleCode && payload.roleCodes.length > 0) {
			roleCode = payload.roleCodes[0];
		}
	});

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
		let deleteMappingId = 0;
		if (action === 'delete') {
			deleteMappingId = Number(fieldText(fd, 'mappingId'));
			const roleCode = fieldText(fd, 'roleCode').trim();
			const ok = await askConfirm({
				title: '删除角色映射',
				description: roleCode
					? `命中该映射的 OAuth 用户将不再获得「${roleCode}」角色。不可撤销。`
					: '命中该映射的 OAuth 用户将不再获得对应角色。不可撤销。',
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
				await createMapping({
					providerId: Number(fieldText(fd, 'providerId')),
					claimName: fieldText(fd, 'claimName').trim(),
					externalValue: fieldText(fd, 'externalValue').trim(),
					roleCode: fieldText(fd, 'roleCode').trim()
				});
			} else if (action === 'update') {
				await updateMapping(Number(fieldText(fd, 'mappingId')), {
					roleCode: fieldText(fd, 'roleCode').trim(),
					enabled: fd.get('enabled') === 'on'
				});
			} else if (action === 'delete') {
				await deleteMapping(deleteMappingId);
			}
			const successKey =
				action === 'create'
					? 'toast.created'
					: action === 'update'
						? 'toast.toggled'
						: 'toast.deleted';
			pushToast({ kind: 'success', message: t(locale, successKey) });
			setDirty(false);
			await goto(appPath('/access/mappings'), { invalidateAll: true });
		} catch (cause) {
			formState = await formFailure(cause, locale);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'access.mappings.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4" onsubmit={onSubmit}>
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'access.mappings.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'access.mappings.description')}</p>
	</header>

	{#if formState?.message}
		<p class="rounded-card border border-danger bg-surface px-3 py-2 text-sm text-danger">
			{formState.message}
		</p>
	{/if}

	<Panel>
		{#if payload.items.length === 0}
			<p class="text-sm text-ink-muted">{t(locale, 'common.empty')}</p>
		{:else}
			<div class="overflow-x-auto">
				<table class="w-full min-w-[820px] text-left text-sm">
					<thead class="text-xs uppercase tracking-wider text-ink-muted">
						<tr>
							<th class="pb-2 pr-4">{t(locale, 'access.mappings.column.provider')}</th>
							<th class="pb-2 pr-4">{t(locale, 'access.mappings.column.claim')}</th>
							<th class="pb-2 pr-4">{t(locale, 'access.mappings.column.externalValue')}</th>
							<th class="pb-2 pr-4">{t(locale, 'access.mappings.column.role')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.status')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.actions')}</th>
						</tr>
					</thead>
					<tbody>
						{#each payload.items as item (item.id)}
							<tr class="border-t border-line">
								<td class="py-2 pr-4">
									<span class="font-medium">{item.providerName}</span>
									<span class="block font-mono text-xs text-ink-muted">
										{item.providerCode}
									</span>
								</td>
								<td class="py-2 pr-4 font-mono text-xs">{item.claimName}</td>
								<td class="py-2 pr-4 font-mono text-xs">{item.externalValue}</td>
								<td class="py-2 pr-4 font-mono text-xs">{item.roleCode}</td>
								<td class="py-2 pr-4 text-xs text-ink-muted">
									{item.enabled ? t(locale, 'common.enabled') : t(locale, 'common.disabled')}
								</td>
								<td class="py-2 pr-4">
									<div class="flex flex-wrap items-center gap-2">
										<form method="POST" action="?/update">
											<input type="hidden" name="mappingId" value={item.id} />
											<input type="hidden" name="roleCode" value={item.roleCode} />
											<input
												type="hidden"
												name="enabled"
												value={item.enabled ? 'off' : 'on'}
											/>
											<button class="rounded-card border border-line px-2 py-1 text-xs" type="submit" disabled={busy}>
												{item.enabled
													? t(locale, 'common.disabled')
													: t(locale, 'common.enabled')}
											</button>
										</form>
										<form method="POST" action="?/delete">
											<input type="hidden" name="mappingId" value={item.id} />
											<input type="hidden" name="roleCode" value={item.roleCode} />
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
					<span class="font-medium">{t(locale, 'access.mappings.field.provider')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						name="providerId"
						bind:value={providerId}
					>
						{#each payload.providers as provider (provider.id)}
							<option value={String(provider.id)}>
								{provider.name} ({provider.code})
							</option>
						{/each}
					</select>
				</label>
				<label class="flex flex-col gap-1 text-sm">
					<span class="font-medium">{t(locale, 'access.mappings.field.role')}</span>
					<select
						class="rounded-card border border-line bg-surface px-3 py-2 text-sm"
						name="roleCode"
						bind:value={roleCode}
					>
						{#each payload.roleCodes as code (code)}
							<option value={code}>{code}</option>
						{/each}
					</select>
				</label>
			</div>
			<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
				<Field
					label={t(locale, 'access.mappings.field.claim')}
					name="claimName"
					value="groups"
					error={fieldErrors.claimName}
				/>
				<Field
					label={t(locale, 'access.mappings.field.externalValue')}
					name="externalValue"
					required
					error={fieldErrors.externalValue}
				/>
			</div>
			<div class="flex gap-2">
				<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
					{t(locale, 'common.create')}
				</Button>
			</div>
		</form>
	</Panel>
</section>
