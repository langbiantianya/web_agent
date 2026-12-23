/**
 * 权限树的三态选择逻辑（V4.14）。
 *
 * 页面权限配置是一棵「导航分组 → 页面 → 权限」的树：
 * - 勾页面 = 全选这个页面的可绑权限；勾分组 = 全选组里所有页面的权限；
 * - 只勾了一部分时，父节点是**半选**（indeterminate）。
 *
 * 这些计算单独放在这里（而不是写在 Svelte 组件里），是为了能用 vitest 直接
 * 钉住：半选判定、父子联动、以及「只算 bindable 的叶子」这条规则——不可绑的
 * 叶子不能因为勾了父节点就被塞进保存结果里，否则保存时 403。
 */

import type { PermissionTreeGroup, PermissionTreePage } from '#lib/types';

/** 选中态：页面 code → 已勾选的权限 id 列表。 */
export type TreeSelection = Record<string, string[]>;

/** 复选框三态。 */
export type CheckState = 'checked' | 'indeterminate' | 'unchecked';

/** 一个页面上**可绑定**的权限 id。 */
export function pagePermissionIds(page: PermissionTreePage): string[] {
	return page.permissions.filter((leaf) => leaf.bindable).map((leaf) => leaf.id);
}

/** 一个页面上可绑定权限的当前勾选态。 */
export function pageState(page: PermissionTreePage, selection: TreeSelection): CheckState {
	const ids = pagePermissionIds(page);
	const chosen = new Set(selection[page.code] ?? []);
	const count = ids.filter((id) => chosen.has(id)).length;
	if (count === 0) return 'unchecked';
	return count === ids.length ? 'checked' : 'indeterminate';
}

/** 一个分组内全部可绑定权限的当前勾选态。 */
export function groupState(group: PermissionTreeGroup, selection: TreeSelection): CheckState {
	const total = group.pages.reduce((sum, page) => sum + pagePermissionIds(page).length, 0);
	if (total === 0) return 'unchecked';
	let count = 0;
	for (const page of group.pages) {
		const chosen = new Set(selection[page.code] ?? []);
		count += pagePermissionIds(page).filter((id) => chosen.has(id)).length;
	}
	if (count === 0) return 'unchecked';
	return count === total ? 'checked' : 'indeterminate';
}

/** 勾/取消勾一个页面（父节点联动）。 */
export function togglePage(
	selection: TreeSelection,
	page: PermissionTreePage,
	checked: boolean
): TreeSelection {
	return { ...selection, [page.code]: checked ? pagePermissionIds(page) : [] };
}

/** 勾/取消勾一个分组（全选/全清组内所有页面）。 */
export function toggleGroup(
	selection: TreeSelection,
	group: PermissionTreeGroup,
	checked: boolean
): TreeSelection {
	const next: TreeSelection = { ...selection };
	for (const page of group.pages) {
		next[page.code] = checked ? pagePermissionIds(page) : [];
	}
	return next;
}

/** 勾/取消勾一个叶子权限。 */
export function toggleLeaf(
	selection: TreeSelection,
	page: PermissionTreePage,
	permissionId: string,
	checked: boolean
): TreeSelection {
	const current = new Set(selection[page.code] ?? []);
	if (checked) current.add(permissionId);
	else current.delete(permissionId);
	return { ...selection, [page.code]: [...current] };
}

/**
 * 把树摊平成「页面 code → 权限数组」，作为整树保存的请求体。
 *
 * 只带**可绑定的**叶子：不可绑的权限就算被塞进选中集也不该发给后端。
 * 没有勾选任何权限的页面也给一个空数组——租户范围下它表示「删掉覆盖、
 * 回落全局」；全局范围下它表示「这个页面不绑定权限」（关键页面会被后端拒）。
 */
export function selectionPayload(
	tree: PermissionTreeGroup[],
	selection: TreeSelection
): Record<string, string[]> {
	const payload: Record<string, string[]> = {};
	for (const group of tree) {
		for (const page of group.pages) {
			const chosen = new Set(selection[page.code] ?? []);
			payload[page.code] = pagePermissionIds(page).filter((id) => chosen.has(id));
		}
	}
	return payload;
}

/** 从「某范围上的显式绑定」还原出树上的选中态。 */
export function selectionFromBindings(
	tree: PermissionTreeGroup[],
	bindingsOf: (pageCode: string) => string[]
): TreeSelection {
	const selection: TreeSelection = {};
	for (const group of tree) {
		for (const page of group.pages) {
			const bound = new Set(bindingsOf(page.code));
			selection[page.code] = pagePermissionIds(page).filter((id) => bound.has(id));
		}
	}
	return selection;
}

/** 选中态里一共勾了多少条权限。 */
export function selectedCount(tree: PermissionTreeGroup[], selection: TreeSelection): number {
	return Object.values(selectionPayload(tree, selection)).reduce((sum, ids) => sum + ids.length, 0);
}
