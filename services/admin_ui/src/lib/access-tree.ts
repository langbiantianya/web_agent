/**
 * 「权限管理」页（V4.18）的权限树投影与三态选择逻辑。
 *
 * 三页合并之后页面上是同一棵树的两种视图：
 *
 * - **角色权限**：叶子 = 页面 / 组件全局「所需权限」，勾选 = 给角色授予该权限；
 * - **所需权限**：叶子 = 页面 / 组件可绑定的候选权限，勾选 = 该范围下要求这条权限。
 *
 * 两种视图都投影成同一份 {@link GroupView}（分组 → 页面 → 组件 → 叶子），
 * 渲染组件只认这一份视图模型。三态判定、联动目标（{@link ToggleTarget}）与
 * 保存载荷的拼装都放在这里——纯函数，可以直接用 vitest 钉住。
 */

import type {
	AccessTreeGroup,
	AccessTreeLeaf,
	PermissionBinding
} from '#lib/types';

/** 复选框三态。 */
export type CheckState = 'checked' | 'indeterminate' | 'unchecked';

/** 一次勾选要落到的目标：某个绑定节点的若干权限 id。 */
export interface ToggleTarget {
	/** 绑定节点的键：页面 code，或 ``页面/组件``。 */
	key: string;
	/** 本次要整组勾 / 取消的权限 id（只含可绑定的）。 */
	ids: string[];
}

/** 叶子视图。 */
export interface LeafView {
	id: string;
	description: string;
	checked: boolean;
	disabled: boolean;
	targets: ToggleTarget[];
}

/** 组件视图。 */
export interface ComponentView {
	key: string;
	code: string;
	label: string;
	kind: string;
	state: CheckState;
	disabled: boolean;
	leaves: LeafView[];
	targets: ToggleTarget[];
}

/** 页面视图。 */
export interface PageView {
	key: string;
	code: string;
	title: string;
	critical: boolean;
	state: CheckState;
	disabled: boolean;
	leaves: LeafView[];
	components: ComponentView[];
	targets: ToggleTarget[];
}

/** 分组视图（导航分组；角色视图末尾另有「其他权限」分组）。 */
export interface GroupView {
	key: string;
	label: string;
	state: CheckState;
	disabled: boolean;
	leaves: LeafView[];
	pages: PageView[];
	targets: ToggleTarget[];
}

/** 角色权限的选中态：已授予角色的权限 id 集合。 */
export type RoleSelection = ReadonlySet<string>;

/** 所需权限的选中态：节点键 → 该范围下要求的权限 id。 */
export type BindingSelection = Record<string, string[]>;

/** 角色视图里「其他权限」分组的固定 key。 */
export const OTHER_GROUP_KEY = '__other__';

/** 由布尔序列归约出三态。 */
export function checkState(flags: boolean[]): CheckState {
	if (flags.length === 0) return 'unchecked';
	const hit = flags.filter(Boolean).length;
	if (hit === 0) return 'unchecked';
	return hit === flags.length ? 'checked' : 'indeterminate';
}

/** 只保留可绑定叶子的 id（去重）。 */
function bindableIds(leaves: AccessTreeLeaf[]): string[] {
	return [...new Set(leaves.filter((leaf) => leaf.bindable).map((leaf) => leaf.id))];
}

/** 勾 / 取消一组 id。 */
export function withToggled(
	chosen: ReadonlySet<string>,
	ids: string[],
	checked: boolean
): Set<string> {
	const next = new Set(chosen);
	for (const id of ids) {
		if (checked) next.add(id);
		else next.delete(id);
	}
	return next;
}

/** 勾 / 取消某个绑定节点的若干 id。 */
export function withBindingToggled(
	selection: BindingSelection,
	key: string,
	ids: string[],
	checked: boolean
): BindingSelection {
	const next = new Set(selection[key] ?? []);
	for (const id of ids) {
		if (checked) next.add(id);
		else next.delete(id);
	}
	return { ...selection, [key]: [...next].sort() };
}

