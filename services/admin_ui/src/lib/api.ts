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
	AccessWorkspacePayload,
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
	SkillImportPreview,
	SkillImportResult,
	SkillInput,
	SkillListPayload,
	ToolCatalogItem,
	ToolListPayload,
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

	/** 字段级错误：字段名 → 机器码（由前端 `err.*` 词典渲染文案）。 */
	readonly fieldErrors: Record<string, string>;

	/** 结构化错误列表（例如工作流图定义校验失败）。 */
	readonly errors: unknown[];

	/** 上游响应体（能解析成 JSON 时）；没有则为 null。 */
	readonly payload: unknown;

	/**
	 * 构造错误。
	 *
	 * @param status HTTP 状态码。
	 * @param message 服务端 `detail` 兜底说明；词典命中 `code` 时不参与渲染。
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
	/** 请求体：JSON 文本，或文件上传用的 FormData。 */
	body?: string | FormData;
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
	if (typeof options.body === 'string' && !headers.has('content-type')) {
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
				detail?: string;
				code?: string;
				fieldErrors?: Record<string, string>;
				errors?: unknown[];
			};
			// 文案按 code 走前端 err.* 词典；detail 只是服务端兜底说明。
			if (body?.detail) message = body.detail;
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

/** 读取工具目录（内置 + MCP）与「智能体可用」开关（V4.22）。 */
export async function loadTools(): Promise<ToolListPayload> {
	return await adminFetch<ToolListPayload>('/admin/api/tools');
}

/** 切换某个工具的「智能体可用」开关（V4.22）。 */
export async function toggleTool(
	name: string,
	enabled: boolean
): Promise<ToolCatalogItem> {
	const result = await adminFetch<{ item: ToolCatalogItem }>(
		`/admin/api/tools/${encodeURIComponent(name)}/toggle`,
		{ method: 'POST', body: JSON.stringify({ enabled }) }
	);
	return result.item;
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

/** 读取单个技能（详情，带资源清单）。 */
export async function loadSkill(code: string): Promise<AdminSkill> {
	const result = await adminFetch<{ item: AdminSkill }>(
		`/admin/api/skills/${encodeURIComponent(code)}`
	);
	return result.item;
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

/** 解析上传的技能包 zip 并返回预览（不落库）。 */
export async function previewSkillImport(file: File): Promise<SkillImportPreview> {
	const form = new FormData();
	form.append('file', file);
	return await adminFetch<SkillImportPreview>('/admin/api/skills/import/preview', {
		method: 'POST',
		body: form,
		// 技能包最大 8 MB 量级：在本地网络里解析一下也不止默认的 15 秒宽裕，但
		// 上传比普通 JSON 慢，给个更宽的超时。
		timeoutMs: 60_000
	});
}

/** 导入技能包。overwrite=true 时整体替换同名技能。 */
export async function importSkill(
	file: File,
	overwrite: boolean
): Promise<SkillImportResult> {
	const form = new FormData();
	form.append('file', file);
	form.append('overwrite', overwrite ? '1' : '0');
	return await adminFetch<SkillImportResult>('/admin/api/skills/import', {
		method: 'POST',
		body: form,
		timeoutMs: 60_000
	});
}

/** 给技能上传（或覆盖）一个资源文件。 */
export async function uploadSkillResource(
	code: string,
	path: string,
	file: File
): Promise<AdminSkill> {
	const form = new FormData();
	form.append('path', path);
	form.append('file', file);
	const result = await adminFetch<{ item: AdminSkill }>(
		`/admin/api/skills/${encodeURIComponent(code)}/resources`,
		{ method: 'POST', body: form, timeoutMs: 60_000 }
	);
	return result.item;
}

/** 删除技能的一个资源文件。 */
export async function deleteSkillResource(
	code: string,
	path: string
): Promise<AdminSkill> {
	const result = await adminFetch<{ item: AdminSkill }>(
		`/admin/api/skills/${encodeURIComponent(code)}/resources?path=${encodeURIComponent(path)}`,
		{ method: 'DELETE' }
	);
	return result.item;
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
/* 访问控制：「权限管理」工作区（角色 × 权限树）/ OAuth 映射                */
/* ------------------------------------------------------------------ */

/** 一次取齐权限管理页需要的全部数据：角色、权限树、绑定与目录。 */
export async function loadAccessWorkspace(): Promise<AccessWorkspacePayload> {
	return await adminFetch<AccessWorkspacePayload>('/admin/api/access/workspace');
}

/**
 * 整树保存页面 / 组件「所需权限」（V4.18）。
 *
 * ``pages`` / ``components`` 都是「节点键 → 权限 id 数组」：空数组
 * = 该节点不要求任何权限（关键页面会被后端拒绝）。
 */
export async function saveAccessBindings(input: {
	pages: Record<string, string[]>;
	components: Record<string, string[]>;
}): Promise<void> {
	await adminFetch('/admin/api/access/bindings', {
		method: 'PUT',
		body: JSON.stringify(input)
	});
}

/** 创建角色（角色不分域名，一律全局）。 */
export async function createRole(
	input: { code: string; permissions: string[] }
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
	input: { permissions: string[] }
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
	input: { parents: string[] }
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
export async function deleteRole(roleCode: string): Promise<void> {
	await adminFetch(`/admin/api/access/roles/${encodeURIComponent(roleCode)}`, {
		method: 'DELETE'
	});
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
