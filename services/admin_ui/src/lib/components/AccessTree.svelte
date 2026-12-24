<script lang="ts">
	import TriCheckbox from './TriCheckbox.svelte';
	import type { GroupView, LeafView, ToggleTarget } from '#lib/access-tree';

	interface Props {
		/** 四层权限树视图：导航分组 → 页面 → 组件 → 权限点。 */
		groups: GroupView[];
		/** 保存中的时候整棵树只读。 */
		disabled?: boolean;
		/** 关键页面徽标文案。 */
		criticalLabel: string;
		/** 三态勾选回调：把 targets 里的权限 id 整组勾上 / 取消。 */
		onchange: (targets: ToggleTarget[], checked: boolean) => void;
	}

	let { groups, disabled = false, criticalLabel, onchange }: Props = $props();

	const totalPages = $derived(groups.reduce((sum, group) => sum + group.pages.length, 0));

	function toggleLeaf(leaf: LeafView, checked: boolean): void {
		if (leaf.disabled) return;
		onchange(leaf.targets, checked);
	}
</script>

<div class="flex flex-col gap-3" data-testid="access-tree" data-pages={totalPages}>
	{#each groups as group (group.key)}
		<details class="rounded-card border border-line bg-surface" open>
			<summary class="flex cursor-pointer items-center gap-2 px-3 py-2">
				<TriCheckbox
					label={group.label}
					value={group.state}
					disabled={disabled || group.disabled}
					onchange={(checked) => onchange(group.targets, checked)}
				/>
				<span class="font-semibold">{group.label}</span>
				<span class="text-xs text-ink-muted">{group.pages.length}</span>
			</summary>

			{#if group.leaves.length > 0}
				<ul class="flex flex-col gap-1 border-t border-line px-3 py-2">
					{#each group.leaves as leaf (leaf.id)}
						<li class="flex items-start gap-2 text-sm">
							<input
								type="checkbox"
								aria-label={leaf.id}
								disabled={disabled || leaf.disabled}
								checked={leaf.checked}
								onchange={(event) => toggleLeaf(leaf, event.currentTarget.checked)}
							/>
							<span class="min-w-0">
								<span class="font-mono text-xs">{leaf.id}</span>
								{#if leaf.description}
									<span class="block text-xs text-ink-muted">{leaf.description}</span>
								{/if}
							</span>
						</li>
					{/each}
				</ul>
			{/if}

			{#if group.pages.length > 0}
				<ul class="flex flex-col gap-2 border-t border-line px-3 py-2">
					{#each group.pages as page (page.key)}
						<li>
							<div class="flex flex-wrap items-center gap-2 text-sm">
								<TriCheckbox
									label={page.title}
									value={page.state}
									disabled={disabled || page.disabled}
									onchange={(checked) => onchange(page.targets, checked)}
								/>
								<span class="font-medium">{page.title}</span>
								<span class="font-mono text-xs text-ink-muted">{page.code}</span>
								{#if page.critical}
									<span
										class="rounded-card border border-line px-1.5 py-0.5 text-[10px] uppercase tracking-wide text-ink-muted"
									>
										{criticalLabel}
									</span>
								{/if}
							</div>

							{#if page.leaves.length > 0}
								<ul class="ml-6 mt-1 flex flex-col gap-1">
									{#each page.leaves as leaf (leaf.id)}
										<li class="flex items-start gap-2 text-sm">
											<input
												type="checkbox"
												aria-label={leaf.id}
												disabled={disabled || leaf.disabled}
												checked={leaf.checked}
												onchange={(event) => toggleLeaf(leaf, event.currentTarget.checked)}
											/>
											<span class="min-w-0">
												<span class="font-mono text-xs">{leaf.id}</span>
												{#if leaf.description}
													<span class="block text-xs text-ink-muted">{leaf.description}</span>
												{/if}
											</span>
										</li>
									{/each}
								</ul>
							{/if}

							{#each page.components as component (component.key)}
								<div class="ml-6 mt-2 rounded-card border border-line px-3 py-2">
									<div class="flex flex-wrap items-center gap-2 text-sm">
										<TriCheckbox
											label={component.label}
											value={component.state}
											disabled={disabled || component.disabled}
											onchange={(checked) => onchange(component.targets, checked)}
										/>
										<span class="font-medium">{component.label}</span>
										<span class="font-mono text-xs text-ink-muted">{component.code}</span>
									</div>
									{#if component.leaves.length > 0}
										<ul class="ml-6 mt-1 flex flex-col gap-1">
											{#each component.leaves as leaf (leaf.id)}
												<li class="flex items-start gap-2 text-sm">
													<input
														type="checkbox"
														aria-label={leaf.id}
														disabled={disabled || leaf.disabled}
														checked={leaf.checked}
														onchange={(event) => toggleLeaf(leaf, event.currentTarget.checked)}
													/>
													<span class="min-w-0">
														<span class="font-mono text-xs">{leaf.id}</span>
														{#if leaf.description}
															<span class="block text-xs text-ink-muted">{leaf.description}</span>
														{/if}
													</span>
												</li>
											{/each}
										</ul>
									{/if}
								</div>
							{/each}
						</li>
					{/each}
				</ul>
			{/if}
		</details>
	{/each}
</div>