/** 对一次视图层回调里的多个目标依次应用勾选。 */
export function applyToggle(
	selection: BindingSelection,
	targets: ToggleTarget[],
	checked: boolean
): BindingSelection {
	let next = selection;
	for (const target of targets) {
		next = withBindingToggled(next, target.key, target.ids, checked);
	}
	return next;
}

/**
 * 角色权限视图：叶子取页面 / 组件的全局「所需权限」。
 *
 * 「其他权限」是兜底分组：没被任何页面 / 组件要求的可绑权限（例如
 * ``admin_user.read``）也必须在树上能勾，否则角色身上的这些权限无处可配。
 */
export function buildRoleTree(
	tree: AccessTreeGroup[],
	other: AccessTreeLeaf[],
	chosen: RoleSelection,
	otherLabel: string
): GroupView[] {
	const leafView = (leaf: AccessTreeLeaf): LeafView => ({
		id: leaf.id,
		description: leaf.description,
		checked: chosen.has(leaf.id),
		disabled: !leaf.bindable,
		targets: leaf.bindable ? [{ key: 'role', ids: [leaf.id] }] : []
	});

	const groups: GroupView[] = tree.map((group) => {
		const pages: PageView[] = group.pages.map((page) => {
			const pageLeaves = page.required.map(leafView);
			const components: ComponentView[] = page.components.map((component) => {
				const ids = bindableIds(component.required);
				return {
					key: `${page.code}/${component.code}`,
					code: component.code,
					label: component.label,
					kind: component.kind,
					state: checkState(ids.map((id) => chosen.has(id))),
					disabled: ids.length === 0,
					leaves: component.required.map(leafView),
					targets: ids.length > 0 ? [{ key: 'role', ids }] : []
				};
			});
			const ids = [
				...new Set([
					...bindableIds(page.required),
					...page.components.flatMap((component) => bindableIds(component.required))
				])
			];
			return {
				key: page.code,
				code: page.code,
				title: page.title,
				critical: page.critical,
				state: checkState(ids.map((id) => chosen.has(id))),
				disabled: ids.length === 0,
				leaves: pageLeaves,
				components,
				targets: ids.length > 0 ? [{ key: 'role', ids }] : []
			};
		});
		const ids = [
			...new Set([
				...bindableIds(group.pages.flatMap((page) => page.required)),
				...group.pages.flatMap((page) =>
					bindableIds(page.components.flatMap((component) => component.required))
				)
			])
		];
		return {
			key: group.key,
			label: group.label,
			state: checkState(ids.map((id) => chosen.has(id))),
			disabled: ids.length === 0,
			leaves: [],
			pages,
			targets: ids.length > 0 ? [{ key: 'role', ids }] : []
		};
	});

	if (other.length > 0) {
		const ids = bindableIds(other);
		groups.push({
			key: OTHER_GROUP_KEY,
			label: otherLabel,
			state: checkState(ids.map((id) => chosen.has(id))),
			disabled: ids.length === 0,
			leaves: other.map(leafView),
			pages: [],
			targets: ids.length > 0 ? [{ key: 'role', ids }] : []
		});
	}
	return groups;
}

/**
 * 所需权限视图：叶子取页面 / 组件的候选权限（注册表推荐 ∪ 已绑定）。
 *
 * 页面节点只切「页面级所需权限」，组件节点各切各的；分组节点把组内页面与
 * 组件一起切。不可绑的候选（当前管理员没有的权限）置灰、不参与勾选。
 * 页面节点的三态把页面级与它下面所有组件的勾选一起算——否则组件全勾了，
 * 页面还显示未选，看着像没配上。
 */
