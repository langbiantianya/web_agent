import { describe, expect, it } from 'vitest';
import {
	OTHER_GROUP_KEY,
	applyToggle,
	bindingPayload,
	buildBindingTree,
	buildRoleTree,
	checkState,
	selectionFromBindings,
	withBindingToggled,
	withToggled
} from '#lib/access-tree';
import type { AccessTreeGroup, AccessTreeLeaf } from '#lib/types';

function leaf(id: string, bindable = true): AccessTreeLeaf {
	const [object, action] = id.split('.');
	return { id, object, action, description: `${object} ${action}`, bindable };
}

const TREE: AccessTreeGroup[] = [
	{
		key: 'Resources',
		label: 'Resources',
		pages: [
			{
				code: 'agents',
				title: 'Agents',
				route: '/admin/agents',
				critical: false,
				required: [leaf('agent.read')],
				permissions: [leaf('agent.read'), leaf('agent.write'), leaf('casbin.role_manage')],
				components: [
					{
						code: 'agent_editor',
						label: 'Agent editor',
						kind: 'editor',
						required: [leaf('agent.write')],
						permissions: [leaf('agent.write'), leaf('billing.manage', false)]
					}
				]
			}
		]
	}
];

const OTHER: AccessTreeLeaf[] = [leaf('admin_user.read')];

describe('checkState', () => {
	it('空集是未选，全选是 selected，部分勾选是半选', () => {
		expect(checkState([])).toBe('unchecked');
		expect(checkState([false, false])).toBe('unchecked');
		expect(checkState([true, false])).toBe('indeterminate');
		expect(checkState([true, true])).toBe('checked');
	});
});

describe('withToggled', () => {
	it('整组勾选与取消，不动其它权限', () => {
		const start = new Set(['admin.read']);
		const added = withToggled(start, ['agent.read', 'agent.write'], true);
		expect([...added].sort()).toEqual(['admin.read', 'agent.read', 'agent.write']);
		const removed = withToggled(added, ['agent.read'], false);
		expect(removed.has('agent.read')).toBe(false);
		expect(removed.has('agent.write')).toBe(true);
		// 原集合不被修改
		expect(start.size).toBe(1);
	});
});

describe('buildRoleTree', () => {
	it('页面 / 组件的三态来自角色已授予的权限', () => {
		const groups = buildRoleTree(TREE, OTHER, new Set(['agent.read']), 'Other');
		const group = groups[0];
		const page = group.pages[0];
		const component = page.components[0];
		expect(page.state).toBe('indeterminate');
		expect(component.state).toBe('unchecked');
		expect(group.state).toBe('indeterminate');

		const full = buildRoleTree(TREE, OTHER, new Set(['agent.read', 'agent.write']), 'Other');
		expect(full[0].pages[0].state).toBe('checked');
		expect(full[0].pages[0].components[0].state).toBe('checked');
		expect(full[0].state).toBe('checked');
	});

	it('页面节点的联动目标覆盖页面自身与它下面所有组件的权限', () => {
		const groups = buildRoleTree(TREE, OTHER, new Set(), 'Other');
		const page = groups[0].pages[0];
		expect(page.targets).toHaveLength(1);
		expect(page.targets[0].ids.sort()).toEqual(['agent.read', 'agent.write']);
		expect(groups[0].targets[0].ids.sort()).toEqual(['agent.read', 'agent.write']);
	});

	it('不可绑的叶子置灰、不进联动目标', () => {
		const tree: AccessTreeGroup[] = [
			{
				key: 'Resources',
				label: 'Resources',
				pages: [
					{
						code: 'agents',
						title: 'Agents',
						route: '/admin/agents',
						critical: false,
						required: [leaf('agent.read'), leaf('billing.manage', false)],
						permissions: [],
						components: []
					}
				]
			}
		];
		const groups = buildRoleTree(tree, [], new Set(), 'Other');
		const page = groups[0].pages[0];
		const locked = page.leaves.find((item) => item.id === 'billing.manage');
		expect(locked?.disabled).toBe(true);
		expect(locked?.targets).toEqual([]);
		expect(page.targets[0].ids).toEqual(['agent.read']);
	});

	it('没被任何页面要求的可绑权限进「其他权限」分组', () => {
		const groups = buildRoleTree(TREE, OTHER, new Set(['admin_user.read']), 'Other');
		const other = groups.find((group) => group.key === OTHER_GROUP_KEY);
		expect(other?.label).toBe('Other');
		expect(other?.state).toBe('checked');
		expect(other?.leaves.map((item) => item.id)).toEqual(['admin_user.read']);
		expect(other?.targets[0].ids).toEqual(['admin_user.read']);
		// 没有其他权限时不伪造分组
		expect(buildRoleTree(TREE, [], new Set(), 'Other')).toHaveLength(1);
	});
});

