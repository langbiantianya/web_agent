<script lang="ts">
	/**
	 * 带「?」说明的下拉单选框（V4.22）。
	 *
	 * 与 `Field.svelte`（输入框 / 文本域）配套：智能体表单里的每个下拉都是同一个
	 * 形状——标题 + 说明浮层 + 原生 `select` + 可选提示 + 字段错误。
	 */
	import HelpTip from './HelpTip.svelte';

	export interface SelectOption {
		value: string;
		label: string;
		disabled?: boolean;
	}

	interface Props {
		label: string;
		name: string;
		options: SelectOption[];
		value?: string;
		help?: string;
		example?: string;
		hint?: string;
		error?: string;
	}

	let { label, name, options, value = '', help, example, hint, error }: Props = $props();
</script>

<label class="flex flex-col gap-1 text-sm">
	<span class="flex items-center gap-1">
		<span class="font-medium">{label}</span>
		{#if help}
			<HelpTip text={help} {example} />
		{/if}
	</span>
	<select
		class={[
			'rounded-card border border-line bg-surface px-3 py-2 text-sm',
			{ 'border-danger': Boolean(error) }
		]}
		{name}
	>
		{#each options as option (option.value)}
			<option value={option.value} disabled={option.disabled} selected={option.value === value}>
				{option.label}
			</option>
		{/each}
	</select>
	{#if hint}
		<span class="text-xs text-ink-muted">{hint}</span>
	{/if}
	{#if error}
		<span class="text-xs text-danger">{error}</span>
	{/if}
</label>
