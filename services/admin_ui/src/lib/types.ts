/** 与 Python 管理面 API（`/admin/api/*`）对齐的类型。 */

/** 管理员主体。 */
export interface AdminPrincipal {
	kind: string;
	principalId: number;
	username: string;
	tenantId: string | null;
	isOwner: boolean;
	isPlatformSuperAdmin: boolean;
}

/** 界面偏好：主题、色温、密度。 */
export interface AdminPreferences {
	theme: string;
	colorMode: string;
	density: string;
}

/** 导航里的一个页面。 */
export interface AdminPage {
	code: string;
	routeKey: string;
	title: string;
	navGroup: string;
	navOrder: number;
}

/** 会话摘要：身份 + 偏好 + 可见页面 + CSRF 令牌。 */
export interface AdminSession {
	principal: AdminPrincipal;
	preferences: AdminPreferences;
	pages: AdminPage[];
	csrfToken: string;
	components?: Record<string, Record<string, boolean>>;
}

/** 管理端登录页可选用的 OAuth 供应商。 */
export interface LoginProvider {
	code: string;
	displayName: string;
}

/** 概览页指标。 */
export interface DashboardCounts {
	conversations: number;
	runs: number;
	admins: number;
	platformAdmins: number;
}

/** 概览页载荷。 */
export interface DashboardPayload {
	counts: DashboardCounts;
	components: { metrics: boolean; quickActions: boolean };
}

/** Agent 列表项。 */
export interface AdminAgent {
	code: string;
	name: string;
	description: string;
	systemPrompt: string;
	model: string;
	temperature: number;
	maxTokens: number;
	maxToolRounds: number | null;
	skillMode: string;
	llmEndpointCode: string;
	tools: string[];
	skills: string[];
	/** 输出格式与 JSON Schema 由后端严格校验；表单提交原始值，前端不复制校验规则。 */
	responseFormat: string;
	responseSchema: unknown;
	/** 编排工作流（V4.14）：空串表示这个智能体还没绑定编排。 */
	workflowCode: string;
	enabled: boolean;
	createdAt: string | null;
	updatedAt: string | null;
}

/** Agent 表单需要的候选项。 */
export interface AgentOptions {
	llmEndpoints: { code: string; name: string; model: string; enabled: boolean }[];
	skills: { code: string; name: string }[];
	mcpServers: { code: string; name: string }[];
	mcpTools: string[];
	workflows: { code: string; name: string; enabled: boolean }[];
}

/** 列表分页参数。 */
export interface ListPage {
	q: string;
	sort: string;
	page: number;
	size: number;
}

/** Agent 列表响应。 */
export interface AgentListPayload {
	items: AdminAgent[];
	total: number;
	page: ListPage;
	options: AgentOptions;
}

/** 写入 Agent 时提交的字段。 */
export interface AgentInput {
	code?: string;
	name: string;
	description: string;
	systemPrompt: string;
	model: string;
	/** 以下可选字段提交原始表单值，范围与枚举由后端校验。 */
	temperature?: number | string;
	maxTokens?: number | string;
	maxToolRounds?: number | string | null;
	skillMode?: string;
	llmEndpointCode: string;
	tools: string[];
	skills: string[];
	responseFormat: string;
	responseSchema: unknown;
	workflowCode: string;
	enabled: boolean;
}

/** LLM 端点。 */
export interface LlmEndpoint {
	code: string;
	name: string;
	baseUrl: string;
	model: string;
	priority: number;
	enabled: boolean;
	hasApiKey: boolean;
	boundAgents: number;
	createdAt: string | null;
	updatedAt: string | null;
}

/** LLM 端点列表响应。 */
export interface LlmListPayload {
	items: LlmEndpoint[];
	total: number;
	page: ListPage;
}

/** 写入 LLM 端点时提交的字段。 */
export interface LlmInput {
	code?: string;
	name: string;
	baseUrl: string;
	model: string;
	apiKey: string;
	/** 表单原始值（字符串或数字）；数值范围由后端校验。 */
	priority: number | string;
	enabled: boolean;
}

/** LLM 端点探测的请求（`POST /admin/api/llm/probe`）。 */
export interface LlmProbeInput {
	mode: 'models' | 'test';
	/** 指向已存端点时，缺省的地址/模型/密钥都从库里取。 */
	code?: string;
	baseUrl?: string;
	apiKey?: string;
	model?: string;
}

