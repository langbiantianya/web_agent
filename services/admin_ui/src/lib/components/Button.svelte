<script lang="ts">
	import type { Snippet } from 'svelte';

	interface Props {
		/** 视觉层级：主操作 / 次操作（默认）/ 危险操作。 */
		variant?: 'primary' | 'secondary' | 'danger';
		/** 显式按钮类型；默认 button，避免在表单里误触发提交。 */
		type?: 'button' | 'submit';
		/** 处理中：禁用按钮并显示 busyLabel。 */
		busy?: boolean;
		disabled?: boolean;
		busyLabel?: string;
		onclick?: (event: MouseEvent) => void;
		/** 允许调用方追加布局类（如 self-start）。 */
		class?: string;
		children: Snippet;
	}

	let {
		variant = 'secondary',
		type = 'button',
		busy = false,
		disabled = false,
		busyLabel = '处理中…',
		onclick,
		class: className = '',
		children
	}: Props = $props();

	const base = 'rounded-card px-3 py-2 text-sm disabled:opacity-60';
	const variants = {
		primary: 'bg-accent text-accent-ink',
		secondary: 'border border-line bg-surface',
		danger: 'border border-danger text-danger'
	};
</script>

<button
	class="{base} {variants[variant]} {className}"
	{type}
	disabled={disabled || busy}
	aria-busy={busy}
	{onclick}
>
	{#if busy}{busyLabel}{:else}{@render children()}{/if}
</button>
