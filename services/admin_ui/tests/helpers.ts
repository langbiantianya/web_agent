import type { AdminSession } from '#lib/types';

/** 测试用的管理员会话摘要（含 CSRF 令牌）。 */
export const TEST_SESSION: AdminSession = {
	principal: {
		kind: 'super_admin',
		principalId: 1,
		username: 'tester',
		tenantId: 'default',
		isOwner: false,
		isPlatformSuperAdmin: true
	},
	preferences: { theme: 'fluent', colorMode: 'system', density: 'comfortable' },
	pages: [],
	csrfToken: 'csrf-test-token'
};

/** 造一个 JSON 响应（默认 content-type 正确）。 */
export function jsonResponse(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json' }
	});
}
