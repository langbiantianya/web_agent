<script lang="ts">
	import { t, type Locale } from '#lib/i18n';
	import { modelOptions } from '#lib/llm-models';

	interface Props {
		/** 表单里的字段名（提交时由 FormData 读取）。 */
		name: string;
		/** 控件 id（label 的 for 指向它）。 */
		id: string;
		locale: Locale;
		/** 默认模型：下拉选择与手动输入共用同一个值。 */
		value?: string;
		/** 获取到的模型列表；为空时只有文本输入，不做下拉。 */
		models?: string[];
		/** 手动输入：获取到列表后仍要填列表外的模型名时切回文本输入。 */
		manual?: boolean;
		error?: string;
	}

	let {
		name,
		id,
		locale,
		value = $bindable(''),
		models = [],
		manual = $bindable(false),
		error
	}: Props = $props();

	/** 有可选项且没切回手动输入时，默认模型用下拉选择。 */
	const options = $derived(models.length > 0 && !manual ? modelOptions(models, value) : []);
	const inputClass = $derived([
		'rounded-card border border-line bg-surface px-3 py-2 text-sm',
		{ 'border-danger': Boolean(error) }
	]);
</script>

<div class="flex flex-col gap-1 text-sm">
	<label class="font-medium" for={id}>{t(locale, 'llm.field.model')}</label>
	{#if options.length > 0}
		<select id={id} class={inputClass} {name} bind:value>
			<option value="" disabled>{t(locale, 'llm.field.model.placeholder')}</option>
			{#each options as modelId (modelId)}
				<option value={modelId}>
					{models.includes(modelId)
						? modelId
						: t(locale, 'llm.field.model.currentOption', { model: modelId })}
				</option>
			{/each}
		</select>
		<div class="flex flex-wrap items-center gap-x-2 text-xs text-ink-muted">
			<span>{t(locale, 'llm.field.model.listHint', { count: models.length })}</span>
			<button class="underline underline-offset-2" type="button" onclick={() => (manual = true)}>
				{t(locale, 'llm.field.model.manual')}
			</button>
		</div>
	{:else}
		<input
			id={id}
			class={inputClass}
			{name}
			list="{id}-options"
			autocomplete="off"
			bind:value
		/>
		<datalist id="{id}-options">
			{#each models as modelId (modelId)}
				<option value={modelId}></option>
			{/each}
		</datalist>
		<div class="flex flex-wrap items-center gap-x-2 text-xs text-ink-muted">
			<span>{t(locale, 'llm.field.model.hint')}</span>
			{#if models.length > 0}
				<button
					class="underline underline-offset-2"
					type="button"
					onclick={() => (manual = false)}
				>
					{t(locale, 'llm.field.model.fromList')}
				</button>
			{/if}
		</div>
	{/if}
	{#if error}
		<span class="text-xs text-danger">{error}</span>
	{/if}
</div>
