import { describe, expect, it } from 'vitest';
import { ADMIN_BASE, PYTHON_OWNED_PATHS, appPath, pythonPath, safeAdminBack } from '#lib/paths';

describe('后台路径', () => {
	it('后端端点路径走 pythonPath', () => {
		expect(pythonPath('/login')).toBe('/admin/login');
		expect(pythonPath('login')).toBe('/admin/login');
	});

	it('SvelteKit 自有路由走 appPath', () => {
		expect(appPath('/workflows')).toBe('/admin/workflows');
		expect(appPath('workflows')).toBe('/admin/workflows');
	});

	it('两条前缀一致，区别只在归属', () => {
		// 同一个前缀下的路径由 SvelteKit 的 base 决定；写错会让链接落到
		// 站点根目录去。
		expect(appPath('/workflows')).toBe(`${ADMIN_BASE}/workflows`);
	});
});

describe('Python 独占路径', () => {
	it('只代理认证/OAuth 后端动作，不代理登录页面', () => {
		expect(PYTHON_OWNED_PATHS).not.toContain('/login');
		expect(PYTHON_OWNED_PATHS).not.toContain('/static');
		expect(PYTHON_OWNED_PATHS).not.toContain('/workflows/validate');
		expect(PYTHON_OWNED_PATHS).toEqual(
			expect.arrayContaining([
				'/login/super-admin',
				'/login/oauth',
				'/auth',
				'/super-admin/forgot-password'
			])
		);
	});
});

describe('safeAdminBack', () => {
	it('接受 /admin 内部的路径并保留查询串与 hash', () => {
		expect(safeAdminBack('/admin/agents?q=x&page=2')).toBe('/admin/agents?q=x&page=2');
		expect(safeAdminBack('/admin/workflows/wf-1#top')).toBe('/admin/workflows/wf-1#top');
		expect(safeAdminBack('/admin/')).toBe('/admin/');
	});

	it('空值或非 /admin 开头退回兜底', () => {
		expect(safeAdminBack('')).toBe('/admin/');
		expect(safeAdminBack(null)).toBe('/admin/');
		expect(safeAdminBack('/api/agents')).toBe('/admin/');
		expect(safeAdminBack('https://evil.example.com/admin/')).toBe('/admin/');
	});

	it('拒绝 //、反斜杠、控制字符与越界归一的路径', () => {
		expect(safeAdminBack('//evil.example.com')).toBe('/admin/');
		expect(safeAdminBack('/admin/\\evil')).toBe('/admin/');
		expect(safeAdminBack('/admin/agents\r\nX-Test: 1')).toBe('/admin/');
		// URL 解析后跑出 /admin 的也拒掉（../ 上跳）。
		expect(safeAdminBack('/admin/../api/agents')).toBe('/admin/');
	});

	it('可以用自定义兜底', () => {
		expect(safeAdminBack('nope', '/admin/workflows')).toBe('/admin/workflows');
	});
});
