/**
 * 管理面 API 客户端（浏览器直连 admin-web）。
 *
 * SSG 之后浏览器直接调用同源的 `/admin/api/*`：
 * - 会话 Cookie 由浏览器自动携带（HttpOnly，JS 拿不到）；
 * - CSRF 令牌来自 `GET /admin/api/session`，只保存在内存里，写请求时放进
 *   `X-CSRF-Token` 头；
 * - 所有校验（字段、跨表引用、工作流图定义、LLM 探测）都由 Python 后端完成，
 *   本模块只负责发请求、解析错误形状。
 */

import type {
	AccessComponentItem,
	AccessComponentsPayload,
	AccessPageItem,
	AccessPagesPayload,
	AdminAgent,
	AdminSession,
	AdminSkill,
	AdminOAuthProvider,
	AdminWorkflow,
	AdminWorkflowDetail,
	AgentInput,
	AgentListPayload,
	AuditItem,
	AuditListPayload,
	DashboardPayload,
	LlmEndpoint,
	LlmInput,
	LlmListPayload,
	LlmProbeInput,
	LlmProbeResult,
	LoginProvider,
	MappingItem,
	OAuthProviderListPayload,
	MappingListPayload,
	McpInput,
	McpListPayload,
	McpServer,
	PlatformAdminItem,
	PlatformAdminListPayload,
	PreferencesPayload,
	RoleItem,
	RoleListPayload,
	SkillInput,
	SkillListPayload,
	WorkflowEditorAgent,
	WorkflowInput,
	WorkflowListPayload,
	WorkflowSaveInput,
	WorkflowValidationResult
} from '#lib/types';

/** 管理端调用失败。 */
export class AdminApiError extends Error {
	/** HTTP 状态码。 */
	readonly status: number;

	/** 稳定的机器码（``unauthorized`` / ``not_found`` / ``duplicate`` …）。 */
	readonly code: string;

	/** 字段级错误：字段名 → 可直接展示的说明。 */
	readonly fieldErrors: Record<string, string>;

	/** 结构化错误列表（例如工作流图定义校验失败）。 */
	readonly errors: unknown[];

	/** 上游响应体（能解析成 JSON 时）；没有则为 null。 */
	readonly payload: unknown;

	/**
	 * 构造错误。
	 *
	 * @param status HTTP 状态码。
	 * @param message 可直接展示给管理员的错误说明。
	 * @param code 机器码；缺省时按状态码推断一个粗粒度的码。
	 * @param fieldErrors 字段级错误。
	 * @param errors 结构化错误列表。
	 * @param payload 上游响应体（能解析成 JSON 时）。
	 */
	constructor(
		status: number,
		message: string,
		code = '',
		fieldErrors: Record<string, string> = {},
		errors: unknown[] = [],
		payload: unknown = null
	) {
		super(message);
		this.name = 'AdminApiError';
		this.status = status;
		this.code = code || inferCode(status);
		this.fieldErrors = fieldErrors;
		this.errors = errors;
		this.payload = payload;
	}
}

/** 按状态码推断一个粗粒度机器码。 */
function inferCode(status: number): string {
	if (status === 401) return 'unauthorized';
	if (status === 403) return 'forbidden';
	if (status === 404) return 'not_found';
	if (status === 409) return 'conflict';
	return 'error';
}

/** 一次转发的输入。 */
export interface AdminFetchOptions {
	/** 请求方法。 */
	method?: string;
	/** 请求体。 */
	body?: string;
	/** 附加请求头。 */
	headers?: Record<string, string>;
	/** 超时毫秒数；默认 {@link ADMIN_API_TIMEOUT_MS}。 */
	timeoutMs?: number;
}

/**
 * 调管理端 API 的默认超时。
 *
 * 没有超时的话，Python 挂起时页面里的 `loadSession` / 各 `+page.ts` 的请求会
 * 一直挂着（每个页面导航都会打一次管理端）。管理面接口都是毫秒级，15 秒足够
 * 宽裕。
 */
const ADMIN_API_TIMEOUT_MS = 15_000;

