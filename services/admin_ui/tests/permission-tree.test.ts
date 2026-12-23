import { describe, expect, it } from 'vitest';
import {
	groupState,
	pageState,
	selectedCount,
	selectionFromBindings,
	selectionPayload,
	toggleGroup,
	toggleLeaf,
	togglePage
} from '#lib/permission-tree';
import type { PermissionTreeGroup } from '#lib/types';

const TREE: PermissionTreeGroup[] = [
	{
		key: 'Overview',
		label: 'Overview',
		pages: [
			{
				code: 'dashboard',
				title: 'Overview',
				route: '/admin/',
				critical: true,
				permissions: [
					{ id: 'admin.read', object: 'admin', action: 'read', description: '', bindable: true }
				]
			}
		]
	},
	{
		key: 'Resources',
		label: 'Resources',
		pages: [
			{
				code: 'agents',
				title: 'Agents',
				route: '/admin/agents',
				critical: false,
				permissions: [
					{ id: 'agent.read', object: 'agent', action: 'read', description: '', bindable: true },
					{ id: 'agent.write', object: 'agent', action: 'write', description: '', bindable: true }
				]
			},
			{
				code: 'workflows',
				title: 'Workflows',
				route: '/admin/workflows',
				critical: false,
				permissions: [
					{ id: 'workflow.read', object: 'workflow', action: 'read', description: '', bindable: true },
					// 当前管理员绑不了这条：勾父节点也不能把它塞进保存结果
					{ id: 'platform_admin.owner', object: 'platform_admin', action: 'owner', description: '', bindable: false }
				]
			}
		]
	}
];

const [overview, resources] = TREE;
const [dashboard] = overview.pages;
const [agents, workflows] = resources.pages;

describe('权限树三态', () => {
	it('没勾任何权限时是未选', () => {
		expect(pageState(agents, {})).toBe('unchecked');
		expect(groupState(resources, {})).toBe('unchecked');
	});

	it('勾满一个页面是选中，只勾一条是半选', () => {
		expect(pageState(agents, { agents: ['agent.read', 'agent.write'] })).toBe('checked');
		expect(pageState(agents, { agents: ['agent.read'] })).toBe('indeterminate');
	});

	it('分组只看可绑定的叶子：不可绑的叶子不参与三态', () => {
		// workflows 只有 workflow.read 可绑：勾上它就是全选
		expect(pageState(workflows, { workflows: ['workflow.read'] })).toBe('checked');
		// 分组 = dashboard(1) + agents(2) + workflows(1) = 4 条可绑
		expect(groupState(resources, { agents: ['agent.read', 'agent.write'], workflows: ['workflow.read'] })).toBe('checked');
		expect(groupState(resources, { agents: ['agent.read'] })).toBe('indeterminate');
	});

	it('勾页面 = 全选该页可绑权限；再取消 = 清空', () => {
		const on = togglePage({}, agents, true);
		expect(on.agents.sort()).toEqual(['agent.read', 'agent.write']);
		expect(togglePage(on, agents, false).agents).toEqual([]);
	});

	it('勾分组 = 全选组内所有页面的可绑权限；取消 = 全清', () => {
		const on = toggleGroup({}, resources, true);
		expect(on.agents).toEqual(['agent.read', 'agent.write']);
		expect(on.workflows).toEqual(['workflow.read']);
		const off = toggleGroup(on, resources, false);
		expect(off.agents).toEqual([]);
		expect(off.workflows).toEqual([]);
	});

	it('叶子勾选不会丢掉其它已选项', () => {
		const next = toggleLeaf({ agents: ['agent.read'] }, agents, 'agent.write', true);
		expect(next.agents.sort()).toEqual(['agent.read', 'agent.write']);
		expect(toggleLeaf(next, agents, 'agent.read', false).agents).toEqual(['agent.write']);
	});
});

describe('整树保存与回显', () => {
	it('保存体只带可绑定的叶子，且每个页面都出现', () => {
		const payload = selectionPayload(TREE, {
			dashboard: ['admin.read'],
			agents: ['agent.read'],
			// 不可绑的权限就算被硬塞进选中集也不该发给后端
			workflows: ['workflow.read', 'platform_admin.owner']
		});
		expect(payload).toEqual({
			dashboard: ['admin.read'],
			agents: ['agent.read'],
			workflows: ['workflow.read']
		});
	});

	it('没勾的页面给空数组（租户范围下表示回落全局）', () => {
		expect(selectionPayload(TREE, {})).toEqual({ dashboard: [], agents: [], workflows: [] });
	});

	it('从某范围的显式绑定还原选中态', () => {
		const selection = selectionFromBindings(TREE, (code) =>
			code === 'agents' ? ['agent.write', 'agent.read'] : []
		);
		expect(selection.agents).toEqual(['agent.read', 'agent.write']);
		expect(selection.dashboard).toEqual([]);
	});

	it('统计选中数量只算可绑定叶子', () => {
		expect(selectedCount(TREE, { agents: ['agent.read'], workflows: ['workflow.read'] })).toBe(2);
		expect(selectedCount(TREE, { workflows: ['platform_admin.owner'] })).toBe(0);
	});
});
