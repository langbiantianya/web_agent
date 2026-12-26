<script lang="ts">
	import type { Snippet } from 'svelte';
	import HelpTip from './HelpTip.svelte';

	interface Props {
		label: string;
		name: string;
		value?: string;
		type?: string;
		step?: string | number;
		required?: boolean;
		placeholder?: string;
		hint?: string;
		error?: string;
		/** 字段说明：显示在标题旁的「?」浮层里（V4.22）。 */
		help?: string;
		/** 填写示例：跟在说明下面一起显示在浮层里。 */
		example?: string;
		/** 关联的 datalist id（模型候选等）。 */
		list?: string;
		textarea?: boolean;
		rows?: number;
		children?: Snippet;
	}

	let {
		label,
		name,
		value = $bindable(''),
		type = 'text',
		step,
		required = false,
		placeholder,
		hint,
		error,
		help,
		example,
		list,
		textarea = false,
		rows = 4,
		children
	}: Props = $props();
</script>

<label class="flex flex-col gap-1 text-sm">
	<span class="flex items-center gap-1">
		<span class="font-medium">{label}{#if required}<span class="text-danger"> *</span>{/if}</span>
		{#if help}
			<HelpTip text={help} {example} />
		{/if}
	</span>
	{#if textarea}
		<textarea
			class={['rounded-card border border-line bg-surface px-3 py-2 font-mono text-sm', { 'border-danger': Boolean(error) }]}
			{name}
			bind:value
			{rows}
			{placeholder}
		></textarea>
	{:else}
		<input
			class={['rounded-card border border-line bg-surface px-3 py-2 text-sm', { 'border-danger': Boolean(error) }]}
			{name}
			{type}
			{step}
			{required}
			{placeholder}
			{list}
			bind:value
		/>
	{/if}
	{#if children}
		{@render children()}
	{:else if hint}
		<span class="text-xs text-ink-muted">{hint}</span>
	{/if}
	{#if error}
		<span class="text-xs text-danger">{error}</span>
	{/if}
</label>