/** 当前会话的 CSRF 令牌；根布局拿到 /admin/api/session 后写入。 */
let sessionCsrfToken = '';

/** 设置当前会话的 CSRF 令牌（只存内存，不落盘）。 */
export function setCsrfToken(token: string): void {
	sessionCsrfToken = token;
}

/** 当前会话的 CSRF 令牌（画布脚本等非模块化调用方读取）。 */
export function getCsrfToken(): string {
	return sessionCsrfToken;
}

/** 调用 Python 管理面 API（浏览器直发，同源，Cookie 自动携带）。 */
export async function adminFetch<T>(
	path: string,
	options: AdminFetchOptions = {}
): Promise<T> {
	const method = (options.method ?? 'GET').toUpperCase();
	const headers = new Headers(options.headers ?? {});
	if (method !== 'GET' && method !== 'HEAD' && sessionCsrfToken) {
		headers.set('x-csrf-token', sessionCsrfToken);
	}
	if (options.body !== undefined && !headers.has('content-type')) {
		headers.set('content-type', 'application/json');
	}
	const response = await fetch(path, {
		method,
		headers,
		body: options.body,
		credentials: 'same-origin',
		cache: 'no-store',
		signal: AbortSignal.timeout(options.timeoutMs ?? ADMIN_API_TIMEOUT_MS)
	});
	if (!response.ok) {
		let message = `管理端接口返回 ${response.status}`;
		let code = '';
		let fieldErrors: Record<string, string> = {};
		let errors: unknown[] = [];
		let payload: unknown = null;
		try {
			payload = await response.json();
			const body = payload as {
				message?: string;
				code?: string;
				fieldErrors?: Record<string, string>;
				errors?: unknown[];
			};
			if (body?.message) message = body.message;
			if (body?.code) code = body.code;
			if (body?.fieldErrors) fieldErrors = body.fieldErrors;
			if (Array.isArray(body?.errors)) errors = body.errors;
		} catch {
			// 响应体不是 JSON：用状态码兜底，不把原文透给前端。
		}
		throw new AdminApiError(response.status, message, code, fieldErrors, errors, payload);
	}
	return (await response.json()) as T;
}

/** 读取管理端登录页可用的 OAuth 供应商。 */
export async function loadLoginProviders(): Promise<LoginProvider[]> {
	const payload = await adminFetch<{ providers: LoginProvider[] }>(
		'/admin/api/login-providers'
	);
	return payload.providers ?? [];
}

/** 读取当前会话摘要；未登录时返回 null。 */
export async function loadSession(): Promise<AdminSession | null> {
	try {
		return await adminFetch<AdminSession>('/admin/api/session');
	} catch (error) {
		if (error instanceof AdminApiError && error.status === 401) return null;
		throw error;
	}
}

/** 读取概览页载荷。 */
export async function loadDashboard(): Promise<DashboardPayload> {
	return await adminFetch<DashboardPayload>('/admin/api/dashboard');
}

/** 读取 Agent 列表（含表单候选项）。 */
export async function loadAgents(
	query: { q?: string; sort?: string; page?: number; size?: number } = {}
): Promise<AgentListPayload> {
	const params = new URLSearchParams();
	if (query.q) params.set('q', query.q);
	if (query.sort) params.set('sort', query.sort);
	if (query.page) params.set('page', String(query.page));
	if (query.size) params.set('size', String(query.size));
	const suffix = params.toString() ? `?${params.toString()}` : '';
	return await adminFetch<AgentListPayload>(`/admin/api/agents${suffix}`);
}

/** 创建 Agent。 */
export async function createAgent(
	input: AgentInput
): Promise<AdminAgent> {
	const result = await adminFetch<{ item: AdminAgent }>('/admin/api/agents', {
		method: 'POST',
		body: JSON.stringify(input)
	});
	return result.item;
}

