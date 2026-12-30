/** 与 Python 管理面 API（`/admin/api/*`）对齐的类型。 */

/** 管理员主体。 */
export interface AdminPrincipal {
	kind: string;
	principalId: number;
	username: string;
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

/** Agent 表单里的「工具」下拉候选项（内置 + studio 代码执行 + MCP，V4.22/V4.23）。 */
export interface ToolOption {
	/** 工具名：内置名（calc）、studio 名（run_code）或 MCP 限定名（mcp__server__tool）。 */
	name: string;
	description: string;
	source: 'builtin' | 'studio' | 'mcp';
	serverCode: string | null;
	serverName: string | null;
	/** 在「工具配置」页对智能体开放？ */
	enabled: boolean;
	/** 来源当前可用？MCP 工具要求所属服务器已启用。 */
	available: boolean;
}

/** Agent 表单里的「技能」下拉候选项。 */
export interface SkillOption {
	code: string;
	name: string;
	enabled: boolean;
	/** published | draft */
	status: string;
}

/** Agent 表单需要的候选项。 */
export interface AgentOptions {
	llmEndpoints: { code: string; name: string; model: string; enabled: boolean }[];
	skills: SkillOption[];
	mcpServers: { code: string; name: string }[];
	tools: ToolOption[];
	workflows: { code: string; name: string; enabled: boolean }[];
}

/** 「工具配置」页的一条工具（内置注册表或 MCP 快照，V4.22）。 */
export interface ToolCatalogItem {
	name: string;
	description: string;
	parameters: Record<string, unknown>;
	source: 'builtin' | 'studio' | 'mcp';
	serverCode: string | null;
	serverName: string | null;
	enabled: boolean;
	available: boolean;
	/** 仍绑定了这个工具的智能体 code。 */
	usedBy: string[];
}

/** 工具目录响应（`GET /admin/api/tools`）。 */
export interface ToolListPayload {
	items: ToolCatalogItem[];
	total: number;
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
/** 技能资源（文件）：路径是相对技能根的查表键，内容只在服务端。 */
export interface SkillResource {
	path: string;
	sizeBytes: number;
	mimeType: string;
	isText: boolean;
}

/** 技能运行档：SKILL.md metadata 里的 runtime-* 三个键。 */
export interface SkillRuntime {
	profile: 'fast' | 'isolated';
	image: string;
	timeoutMs: number | null;
}

/** 技能。 */
export interface AdminSkill {
	code: string;
	name: string;
	description: string;
	license: string;
	compatibility: string;
	metadata: Record<string, string>;
	allowedTools: string[];
	body: string;
	status: 'published' | 'draft';
	enabled: boolean;
	origin: string;
	version: number;
	contentHash: string;
	runtime: SkillRuntime;
	/** metadata.cli-entry：skill_exec 省略 script 时执行的默认 CLI 入口。 */
	cliEntry: string;
	usedBy: string[];
	/** 只有详情接口才带资源清单（列表页不带，避免 N+1）。 */
	resources?: SkillResource[];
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
	/** 技能名称：不传 code 时后端按它生成 code（技能名 = code）。 */
	name?: string;
	description: string;
	license?: string;
	compatibility?: string;
	allowedTools: string | string[];
	body: string;
	status: string;
	enabled: boolean;
	/** 运行档三件套：后端并进 metadata 的 runtime-* 键并校验。 */
	runtimeProfile?: string;
	runtimeImage?: string;
	runtimeTimeoutMs?: string;
	/** 默认 CLI 入口（scripts/ 下的相对路径），后端映射到 metadata.cli-entry。 */
	cliEntry?: string;
}

/** 技能包预览里的包内容（POST /admin/api/skills/import/preview）。 */
export interface SkillImportPackage {
	code: string;
	name: string;
	description: string;
	license: string;
	compatibility: string;
	metadata: Record<string, string>;
	allowedTools: string[];
	body: string;
	bodyChars: number;
	resources: SkillResource[];
	totalResourceBytes: number;
	/** SKILL.md 所在目录名（平铺包为空串）。 */
	sourceDir: string;
	runtime: SkillRuntime;
	cliEntry: string;
}

/** 预览里「同码技能已存在」的提示。 */
export interface SkillImportConflict {
	code: string;
	version: number;
	status: string;
	enabled: boolean;
	origin: string;
	archived: boolean;
}

/** 技能包解析预览响应。 */
export interface SkillImportPreview {
	package: SkillImportPackage;
	warnings: string[];
	conflict: SkillImportConflict | null;
}

/** 技能包导入响应。 */
export interface SkillImportResult {
	item: AdminSkill;
	warnings: string[];
	created: boolean;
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
/* 访问控制：「权限管理」工作区（角色 × 权限树）与 OAuth 映射              */
/* ------------------------------------------------------------------ */

/** 权限目录里的一项。 */
export interface PermissionOption {
	id: string;
	object: string;
	action: string;
	description: string;
}

/** 页面 / 组件的权限绑定。 */
export interface PermissionBinding {
	permissions: string[];
}

/** 权限树叶子：一条权限点（``对象.操作``）。 */
export interface AccessTreeLeaf {
	id: string;
	object: string;
	action: string;
	description: string;
	/** 当前管理员能不能绑这条权限（不能绑的叶子在前端置灰）。 */
	bindable: boolean;
}

/** 权限树里的一个组件。 */
export interface AccessTreeComponent {
	code: string;
	label: string;
	kind: string;
	/** 全局绑定里这个组件当前「需要」的权限（角色权限树按它投影）。 */
	required: AccessTreeLeaf[];
	/** 可勾选的候选权限：注册表推荐 ∪ 任一范围已绑定。 */
	permissions: AccessTreeLeaf[];
}

/** 权限树里的一个页面。 */
export interface AccessTreePage {
	code: string;
	title: string;
	route: string;
	critical: boolean;
	required: AccessTreeLeaf[];
	permissions: AccessTreeLeaf[];
	components: AccessTreeComponent[];
}

/** 权限树的一个导航分组（模块）。 */
export interface AccessTreeGroup {
	key: string;
	label: string;
	pages: AccessTreePage[];
}

/** 合并后的「权限管理」页一次取齐的载荷（``GET /admin/api/access/workspace``）。 */
export interface AccessWorkspacePayload {
	tree: AccessTreeGroup[];
	/** 没被任何页面 / 组件要求的可绑权限（角色树里的「其他权限」分组）。 */
	otherPermissions: AccessTreeLeaf[];
	/** 全部角色（不分页；前端本地筛选）。角色不分域名，也没有后选组。 */
	roles: RoleItem[];
	permissionOptions: PermissionOption[];
	bindings: {
		pages: Record<string, PermissionBinding[]>;
		components: Record<string, PermissionBinding[]>;
	};
}

/** 一个 Casbin 角色的投影（V4.20 起角色不分域名）。 */
export interface RoleItem {
	code: string;
	permissions: string[];
	parents: string[];
	memberCount: number;
	mappingCount: number;
	childCount: number;
	builtin: boolean;
	canDelete: boolean;
}

/** OAuth 外部角色映射。 */
export interface MappingItem {
	id: number;
	providerId: number;
	providerCode: string;
	providerName: string;
	claimName: string;
	externalValue: string;
	roleCode: string;
	enabled: boolean;
}

/** OAuth 角色映射响应。 */
export interface MappingListPayload {
	items: MappingItem[];
	providers: { id: number; code: string; name: string }[];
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
