<script lang="ts">
	import { isDirty } from '../dirty.svelte';
	import { t, type Locale } from '../i18n';

	let { locale }: { locale: Locale } = $props();

	// isDirty() 内部读 $state 标志与版本计数（dirty.svelte）：表单输入、
	// 权限树草稿、画布 state.dirty 翻转都会让这里实时重算。
	const dirty = $derived(isDirty());
</script>

{#if dirty}
	<div
		class="fixed bottom-4 left-4 z-40 flex items-center gap-2 rounded-card border border-line bg-surface px-3 py-1.5 text-xs text-ink shadow-sm"
		role="status"
		title={t(locale, 'common.unsaved')}
	>
		<span class="h-2 w-2 shrink-0 rounded-full bg-accent" aria-hidden="true"></span>
		{t(locale, 'common.unsaved')}
	</div>
{/if}