describe('buildBindingTree', () => {
	it('页面节点三态把页面级与组件级勾选一起算', () => {
		const groups = buildBindingTree(TREE, {
			agents: ['agent.write'],
			'agents/agent_editor': []
		});
		const page = groups[0].pages[0];
		expect(page.state).toBe('indeterminate');
		expect(page.components[0].state).toBe('unchecked');

		const full = buildBindingTree(TREE, {
			agents: ['agent.read', 'agent.write', 'casbin.role_manage'],
			'agents/agent_editor': ['agent.write']
		});
		expect(full[0].pages[0].state).toBe('checked');
		expect(full[0].pages[0].components[0].state).toBe('checked');
		expect(full[0].state).toBe('checked');
	});

	it('页面节点只切页面级绑定，组件节点单独切', () => {
		const groups = buildBindingTree(TREE, {});
		const page = groups[0].pages[0];
		expect(page.targets).toHaveLength(2);
		expect(page.targets[0]).toEqual({
			key: 'agents',
			ids: ['agent.read', 'agent.write', 'casbin.role_manage']
		});
		expect(page.targets[1]).toEqual({ key: 'agents/agent_editor', ids: ['agent.write'] });
		expect(page.components[0].targets).toEqual([
			{ key: 'agents/agent_editor', ids: ['agent.write'] }
		]);
	});

	it('不可绑的候选叶子置灰、不进联动目标', () => {
		const groups = buildBindingTree(TREE, {});
		const component = groups[0].pages[0].components[0];
		const locked = component.leaves.find((item) => item.id === 'billing.manage');
		expect(locked?.disabled).toBe(true);
		expect(component.targets[0].ids).toEqual(['agent.write']);
	});
});

describe('selectionFromBindings / bindingPayload', () => {
	it('取显式绑定，没有绑定时回落到空', () => {
		const selection = selectionFromBindings(
			TREE,
			{ agents: [{ permissions: ['agent.read'] }] },
			{ 'agents/agent_editor': [{ permissions: ['agent.write'] }] }
		);
		expect(selection.agents).toEqual(['agent.read']);
		expect(selection['agents/agent_editor']).toEqual(['agent.write']);

		const empty = selectionFromBindings(TREE, {}, {});
		expect(empty.agents).toEqual([]);
		expect(empty['agents/agent_editor']).toEqual([]);
	});

	it('不传 scope 也能取到绑定，每键取首条', () => {
		const selection = selectionFromBindings(
			TREE,
			{ agents: [{ permissions: ['agent.read'] }, { permissions: ['agent.write'] }] },
			{ 'agents/agent_editor': [{ permissions: ['agent.write'] }] }
		);
		expect(selection.agents).toEqual(['agent.read']);
		expect(selection['agents/agent_editor']).toEqual(['agent.write']);
	});

	it('请求体只带有可绑候选的节点，空数组照常保留', () => {
		const selection = selectionFromBindings(TREE, {}, {});
		selection.agents = ['agent.read'];
		const body = bindingPayload(TREE, selection);
		expect(body.pages).toEqual({ agents: ['agent.read'] });
		expect(body.components).toEqual({ 'agents/agent_editor': [] });
	});

	it('整节点都不可绑时不进请求体，避免把别人的绑定清掉', () => {
		const lockedTree: AccessTreeGroup[] = [
			{
				key: 'Security',
				label: 'Security',
				pages: [
					{
						code: 'platform_admins',
						title: 'Platform super admins',
						route: '/admin/platform-admins',
						critical: true,
						required: [],
						permissions: [leaf('platform_admin.owner', false)],
						components: []
					}
				]
			}
		];
		const body = bindingPayload(lockedTree, { platform_admins: [] });
		expect(body.pages).toEqual({});
		expect(body.components).toEqual({});
	});
});

describe('applyToggle / withBindingToggled', () => {
	it('分组联动把每个节点的目标分别写回', () => {
		const groups = buildBindingTree(TREE, {});
		const page = groups[0].pages[0];
		const next = applyToggle({}, page.targets, true);
		expect(next.agents.slice().sort()).toEqual(['agent.read', 'agent.write', 'casbin.role_manage']);
		expect(next['agents/agent_editor']).toEqual(['agent.write']);

		const cleared = applyToggle(next, page.targets, false);
		expect(cleared.agents).toEqual([]);
		expect(cleared['agents/agent_editor']).toEqual([]);
	});

	it('单条切换只动该节点', () => {
		const next = withBindingToggled({ agents: ['agent.read'] }, 'agents', ['agent.write'], true);
		expect(next.agents).toEqual(['agent.read', 'agent.write']);
	});
});