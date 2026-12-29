<script lang="ts">
	import { invalidateAll } from '$app/navigation';
	import { pythonPath } from '#lib/paths';
	import { LOCALE_COOKIE, t, type Locale, type MessageKey } from '#lib/i18n';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	let showPassword = $state(false);
	let showReset = $state(false);
	let submitting = $state(false);

	/** 切换界面语言：写非 HttpOnly Cookie 后重跑布局/页面加载。 */
	async function switchLocale(next: Locale) {
		document.cookie = `${LOCALE_COOKIE}=${encodeURIComponent(next)}; path=/admin; samesite=lax`;
		await invalidateAll();
	}

	const ERROR_KEYS: Record<string, MessageKey> = {
		invalid_origin: 'login.error.invalidOrigin',
		super_admin_login_failed: 'login.error.invalidCredentials',
		super_admin_not_found: 'login.error.invalidCredentials',
		super_admin_locked: 'login.error.locked',
		super_admin_password_expired: 'login.error.sessionExpired',
		rate_limited: 'login.error.rateLimited',
		reset_rate_limited: 'login.error.rateLimited',
		provider_not_found: 'login.error.providerNotFound',
		provider_error: 'login.error.provider',
		code_missing: 'login.error.sessionExpired',
		state_missing: 'login.error.sessionExpired',
		state_invalid: 'login.error.sessionExpired',
		state_expired: 'login.error.sessionExpired',
		state_replayed: 'login.error.sessionExpired',
		login_csrf: 'login.error.sessionExpired',
		admin_role_required: 'login.error.forbidden',
		admin_provisioning_failed: 'login.error.forbidden',
		super_admin_provisioning_failed: 'login.error.forbidden'
	};

	const NOTICE_KEYS: Record<string, MessageKey> = {
		password_sent: 'login.notice.passwordSent',
		password_resent: 'login.notice.passwordSent'
	};

	const flash = $derived.by(() => {
		if (data.error) {
			return {
				kind: 'warn' as const,
				text: t(locale, ERROR_KEYS[data.error] ?? 'login.error.generic')
			};
		}
		if (data.notice) {
			return {
				kind: 'info' as const,
				text: t(locale, NOTICE_KEYS[data.notice] ?? 'login.notice.passwordSent')
			};
		}
		return null;
	});

	const inputClass =
		'mt-1 w-full rounded-card border border-line bg-app px-3 py-2 text-sm text-ink outline-none focus:border-accent';
	const buttonClass =
		'rounded-card border border-line px-4 py-2 text-sm font-medium transition hover:bg-surface-2 disabled:opacity-50';
</script>

<svelte:head>
	<title>{t(locale, 'login.title')} · web_agent Admin</title>
</svelte:head>

