import { describe, expect, it } from 'vitest';
import { ADMIN_BASE, PYTHON_OWNED_PATHS, appPath, pythonPath } from '#lib/paths';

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
