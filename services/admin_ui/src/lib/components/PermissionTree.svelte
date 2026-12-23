<script lang="ts">
	import type { PermissionTreeGroup, PermissionTreePage } from '#lib/types';
	import TriCheckbox from './TriCheckbox.svelte';
	import {
		groupState,
		pagePermissionIds,
		pageState,
		toggleGroup,
		toggleLeaf,
		togglePage,
		type CheckState,
		type TreeSelection
	} from '#lib/permission-tree';

	interface Props {
		/** 三层权限树：导航分组 → 页面 → 权限。 */
		tree: PermissionTreeGroup[];
		/** 选中态（页面 code → 已勾选的权限 id）；双向绑定。 */
		selected?: TreeSelection;
		/** 保存中的时候整棵树只读。 */
		disabled?: boolean;
	}

	let { tree, selected = $bindable({}), disabled = false }: Props = $props();

	function leafChecked(page: PermissionTreePage, id: string): boolean {
		return (selected[page.code] ?? []).includes(id);
	}

	const totalPages = $derived(tree.reduce((sum, group) => sum + group.pages.length, 0));
	const totalLeaves = $derived(
		tree.reduce(
			(sum, group) =>
				sum + group.pages.reduce((acc, page) => acc + pagePermissionIds(page).length, 0),
			0
		)
	);

	/** 分组与页面的三态（key 分别是 group.key / page.code）。 */
	const groupStates = $derived(
		new Map(tree.map((group) => [group.key, groupState(group, selected)] as const))
	);
	const pageStates = $derived(
		new Map(
			tree.flatMap((group) =>
				group.pages.map((page) => [page.code, pageState(page, selected)] as const)
			)
		)
	);

	function stateOf(states: Map<string, CheckState>, key: string): CheckState {
		return states.get(key) ?? 'unchecked';
	}
</script>

<div class="flex flex-col gap-3" data-testid="permission-tree" data-pages={totalPages} data-leaves={totalLeaves}>
	{#each tree as group (group.key)}
		<details class="rounded-card border border-line bg-surface" open>
			<summary class="flex cursor-pointer items-center gap-2 px-3 py-2">
				<TriCheckbox
					label={group.label}
					value={stateOf(groupStates, group.key)}
					{disabled}
					onchange={(checked) => (selected = toggleGroup(selected, group, checked))}
				/>
				<span class="font-semibold">{group.label}</span>
				<span class="text-xs text-ink-muted">{group.pages.length}</span>
			</summary>
			<ul class="flex flex-col gap-2 border-t border-line px-3 py-2">
				{#each group.pages as page (page.code)}
					<li>
						<div class="flex flex-wrap items-center gap-2 text-sm">
							<TriCheckbox
								label={page.title}
								value={stateOf(pageStates, page.code)}
								{disabled}
								onchange={(checked) => (selected = togglePage(selected, page, checked))}
							/>
							<span class="font-medium">{page.title}</span>
							<span class="font-mono text-xs text-ink-muted">{page.code}</span>
						</div>
						<ul class="ml-6 mt-1 flex flex-col gap-1">
							{#each page.permissions as leaf (leaf.id)}
								<li class="flex items-start gap-2 text-sm">
									<input
										type="checkbox"
										aria-label={leaf.id}
										disabled={disabled || !leaf.bindable}
										checked={leafChecked(page, leaf.id)}
										onchange={(event) =>
											(selected = toggleLeaf(
												selected,
												page,
												leaf.id,
												event.currentTarget.checked
											))}
									/>
									<span class="min-w-0">
										<span class="font-mono text-xs">{leaf.id}</span>
										{#if leaf.description}
											<span class="block text-xs text-ink-muted">{leaf.description}</span>
										{/if}
									</span>
								</li>
							{:else}
								<li class="text-xs text-ink-muted">—</li>
							{/each}
						</ul>
					</li>
				{/each}
			</ul>
		</details>
	{/each}
</div>
