<script lang="ts">
	import { pythonPath } from '#lib/paths';
	import { t, type Locale } from '#lib/i18n';
	import type { AdminPrincipal } from '#lib/types';

	interface Props {
		principal?: AdminPrincipal;
		locale: Locale;
		/** 当前会话的 CSRF 令牌；登出表单作为一个隐藏字段交给 Python 校验。 */
		csrfToken?: string;
	}

	let { principal, locale, csrfToken = '' }: Props = $props();
</script>

<header class="flex items-center justify-end gap-3 border-b border-line bg-surface px-5 py-3">
	<span class="text-sm text-ink-muted">
		{principal?.isPlatformSuperAdmin ? '平台所有者' : principal?.username}
	</span>
	<span class="text-sm font-medium">{principal?.username}</span>
	<form method="POST" action={pythonPath('/logout')}>
		<input type="hidden" name="csrf_token" value={csrfToken} />
		<button class="rounded-card border border-line px-3 py-1.5 text-sm" type="submit">
			{t(locale, 'shell.signOut')}
		</button>
	</form>
</header>