/** 更新 Agent。 */
export async function updateAgent(
	code: string,
	input: AgentInput
): Promise<AdminAgent> {
	const result = await adminFetch<{ item: AdminAgent }>(
		`/admin/api/agents/${encodeURIComponent(code)}`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/** 切换 Agent 的启用状态。 */
export async function toggleAgent(
	code: string,
	enabled: boolean
): Promise<AdminAgent> {
	const result = await adminFetch<{ item: AdminAgent }>(
		`/admin/api/agents/${encodeURIComponent(code)}/toggle`,
		{
			method: 'POST',
			body: JSON.stringify({ enabled })
		}
	);
	return result.item;
}

/** 删除 Agent。 */
export async function deleteAgent(
	code: string
): Promise<number | null> {
	const result = await adminFetch<{ ok: boolean; undoId?: number }>(`/admin/api/agents/${encodeURIComponent(code)}`, {
		method: 'DELETE',
	});
	return result.undoId ?? null;
}

/** 读取 LLM 端点列表。 */
export async function loadLlmEndpoints(
	query: { q?: string; sort?: string; page?: number; size?: number } = {}
): Promise<LlmListPayload> {
	const params = new URLSearchParams();
	if (query.q) params.set('q', query.q);
	if (query.sort) params.set('sort', query.sort);
	if (query.page) params.set('page', String(query.page));
	if (query.size) params.set('size', String(query.size));
	const suffix = params.toString() ? `?${params.toString()}` : '';
	return await adminFetch<LlmListPayload>(`/admin/api/llm${suffix}`);
}

/** 新增 LLM 端点。 */
export async function createLlmEndpoint(
	input: LlmInput
): Promise<LlmEndpoint> {
	const result = await adminFetch<{ item: LlmEndpoint }>('/admin/api/llm', {
		method: 'POST',
		body: JSON.stringify(input)
	});
	return result.item;
}

/** 更新 LLM 端点。 */
export async function updateLlmEndpoint(
	code: string,
	input: LlmInput
): Promise<LlmEndpoint> {
	const result = await adminFetch<{ item: LlmEndpoint }>(
		`/admin/api/llm/${encodeURIComponent(code)}`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/** 切换 LLM 端点的启用状态。 */
export async function toggleLlmEndpoint(
	code: string,
	enabled: boolean
): Promise<LlmEndpoint> {
	const result = await adminFetch<{ item: LlmEndpoint }>(
		`/admin/api/llm/${encodeURIComponent(code)}/toggle`,
		{
			method: 'POST',
			body: JSON.stringify({ enabled })
		}
	);
	return result.item;
}

/** 删除 LLM 端点。 */
export async function deleteLlmEndpoint(
	code: string
): Promise<number | null> {
	const result = await adminFetch<{ ok: boolean; undoId?: number }>(`/admin/api/llm/${encodeURIComponent(code)}`, {
		method: 'DELETE',
	});
	return result.undoId ?? null;
}
/** 把查询参数拼成列表接口的查询串。 */
function listQuery(
	query: { q?: string; sort?: string; page?: number; size?: number } = {}
): string {
	const params = new URLSearchParams();
	if (query.q) params.set('q', query.q);
	if (query.sort) params.set('sort', query.sort);
	if (query.page) params.set('page', String(query.page));
	if (query.size) params.set('size', String(query.size));
	return params.toString() ? `?${params.toString()}` : '';
}

/** 读取技能列表。 */
export async function loadSkills(
	query: { q?: string; sort?: string; page?: number; size?: number } = {}
): Promise<SkillListPayload> {
	return await adminFetch<SkillListPayload>(`/admin/api/skills${listQuery(query)}`);
}

/** 创建技能。 */
export async function createSkill(
	input: SkillInput
): Promise<AdminSkill> {
	const result = await adminFetch<{ item: AdminSkill }>('/admin/api/skills', {
		method: 'POST',
		body: JSON.stringify(input)
	});
	return result.item;
}

/** 更新技能。 */
export async function updateSkill(
	code: string,
	input: SkillInput
): Promise<AdminSkill> {
	const result = await adminFetch<{ item: AdminSkill }>(
		`/admin/api/skills/${encodeURIComponent(code)}`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/** 归档技能。 */
export async function archiveSkill(
	code: string
): Promise<void> {
	await adminFetch<{ ok: boolean }>(`/admin/api/skills/${encodeURIComponent(code)}/archive`, {
		method: 'POST',
	});
}

/** 读取 MCP 服务器列表。 */
export async function loadMcpServers(
	query: { q?: string; sort?: string; page?: number; size?: number } = {}
): Promise<McpListPayload> {
	return await adminFetch<McpListPayload>(`/admin/api/mcp${listQuery(query)}`);
}

/** 注册 MCP 服务器。 */
export async function createMcpServer(
	input: McpInput
): Promise<McpServer> {
	const result = await adminFetch<{ item: McpServer }>('/admin/api/mcp', {
		method: 'POST',
		body: JSON.stringify(input)
	});
	return result.item;
}

/** 更新 MCP 服务器。 */
export async function updateMcpServer(
	code: string,
	input: McpInput
): Promise<McpServer> {
	const result = await adminFetch<{ item: McpServer }>(
		`/admin/api/mcp/${encodeURIComponent(code)}`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/** 切换 MCP 服务器的启用状态。 */
export async function toggleMcpServer(
	code: string,
	enabled: boolean
): Promise<McpServer> {
	const result = await adminFetch<{ item: McpServer }>(
		`/admin/api/mcp/${encodeURIComponent(code)}/toggle`,
		{
			method: 'POST',
			body: JSON.stringify({ enabled })
		}
	);
	return result.item;
}

/** 刷新 MCP 工具目录。 */
export async function refreshMcpCatalog(
	code: string
): Promise<string[]> {
	const result = await adminFetch<{ ok: boolean; imported: string[] }>(
		`/admin/api/mcp/${encodeURIComponent(code)}/refresh`,
		{ method: 'POST' }
	);
	return result.imported;
}

/** 删除 MCP 服务器。 */
export async function deleteMcpServer(
	code: string
): Promise<number | null> {
	const result = await adminFetch<{ ok: boolean; undoId?: number }>(`/admin/api/mcp/${encodeURIComponent(code)}`, {
		method: 'DELETE',
	});
	return result.undoId ?? null;
}

/**
 * 调 LLM 探测（拉模型列表 / 最小对话测试）。
 *
 * Python 在探测失败时回 400 + ``{ok:false, errorCode, message, models}``：
 * 这是**业务结果**而不是调用失败，所以把 payload 还原成结果交给页面按
 * ``errorCode`` 本地化（UX-37），不把它当成抛错。
 */
export async function probeLlmEndpoint(
	input: LlmProbeInput
): Promise<LlmProbeResult> {
	try {
		return await adminFetch<LlmProbeResult>('/admin/api/llm/probe', {
			method: 'POST',
			body: JSON.stringify(input)
	});
	} catch (cause) {
		if (cause instanceof AdminApiError && cause.payload && typeof cause.payload === 'object') {
			const payload = cause.payload as Partial<LlmProbeResult> & { ok?: boolean };
			if (payload.ok === false) {
				return {
					ok: false,
					mode: input.mode,
					models: Array.isArray(payload.models) ? payload.models : [],
					errorCode: payload.errorCode ?? cause.code,
					message: payload.message ?? cause.message,
					limited: payload.limited === true
				};
			}
		}
		throw cause;
	}
}

/** 读取工作流列表。 */
export async function loadWorkflows(
	query: { q?: string; sort?: string; page?: number; size?: number } = {}
): Promise<WorkflowListPayload> {
	return await adminFetch<WorkflowListPayload>(`/admin/api/workflows${listQuery(query)}`);
}

/**
 * 列出 OAuth 供应商。
 */
export async function loadOAuthProviders(): Promise<OAuthProviderListPayload> {
	return await adminFetch<OAuthProviderListPayload>('/admin/api/oauth-providers');
}

/** 新建一个 OAuth 供应商。 */
export async function createOAuthProvider(
	input: Record<string, unknown>
): Promise<AdminOAuthProvider> {
	const result = await adminFetch<{ item: AdminOAuthProvider }>(
		'/admin/api/oauth-providers',
		{
			method: 'POST',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/**
 * 局部更新一个 OAuth 供应商。
 *
 * `clientSecret` 不传表示保持原值，传空串表示清除。
 */
export async function updateOAuthProvider(
	code: string,
	input: Record<string, unknown>
): Promise<AdminOAuthProvider> {
	const result = await adminFetch<{ item: AdminOAuthProvider }>(
		`/admin/api/oauth-providers/${encodeURIComponent(code)}`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/** 切换供应商的总开关。 */
export async function toggleOAuthProvider(
	code: string,
	enabled: boolean
): Promise<AdminOAuthProvider> {
	const result = await adminFetch<{ item: AdminOAuthProvider }>(
		`/admin/api/oauth-providers/${encodeURIComponent(code)}/toggle`,
		{
			method: 'POST',
			body: JSON.stringify({ enabled })
		}
	);
	return result.item;
}

/** 删除一个供应商。 */
export async function deleteOAuthProvider(
	code: string
): Promise<void> {
	await adminFetch<{ ok: boolean }>(
		`/admin/api/oauth-providers/${encodeURIComponent(code)}`,
		{ method: 'DELETE' }
	);
}

/** 取单个工作流、画布 Agent 列表与当前写权限。 */
export async function loadWorkflowDetail(
	code: string
): Promise<{
	workflow: AdminWorkflowDetail;
	agents: WorkflowEditorAgent[];
	canWrite: boolean;
}> {
	const result = await adminFetch<{
		item: AdminWorkflowDetail;
		agents?: WorkflowEditorAgent[];
		canWrite?: boolean;
	}>(`/admin/api/workflows/${encodeURIComponent(code)}`);
	return {
		workflow: result.item,
		agents: result.agents ?? [],
		canWrite: Boolean(result.canWrite)
	};
}

/** 保存工作流元信息与完整图定义。 */
export async function saveWorkflowDefinition(
	code: string,
	input: WorkflowSaveInput
): Promise<AdminWorkflow> {
	const result = await adminFetch<{ ok?: boolean; item: AdminWorkflow }>(
		`/admin/api/workflows/${encodeURIComponent(code)}`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/** 调用 Python 的图定义校验 API。 */
export async function validateWorkflowDefinition(
	definition: Record<string, unknown>,
	locale: string
): Promise<WorkflowValidationResult> {
	return await adminFetch<WorkflowValidationResult>(
		'/admin/api/workflows/validate',
		{
			method: 'POST',
			body: JSON.stringify({ definition, locale })
		}
	);
}

/** 新建工作流。 */
export async function createWorkflow(
	input: WorkflowInput
): Promise<AdminWorkflow> {
	const result = await adminFetch<{ item: AdminWorkflow }>('/admin/api/workflows', {
		method: 'POST',
		body: JSON.stringify(input)
	});
	return result.item;
}

/** 更新工作流元信息。 */
export async function updateWorkflow(
	code: string,
	input: WorkflowInput
): Promise<AdminWorkflow> {
	const result = await adminFetch<{ item: AdminWorkflow }>(
		`/admin/api/workflows/${encodeURIComponent(code)}`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/** 切换工作流的启用状态。 */
export async function toggleWorkflow(
	code: string,
	enabled: boolean
): Promise<AdminWorkflow> {
	const result = await adminFetch<{ item: AdminWorkflow }>(
		`/admin/api/workflows/${encodeURIComponent(code)}/toggle`,
		{
			method: 'POST',
			body: JSON.stringify({ enabled })
		}
	);
	return result.item;
}

/** 删除工作流。 */
export async function deleteWorkflow(
	code: string
): Promise<number | null> {
	const result = await adminFetch<{ ok: boolean; undoId?: number }>(`/admin/api/workflows/${encodeURIComponent(code)}`, {
		method: 'DELETE',
	});
	return result.undoId ?? null;
}


/* ------------------------------------------------------------------ */
/* 访问控制：页面权限 / 组件权限 / 角色 / OAuth 映射                        */
/* ------------------------------------------------------------------ */

/** 读取页面权限矩阵。 */
export async function loadAccessPages(): Promise<AccessPagesPayload> {
	return await adminFetch<AccessPagesPayload>('/admin/api/access/pages');
}

/** 保存某个租户范围下的页面权限绑定（单页，旧入口）。 */
export async function saveAccessPage(
	pageCode: string,
	input: { tenantId: string | null; permissions: string[]; operation?: string }
): Promise<void> {
	await adminFetch(`/admin/api/access/pages/${encodeURIComponent(pageCode)}`, {
		method: 'PUT',
		body: JSON.stringify(input)
	});
}

/**
 * 按权限树整棵保存某个租户范围的页面权限（V4.14）。
 *
 * ``pages`` 是「页面 code → 权限 id 数组」：全局范围下空数组 = 该页不绑定任何
 * 权限（关键页面会被后端拒绝）；租户范围下空数组 = 删掉该租户的覆盖、回落全局。
 */
export async function saveAccessPages(input: {
	tenantId: string | null;
	pages: Record<string, string[]>;
}): Promise<void> {
	await adminFetch('/admin/api/access/pages', {
		method: 'PUT',
		body: JSON.stringify(input)
	});
}

/** 读取组件权限矩阵。 */
export async function loadAccessComponents(): Promise<AccessComponentsPayload> {
	return await adminFetch<AccessComponentsPayload>('/admin/api/access/components');
}

/** 保存某个租户范围下的组件权限绑定。 */
export async function saveAccessComponent(
	pageCode: string,
	componentCode: string,
	input: { tenantId: string | null; permissions: string[]; operation?: string }
): Promise<void> {
	await adminFetch(
		`/admin/api/access/components/${encodeURIComponent(pageCode)}/${encodeURIComponent(componentCode)}`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
}

/** 读取角色列表。 */
export async function loadRoles(
	query: { q?: string; sort?: string; page?: number; size?: number } = {}
): Promise<RoleListPayload> {
	const params = new URLSearchParams();
	if (query.q) params.set('q', query.q);
	if (query.sort) params.set('sort', query.sort);
	if (query.page) params.set('page', String(query.page));
	if (query.size) params.set('size', String(query.size));
	const suffix = params.toString() ? `?${params.toString()}` : '';
	return await adminFetch<RoleListPayload>(`/admin/api/access/roles${suffix}`);
}

/** 创建角色。 */
export async function createRole(
	input: { code: string; domain: string; permissions: string[] }
): Promise<RoleItem> {
	const result = await adminFetch<{ item: RoleItem }>('/admin/api/access/roles', {
		method: 'POST',
		body: JSON.stringify(input)
	});
	return result.item;
}

/** 替换角色的权限集合。 */
export async function updateRole(
	roleCode: string,
	input: { domain: string; permissions: string[] }
): Promise<RoleItem> {
	const result = await adminFetch<{ item: RoleItem }>(
		`/admin/api/access/roles/${encodeURIComponent(roleCode)}`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/** 替换角色的父角色。 */
export async function updateRoleInheritance(
	roleCode: string,
	input: { domain: string; parents: string[] }
): Promise<RoleItem> {
	const result = await adminFetch<{ item: RoleItem }>(
		`/admin/api/access/roles/${encodeURIComponent(roleCode)}/inheritance`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/** 删除角色。 */
export async function deleteRole(
	roleCode: string,
	domain: string
): Promise<void> {
	await adminFetch(
		`/admin/api/access/roles/${encodeURIComponent(roleCode)}?domain=${encodeURIComponent(domain)}`,
		{ method: 'DELETE' }
	);
}

/** 读取 OAuth 角色映射。 */
export async function loadMappings(): Promise<MappingListPayload> {
	return await adminFetch<MappingListPayload>('/admin/api/access/mappings');
}

/** 新增 OAuth 角色映射。 */
export async function createMapping(
	input: {
		providerId: number;
		claimName: string;
		externalValue: string;
		roleCode: string;
	}
): Promise<MappingItem> {
	const result = await adminFetch<{ item: MappingItem }>('/admin/api/access/mappings', {
		method: 'POST',
		body: JSON.stringify(input)
	});
	return result.item;
}

/** 修改 OAuth 角色映射。 */
export async function updateMapping(
	mappingId: number,
	input: { roleCode: string; enabled: boolean }
): Promise<MappingItem> {
	const result = await adminFetch<{ item: MappingItem }>(
		`/admin/api/access/mappings/${mappingId}`,
		{
			method: 'PUT',
			body: JSON.stringify(input)
		}
	);
	return result.item;
}

/** 删除 OAuth 角色映射。 */
export async function deleteMapping(
	mappingId: number
): Promise<void> {
	await adminFetch(`/admin/api/access/mappings/${mappingId}`, {
		method: 'DELETE',
	});
}

/* ------------------------------------------------------------------ */
/* 平台超级管理员、外观偏好、工具审计与撤销删除                             */
/* ------------------------------------------------------------------ */

/** 读取平台超级管理员列表。 */
export async function loadPlatformAdmins(
	query: { q?: string; page?: number; size?: number } = {}
): Promise<PlatformAdminListPayload> {
	const params = new URLSearchParams();
	if (query.q) params.set('q', query.q);
	if (query.page) params.set('page', String(query.page));
	if (query.size) params.set('size', String(query.size));
	const suffix = params.toString() ? `?${params.toString()}` : '';
	return await adminFetch<PlatformAdminListPayload>(
		`/admin/api/platform-admins${suffix}`,
		{}
	);
}

/** 创建平台超级管理员。 */
export async function createPlatformAdmin(
	input: { username: string; email: string; phone: string }
): Promise<PlatformAdminItem> {
	const result = await adminFetch<{ item: PlatformAdminItem }>('/admin/api/platform-admins', {
		method: 'POST',
		body: JSON.stringify(input)
	});
	return result.item;
}

/** 删除平台超级管理员，返回可撤销的快照编号。 */
export async function deletePlatformAdmin(
	accountId: number
): Promise<number | null> {
	const result = await adminFetch<{ ok?: boolean; undoId?: number }>(
		`/admin/api/platform-admins/${accountId}`,
		{ method: 'DELETE' }
	);
	return result.undoId ?? null;
}

/** 重置平台超级管理员的密码。 */
export async function resetPlatformAdminPassword(
	accountId: number
): Promise<void> {
	await adminFetch(`/admin/api/platform-admins/${accountId}/reset-password`, {
		method: 'POST',
		body: JSON.stringify({})
	});
}

/** 读取外观偏好。 */
export async function loadPreferences(): Promise<PreferencesPayload> {
	return await adminFetch<PreferencesPayload>('/admin/api/preferences');
}

/** 保存外观偏好。 */
export async function savePreferences(
	input: { theme: string; colorMode: string; density: string }
): Promise<PreferencesPayload> {
	return await adminFetch<PreferencesPayload>('/admin/api/preferences', {
		method: 'PUT',
		body: JSON.stringify(input)
	});
}

/** 查询工具审计记录。 */
export async function loadAudit(
	query: {
		runId?: string;
		toolName?: string;
		source?: string;
		ok?: string;
		page?: number;
		size?: number;
	} = {}
): Promise<AuditListPayload> {
	const params = new URLSearchParams();
	if (query.runId) params.set('runId', query.runId);
	if (query.toolName) params.set('toolName', query.toolName);
	if (query.source) params.set('source', query.source);
	if (query.ok) params.set('ok', query.ok);
	if (query.page) params.set('page', String(query.page));
	if (query.size) params.set('size', String(query.size));
	const suffix = params.toString() ? `?${params.toString()}` : '';
	return await adminFetch<AuditListPayload>(`/admin/api/audit${suffix}`);
}

/** 撤销一次删除。 */
export async function undoDelete(
	undoId: number
): Promise<void> {
	await adminFetch(`/admin/api/undo/${undoId}`, {
		method: 'POST',
		body: JSON.stringify({})
	});
}