<div class="flex min-h-screen items-center justify-center bg-app p-6">
	<section class="w-full max-w-xl rounded-card border border-line bg-surface p-7 shadow-sm">
		<div class="mb-6 flex items-center justify-between gap-4">
			<p class="text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted">
				{t(locale, 'login.eyebrow')}
			</p>
			<div class="flex gap-1">
				<button
					class={['rounded px-2 py-1 text-xs text-ink-muted hover:bg-surface-2', { 'bg-surface-2': locale === 'en' }]}
					type="button"
					onclick={() => switchLocale('en')}
				>
					EN
				</button>
				<button
					class={['rounded px-2 py-1 text-xs text-ink-muted hover:bg-surface-2', { 'bg-surface-2': locale === 'zh-CN' }]}
					type="button"
					onclick={() => switchLocale('zh-CN')}
				>
					简中
				</button>
			</div>
		</div>

		<h1 class="text-3xl font-semibold tracking-tight">{t(locale, 'login.title')}</h1>
		<p class="mt-2 text-sm leading-6 text-ink-muted">{t(locale, 'login.lead')}</p>

		{#if flash}
			<div
				class={[
					'mt-5 rounded-card border px-3 py-2 text-sm',
					{ 'border-danger': flash.kind === 'warn', 'text-danger': flash.kind === 'warn', 'border-line': flash.kind === 'info', 'text-ink-muted': flash.kind === 'info' }
				]}
				role="status"
			>
				{flash.text}
			</div>
		{/if}

		<div class="mt-7 space-y-5">
			<section>
				<h2 class="text-sm font-semibold">{t(locale, 'login.identityHeading')}</h2>
				<p class="mt-1 text-xs leading-5 text-ink-muted">{t(locale, 'login.identityHint')}</p>
				<div class="mt-3 flex flex-col gap-2">
					{#if data.providers.length > 0}
						{#each data.providers as provider (provider.code)}
							<form
								method="POST"
								action={pythonPath(`/login/oauth/${encodeURIComponent(provider.code)}`)}
								onsubmit={() => {
									submitting = true;
								}}
							>
								<button
									class="{buttonClass} w-full border-accent bg-accent text-accent-ink hover:opacity-90"
									type="submit"
									disabled={submitting}
								>
									Continue with {provider.displayName}
								</button>
							</form>
						{/each}
					{:else}
						<p class="text-sm text-ink-muted">{t(locale, 'login.noProviders')}</p>
					{/if}
				</div>
			</section>

			<hr class="border-line" />

			{#if showReset}
				<section>
					<h2 class="text-sm font-semibold">{t(locale, 'login.resetPassword')}</h2>
					<p class="mt-1 text-xs leading-5 text-ink-muted">{t(locale, 'login.resetHint')}</p>
					<form
						method="POST"
						action={pythonPath('/super-admin/forgot-password')}
						class="mt-3 space-y-3"
						onsubmit={() => {
							submitting = true;
						}}
					>
						<label class="block text-xs font-medium text-ink-muted">
							{t(locale, 'login.username')}
							<input class={inputClass} name="username" autocomplete="username" required />
						</label>
						<div class="flex flex-wrap gap-2">
							<button
								class="{buttonClass} border-accent bg-accent text-accent-ink"
								type="submit"
								disabled={submitting}
							>
								{t(locale, 'login.sendNewPassword')}
							</button>
							<button
								class={buttonClass}
								type="button"
								onclick={() => {
									showReset = false;
									showPassword = true;
								}}
							>
								{t(locale, 'login.backToSignIn')}
							</button>
						</div>
					</form>
				</section>
			{:else if showPassword}
				<section>
					<h2 class="text-sm font-semibold">{t(locale, 'login.usePassword')}</h2>
					<form
						method="POST"
						action={pythonPath('/login/super-admin')}
						class="mt-3 space-y-3"
						onsubmit={() => {
							submitting = true;
						}}
					>
						<label class="block text-xs font-medium text-ink-muted">
							{t(locale, 'login.username')}
							<input class={inputClass} name="username" autocomplete="username" required />
						</label>
						<label class="block text-xs font-medium text-ink-muted">
							{t(locale, 'login.password')}
							<input
								class={inputClass}
								name="password"
								type="password"
								autocomplete="current-password"
								required
							/>
						</label>
						<input type="hidden" name="next" value="/admin/" />
						<div class="flex flex-wrap gap-2">
							<button
								class="{buttonClass} border-accent bg-accent text-accent-ink"
								type="submit"
								disabled={submitting}
							>
								{t(locale, 'login.signIn')}
							</button>
							<button
								class={buttonClass}
								type="button"
								onclick={() => {
									showPassword = false;
									showReset = true;
								}}
							>
								{t(locale, 'login.resetPassword')}
							</button>
							<button
								class={buttonClass}
								type="button"
								onclick={() => (showPassword = false)}
							>
								{t(locale, 'common.cancel')}
							</button>
						</div>
					</form>
				</section>
			{:else}
				<button class="{buttonClass} w-full" type="button" onclick={() => (showPassword = true)}>
					{t(locale, 'login.usePassword')}
				</button>
			{/if}
		</div>
	</section>
</div>
