<script lang="ts">
	/**
	 * 带「?」说明的下拉多选框（V4.22）。
	 *
	 * 用来替换原生 `<select multiple>`：原生多选框要点着 Ctrl 一项一项点，
	 * 选项一多就看不见已经选了什么。这里改成「已选 chips + 带搜索的下拉面板」：
	 *
	 * - 选中的值写进一组同名隐藏 input（`name`），提交时照旧用
	 *   `fieldList(fd, name)` 读出来——表单协议不变；
	 * - 选项可以分组（例如内置工具 / 各台 MCP 服务器）并带说明；
	 * - 不可选的选项（已停用 / 来源不可用）置灰并显示原因徽标；
	 * - 已绑定但现在已经不可选的旧值仍显示为红色 chip，方便先移除再保存。
	 */
	import HelpTip from './HelpTip.svelte';
	import { t, type Locale } from '#lib/i18n';

	export interface SelectOption {
		value: string;
		label: string;
		/** 分组标题（同一分组连续排列）。 */
		group?: string;
		/** 补充说明（例如工具描述）。 */
		hint?: string;
		/** 不可选：置灰、不可勾选。 */
		disabled?: boolean;
		/** 不可选原因等短徽标。 */
		badge?: string;
	}

	interface Props {
		label: string;
		name: string;
		options: SelectOption[];
		value?: string[];
		locale: Locale;
		help?: string;
		example?: string;
		error?: string;
		/** 下拉面板底部的跳转链接（去对应管理页维护候选项）。 */
		linkLabel?: string;
		linkHref?: string;
	}

	let {
		label,
		name,
		options,
		value = $bindable([]),
		locale,
		help,
		example,
		error,
		linkLabel,
		linkHref
	}: Props = $props();

	let open = $state(false);
	let query = $state('');
	let root: HTMLDivElement | undefined = $state();

	const chosen = $derived(new Set(value));
	const optionMap = $derived(new Map(options.map((option) => [option.value, option])));
	const filtered = $derived.by(() => {
		const keyword = query.trim().toLowerCase();
		if (!keyword) return options;
		return options.filter((option) =>
			`${option.label} ${option.value} ${option.hint ?? ''}`.toLowerCase().includes(keyword)
		);
	});
	const groups = $derived.by(() => {
		const out: { name: string; items: SelectOption[] }[] = [];
		for (const option of filtered) {
			const key = option.group ?? '';
			const bucket = out.find((group) => group.name === key);
			if (bucket) bucket.items.push(option);
			else out.push({ name: key, items: [option] });
		}
		return out;
	});

	function toggleOption(option: SelectOption): void {
		if (option.disabled) return;
		value = chosen.has(option.value)
			? value.filter((item) => item !== option.value)
			: [...value, option.value];
	}

	function removeValue(item: string): void {
		value = value.filter((current) => current !== item);
		root?.dispatchEvent(new Event('change', { bubbles: true }));
	}

	/** chip 上的显示名：候选项里找得到就用它，找不到（已被删除）就显示原值。 */
	function labelOf(item: string): string {
		return optionMap.get(item)?.label ?? item;
	}

	/** chip 是否仍可提交：候选项存在且未被置灰。 */
	function chipSelectable(item: string): boolean {
		const option = optionMap.get(item);
		return Boolean(option && !option.disabled);
	}

	function onWindowClick(event: MouseEvent): void {
		if (!open) return;
		if (root && event.target instanceof Node && root.contains(event.target)) return;
		open = false;
	}

	function onWindowKeydown(event: KeyboardEvent): void {
		if (open && event.key === 'Escape') open = false;
	}
</script>

<svelte:window onclick={onWindowClick} onkeydown={onWindowKeydown} />

<div class="flex flex-col gap-1 text-sm" bind:this={root}>
	<span class="flex items-center gap-1">
		<span class="font-medium">{label}</span>
		{#if help}
			<HelpTip text={help} {example} />
		{/if}
	</span>

	{#each value as item (item)}
		<input type="hidden" {name} value={item} />
	{/each}

	{#if value.length > 0}
		<div class="flex flex-wrap gap-1">
			{#each value as item (item)}
				<span
					class={[
						'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs',
						chipSelectable(item)
							? 'border-line bg-surface-2 text-ink'
							: 'border-danger text-danger'
					]}
					title={chipSelectable(item) ? undefined : t(locale, 'common.unavailableValue')}
				>
					<span>{labelOf(item)}</span>
					<button
						type="button"
						class="text-ink-muted hover:text-ink"
						aria-label={`${t(locale, 'common.remove')} ${labelOf(item)}`}
						onclick={() => removeValue(item)}
					>
						×
					</button>
				</span>
			{/each}
		</div>
	{/if}

	<div class="relative">
		<button
			type="button"
			class={[
				'flex w-full items-center justify-between gap-2 rounded-card border bg-surface px-3 py-2 text-left text-sm',
				error ? 'border-danger' : 'border-line'
			]}
			aria-expanded={open}
			aria-haspopup="listbox"
			onclick={() => (open = !open)}
		>
			<span class="truncate text-ink-muted">
				{value.length === 0
					? t(locale, 'common.select')
					: t(locale, 'common.selectedCount', { count: value.length })}
			</span>
			<span class="text-ink-muted">▾</span>
		</button>

		{#if open}
			<div
				class="absolute left-0 top-full z-20 mt-1 flex w-full max-w-[28rem] flex-col gap-2 rounded-card border border-line bg-surface p-2 shadow-lg"
			>
				<input
					class="rounded-card border border-line bg-surface px-2 py-1 text-sm"
					placeholder={t(locale, 'common.search')}
					bind:value={query}
				/>
				<div class="max-h-64 overflow-y-auto">
					{#if filtered.length === 0}
						<p class="px-1 py-2 text-xs text-ink-muted">{t(locale, 'common.noMatch')}</p>
					{:else}
						{#each groups as group (group.name)}
							{#if group.name}
								<div
									class="px-1 pt-2 pb-1 text-xs font-semibold uppercase tracking-wider text-ink-muted"
								>
									{group.name}
								</div>
							{/if}
							{#each group.items as option (option.value)}
								<label
									class={[
										'flex items-start gap-2 rounded-card px-1.5 py-1.5 text-sm',
										option.disabled ? 'cursor-not-allowed opacity-60' : 'cursor-pointer hover:bg-surface-2'
									]}
								>
									<input
										type="checkbox"
										class="mt-0.5"
										checked={chosen.has(option.value)}
										disabled={option.disabled}
										onchange={() => toggleOption(option)}
									/>
									<span class="min-w-0 flex-1">
										<span class="flex items-center gap-2">
											<span class="truncate font-mono text-xs">{option.label}</span>
											{#if option.badge}
												<span
													class="shrink-0 rounded-full border border-line px-1.5 text-[10px] text-ink-muted"
												>
													{option.badge}
												</span>
											{/if}
										</span>
										{#if option.hint}
											<span class="mt-0.5 line-clamp-2 block text-xs text-ink-muted">
												{option.hint}
											</span>
										{/if}
									</span>
								</label>
							{/each}
						{/each}
					{/if}
				</div>
				{#if linkLabel && linkHref}
					<a
						class="border-t border-line pt-2 text-xs text-accent underline underline-offset-2"
						href={linkHref}
					>
						{linkLabel}
					</a>
				{/if}
			</div>
		{/if}
	</div>

	{#if error}
		<span class="text-xs text-danger">{error}</span>
	{/if}
</div>
