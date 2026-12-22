import { describe, expect, it } from 'vitest';
import { ADMIN_BASE, appPath, pythonPath } from '#lib/paths';

describe('后台路径', () => {
	it('后端端点路径走 pythonPath', () => {
		expect(pythonPath('/login')).toBe('/admin/login');
		expect(pythonPath('login')).toBe('/admin/login');
	});

	it('前端页面路径走 appPath', () => {
		expect(appPath('/workflows')).toBe('/admin/workflows');
		expect(appPath('workflows')).toBe('/admin/workflows');
	});

	it('两条前缀都挂在 /admin 下', () => {
		expect(appPath('/workflows')).toBe(`${ADMIN_BASE}/workflows`);
		expect(pythonPath('/api/agents')).toBe(`${ADMIN_BASE}/api/agents`);
	});
});