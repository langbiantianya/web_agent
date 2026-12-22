/**
 * 路径工具。
 *
 * 后台挂载在 `/admin` 下：`paths.base` 与 Python 侧的公开路径前缀都按它对齐。
 * SSG 之后没有 Node 服务端，本文件只在浏览器里用。
 */

/** 后台公开路径前缀。 */
export const ADMIN_BASE = '/admin';

/** 指向 admin-web 后端动作（登录、登出、OAuth）的路径。 */
export function pythonPath(path: string): string {
	return `${ADMIN_BASE}${path.startsWith('/') ? path : `/${path}`}`;
}

/** 指向 SvelteKit 前端页面或 API 的路径。 */
export function appPath(path: string): string {
	return `${ADMIN_BASE}${path.startsWith('/') ? path : `/${path}`}`;
}