/** LLM 端点探测的结果。 */
export interface LlmProbeResult {
	ok: boolean;
	mode?: string;
	models?: string[];
	model?: string;
	latencyMs?: number;
	reply?: string;
	/** 稳定失败分类（`http_401` / `network` / `model_required` …）。 */
	errorCode?: string;
	message?: string;
	/** 402/429：地址与密钥可用，只是账号被限流或额度不足。 */
	limited?: boolean;
}
/** 技能。 */
export interface AdminSkill {
	code: string;
	name: string;
	description: string;
	allowedTools: string[];
	body: string;
	status: 'published' | 'draft';
	enabled: boolean;
	origin: string;
	version: number;
	contentHash: string;
	usedBy: string[];
	createdAt: string | null;
	updatedAt: string | null;
}

/** 技能列表响应。 */
export interface SkillListPayload {
	items: AdminSkill[];
	total: number;
	page: ListPage;
}

/** 写入技能时提交的字段。 */
export interface SkillInput {
	code?: string;
	description: string;
	allowedTools: string | string[];
	body: string;
	status: string;
	enabled: boolean;
}

/** MCP 服务器。 */
export interface McpServer {
	code: string;
	name: string;
	transport: 'stdio' | 'http';
	command: string;
	url: string;
	envKeys: string[];
	headerKeys: string[];
	timeoutSec: number;
	enabled: boolean;
	toolCount: number;
	usedBy: string[];
	createdAt: string | null;
	updatedAt: string | null;
}

/** MCP 服务器列表响应。 */
export interface McpListPayload {
	items: McpServer[];
	total: number;
	page: ListPage;
}

/** 写入 MCP 服务器时提交的字段。 */
export interface McpInput {
	code?: string;
	name: string;
	transport: 'stdio' | 'http';
	url: string;
	command: string;
	timeoutSec: number | string;
	enabled: boolean;
}

/** 工作流。 */
export interface AdminWorkflow {
	code: string;
	name: string;
	description: string;
	enabled: boolean;
	version: number;
	nodeCount: number;
	createdAt: string | null;
	updatedAt: string | null;
}

/** 工作流画布可选的已启用 Agent。 */
export interface WorkflowEditorAgent {
	code: string;
	name: string;
	enabled: boolean;
}

/** 工作流画布保存时提交的完整载荷。 */
export interface WorkflowSaveInput {
	name: string;
	description: string;
	enabled: boolean;
	/** 图定义对象，或原始 JSON 文本（由后端解析并校验）。 */
	definition: Record<string, unknown> | string;
	locale?: string;
}

/** 一次图定义校验的结果。 */
export interface WorkflowValidationResult {
	ok: boolean;
	errors: Array<Record<string, unknown>>;
}

/**
 * 单个工作流详情（含图定义）。
 *
 * 图定义只在**读取**时带回：写路径只有画布一条，前端拿到定义是为了显示，
 * 不是为了从别处改它。
 */
export interface AdminWorkflowDetail extends AdminWorkflow {
	definition: Record<string, unknown>;
}

/**
 * 一个 OAuth / OIDC 供应商。
 *
 * **密钥只写不回显**：这里只有 `hasClientSecret` 一个布尔值，明文密钥
 * 永远不下发给浏览器。
 */
export interface AdminOAuthProvider {
	code: string;
	displayName: string;
	issuer: string;
	discoveryUrl: string;
	authorizationEndpoint: string;
	tokenEndpoint: string;
	jwksUri: string;
	clientId: string;
	hasClientSecret: boolean;
	tokenAuthMethod: string;
	scopes: string[];
	usernameClaim: string;
	roleClaim: string;
	roleClaimRequired: boolean;
	roleSyncMaxAgeSeconds: number;
	autoCreate: boolean;
	clientLoginEnabled: boolean;
	adminLoginEnabled: boolean;
	enabled: boolean;
}

/** 供应商列表响应。 */
export interface OAuthProviderListPayload {
	items: AdminOAuthProvider[];
	total: number;
}

/** 常用 Agent 工作流模板。 */
export interface WorkflowTemplate {
	id: string;
	name: string;
	nameEn: string;
	description: string;
	descriptionEn: string;
}

/** 工作流列表响应。 */
export interface WorkflowListPayload {
	items: AdminWorkflow[];
	total: number;
	page: ListPage;
	options: { agents: { code: string; name: string }[]; templates: WorkflowTemplate[] };
}

/** 写入工作流时提交的字段。 */
export interface WorkflowInput {
	code?: string;
	name: string;
	description: string;
	agentCode: string;
	/** 模板 id；不带时后端仍生成单节点骨架。 */
	templateId?: string;
	enabled: boolean;
}

