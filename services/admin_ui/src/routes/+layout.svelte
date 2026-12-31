<script lang="ts">
	import '../app.css';
	import favicon from '../lib/assets/favicon.svg';
	import Sidebar from '../lib/components/Sidebar.svelte';
	import Topbar from '../lib/components/Topbar.svelte';
	import ToastHost from '../lib/components/ToastHost.svelte';
	import ConfirmHost from '../lib/components/ConfirmHost.svelte';
	import DirtyGuard from '../lib/components/DirtyGuard.svelte';
	import UnsavedBadge from '../lib/components/UnsavedBadge.svelte';
	import { groupTitle, pageTitle, t, type Locale } from '#lib/i18n';
	import type { LayoutProps } from './$types';

	let { data, children }: LayoutProps = $props();

	const locale = $derived(data.locale as Locale);
	const session = $derived(data.session);

	$effect(() => {
		document.documentElement.lang = locale === 'zh-CN' ? 'zh-CN' : 'en';
		document.documentElement.dataset.adminTheme = session?.preferences.theme ?? 'fluent';
		document.documentElement.dataset.adminColorMode = session?.preferences.colorMode ?? 'system';
		document.documentElement.dataset.adminDensity = session?.preferences.density ?? 'comfortable';
	});
</script>

<svelte:head>
	<link rel="icon" href={favicon} />
	<title>{t(locale, 'app.title')}</title>
</svelte:head>

{#if data.bare}
	<main class="min-h-screen">
		{@render children()}
	</main>
{:else}
	<!--
		外壳定高到视口（V4.40）：左侧菜单与右侧内容各自独立滚动，不再整页一起滚——
		以前是 min-h-screen，页面长了侧栏会被一起滚出屏幕。
	-->
	<div class="flex h-screen overflow-hidden">
		<Sidebar
			pages={session?.pages ?? []}
			{locale}
			titleFor={(code, fallback) => pageTitle(locale, code, fallback)}
			groupFor={(group, fallback) => groupTitle(locale, group, fallback)}
		/>
		<div class="flex min-h-0 min-w-0 flex-1 flex-col">
			<Topbar principal={session?.principal} {locale} csrfToken={session?.csrfToken ?? ''} />
			<!-- 内容区是唯一的纵向滚动容器；Topbar 在它外面，所以始终留在顶部。 -->
			<main class="min-h-0 flex-1 overflow-y-auto overscroll-contain p-6">
				{@render children()}
			</main>
		</div>
	</div>
{/if}

<ToastHost />

<ConfirmHost />

<DirtyGuard />

<UnsavedBadge {locale} />

<style>
	:global(body) {
		margin: 0;
	}
</style>