export function buildBindingTree(
	tree: AccessTreeGroup[],
	selection: BindingSelection
): GroupView[] {
	const leafView = (leaf: AccessTreeLeaf, key: string): LeafView => ({
		id: leaf.id,
		description: leaf.description,
		checked: (selection[key] ?? []).includes(leaf.id),
		disabled: !leaf.bindable,
		targets: leaf.bindable ? [{ key, ids: [leaf.id] }] : []
	});

	return tree.map((group) => {
		const groupFlags: boolean[] = [];
		const pages: PageView[] = group.pages.map((page) => {
			const pageIds = bindableIds(page.permissions);
			const pageChosen = new Set(selection[page.code] ?? []);
			const pageFlags: boolean[] = pageIds.map((id) => pageChosen.has(id));
			const components: ComponentView[] = page.components.map((component) => {
				const key = `${page.code}/${component.code}`;
				const ids = bindableIds(component.permissions);
				const chosen = new Set(selection[key] ?? []);
				const flags = ids.map((id) => chosen.has(id));
				pageFlags.push(...flags);
				return {
					key,
					code: component.code,
					label: component.label,
					kind: component.kind,
					state: checkState(flags),
					disabled: ids.length === 0,
					leaves: component.permissions.map((leaf) => leafView(leaf, key)),
					targets: ids.length > 0 ? [{ key, ids }] : []
				};
			});
			groupFlags.push(...pageFlags);
			const targets: ToggleTarget[] = [];
			if (pageIds.length > 0) targets.push({ key: page.code, ids: pageIds });
			for (const component of components) {
				if (component.targets.length > 0) targets.push(component.targets[0]);
			}
			return {
				key: page.code,
				code: page.code,
				title: page.title,
				critical: page.critical,
				state: checkState(pageFlags),
				disabled: targets.length === 0,
				leaves: page.permissions.map((leaf) => leafView(leaf, page.code)),
				components,
				targets
			};
		});
		const targets = pages.flatMap((page) => page.targets);
		return {
			key: group.key,
			label: group.label,
			state: checkState(groupFlags),
			disabled: targets.length === 0,
			leaves: [],
			pages,
			targets
		};
	});
}

/** 从某范围的显式绑定还原选中态（「所需权限」视图的初始草稿）。 */
export function selectionFromBindings(
	tree: AccessTreeGroup[],
	pagesBindings: Record<string, PermissionBinding[]>,
	componentBindings: Record<string, PermissionBinding[]>,
	scope: string | null
): BindingSelection {
	const selection: BindingSelection = {};
	const pick = (bindings: PermissionBinding[] | undefined): string[] => {
		const hit = (bindings ?? []).find((binding) => binding.tenantId === scope);
		return hit ? [...hit.permissions] : [];
	};
	for (const group of tree) {
		for (const page of group.pages) {
			selection[page.code] = pick(pagesBindings[page.code]);
			for (const component of page.components) {
				const key = `${page.code}/${component.code}`;
				selection[key] = pick(componentBindings[key]);
			}
		}
	}
	return selection;
}

/**
 * 把草稿拼成 ``PUT /admin/api/access/bindings`` 的请求体。
 *
 * 只带有可绑候选的节点：整节点都不可绑（当前管理员无权改）的页面 / 组件
 * 不能出现在请求里，否则空数组会把别人配好的绑定清掉。
 */
export function bindingPayload(
	tree: AccessTreeGroup[],
	selection: BindingSelection
): { pages: Record<string, string[]>; components: Record<string, string[]> } {
	const pages: Record<string, string[]> = {};
	const components: Record<string, string[]> = {};
	for (const group of tree) {
		for (const page of group.pages) {
			if (bindableIds(page.permissions).length > 0) {
				pages[page.code] = [...(selection[page.code] ?? [])].sort();
			}
			for (const component of page.components) {
				if (bindableIds(component.permissions).length === 0) continue;
				const key = `${page.code}/${component.code}`;
				components[key] = [...(selection[key] ?? [])].sort();
			}
		}
	}
	return { pages, components };
}