/* ------------------------------------------------------------------ */
/* 访问控制：页面权限、组件权限、角色与 OAuth 映射                        */
/* ------------------------------------------------------------------ */

/** 权限目录里的一项。 */
export interface PermissionOption {
	id: string;
	object: string;
	action: string;
	description: string;
}

/** 某个租户范围下的权限绑定。 */
export interface PermissionBinding {
	tenantId: string | null;
	permissions: string[];
}

/** 页面权限矩阵里的一行。 */
export interface AccessPageItem {
	code: string;
	title: string;
	navGroup: string;
	navOrder: number;
	enabled: boolean;
	accessMode: string;
	critical: boolean;
	recommended: string[];
	bindings: PermissionBinding[];
}

/** 权限树叶子：某个页面可绑定的一条权限（``对象.操作``）。 */
export interface PermissionTreeLeaf {
	id: string;
	object: string;
	action: string;
	description: string;
	/** 当前管理员能不能绑这条权限（不能绑的叶子在前端置灰）。 */
	bindable: boolean;
}

/** 权限树里的一个页面。 */
export interface PermissionTreePage {
	code: string;
	title: string;
	route: string;
	critical: boolean;
	permissions: PermissionTreeLeaf[];
}

/** 权限树的一个导航分组（模块）。 */
export interface PermissionTreeGroup {
	key: string;
	label: string;
	pages: PermissionTreePage[];
}

/** 页面权限矩阵响应（V4.14 起附带三层权限树 ``tree``）。 */
export interface AccessPagesPayload {
	items: AccessPageItem[];
	permissionOptions: PermissionOption[];
	tenantOptions: string[];
	tree: PermissionTreeGroup[];
}

/** 组件权限矩阵里的一行。 */
export interface AccessComponentItem {
	pageCode: string;
	pageTitle: string;
	componentCode: string;
	label: string;
	kind: string;
	accessMode: string;
	enabled: boolean;
	sortOrder: number;
	recommended: string[];
	bindings: PermissionBinding[];
}

/** 组件权限矩阵响应。 */
export interface AccessComponentsPayload {
	items: AccessComponentItem[];
	permissionOptions: PermissionOption[];
	tenantOptions: string[];
}

/** 一个 Casbin 角色在某个域名下的投影。 */
export interface RoleItem {
	code: string;
	domain: string;
	permissions: string[];
	parents: string[];
	memberCount: number;
	mappingCount: number;
	childCount: number;
	builtin: boolean;
	canDelete: boolean;
}

/** 角色列表响应。 */
export interface RoleListPayload {
	items: RoleItem[];
	total: number;
	page: ListPage;
	permissionOptions: PermissionOption[];
	domains: string[];
	/** 每个域名下的全部角色编码（不受列表分页影响）。 */
	rolesByDomain: Record<string, string[]>;
}

/** OAuth 外部角色映射。 */
export interface MappingItem {
	id: number;
	providerId: number;
	providerCode: string;
	providerName: string;
	tenantId: string | null;
	claimName: string;
	externalValue: string;
	roleCode: string;
	enabled: boolean;
}

/** OAuth 角色映射响应。 */
export interface MappingListPayload {
	items: MappingItem[];
	providers: { id: number; code: string; name: string; tenantId: string | null }[];
	roleCodes: string[];
}

/* ------------------------------------------------------------------ */
/* 平台超级管理员、外观偏好与工具审计                                     */
/* ------------------------------------------------------------------ */

/** 平台超级管理员账号。 */
export interface PlatformAdminItem {
	id: number;
	username: string;
	email: string | null;
	phone: string | null;
	status: string;
	ownerSlot: string | null;
	createdAt: string | null;
	updatedAt: string | null;
}

/** 平台超级管理员列表响应。 */
export interface PlatformAdminListPayload {
	items: PlatformAdminItem[];
	total: number;
	page: ListPage;
}

/** 外观偏好响应。 */
export interface PreferencesPayload {
	theme: string;
	colorMode: string;
	density: string;
	options: { themes: string[]; colorModes: string[]; densities: string[] };
}

/** 一条工具审计记录。 */
export interface AuditItem {
	id: number;
	runId: number;
	nodeId: string;
	toolName: string;
	source: string;
	server: string | null;
	ok: boolean;
	failureType: string | null;
	durationMs: number;
	createdAt: string | null;
}

/** 工具审计查询响应。 */
export interface AuditListPayload {
	items: AuditItem[];
	total: number;
	page: ListPage;
	filters: { runId: string; toolName: string; source: string; ok: string };
	sources: string[];
}
