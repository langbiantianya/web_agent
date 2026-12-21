/**
 * 同源校验与 Origin 重写（客户端网关）。
 *
 * **问题**：浏览器发来的 `Origin` 是**公网地址**（比如
 * `https://app.example.com`），而 Python 客户端服务看到的是**内部地址**
 * （`http://api:8000`）。Python 的 `origin_ok()` 拿 Origin 和「自己的
 * scheme://Host」比，于是代理过来的请求一律被判成跨源，登录直接失败。
 *
 * **解法是分层校验，而不是放行**：
 *
 * 1. **浏览器 → SvelteKit**：由本模块校验。Origin 必须等于应用自身 origin
 *    （`event.url.origin`，受 SvelteKit 的 `ORIGIN` 环境变量影响，因此 HTTPS
 *    终止在反代后面也能算对），或落在显式白名单里。不通过就 403。
 * 2. **SvelteKit → Python**：按 Python 当前的校验策略决定转发哪个 Origin
 *    （见 `forwardOrigin`）。
 *
 * 策略本身不在这里猜：`AUTH_ALLOWED_ORIGINS` 是 Python 侧的启动配置，
 * 网关通过 `GET /api/auth/origin-policy` 读实际生效的模式并缓存 5 分钟。
 */

import { clientApiBaseUrl } from './config';

/** 允许跨源写请求的额外 Origin 白名单（逗号分隔）。 */
export function allowedOrigins(): string[] {
	const raw = process.env.CLIENT_ALLOWED_ORIGINS ?? '';
	return raw
		.split(',')
		.map((item) => item.trim().replace(/\/+$/, ''))
		.filter((item) => item.length > 0);
}

/**
 * 判断浏览器发来的 Origin 是否可以写。
 *
 * @param origin 浏览器发来的 Origin 头（可能为空）。
 * @param selfOrigin 应用自身的 origin。
 */
export function isOriginAllowed(origin: string | null, selfOrigin: string): boolean {
	// 没有 Origin 头的不是浏览器写请求（例如 curl），按既有语义放行。
	if (!origin) return true;
	const normalized = origin.replace(/\/+$/, '');
	if (normalized === selfOrigin.replace(/\/+$/, '')) return true;
	return allowedOrigins().includes(normalized);
}

/**
 * 客户端服务当前的同源校验策略。
 *
 * - ``allowlist``：Python 按 ``AUTH_ALLOWED_ORIGINS`` 白名单比对；
 * - ``host``：Python 按请求自身的 ``scheme://Host`` 比对。
 */
export interface OriginPolicy {
	mode: 'allowlist' | 'host';
	origins: string[];
}

/**
 * 决定转发给 Python 时该带哪个 Origin。
 *
 * **两种模式的改写方向是相反的**：白名单模式下 Python 只认白名单里的
 * 地址，而浏览器的 Origin 正是客户端服务的公开地址（用户能登录，就说明它
 * 在白名单里），所以**原样转发**；Host 模式下 Python 拿 Origin 与自己看到
 * 的 ``scheme://Host`` 比，而转发时它看到的是内部地址，所以要**改写成内部
 * 地址**。方向搞反，两种模式下都会把写请求全部拒掉。
 *
 * @param browserOrigin 浏览器发来的 Origin（可能为空）。
 * @param policy Python 当前的同源校验策略。
 * @param python Python 服务的 origin（内部地址）。
 */
export function forwardOrigin(
	browserOrigin: string | null,
	policy: OriginPolicy,
	python: string
): string | null {
	if (!browserOrigin) return null;
	if (policy.mode === 'allowlist') return browserOrigin;
	return python || browserOrigin;
}

/**
 * 取转发给 Python 时应使用的 Origin。
 *
 * 用 Python 服务自己的 origin，让它的 `origin_ok()` 比较相等。
 *
 * @param baseUrl Python 客户端服务的基础地址。
 */
export function pythonOrigin(baseUrl: string): string {
	try {
		return new URL(baseUrl).origin;
	} catch {
		// 地址写坏时退回空串：不带 Origin 头，Python 侧按「无 Origin」放行，
		// 而不是拿一个半截地址去比较。
		return '';
	}
}

/** 策略的语义：只认这两个值，其余一律当读失败。 */
function parsePolicy(payload: unknown): OriginPolicy | null {
	if (!payload || typeof payload !== 'object') return null;
	const record = payload as { mode?: unknown; origins?: unknown };
	if (record.mode !== 'allowlist' && record.mode !== 'host') return null;
	const origins = Array.isArray(record.origins)
		? record.origins.filter((item): item is string => typeof item === 'string')
		: [];
	return { mode: record.mode, origins };
}

/** 同源策略的缓存（5 分钟）：策略是启动期配置，不会频繁变。 */
let policyCache: { policy: OriginPolicy; at: number } | null = null;

/** 清掉策略缓存（测试用）。 */
export function resetOriginPolicyCache(): void {
	policyCache = null;
}

/**
 * 读取 Python 客户端服务当前的同源校验策略。
 *
 * 读不到时退回 Host 模式——那是本地开发的默认形态，也是**更严**的一侧
 * （转发时把 Origin 改写成 Python 自己的地址）。请求本身给了 5 秒上限：
 * 策略端点挂住不能把每一个写请求一起拖住。
 *
 * @param baseUrl Python 客户端服务的基础地址；缺省读配置。
 */
export async function loadOriginPolicy(baseUrl?: string): Promise<OriginPolicy> {
	const now = Date.now();
	if (policyCache && now - policyCache.at < 300_000) return policyCache.policy;
	try {
		const base = (baseUrl ?? clientApiBaseUrl()).replace(/\/+$/, '');
		const response = await fetch(`${base}/api/auth/origin-policy`, {
			headers: { accept: 'application/json' },
			signal: AbortSignal.timeout(5_000)
		});
		if (!response.ok) return { mode: 'host', origins: [] };
		const policy = parsePolicy(await response.json());
		if (!policy) return { mode: 'host', origins: [] };
		policyCache = { policy, at: now };
		return policy;
	} catch {
		return { mode: 'host', origins: [] };
	}
}
