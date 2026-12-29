<script lang="ts">
	import { goto } from '$app/navigation';
	import Button from '../../lib/components/Button.svelte';
	import Panel from '../../lib/components/Panel.svelte';
	import ProviderForm from './ProviderForm.svelte';
	import { t, type Locale } from '#lib/i18n';
	import { askConfirm } from '#lib/confirm.svelte';
	import { pushToast } from '#lib/toast.svelte';
	import { isDirty, setDirty, trackFormDirty } from '#lib/dirty.svelte';
	import {
		createOAuthProvider,
		deleteOAuthProvider,
		toggleOAuthProvider,
		updateOAuthProvider
	} from '#lib/api';
	import { actionName, fieldOn, fieldText, formFailure, type FormState } from '#lib/load';
	import { appPath } from '#lib/paths';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const payload = $derived(data.payload);
	const editing = $derived(payload.items.find((item) => item.code === data.editing) ?? null);

	let formState = $state<FormState | null>(null);
	let busy = $state(false);
	let editForm = $state<HTMLFormElement | null>(null);
	let createForm = $state<HTMLFormElement | null>(null);
	const fieldErrors = $derived((formState?.fieldErrors ?? {}) as Record<string, string>);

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

	/**
	 * 表单 → OAuth 供应商载荷（camelCase）。
	 *
	 * 只做取值与「只写密钥」的表单语义：scopes 文本、数值范围、必填与 URL
	 * 合法性全部由后端解析/校验。
	 */
	function readInput(fd: FormData): Record<string, unknown> {
		return {
			displayName: fieldText(fd, 'displayName').trim(),
			issuer: fieldText(fd, 'issuer').trim(),
			clientId: fieldText(fd, 'clientId').trim(),
			clientSecret: fieldText(fd, 'clientSecret'),
			discoveryUrl: fieldText(fd, 'discoveryUrl').trim(),
			authorizationEndpoint: fieldText(fd, 'authorizationEndpoint').trim(),
			tokenEndpoint: fieldText(fd, 'tokenEndpoint').trim(),
			jwksUri: fieldText(fd, 'jwksUri').trim(),
			tokenAuthMethod: fieldText(fd, 'tokenAuthMethod'),
			scopes: fieldText(fd, 'scopes'),
			usernameClaim: fieldText(fd, 'usernameClaim').trim(),
			roleClaim: fieldText(fd, 'roleClaim').trim(),
			roleSyncMaxAgeSeconds: fieldText(fd, 'roleSyncMaxAgeSeconds'),
			clientLoginEnabled: fieldOn(fd, 'clientLoginEnabled'),
			adminLoginEnabled: fieldOn(fd, 'adminLoginEnabled'),
			roleClaimRequired: fieldOn(fd, 'roleClaimRequired'),
			autoCreate: fieldOn(fd, 'autoCreate'),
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
				title: `删除身份提供方「${deleteCode}」`,
				description: '使用它登录的用户将无法登录，此操作不可撤销。',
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
				await createOAuthProvider({ ...readInput(fd), code: fieldText(fd, 'code').trim() });
			} else if (action === 'update') {
				const input = readInput(fd);
				// 密钥只写：留空 = 保持原值（省略字段），勾选清除 = 传空串。
				if (input.clientSecret === '' && !fieldOn(fd, 'clearSecret')) {
					delete input.clientSecret;
				}
				await updateOAuthProvider(fieldText(fd, 'code'), input);
			} else if (action === 'toggle') {
				await toggleOAuthProvider(fieldText(fd, 'code'), fd.get('enabled') === 'on');
			} else if (action === 'delete') {
				await deleteOAuthProvider(deleteCode);
			}
			const successKey =
				action === 'create'
					? 'toast.created'
					: action === 'toggle'
						? 'toast.toggled'
						: action === 'delete'
							? 'toast.deleted'
							: 'toast.saved';
			pushToast({ kind: 'success', message: t(locale, successKey) });
			setDirty(false);
			await goto(appPath('/oauth-providers'), { invalidateAll: true });
		} catch (cause) {
			formState = await formFailure(cause, locale);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t(locale, 'oauth.title')} · web_agent</title>
</svelte:head>

<section class="flex flex-col gap-4" onsubmit={onSubmit}>
	<header class="flex flex-col gap-1">
		<h1 class="text-2xl font-semibold">{t(locale, 'oauth.title')}</h1>
		<p class="text-sm text-ink-muted">{t(locale, 'oauth.description')}</p>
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
							<th class="pb-2 pr-4">{t(locale, 'common.code')}</th>
							<th class="pb-2 pr-4">{t(locale, 'oauth.column.issuer')}</th>
							<th class="pb-2 pr-4">{t(locale, 'oauth.column.loginScopes')}</th>
							<th class="pb-2 pr-4">{t(locale, 'oauth.column.roleSync')}</th>
							<th class="pb-2 pr-4">{t(locale, 'oauth.column.state')}</th>
							<th class="pb-2 pr-4">{t(locale, 'common.actions')}</th>
						</tr>
					</thead>
					<tbody>
						{#each payload.items as item (item.code)}
							<tr class="border-t border-line">
								<td class="py-2 pr-4">
									<div class="font-mono text-xs">{item.code}</div>
									<div class="text-xs text-ink-muted">{item.displayName}</div>
								</td>
								<td class="py-2 pr-4 font-mono text-xs">{item.issuer}</td>
								<td class="py-2 pr-4 text-xs">{item.scopes.join(' ') || '—'}</td>
								<td class="py-2 pr-4 text-xs">
									{item.roleClaim}
									<span class="text-ink-muted">
										({item.roleSyncMaxAgeSeconds}s)
									</span>
								</td>
								<td class="py-2 pr-4 text-xs">
									<div>{item.enabled ? t(locale, 'common.enabled') : t(locale, 'common.disabled')}</div>
									<div class="text-ink-muted">
										{item.hasClientSecret
											? t(locale, 'oauth.secret.configured')
											: t(locale, 'oauth.secret.missing')}
									</div>
								</td>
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
			<form class="flex flex-col gap-3" method="POST" action="?/update" bind:this={editForm}>
				<input type="hidden" name="code" value={editing.code} />
				<ProviderForm {locale} mode="edit" values={editing} errors={fieldErrors} />
				<div class="flex gap-2">
					<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
						{t(locale, 'common.save')}
					</Button>
					<a
						class="rounded-card border border-line px-3 py-2 text-sm"
						href="/admin/oauth-providers"
					>
						{t(locale, 'common.cancel')}
					</a>
				</div>
			</form>
		</Panel>
	{:else}
		<Panel title={t(locale, 'common.create')}>
			<form class="flex flex-col gap-3" method="POST" action="?/create" bind:this={createForm}>
				<ProviderForm {locale} mode="create" errors={fieldErrors} />
				<div class="flex gap-2">
					<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">
						{t(locale, 'common.create')}
					</Button>
				</div>
			</form>
		</Panel>
	{/if}
</section>
