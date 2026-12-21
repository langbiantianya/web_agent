/**
 * 路径工具。
 *
 * **为什么这里硬编码 `/admin`**：后台的公开路径前缀由 Python 侧决定
 * （`services/admin_web/registry.py` 里每个页面的 `route` 就是 `/admin/xxx`），
 * SvelteKit 侧的 `paths.base` 与它保持一致。硬编码一份常量，是为了让
 * 「指向 Python 页面的链接」与「SvelteKit 自己的路由」都能被类型检查覆盖，
 * 而不是散落着字符串拼接。
 */

/** 后台公开路径前缀。 */
export const ADMIN_BASE = '/admin';

/** 指向仍由 Python 提供的认证/后端端点（不是页面）。 */
export function pythonPath(path: string): string {
	return `${ADMIN_BASE}${path.startsWith('/') ? path : `/${path}`}`;
}

/**
 * 指向 SvelteKit 自己的路由。
 *
 * 与 {@link pythonPath} 分开，是为了让「这条路径归谁处理」在代码里一眼
 * 看得出：SvelteKit 页面与接口走后者，Python 的认证/OAuth 后端动作走前者。
 */
export function appPath(path: string): string {
	return `${ADMIN_BASE}${path.startsWith('/') ? path : `/${path}`}`;
}

/**
 * 仍由 Python 独占的后端路径前缀（相对 base）。
 *
 * 这些不是页面：登录页、错误页和管理员业务页都由 SvelteKit 渲染。这里只
 * 保留必须由 Python 执行的认证动作——会话 Cookie、CSRF 与 OAuth 回调都在
 * Python 侧。未列出的路径一律交给 SvelteKit（未知路径渲染 404 错误页）。
 */
export const PYTHON_OWNED_PATHS = [
	'/login/super-admin',
	'/login/oauth',
	'/auth',
	'/super-admin/forgot-password'
];

/** 解析「未知来源路径」时用的哨兵 origin（只用来做 URL 解析，不外发）。 */
const PARSE_ORIGIN = 'http://admin.invalid';

/**
 * 把「回到哪一页」的原始输入规范成站内 `/admin` 路径。
 *
 * 对照 Python 的 ``common.safe_next``：非 `/admin` 开头、`//` 开头、含 `\` 或
 * 控制字符、解析出别的 origin、规范化后跑出 `/admin` 的路径，一律退回
 * ``fallback``。重定向的 `Location` 直接用它，不能信表单里的任意字符串。
 *
 * @param raw 表单/查询串里带来的原始值。
 * @param fallback 不合法时的落点（默认后台首页）。
 */
export function safeAdminBack(raw: string | null | undefined, fallback = `${ADMIN_BASE}/`): string {
	const value = (raw ?? '').trim();
	if (!value.startsWith('/') || value.startsWith('//') || value.includes('\\')) {
		return fallback;
	}
	if (/[\u0000-\u001f\u007f]/.test(value)) {
		return fallback;
	}
	let parsed: URL;
	try {
		parsed = new URL(value, PARSE_ORIGIN);
	} catch {
		return fallback;
	}
	if (parsed.origin !== PARSE_ORIGIN) {
		return fallback;
	}
	if (parsed.pathname !== ADMIN_BASE && !parsed.pathname.startsWith(`${ADMIN_BASE}/`)) {
		return fallback;
	}
	return `${parsed.pathname}${parsed.search}${parsed.hash}`;
}
