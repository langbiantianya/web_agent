/**
 * 界面词典。
 *
 * **为什么不再用「运行时遍历 DOM 翻译」**：旧实现（`admin-ui.js` 的
 * `translateDocument`）在浏览器里遍历文本节点、逐个查表替换。它的问题不是
 * 慢，而是**脆**：文案一旦出现在属性、标题或第三方组件里就会漏翻，而且
 * 翻译发生在渲染之后，SSR 与客户端的首帧可能不一致。这里改成**构建期
 * 固定的双语词典**，文案在组件里显式取用，漏翻在类型检查和快照测试里
 * 就能发现。
 */

/** 支持的语言。 */
export const LOCALES = ['en', 'zh-CN'] as const;

/** 语言代码。 */
export type Locale = (typeof LOCALES)[number];

/** 默认语言。 */
export const DEFAULT_LOCALE: Locale = 'en';

/** 界面语言 Cookie 名（非 HttpOnly，客户端可读写）。 */
export const LOCALE_COOKIE = 'admin_locale';

/** 词典键。 */
export type MessageKey =
	| 'app.title'
	| 'login.title'
	| 'login.eyebrow'
	| 'login.lead'
	| 'login.identityHeading'
	| 'login.identityHint'
	| 'login.usePassword'
	| 'login.username'
	| 'login.password'
	| 'login.signIn'
	| 'login.resetPassword'
	| 'login.resetHint'
	| 'login.sendNewPassword'
	| 'login.backToSignIn'
	| 'login.noProviders'
	| 'login.error.invalidCredentials'
	| 'login.error.locked'
	| 'login.error.rateLimited'
	| 'login.error.invalidOrigin'
	| 'login.error.providerNotFound'
	| 'login.error.provider'
	| 'login.error.sessionExpired'
	| 'login.error.forbidden'
	| 'login.error.generic'
	| 'login.notice.passwordSent'
	| 'error.title'
	| 'error.description'
	| 'error.notFound'
	| 'error.unauthorized'
	| 'error.forbidden'
	| 'error.generic'
	| 'error.signIn'
	| 'error.home'
	| 'nav.group.overview'
	| 'nav.group.access'
	| 'nav.group.resources'
	| 'nav.group.security'
	| 'nav.group.settings'
	| 'nav.group.operations'
	| 'nav.overview'
	| 'nav.access'
	| 'nav.access.mappings'
	| 'nav.workflows'
	| 'nav.agents'
	| 'nav.skills'
	| 'nav.mcp'
	| 'nav.llm'
	| 'nav.oauth'
	| 'nav.platformAdmins'
	| 'nav.preferences'
	| 'nav.audit'
	| 'nav.tools'
	| 'shell.language'
	| 'shell.signOut'
	| 'dashboard.title'
	| 'dashboard.platformOverview'
	| 'dashboard.conversations'
	| 'dashboard.runs'
	| 'dashboard.activeAdmins'
	| 'dashboard.platformAdmins'
	| 'dashboard.quickActions'
	| 'dashboard.empty'
	| 'common.search'
	| 'common.sort'
	| 'common.apply'
	| 'common.prev'
	| 'common.next'
	| 'common.total'
	| 'common.actions'
	| 'common.enabled'
	| 'common.disabled'
	| 'common.code'
	| 'common.name'
	| 'common.model'
	| 'common.created'
	| 'common.empty'
	| 'common.save'
	| 'common.cancel'
	| 'common.create'
	| 'common.edit'
	| 'common.delete'
	| 'common.confirmDelete'
	| 'toast.saved'
	| 'toast.created'
	| 'toast.deleted'
	| 'toast.toggled'
	| 'toast.actionFailed'
	| 'err.unauthorized'
	| 'err.invalid_origin'
	| 'err.invalid_csrf'
	| 'err.not_found'
	| 'err.invalid_json'
	| 'err.invalid_input'
	| 'err.duplicate'
	| 'err.missing'
	| 'err.forbidden'
	| 'err.in_use'
	| 'err.agent_in_use'
	| 'err.endpoint_in_use'
	| 'err.tool_in_use'
	| 'err.mcp_tools_in_use'
	| 'err.tool_unavailable'
	| 'err.workflow_in_use'
	| 'err.required'
	| 'err.base_url_required'
	| 'err.llm_endpoint_required'
	| 'err.agent_not_enabled'
	| 'err.template_not_found'
	| 'err.invalid_definition'
	| 'err.critical_page_locked'
	| 'err.invalid_type'
	| 'err.invalid_value'
	| 'err.url_required'
	| 'err.command_required'
	| 'err.timeout_invalid'
	| 'err.stdio_start_failed'
	| 'err.http_url_invalid'
	| 'err.connection_invalid'
	| 'err.invalid_llm_endpoint'
	| 'err.llm_model_required'
	| 'err.invalid_skill_binding'
	| 'err.invalid_tool_binding'
	| 'err.invalid_response_format'
	| 'err.invalid_response_schema'
	| 'err.invalid_workflow_binding'
	| 'err.operation_failed'
	| 'err.invalid_generic'
	| 'err.string_too_short'
	| 'err.string_too_long'
	| 'err.too_short'
	| 'err.too_long'
	| 'err.int_parsing'
	| 'err.bool_parsing'
	| 'agents.title'
	| 'agents.description'
	| 'agents.column.endpoint'
	| 'agents.column.response'
	| 'agents.column.workflow'
	| 'agents.field.code'
	| 'agents.field.name'
	| 'agents.field.description'
	| 'agents.field.systemPrompt'
	| 'agents.field.model'
	| 'agents.field.temperature'
	| 'agents.field.maxTokens'
	| 'agents.field.maxToolRounds'
	| 'agents.field.skillMode'
	| 'agents.maxToolRounds.hint'
	| 'agents.skillMode.progressive'
	| 'agents.skillMode.eager'
	| 'agents.skillMode.hint'
	| 'agents.field.endpoint'
	| 'agents.field.tools'
	| 'agents.field.skills'
	| 'agents.field.responseFormat'
	| 'agents.field.responseSchema'
	| 'agents.field.workflow'
	| 'agents.field.enabled'
	| 'agents.responseFormat.text'
	| 'agents.responseFormat.json'
	| 'agents.responseSchema.hint'
	| 'agents.workflow.none'
	| 'agents.workflow.hint'
	| 'agents.sort.default'
	| 'agents.sort.name'
	| 'agents.sort.code'
	| 'agents.sort.created'
	| 'llm.title'
	| 'llm.description'
	| 'llm.column.baseUrl'
	| 'llm.column.priority'
	| 'llm.column.boundAgents'
	| 'llm.field.code'
	| 'llm.field.name'
	| 'llm.field.baseUrl'
	| 'llm.field.model'
	| 'llm.field.model.hint'
	| 'llm.field.model.listHint'
	| 'llm.field.model.manual'
	| 'llm.field.model.fromList'
	| 'llm.field.model.placeholder'
	| 'llm.field.model.currentOption'
	| 'llm.field.apiKey'
	| 'llm.field.priority'
	| 'llm.field.enabled'
	| 'llm.apiKey.hint'
	| 'llm.sort.default'
	| 'llm.sort.name'
	| 'llm.sort.code'
	| 'llm.sort.priority'
	| 'llm.sort.created'
	| 'common.archive'
	| 'common.refresh'
	| 'common.usedBy'
	| 'common.status'
	| 'skills.title'
	| 'skills.description'
	| 'skills.column.status'
	| 'skills.field.code'
	| 'skills.field.description'
	| 'skills.field.allowedTools'
	| 'skills.field.body'
	| 'skills.field.status'
	| 'skills.field.enabled'
	| 'skills.status.published'
	| 'skills.status.draft'
	| 'skills.sort.default'
	| 'skills.sort.name'
	| 'skills.sort.code'
	| 'skills.sort.created'
	| 'skills.example.name'
	| 'skills.example.status'
	| 'skills.field.license'
	| 'skills.field.compatibility'
	| 'skills.field.runtimeProfile'
	| 'skills.field.runtimeImage'
	| 'skills.field.runtimeTimeoutMs'
	| 'skills.runtime.fast'
	| 'skills.runtime.isolated'
	| 'skills.section.basic'
	| 'skills.section.basicHint'
	| 'skills.section.body'
	| 'skills.section.bodyHint'
	| 'skills.section.capability'
	| 'skills.section.capabilityHint'
	| 'skills.section.runtime'
	| 'skills.section.runtimeHint'
	| 'skills.section.status'
	| 'skills.section.statusHint'
	| 'skills.section.resources'
	| 'skills.section.resourcesHint'
	| 'skills.help.description'
	| 'skills.example.description'
	| 'skills.help.license'
	| 'skills.example.license'
	| 'skills.help.compatibility'
	| 'skills.example.compatibility'
	| 'skills.help.body'
	| 'skills.example.body'
	| 'skills.help.allowedTools'
	| 'skills.example.allowedTools'
	| 'skills.help.runtimeProfile'
	| 'skills.example.runtimeProfile'
	| 'skills.help.runtimeImage'
	| 'skills.example.runtimeImage'
	| 'skills.help.runtimeTimeoutMs'
	| 'skills.example.runtimeTimeoutMs'
	| 'skills.help.status'
	| 'skills.help.enabled'
	| 'skills.example.enabled'
	| 'skills.code.hint'
	| 'skills.origin.import'
	| 'skills.origin.manual'
	| 'skills.column.origin'
	| 'skills.resources.empty'
	| 'skills.resources.path'
	| 'skills.resources.pathHelp'
	| 'skills.resources.pathExample'
	| 'skills.resources.file'
	| 'skills.resources.upload'
	| 'skills.resources.text'
	| 'skills.resources.binary'
	| 'skills.resources.deleteTitle'
	| 'skills.resources.deleteDesc'
	| 'skills.confirm.archiveTitle'
	| 'skills.confirm.archiveDesc'
	| 'skills.confirm.archiveLabel'
	| 'skills.confirm.discardTitle'
	| 'skills.confirm.discardDesc'
	| 'skills.confirm.discardLabel'
	| 'toast.imported'
	| 'skills.import.title'
	| 'skills.import.hint'
	| 'skills.import.structure'
	| 'skills.import.selected'
	| 'skills.import.preview'
	| 'skills.import.reparse'
	| 'skills.import.confirm'
	| 'skills.import.overwrite'
	| 'skills.import.overwriteHint'
	| 'skills.import.conflict'
	| 'skills.import.conflictArchived'
	| 'skills.import.previewTitle'
	| 'skills.import.bodyChars'
	| 'skills.import.resources'
	| 'skills.import.noResources'
	| 'skills.import.totalBytes'
	| 'skills.import.warnings'
	| 'skills.import.noWarnings'
	| 'skills.import.draftNote'
	| 'skills.import.fileField'
	| 'skills.import.noFile'
	| 'err.invalid_skill_package'
	| 'err.payload_too_large'
	| 'mcp.title'
	| 'mcp.description'
	| 'mcp.column.transport'
	| 'mcp.column.tools'
	| 'mcp.field.code'
	| 'mcp.field.name'
	| 'mcp.field.transport'
	| 'mcp.field.url'
	| 'mcp.field.command'
	| 'mcp.field.args'
	| 'mcp.help.url'
	| 'mcp.example.url'
	| 'mcp.help.command'
	| 'mcp.example.command'
	| 'mcp.help.args'
	| 'mcp.example.args'
	| 'mcp.field.timeout'
	| 'mcp.field.enabled'
	| 'mcp.transport.stdio'
	| 'mcp.transport.http'
	| 'mcp.sort.default'
	| 'mcp.sort.name'
	| 'mcp.sort.code'
	| 'mcp.sort.created'
	| 'common.back'
	| 'oauth.title'
	| 'oauth.description'
	| 'oauth.column.issuer'
	| 'oauth.column.loginScopes'
	| 'oauth.column.roleSync'
	| 'oauth.column.state'
	| 'oauth.field.code'
	| 'oauth.field.displayName'
	| 'oauth.field.issuer'
	| 'oauth.field.clientId'
	| 'oauth.field.clientSecret'
	| 'oauth.field.discoveryUrl'
	| 'oauth.field.authorizationEndpoint'
	| 'oauth.field.tokenEndpoint'
	| 'oauth.field.jwksUri'
	| 'oauth.field.tokenAuthMethod'
	| 'oauth.field.scopes'
	| 'oauth.field.usernameClaim'
	| 'oauth.field.roleClaim'
	| 'oauth.field.roleSyncMaxAge'
	| 'oauth.field.clientLogin'
	| 'oauth.field.adminLogin'
	| 'oauth.field.roleClaimRequired'
	| 'oauth.field.autoCreate'
	| 'oauth.field.enabled'
	| 'oauth.secret.configured'
	| 'oauth.secret.missing'
	| 'oauth.secret.hint'
	| 'oauth.secret.clear'
	| 'oauth.tokenAuth.basic'
	| 'oauth.tokenAuth.post'
	| 'workflows.title'
	| 'workflows.canvas.title'
	| 'workflows.description'
	| 'workflows.column.nodes'
	| 'workflows.field.code'
	| 'workflows.field.name'
	| 'workflows.field.description'
	| 'workflows.field.agent'
	| 'workflows.field.template'
	| 'workflows.template.hint'
	| 'workflows.field.enabled'
	| 'workflows.sort.default'
	| 'workflows.sort.name'
	| 'workflows.sort.code'
	| 'common.reset'
	| 'common.undo'
	| 'common.unsaved'
	| 'common.resetPassword'
	| 'common.scope'
	| 'common.permissions'
	| 'common.recommended'
	| 'common.description'
	| 'common.parents'
	| 'common.members'
	| 'common.references'
	| 'common.builtin'
	| 'common.claim'
	| 'common.externalValue'
	| 'common.role'
	| 'common.provider'
	| 'common.advanced'
	| 'common.autoGenerated'
	| 'agents.endpoint.none'
	| 'agents.model.autoHint'
	| 'skills.field.name'
	| 'skills.field.nameHint'
	| 'workflows.field.nameHint'
	| 'common.deleteHint'
	| 'access.workspace.title'
	| 'access.workspace.description'
	| 'access.workspace.tab.roles'
	| 'access.workspace.tab.bindings'
	| 'access.workspace.critical'
	| 'access.workspace.otherPermissions'
	| 'access.workspace.roles.heading'
	| 'access.workspace.roles.search'
	| 'access.workspace.roles.create'
	| 'access.workspace.roles.code'
	| 'access.workspace.roles.createSubmit'
	| 'access.workspace.roles.copyFrom'
	| 'access.workspace.roles.members'
	| 'access.workspace.roles.mappings'
	| 'access.workspace.editor.select'
	| 'access.workspace.editor.permissions'
	| 'access.workspace.editor.selected'
	| 'access.workspace.editor.save'
	| 'access.workspace.editor.inheritance'
	| 'access.workspace.editor.saveInheritance'
	| 'access.workspace.editor.delete'
	| 'access.workspace.editor.locked'
	| 'access.workspace.editor.noParents'
	| 'access.workspace.bindings.scope'
	| 'access.workspace.bindings.hint'
	| 'access.workspace.bindings.save'
	| 'access.workspace.bindings.selected'
	| 'access.mappings.title'
	| 'access.mappings.description'
	| 'access.mappings.column.provider'
	| 'access.mappings.column.claim'
	| 'access.mappings.column.externalValue'
	| 'access.mappings.column.role'
	| 'access.mappings.field.provider'
	| 'access.mappings.field.claim'
	| 'access.mappings.field.externalValue'
	| 'access.mappings.field.role'
	| 'platformAdmins.title'
	| 'platformAdmins.description'
	| 'platformAdmins.column.username'
	| 'platformAdmins.column.contact'
	| 'platformAdmins.column.status'
	| 'platformAdmins.field.username'
	| 'platformAdmins.field.email'
	| 'platformAdmins.field.phone'
	| 'platformAdmins.create'
	| 'platformAdmins.protected'
	| 'platformAdmins.resetDone'
	| 'preferences.title'
	| 'preferences.description'
	| 'preferences.field.theme'
	| 'preferences.field.colorMode'
	| 'preferences.field.density'
	| 'preferences.theme.fluent'
	| 'preferences.theme.cloudscape'
	| 'preferences.theme.material'
	| 'preferences.colorMode.light'
	| 'preferences.colorMode.dark'
	| 'preferences.colorMode.system'
	| 'preferences.density.comfortable'
	| 'preferences.density.compact'
	| 'preferences.previewHint'
	| 'preferences.saving'
	| 'preferences.themeHint.fluent'
	| 'preferences.themeHint.cloudscape'
	| 'preferences.themeHint.material'
	| 'audit.title'
	| 'audit.description'
	| 'audit.column.tool'
	| 'audit.column.run'
	| 'audit.column.source'
	| 'audit.column.result'
	| 'audit.column.duration'
	| 'audit.column.time'
	| 'audit.field.runId'
	| 'audit.field.toolName'
	| 'audit.field.source'
	| 'audit.field.result'
	| 'audit.result.ok'
	| 'audit.result.failed'
	| 'audit.source.builtin'
	| 'audit.source.skill'
	| 'audit.source.mcp'
	| 'audit.source.studio'
	| 'llm.preset.label'
	| 'llm.preset.placeholder'
	| 'llm.preset.hint'
	| 'llm.probe.models'
	| 'llm.probe.test'
	| 'llm.probe.busy'
	| 'llm.probe.modelsFound'
	| 'llm.probe.passed'
	| 'llm.probe.limited'
	| 'llm.probe.failed'
	| 'llm.probe.error.http'
	| 'llm.probe.error.http_400'
	| 'llm.probe.error.http_401'
	| 'llm.probe.error.http_402'
	| 'llm.probe.error.http_403'
	| 'llm.probe.error.http_404'
	| 'llm.probe.error.http_408'
	| 'llm.probe.error.http_429'
	| 'llm.probe.error.http_500'
	| 'llm.probe.error.http_502'
	| 'llm.probe.error.http_503'
	| 'llm.probe.error.http_504'
	| 'llm.probe.error.network'
	| 'llm.probe.error.invalid_response'
	| 'llm.probe.error.no_models'
	| 'llm.probe.error.model_required'
	| 'llm.probe.error.invalid_base_url'
	| 'llm.probe.error.unknown'
	| 'common.help'
	| 'common.select'
	| 'common.selectedCount'
	| 'common.noMatch'
	| 'common.remove'
	| 'common.unavailableValue'
	| 'agents.section.basic'
	| 'agents.section.basicHint'
	| 'agents.section.prompt'
	| 'agents.section.promptHint'
	| 'agents.section.model'
	| 'agents.section.modelHint'
	| 'agents.section.capabilities'
	| 'agents.section.capabilitiesHint'
	| 'agents.section.output'
	| 'agents.section.outputHint'
	| 'agents.section.runtime'
	| 'agents.section.runtimeHint'
	| 'agents.help.name'
	| 'agents.example.name'
	| 'agents.help.description'
	| 'agents.example.description'
	| 'agents.help.systemPrompt'
	| 'agents.example.systemPrompt'
	| 'agents.help.endpoint'
	| 'agents.example.endpoint'
	| 'agents.help.model'
	| 'agents.example.model'
	| 'agents.help.temperature'
	| 'agents.example.temperature'
	| 'agents.help.maxTokens'
	| 'agents.example.maxTokens'
	| 'agents.help.maxToolRounds'
	| 'agents.example.maxToolRounds'
	| 'agents.help.skillMode'
	| 'agents.example.skillMode'
	| 'agents.help.skills'
	| 'agents.example.skills'
	| 'agents.help.tools'
	| 'agents.example.tools'
	| 'agents.help.workflow'
	| 'agents.example.workflow'
	| 'agents.help.responseFormat'
	| 'agents.example.responseFormat'
	| 'agents.help.responseSchema'
	| 'agents.example.responseSchema'
	| 'agents.help.enabled'
	| 'agents.example.enabled'
	| 'agents.code.auto'
	| 'agents.tool.groupBuiltin'
	| 'agents.tool.groupStudio'
	| 'agents.tool.groupMcp'
	| 'agents.tool.disabledBadge'
	| 'agents.tool.serverDisabledBadge'
	| 'agents.tool.studioUnavailableBadge'
	| 'agents.skill.disabledBadge'
	| 'agents.skill.draftBadge'
	| 'agents.link.tools'
	| 'agents.link.skills'
	| 'agents.skills.empty'
	| 'agents.tools.empty'
	| 'tools.title'
	| 'tools.description'
	| 'tools.summary'
	| 'tools.filter.placeholder'
	| 'tools.group.builtin'
	| 'tools.group.studio'
	| 'tools.group.mcp'
	| 'tools.column.tool'
	| 'tools.column.source'
	| 'tools.column.availability'
	| 'tools.column.usedBy'
	| 'tools.source.builtin'
	| 'tools.source.studio'
	| 'tools.source.mcpServer'
	| 'tools.state.available'
	| 'tools.state.disabled'
	| 'tools.state.serverDisabled'
	| 'tools.state.studioUnavailable'
	| 'tools.action.enable'
	| 'tools.action.disable'
	| 'tools.action.enableBlocked'
	| 'tools.action.enableBlockedStudio'
	| 'tools.inUseHint'
	| 'tools.params.none'
	| 'tools.params.count'
	| 'tools.params.toggle'
	| 'tools.mcp.empty'
	| 'tools.link.mcp'
	| 'tools.studio.hint'
	| 'tools.studio.unavailable'
	| 'tools.help.availability'
	| 'tools.noMatch';

const EN: Record<MessageKey, string> = {
	'app.title': 'web_agent',
	'login.title': 'Sign in',
	'login.eyebrow': 'WEB_AGENT CLOUD',
	'login.lead': 'Manage platform configuration, access policy, and operations.',
	'login.identityHeading': 'Administrator identity',
	'login.identityHint': 'Use your account identity. Roles are synchronized from OAuth claims.',
	'login.usePassword': 'Use username and password',
	'login.username': 'Username',
	'login.password': 'Password',
	'login.signIn': 'Sign in',
	'login.resetPassword': 'Reset password',
	'login.resetHint': 'Enter your username and we will send a new password to the registered contact channel.',
	'login.sendNewPassword': 'Send new password',
	'login.backToSignIn': 'Back to sign in',
	'login.noProviders': 'No OAuth provider is configured.',
	'login.error.invalidCredentials': 'The username or password is incorrect.',
	'login.error.locked': 'This account is temporarily locked. Try again later.',
	'login.error.rateLimited': 'Too many login attempts. Try again later.',
	'login.error.invalidOrigin': 'The request origin is not allowed.',
	'login.error.providerNotFound': 'The selected sign-in provider is not configured.',
	'login.error.provider': 'The identity provider could not complete sign-in.',
	'login.error.sessionExpired': 'Your login session was incomplete or expired. Try again.',
	'login.error.forbidden': 'This identity is not allowed to enter the admin console.',
	'login.error.generic': 'Sign-in failed. Please try again.',
	'login.notice.passwordSent': 'If the account exists, a new password was sent.',
	'error.title': 'Something went wrong',
	'error.description': 'The management console could not complete this request.',
	'error.notFound': 'The requested page does not exist.',
	'error.unauthorized': 'Sign in to continue.',
	'error.forbidden': 'You do not have permission to view this page.',
	'error.generic': 'An unexpected error occurred.',
	'error.signIn': 'Return to sign in',
	'error.home': 'Back to dashboard',
	'nav.group.overview': 'Overview',
	'nav.group.access': 'Access control',
	'nav.group.resources': 'Resources',
	'nav.group.security': 'Security',
	'nav.group.settings': 'Settings',
	'nav.group.operations': 'Operations',
	'nav.overview': 'Overview',
	'nav.access': 'Access control',
	'nav.access.mappings': 'OAuth role mappings',
	'nav.workflows': 'Workflows',
	'nav.agents': 'Agents',
	'nav.skills': 'Skills',
	'nav.mcp': 'MCP servers',
	'nav.llm': 'Model configurations',
	'nav.oauth': 'OAuth identity providers',
	'nav.platformAdmins': 'Platform super admins',
	'nav.preferences': 'Preferences',
	'nav.audit': 'Tool audit',
	'nav.tools': 'Tools',
	'shell.language': 'Language',
	'shell.signOut': 'Sign out',
	'dashboard.title': 'Overview',
	'dashboard.platformOverview': 'Platform overview',
	'dashboard.conversations': 'Conversations',
	'dashboard.runs': 'Runs',
	'dashboard.activeAdmins': 'Active OAuth admins',
	'dashboard.platformAdmins': 'Platform admins',
	'dashboard.quickActions': 'Quick actions',
	'dashboard.empty':
		'Your administrator account is active, but all dashboard components are hidden by the current UI policy.',
	'llm.title': 'Model configurations',
	'llm.description':
		'OpenAI-compatible model configurations. The first enabled configuration wins when a request fails over.',
	'llm.column.baseUrl': 'Base URL',
	'llm.column.priority': 'Priority',
	'llm.column.boundAgents': 'Agents',
	'llm.field.code': 'Code',
	'llm.field.name': 'Name',
	'llm.field.baseUrl': 'Base URL',
	'llm.field.model': 'Default model',
	'llm.field.model.hint': 'Click “Fetch models” to pick the default model from the returned list, or type one in.',
	'llm.field.model.listHint': '{count} model(s) fetched — pick the default model from the list.',
	'llm.field.model.manual': 'Type manually',
	'llm.field.model.fromList': 'Pick from list',
	'llm.field.model.placeholder': 'Choose a model',
	'llm.field.model.currentOption': '{model} (current)',
	'llm.field.apiKey': 'API key',
	'llm.field.priority': 'Priority',
	'llm.field.enabled': 'Enabled',
	'llm.apiKey.hint': 'Leave blank to keep the stored key.',
	'llm.sort.default': 'Default',
	'llm.sort.name': 'Name',
	'llm.sort.code': 'Code',
	'llm.sort.priority': 'Priority',
	'llm.sort.created': 'Newest',
	'common.archive': 'Archive',
	'common.refresh': 'Refresh tools',
	'common.usedBy': 'Used by',
	'common.status': 'Status',
	'skills.title': 'Skills',
	'skills.description': 'Skill packs only carry instructions for the model; tool access still comes from the agent tool list. Upload a standard zip or author one here.',
	'skills.column.status': 'Status',
	'skills.field.code': 'Code',
	'skills.field.description': 'Description',
	'skills.field.allowedTools': 'Allowed tools',
	'skills.field.body': 'Instruction body',
	'skills.field.status': 'Status',
	'skills.field.enabled': 'Enabled',
	'skills.status.published': 'Published',
	'skills.status.draft': 'Draft',
	'skills.sort.default': 'Default',
	'skills.sort.name': 'Name',
	'skills.sort.code': 'Code',
	'skills.sort.created': 'Newest',
	'skills.example.name': 'e.g. pdf-invoice-extractor',
	'skills.example.status': 'e.g. keep it as draft until the body is reviewed',
	'skills.field.license': 'License',
	'skills.field.compatibility': 'Compatibility',
	'skills.field.runtimeProfile': 'Runtime profile',
	'skills.field.runtimeImage': 'Sandbox image',
	'skills.field.runtimeTimeoutMs': 'Script timeout (ms)',
	'skills.runtime.fast': 'fast (shared studio)',
	'skills.runtime.isolated': 'isolated (sandbox)',
	'skills.section.basic': 'Basic info',
	'skills.section.basicHint': 'The SKILL.md frontmatter: name, description and the optional license / compatibility fields.',
	'skills.section.body': 'SKILL.md body',
	'skills.section.bodyHint': 'The Markdown after the frontmatter. In progressive mode the model only sees the name and description until it calls skill_read.',
	'skills.section.capability': 'Capability declaration',
	'skills.section.capabilityHint': 'allowed-tools is a declaration from the spec and never grants permission by itself.',
	'skills.section.runtime': 'Runtime profile',
	'skills.section.runtimeHint': 'Where the scripts under scripts/ run. fast uses the shared studio runtime; isolated starts a sandbox.',
	'skills.section.status': 'Status',
	'skills.section.statusHint': 'Draft or disabled skills are not injected into prompts.',
	'skills.section.resources': 'Resource files',
	'skills.section.resourcesHint': 'Files under scripts/, references/ and assets/. The model reads them on demand with skill_resource.',
	'skills.help.description': 'What the skill does and when to use it. In progressive mode this is the text the model sees when picking a skill.',
	'skills.example.description': 'e.g. Extract tables from PDF invoices and fill the monthly report.',
	'skills.help.license': 'Optional license name, written to the SKILL.md frontmatter.',
	'skills.example.license': 'e.g. Apache-2.0',
	'skills.help.compatibility': 'Optional compatibility note, e.g. which environment the skill expects.',
	'skills.example.compatibility': 'e.g. Requires Python 3.12 and pandas',
	'skills.help.body': 'The instructions the model follows. Write the relative paths (references/..., scripts/...) explicitly: skill_read lists the bundled files, and skill_exec runs a scripts/ file by the same relative path written here.',
	'skills.example.body': 'e.g. 1. Read references/checklist.md first. 2. Run scripts/extract.py on the uploaded file.',
	'skills.help.allowedTools': 'The experimental allowed-tools field from the Agent Skills spec: space-separated tool patterns such as Bash(git:*) Read. It is a declaration only: the tools the model may call still come from the agent tool list.',
	'skills.example.allowedTools': 'e.g. Bash(git:*) Read',
	'skills.help.runtimeProfile': 'fast uses the shared studio runtime; isolated runs scripts in a sandbox (studio has to support it).',
	'skills.example.runtimeProfile': 'e.g. isolated when scripts install third-party packages',
	'skills.help.runtimeImage': 'Sandbox image, only meaningful for the isolated profile. Leave empty for the default image.',
	'skills.example.runtimeImage': 'e.g. ml-py311',
	'skills.help.runtimeTimeoutMs': 'How long a script may run, in milliseconds (1000 to 600000). Leave empty for the studio default.',
	'skills.example.runtimeTimeoutMs': 'e.g. 60000',
	'skills.help.status': 'Published skills can be bound to agents and injected into prompts; drafts stay out of prompts.',
	'skills.help.enabled': 'Disabled skills are skipped even when an agent binds them.',
	'skills.example.enabled': 'e.g. turn it off while the body is still being drafted',
	'skills.code.hint': 'The code is the name in SKILL.md and cannot change after creation.',
	'skills.origin.import': 'Imported',
	'skills.origin.manual': 'Manual',
	'skills.column.origin': 'Origin',
	'skills.resources.empty': 'No resource files yet.',
	'skills.resources.path': 'Path',
	'skills.resources.pathHelp': 'Relative path from the skill root. Only letters, digits, dot, underscore, dash and slash are allowed.',
	'skills.resources.pathExample': 'references/guide.md',
	'skills.resources.file': 'File',
	'skills.resources.upload': 'Upload resource',
	'skills.resources.text': 'text',
	'skills.resources.binary': 'binary',
	'skills.resources.deleteTitle': 'Delete resource {path}',
	'skills.resources.deleteDesc': 'The file is removed from the skill. A revision snapshot is kept so it can be rolled back.',
	'skills.confirm.archiveTitle': 'Archive skill {code}',
	'skills.confirm.archiveDesc': 'Archived skills are disabled and agents can no longer load them.',
	'skills.confirm.archiveLabel': 'Archive',
	'skills.confirm.discardTitle': 'Discard unsaved edits?',
	'skills.confirm.discardDesc': 'The edit form has unsaved changes; continuing drops them.',
	'skills.confirm.discardLabel': 'Continue',
	'toast.imported': 'Skill package imported',
	'skills.import.title': 'Upload a skill package (zip)',
	'skills.import.hint': 'Import a standard Agent Skills package: a folder named after the skill with SKILL.md inside, plus optional scripts/, references/ and assets/ directories.',
	'skills.import.structure': '<skill-name>/SKILL.md + scripts/ + references/ + assets/',
	'skills.import.selected': 'Selected: {name} ({size} bytes)',
	'skills.import.preview': 'Parse and preview',
	'skills.import.reparse': 'Parse again',
	'skills.import.confirm': 'Import skill',
	'skills.import.overwrite': 'Overwrite the existing skill',
	'skills.import.overwriteHint': 'The old body and resources are snapshotted first; resources are replaced as a whole.',
	'skills.import.conflict': 'A skill with this code already exists: v{version} {status}.',
	'skills.import.conflictArchived': 'An archived skill already uses this code. Overwriting restores it as a draft.',
	'skills.import.previewTitle': 'Package preview',
	'skills.import.bodyChars': 'Body: {count} chars',
	'skills.import.resources': 'Resources ({count})',
	'skills.import.noResources': 'The package has no resource files.',
	'skills.import.totalBytes': '{count} bytes in total',
	'skills.import.warnings': 'Risk notes',
	'skills.import.noWarnings': 'No risk notes detected.',
	'skills.import.draftNote': 'Imported skills start as draft and disabled. Review the body below, then publish and enable them.',
	'skills.import.fileField': 'Skill package (zip)',
	'skills.import.noFile': 'Choose a zip file first.',
	'err.invalid_skill_package': 'The skill package failed validation. Check the zip structure and the SKILL.md frontmatter, then try again.',
	'err.payload_too_large': 'The upload is larger than the allowed size.',
	'mcp.title': 'MCP servers',
	'mcp.description': 'Register MCP servers and refresh their tool catalog.',
	'mcp.column.transport': 'Transport',
	'mcp.column.tools': 'Tools',
	'mcp.field.code': 'Code',
	'mcp.field.name': 'Name',
	'mcp.field.transport': 'Transport',
	'mcp.field.url': 'URL',
	'mcp.field.command': 'Command',
	'mcp.field.args': 'Arguments',
	'mcp.help.url': 'Streamable HTTP endpoint for the http transport. Private and loopback addresses are rejected unless allow-listed.',
	'mcp.example.url': 'https://mcp.example.com/mcp',
	'mcp.help.command': 'Executable for the stdio transport. It must sit under MCP_ALLOWED_COMMAND_PREFIXES, otherwise registration is refused.',
	'mcp.example.command': '/usr/local/bin/python',
	'mcp.help.args': 'stdio only: one argument per line. Each line is passed to the command as a single argv item (no shell parsing).',
	'mcp.example.args': 'scripts/e2e_mcp_server.py',
	'mcp.field.timeout': 'Timeout (seconds)',
	'mcp.field.enabled': 'Enabled',
	'mcp.transport.stdio': 'stdio',
	'mcp.transport.http': 'HTTP',
	'mcp.sort.default': 'Default',
	'mcp.sort.name': 'Name',
	'mcp.sort.code': 'Code',
	'mcp.sort.created': 'Newest',
	'common.back': 'Back',
	'workflows.title': 'Workflows',
	'workflows.canvas.title': 'Workflow canvas',
	'oauth.title': 'OAuth providers',
	'oauth.description': 'Configure each OIDC provider once, then decide who may sign in with it. Client secrets are write-only.',
	'oauth.column.issuer': 'Issuer',
	'oauth.column.loginScopes': 'Login scopes',
	'oauth.column.roleSync': 'Role sync',
	'oauth.column.state': 'State',
	'oauth.field.code': 'Provider code',
	'oauth.field.displayName': 'Display name',
	'oauth.field.issuer': 'Issuer',
	'oauth.field.clientId': 'Client ID',
	'oauth.field.clientSecret': 'Client secret',
	'oauth.field.discoveryUrl': 'Discovery URL',
	'oauth.field.authorizationEndpoint': 'Authorization endpoint',
	'oauth.field.tokenEndpoint': 'Token endpoint',
	'oauth.field.jwksUri': 'JWKS URI',
	'oauth.field.tokenAuthMethod': 'Token auth method',
	'oauth.field.scopes': 'Scopes',
	'oauth.field.usernameClaim': 'Username claim',
	'oauth.field.roleClaim': 'Role claim',
	'oauth.field.roleSyncMaxAge': 'Role sync max age (seconds)',
	'oauth.field.clientLogin': 'Client login',
	'oauth.field.adminLogin': 'Admin login',
	'oauth.field.roleClaimRequired': 'Role claim required',
	'oauth.field.autoCreate': 'Auto create client users',
	'oauth.field.enabled': 'Provider enabled',
	'oauth.secret.configured': 'Secret configured',
	'oauth.secret.missing': 'No client secret',
	'oauth.secret.hint': 'Write-only: leave blank to keep the current secret.',
	'oauth.secret.clear': 'Clear the stored secret',
	'oauth.tokenAuth.basic': 'Client secret basic',
	'oauth.tokenAuth.post': 'Client secret post',
	'workflows.description': 'Workflow graphs are edited on the canvas; this page manages their metadata.',
	'workflows.column.nodes': 'Nodes',
	'workflows.field.code': 'Code',
	'workflows.field.name': 'Name',
	'workflows.field.description': 'Description',
	'workflows.field.agent': 'Initial agent',
	'workflows.field.template': 'Workflow template',
	'workflows.template.hint': 'Templates create a multi-node starting graph; every node can be edited on the canvas afterwards.',
	'workflows.field.enabled': 'Enabled',
	'workflows.sort.default': 'Default',
	'workflows.sort.name': 'Name',
	'workflows.sort.code': 'Code',
	'common.search': 'Search',
	'common.sort': 'Sort by',
	'common.apply': 'Apply',
	'common.prev': 'Previous',
	'common.next': 'Next',
	'common.total': '{count} items',
	'common.actions': 'Actions',
	'common.enabled': 'Enabled',
	'common.disabled': 'Disabled',
	'common.code': 'Code',
	'common.name': 'Name',
	'common.model': 'Model',
	'common.created': 'Created',
	'common.empty': 'Nothing configured yet.',
	'common.save': 'Save changes',
	'common.cancel': 'Cancel',
	'common.create': 'Create',
	'common.edit': 'Edit',
	'common.delete': 'Delete',
	'common.confirmDelete': 'Delete this item?',
	'toast.saved': 'Saved',
	'toast.created': 'Created',
	'toast.deleted': 'Deleted',
	'toast.toggled': 'Status updated',
	'toast.actionFailed': 'Action failed',
	'err.unauthorized': 'Please sign in to the admin console first.',
	'err.invalid_origin': 'The request origin is invalid.',
	'err.invalid_csrf': 'Your session expired or failed verification. Reload and try again.',
	'err.not_found': 'This record is unavailable or you lack permission to see it.',
	'err.invalid_json': 'The request body is not valid JSON.',
	'err.invalid_input': 'The submitted values are invalid. Check the highlighted fields.',
	'err.duplicate': 'A record with this code already exists. Pick a different code.',
	'err.missing': 'A required field is missing.',
	'err.forbidden': 'You do not have permission for this action.',
	'err.in_use': 'This resource is still referenced and cannot be removed.',
	'err.agent_in_use': 'This agent is bound by a workflow or another agent and cannot be deleted.',
	'err.endpoint_in_use': 'This model configuration is still used by agents.',
	'err.tool_in_use': 'This tool is still referenced and cannot be removed.',
	'err.mcp_tools_in_use': 'This MCP server still provides tools that are in use.',
	'err.tool_unavailable': 'The tool is currently unavailable.',
	'err.workflow_in_use': 'This workflow is set as an agent’s orchestration and cannot be removed.',
	'err.required': 'This field is required.',
	'err.base_url_required': 'Enter the base URL first.',
	'err.llm_endpoint_required': 'Configure an enabled model configuration first.',
	'err.agent_not_enabled': 'Select an enabled agent.',
	'err.template_not_found': 'Select a valid workflow template.',
	'err.invalid_definition': 'The workflow definition is invalid.',
	'err.critical_page_locked': 'Critical pages cannot be fully turned off.',
	'err.invalid_type': 'Provide an array of permission values.',
	'err.invalid_value': 'The value is not valid.',
	'err.url_required': 'Enter the HTTP URL for this server.',
	'err.command_required': 'Enter the stdio command for this server.',
	'err.timeout_invalid': 'Timeout must be a whole number.',
	'err.stdio_start_failed': 'The stdio command could not be started.',
	'err.http_url_invalid': 'The HTTP URL could not be validated.',
	'err.connection_invalid': 'The connection could not be validated.',
	'err.invalid_llm_endpoint': 'Select an enabled LLM connection.',
	'err.llm_model_required': 'This connection has no default model; enter one.',
	'err.invalid_skill_binding': 'One or more selected skills no longer exist.',
	'err.invalid_tool_binding': 'One or more selected tools are disabled or unavailable. Refresh and pick again.',
	'err.invalid_response_format': 'Choose either plain text or JSON.',
	'err.invalid_response_schema': 'The JSON Schema must be a valid JSON Schema object.',
	'err.invalid_workflow_binding': 'Select an existing workflow as the orchestrator.',
	'err.operation_failed': 'The action failed. Please try again.',
	'err.invalid_generic': 'The request was rejected ({code}).',
	'err.string_too_short': 'This value is too short.',
	'err.string_too_long': 'This value is too long.',
	'err.too_short': 'This value has too few items.',
	'err.too_long': 'This value has too many items.',
	'err.int_parsing': 'Enter a whole number.',
	'err.bool_parsing': 'Enter true or false.',
	'agents.title': 'Agents',
	'agents.description':
		'Each agent picks a configured model configuration and binds skills and tools explicitly.',
	'agents.column.endpoint': 'Model configuration',
	'agents.column.response': 'Output',
	'agents.column.workflow': 'Orchestration workflow',
	'agents.field.code': 'Code',
	'agents.field.name': 'Name',
	'agents.field.description': 'Description',
	'agents.field.systemPrompt': 'System prompt',
	'agents.field.model': 'Model',
	'agents.field.temperature': 'Temperature',
	'agents.field.maxTokens': 'Max tokens',
	'agents.field.maxToolRounds': 'Max tool rounds',
	'agents.field.skillMode': 'Skill loading',
	'agents.maxToolRounds.hint': 'Number of model calls per node; leave empty to use the global default.',
	'agents.skillMode.progressive': 'Progressive (catalog, load on demand)',
	'agents.skillMode.eager': 'Eager (full text injected)',
	'agents.skillMode.hint': 'Progressive injects skill names and descriptions first; the model calls skill_read when needed.',
	'agents.field.endpoint': 'Model configuration',
	'agents.field.tools': 'Tools',
	'agents.field.skills': 'Skills',
	'agents.field.responseFormat': 'Output format',
	'agents.field.responseSchema': 'JSON schema',
	'agents.field.workflow': 'Orchestration workflow',
	'agents.field.enabled': 'Enabled',
	'agents.responseFormat.text': 'Plain text',
	'agents.responseFormat.json': 'JSON',
	'agents.responseSchema.hint': 'Leave blank for any JSON value.',
	'agents.workflow.none': 'No orchestration workflow',
	'agents.workflow.hint':
		'An agent runs its bound workflow when used as a conversation entry. A workflow node can still reference the agent by code.',
	'agents.sort.default': 'Default',
	'agents.sort.name': 'Name',
	'agents.sort.code': 'Code',
	'agents.sort.created': 'Newest',

	'common.reset': 'Reset',
	'common.undo': 'Undo delete',
	'common.unsaved': 'Unsaved changes',
	'common.resetPassword': 'Reset password',
	'common.scope': 'Scope',
	'common.permissions': 'Permissions',
	'common.recommended': 'Recommended',
	'common.description': 'Description',
	'common.parents': 'Inherits',
	'common.members': 'Members',
	'common.references': 'References',
	'common.builtin': 'Built-in',
	'common.claim': 'Claim',
	'common.externalValue': 'External value',
	'common.role': 'Role',
	'common.provider': 'Provider',
	'common.advanced': 'Advanced settings',
	'common.autoGenerated': 'Leave empty to generate automatically',
	'agents.endpoint.none': 'No enabled model configuration yet — create one on the Model configurations page first.',
	'agents.model.autoHint': 'Leave empty to use the configuration default model',
	'skills.field.name': 'Skill name',
	'skills.field.nameHint': 'Also used as the skill code (lowercased, letters/digits/dashes).',
	'workflows.field.nameHint': 'Leave empty to use the generated code',
	'common.deleteHint': 'Confirm deleting this record?',
	'access.workspace.title': 'Access control',
	'access.workspace.description':
		'One role × permission tree: grant permissions to roles and configure what every page and component requires.',
	'access.workspace.tab.roles': 'Role permissions',
	'access.workspace.tab.bindings': 'Page requirements',
	'access.workspace.critical': 'critical',
	'access.workspace.otherPermissions': 'Other permissions',
	'access.workspace.roles.heading': 'Roles',
	'access.workspace.roles.search': 'Search role code',
	'access.workspace.roles.create': 'New role',
	'access.workspace.roles.code': 'Role code',
	'access.workspace.roles.createSubmit': 'Create',
	'access.workspace.roles.copyFrom': 'Copy permissions from',
	'access.workspace.roles.members': '{count} member(s)',
	'access.workspace.roles.mappings': '{count} mapping(s)',
	'access.workspace.editor.select': 'Pick a role on the left to configure its permissions.',
	'access.workspace.editor.permissions': 'Permissions',
	'access.workspace.editor.selected': '{count} permission(s) granted',
	'access.workspace.editor.save': 'Save permissions',
	'access.workspace.editor.inheritance': 'Inheritance',
	'access.workspace.editor.saveInheritance': 'Save inheritance',
	'access.workspace.editor.delete': 'Delete role',
	'access.workspace.editor.locked':
		'Kept as-is because the current administrator cannot edit them: {permissions}',
	'access.workspace.editor.noParents': 'No other role to inherit from',
	'access.workspace.bindings.scope': 'Scope',
	'access.workspace.bindings.hint':
		'Tick the permissions a page or component requires. Clearing every permission means the node requires none.',
	'access.workspace.bindings.save': 'Save requirements',
	'access.workspace.bindings.selected': '{count} binding(s) selected',
	'access.mappings.title': 'OAuth role mappings',
	'access.mappings.description': 'Map external IdP role values onto Casbin roles.',
	'access.mappings.column.provider': 'Provider',
	'access.mappings.column.claim': 'Claim',
	'access.mappings.column.externalValue': 'External value',
	'access.mappings.column.role': 'Role',
	'access.mappings.field.provider': 'Provider',
	'access.mappings.field.claim': 'Claim',
	'access.mappings.field.externalValue': 'External value',
	'access.mappings.field.role': 'Role',
	'platformAdmins.title': 'Platform super admins',
	'platformAdmins.description': 'Only the owner account can manage platform super admins.',
	'platformAdmins.column.username': 'Username',
	'platformAdmins.column.contact': 'Contact',
	'platformAdmins.column.status': 'Status',
	'platformAdmins.field.username': 'Username',
	'platformAdmins.field.email': 'Email',
	'platformAdmins.field.phone': 'Phone',
	'platformAdmins.create': 'Create super admin',
	'platformAdmins.protected': 'The owner account cannot be deleted.',
	'platformAdmins.resetDone': 'A new password has been sent to the registered channel.',
	'preferences.title': 'Appearance',
	'preferences.description': 'Theme, colour mode and density are stored per administrator.',
	'preferences.field.theme': 'Theme',
	'preferences.field.colorMode': 'Colour mode',
	'preferences.field.density': 'Density',
	'preferences.theme.fluent': 'Fluent',
	'preferences.theme.cloudscape': 'Cloudscape',
	'preferences.theme.material': 'Material',
	'preferences.colorMode.light': 'Light',
	'preferences.colorMode.dark': 'Dark',
	'preferences.colorMode.system': 'Follow system',
	'preferences.density.comfortable': 'Comfortable',
	'preferences.density.compact': 'Compact',
	'preferences.previewHint': 'Changes preview and save automatically; no need to press Save.',
	'preferences.saving': 'Saving…',
	'preferences.themeHint.fluent': 'Fluent — Windows 11 look: cool blue-grey, soft corners.',
	'preferences.themeHint.cloudscape': 'Cloudscape — AWS console look: neutral grey, crisp corners.',
	'preferences.themeHint.material': 'Material — Material 3 look: lavender tint, round corners.',
	'audit.title': 'Tool audit',
	'audit.description': 'Every tool execution is recorded with its outcome.',
	'audit.column.tool': 'Tool',
	'audit.column.run': 'Run',
	'audit.column.source': 'Source',
	'audit.column.result': 'Result',
	'audit.column.duration': 'Duration',
	'audit.column.time': 'Time',
	'audit.field.runId': 'Run ID',
	'audit.field.toolName': 'Tool name',
	'audit.field.source': 'Source',
	'audit.field.result': 'Result',
	'audit.result.ok': 'Succeeded',
	'audit.result.failed': 'Failed',
	'audit.source.builtin': 'Built-in',
	'audit.source.skill': 'Skill',
	'audit.source.mcp': 'MCP',
	'audit.source.studio': 'Studio',
	'llm.preset.label': 'Provider preset',
	'llm.preset.placeholder': 'Choose a preset to fill code, name and base URL',
	'llm.preset.hint': 'Choosing a preset fills the code, name and base URL only — never the API key or the model.',
	'llm.probe.models': 'Fetch models',
	'llm.probe.test': 'Test connection',
	'llm.probe.busy': 'Probing…',
	'llm.probe.modelsFound': '{count} model(s) found',
	'llm.probe.passed': 'Passed · {latency} ms · {model}',
	'llm.probe.limited': 'Reachable, chat limited · {reason}',
	'llm.probe.failed': 'Failed · {reason}',
	'llm.probe.error.http': 'The endpoint returned HTTP {status}.',
	'llm.probe.error.http_400': 'The endpoint rejected the request. Check the model name.',
	'llm.probe.error.http_401': 'The API key was rejected. Check the key and its account.',
	'llm.probe.error.http_402': 'The account has no remaining credit for this endpoint.',
	'llm.probe.error.http_403': 'The endpoint refused the request. The key may lack a scope.',
	'llm.probe.error.http_404': 'The path was not found. Check the base URL.',
	'llm.probe.error.http_408': 'The endpoint timed out.',
	'llm.probe.error.http_429': 'The endpoint is rate limiting this key. Try again later.',
	'llm.probe.error.http_500': 'The endpoint returned a server error.',
	'llm.probe.error.http_502': 'The upstream gateway returned an invalid response.',
	'llm.probe.error.http_503': 'The endpoint is temporarily unavailable.',
	'llm.probe.error.http_504': 'The upstream gateway timed out.',
	'llm.probe.error.network': 'Could not reach the endpoint. Check the base URL and network.',
	'llm.probe.error.invalid_response': 'The endpoint returned an unparsable response.',
	'llm.probe.error.no_models': 'The endpoint returned no models.',
	'llm.probe.error.model_required': 'Fill in a model name first.',
	'llm.probe.error.invalid_base_url': 'The base URL is not a valid http(s) URL.',
	'llm.probe.error.unknown': 'The probe failed.',

	'common.help': 'Field help',
	'common.select': 'Select…',
	'common.selectedCount': '{count} selected',
	'common.noMatch': 'No matching options',
	'common.remove': 'Remove',
	'common.unavailableValue': 'Currently unavailable — remove it or enable it first',
	'agents.section.basic': 'Basics',
	'agents.section.basicHint': 'Who this agent is. The code is generated from the name automatically.',
	'agents.section.prompt': 'System prompt',
	'agents.section.promptHint': 'Instructions the model always sees first: role, tone and boundaries.',
	'agents.section.model': 'Model and parameters',
	'agents.section.modelHint': 'Which model to call and how freely it may answer.',
	'agents.section.capabilities': 'Capabilities',
	'agents.section.capabilitiesHint': 'What this agent can do: an orchestration workflow, skills and tools. Pick from what already exists.',
	'agents.section.output': 'Output',
	'agents.section.outputHint': 'The shape of the reply returned to callers.',
	'agents.section.runtime': 'Status',
	'agents.section.runtimeHint': 'Whether new conversations may use this agent.',
	'agents.help.name': 'Display name shown in the admin table and the console.',
	'agents.example.name': 'e.g. Order lookup assistant',
	'agents.help.description': 'A short note for administrators. It is not sent to the model.',
	'agents.example.description': 'e.g. Answers questions about orders and shipments.',
	'agents.help.systemPrompt': 'The role, tone and limits of this agent. It is sent at the start of every conversation.',
	'agents.example.systemPrompt': 'e.g. You are a support assistant for an online store. Answer in the user\\\'s language and never invent order details.',
	'agents.help.endpoint': 'Which model configuration this agent calls. Manage them on the Model configurations page.',
	'agents.example.endpoint': 'e.g. MiniMax M3.1 Flash (MiniMax-M3.1-Flash)',
	'agents.help.model': 'Model ID to use. Leave empty to inherit the default model of the selected model configuration.',
	'agents.example.model': 'e.g. MiniMax-M3.1-Flash',
	'agents.help.temperature': 'Randomness of replies. Lower is steadier, higher is more creative; 0.7 is a common starting point.',
	'agents.example.temperature': 'e.g. 0.2 for factual answers, 0.7 for chat',
	'agents.help.maxTokens': 'Upper bound on the length of a single model reply, in tokens.',
	'agents.example.maxTokens': 'e.g. 2048',
	'agents.help.maxToolRounds': 'How many times a node may call the model when tools are involved. Leave empty to use the global default.',
	'agents.example.maxToolRounds': 'e.g. 6',
	'agents.help.skillMode': 'Progressive lists skill names and descriptions first and loads the full text on demand; eager injects every skill text up front.',
	'agents.example.skillMode': 'e.g. Progressive when there are many skills',
	'agents.help.skills': 'Skills this agent may use. Only enabled and published skills can be picked; manage them on the Skills page.',
	'agents.example.skills': 'e.g. web-search, data-analysis',
	'agents.help.tools': 'Tools this agent may call. Only tools enabled on the Tool configuration page can be picked; built-in and MCP tools are listed together.',
	'agents.example.tools': 'e.g. calc, now, mcp__weather__forecast',
	'agents.help.workflow': 'Orchestration workflow executed when this agent is the conversation entry. A workflow node can still reference the agent by code.',
	'agents.example.workflow': 'e.g. Customer support flow',
	'agents.help.responseFormat': 'Plain text returns free-form replies; JSON asks the model to answer with a JSON value.',
	'agents.example.responseFormat': 'e.g. JSON when downstream code parses the reply',
	'agents.help.responseSchema': 'Optional JSON Schema for the reply structure. Leave empty to accept any JSON; only used when the output format is JSON.',
	'agents.example.responseSchema': '{"type":"object","properties":{"answer":{"type":"string"}},"required":["answer"]}',
	'agents.help.enabled': 'Disabled agents are skipped when choosing an entry for new conversations; existing references stay intact.',
	'agents.example.enabled': 'e.g. turn it off while the prompt is still a draft',
	'agents.code.auto': 'The agent code is generated from the name (e.g. order-assistant) and stays fixed after creation.',
	'agents.tool.groupBuiltin': 'Built-in tools',
	'agents.tool.groupStudio': 'Studio code execution',
	'agents.tool.groupMcp': 'MCP tools',
	'agents.tool.disabledBadge': 'Disabled for agents',
	'agents.tool.serverDisabledBadge': 'MCP server disabled',
	'agents.tool.studioUnavailableBadge': 'Studio unavailable',
	'agents.skill.disabledBadge': 'Disabled',
	'agents.skill.draftBadge': 'Draft',
	'agents.link.tools': 'Manage tools on the Tool configuration page',
	'agents.link.skills': 'Manage skills on the Skills page',
	'agents.skills.empty': 'No skills yet.',
	'agents.tools.empty': 'No tools in the catalog yet.',
	'tools.title': 'Tool configuration',
	'tools.description': 'Choose which tools agents may use. Tools themselves come from the built-in registry, studio code execution and MCP server catalogs; this page only switches whether agents can select them.',
	'tools.summary': '{enabled} of {total} tools available to agents',
	'tools.filter.placeholder': 'Filter tools by name or description',
	'tools.group.builtin': 'Built-in tools',
	'tools.group.studio': 'Studio code execution',
	'tools.group.mcp': 'MCP tools',
	'tools.column.tool': 'Tool',
	'tools.column.source': 'Source',
	'tools.column.availability': 'Available to agents',
	'tools.column.usedBy': 'Used by agents',
	'tools.source.builtin': 'Built-in',
	'tools.source.studio': 'Studio',
	'tools.source.mcpServer': 'MCP · {server}',
	'tools.state.available': 'Available',
	'tools.state.disabled': 'Disabled',
	'tools.state.serverDisabled': 'MCP server disabled',
	'tools.state.studioUnavailable': 'Studio unavailable',
	'tools.action.enable': 'Enable',
	'tools.action.disable': 'Disable',
	'tools.action.enableBlocked': 'Enable the MCP server on the MCP servers page first',
	'tools.action.enableBlockedStudio': 'Studio is not ready (not configured or unreachable)',
	'tools.inUseHint': 'Referenced by agents; remove the binding from those agents before disabling.',
	'tools.params.none': 'No parameters',
	'tools.params.count': '{count} parameters',
	'tools.params.toggle': 'View parameter schema',
	'tools.mcp.empty': 'No MCP tools discovered yet. Add or refresh a server on the MCP servers page.',
	'tools.link.mcp': 'Go to MCP servers',
	'tools.studio.hint': 'These tools run code in the sandboxed studio container: model-written code never executes inside the main service. They are selectable only while studio is ready.',
	'tools.studio.unavailable': 'Studio is not ready (not configured or unreachable). The tools below are listed but cannot be enabled or bound to agents right now.',
	'tools.help.availability': 'When a tool is disabled here, agents cannot select it any more and saving an agent that still binds it fails.',
	'tools.noMatch': 'No tools match the current filter.',
};

const ZH_CN: Record<MessageKey, string> = {
	'app.title': 'web_agent',
	'login.title': '登录管理后台',
	'login.eyebrow': 'WEB_AGENT CLOUD',
	'login.lead': '管理平台配置、访问策略与运行操作。',
	'login.identityHeading': '管理员身份',
	'login.identityHint': '使用账号身份登录，角色由 OAuth claims 同步。',
	'login.usePassword': '使用用户名和密码',
	'login.username': '用户名',
	'login.password': '密码',
	'login.signIn': '登录',
	'login.resetPassword': '重置密码',
	'login.resetHint': '输入用户名，我们会把新密码发送到账户登记的渠道。',
	'login.sendNewPassword': '发送新密码',
	'login.backToSignIn': '返回登录',
	'login.noProviders': '尚未配置 OAuth 登录供应商。',
	'login.error.invalidCredentials': '用户名或密码不正确。',
	'login.error.locked': '账号已被临时锁定，请稍后再试。',
	'login.error.rateLimited': '登录尝试过于频繁，请稍后再试。',
	'login.error.invalidOrigin': '请求来源不在允许范围内。',
	'login.error.providerNotFound': '所选登录供应商尚未配置或已停用。',
	'login.error.provider': '身份提供方未能完成登录。',
	'login.error.sessionExpired': '登录会话不完整或已过期，请重新登录。',
	'login.error.forbidden': '该身份无权进入管理后台。',
	'login.error.generic': '登录失败，请重试。',
	'login.notice.passwordSent': '如果账号存在，新密码已经发送。',
	'error.title': '页面出错',
	'error.description': '管理后台无法完成本次请求。',
	'error.notFound': '请求的页面不存在。',
	'error.unauthorized': '请先登录后继续。',
	'error.forbidden': '你没有权限查看该页面。',
	'error.generic': '发生了未预期的错误。',
	'error.signIn': '返回登录',
	'error.home': '返回概览',
	'nav.group.overview': '概览',
	'nav.group.access': '访问控制',
	'nav.group.resources': '资源',
	'nav.group.security': '安全',
	'nav.group.settings': '设置',
	'nav.group.operations': '运维',
	'nav.overview': '概览',
	'nav.access': '权限管理',
	'nav.access.mappings': 'OAuth 角色映射',
	'nav.workflows': '工作流',
	'nav.agents': '智能体',
	'nav.skills': '技能',
	'nav.mcp': 'MCP 服务器',
	'nav.llm': '模型配置',
	'nav.oauth': 'OAuth 身份提供方',
	'nav.platformAdmins': '平台超级管理员',
	'nav.preferences': '偏好设置',
	'nav.audit': '工具审计',
	'nav.tools': '工具配置',
	'shell.language': '语言',
	'shell.signOut': '退出登录',
	'dashboard.title': '概览',
	'dashboard.platformOverview': '平台概览',
	'dashboard.conversations': '会话',
	'dashboard.runs': '运行',
	'dashboard.activeAdmins': '活跃 OAuth 管理员',
	'dashboard.platformAdmins': '平台管理员',
	'dashboard.quickActions': '快捷操作',
	'dashboard.empty': '管理员账号有效，但当前界面策略隐藏了全部概览组件。',
	'llm.title': '模型配置',
	'llm.description': 'OpenAI 兼容模型配置。请求失败时按优先级切到下一个启用的配置。',
	'llm.column.baseUrl': '接口地址',
	'llm.column.priority': '优先级',
	'llm.column.boundAgents': '引用它的智能体',
	'llm.field.code': '编码',
	'llm.field.name': '名称',
	'llm.field.baseUrl': '接口地址',
	'llm.field.model': '默认模型',
	'llm.field.model.hint': '点击「获取模型列表」后可从返回的模型里选择，也可以手动填写模型名。',
	'llm.field.model.listHint': '已获取 {count} 个模型，可直接选择作为默认模型。',
	'llm.field.model.manual': '手动输入',
	'llm.field.model.fromList': '从列表选择',
	'llm.field.model.placeholder': '请选择模型',
	'llm.field.model.currentOption': '{model}（当前）',
	'llm.field.apiKey': 'API Key',
	'llm.field.priority': '优先级',
	'llm.field.enabled': '启用',
	'llm.apiKey.hint': '留空表示沿用已存的 Key。',
	'llm.sort.default': '默认',
	'llm.sort.name': '名称',
	'llm.sort.code': '编码',
	'llm.sort.priority': '优先级',
	'llm.sort.created': '最新',
	'common.archive': '归档',
	'common.refresh': '刷新工具目录',
	'common.usedBy': '被引用',
	'common.status': '状态',
	'skills.title': '技能',
	'skills.description': '技能包只给模型提供指令正文，工具权限仍然只看智能体勾选的工具清单。可以上传标准 zip，也可以手工创建。',
	'skills.column.status': '状态',
	'skills.field.code': '编码',
	'skills.field.description': '描述',
	'skills.field.allowedTools': '允许的工具',
	'skills.field.body': '指令正文',
	'skills.field.status': '状态',
	'skills.field.enabled': '启用',
	'skills.status.published': '已发布',
	'skills.status.draft': '草稿',
	'skills.sort.default': '默认',
	'skills.sort.name': '名称',
	'skills.sort.code': '编码',
	'skills.sort.created': '最新',
	'skills.example.name': '例：pdf-invoice-extractor',
	'skills.example.status': '例：正文还没复核前先存草稿',
	'skills.field.license': '许可证',
	'skills.field.compatibility': '兼容性',
	'skills.field.runtimeProfile': '运行档',
	'skills.field.runtimeImage': '沙箱镜像',
	'skills.field.runtimeTimeoutMs': '脚本超时（毫秒）',
	'skills.runtime.fast': 'fast（共享 studio）',
	'skills.runtime.isolated': 'isolated（强隔离沙箱）',
	'skills.section.basic': '基本信息',
	'skills.section.basicHint': 'SKILL.md 的 frontmatter：名称、描述，以及可选的 license / compatibility。',
	'skills.section.body': '指令正文',
	'skills.section.bodyHint': 'frontmatter 之后的 Markdown。渐进模式下模型先只看到名称与描述，需要时再调用 skill_read 读正文。',
	'skills.section.capability': '能力声明',
	'skills.section.capabilityHint': 'allowed-tools 是规范里的声明字段，本身不授予任何权限。',
	'skills.section.runtime': '运行档',
	'skills.section.runtimeHint': 'scripts/ 下的脚本在哪里执行：fast 用共享 studio，isolated 走沙箱。',
	'skills.section.status': '状态',
	'skills.section.statusHint': '草稿或停用的技能不会注入提示词。',
	'skills.section.resources': '资源文件',
	'skills.section.resourcesHint': 'scripts/、references/、assets/ 下的文件，模型需要时用 skill_resource 按需读取。',
	'skills.help.description': '这个技能做什么、什么时候用。渐进模式下模型挑技能时看到的就是这段文字。',
	'skills.example.description': '例：从 PDF 发票里提取表格，并填进月度报表。',
	'skills.help.license': '可选的许可证名称，会写进 SKILL.md 的 frontmatter。',
	'skills.example.license': '例：Apache-2.0',
	'skills.help.compatibility': '可选的兼容性说明，例如这个技能需要什么运行环境。',
	'skills.example.compatibility': '例：需要 Python 3.12 与 pandas',
	'skills.help.body': '模型照着做的说明。把相对路径写清楚（references/…、scripts/…）：skill_read 会列出随包资源清单，skill_exec 按正文里写的同一个相对路径执行 scripts/ 下的脚本。',
	'skills.example.body': '例：1. 先读 references/checklist.md；2. 对上传的文件运行 scripts/extract.py。',
	'skills.help.allowedTools': 'Agent Skills 规范里实验性的 allowed-tools 字段：空格分隔的工具模式，如 Bash(git:*) Read。它只是声明，模型能调用的工具仍由智能体绑定的工具决定。',
	'skills.example.allowedTools': '例：Bash(git:*) Read',
	'skills.help.runtimeProfile': 'fast 用共享 studio 运行时；isolated 会为脚本起沙箱（需要 studio 支持）。',
	'skills.example.runtimeProfile': '例：脚本要装第三方依赖时选 isolated',
	'skills.help.runtimeImage': '沙箱镜像，只在 isolated 档有意义；留空用默认镜像。',
	'skills.example.runtimeImage': '例：ml-py311',
	'skills.help.runtimeTimeoutMs': '脚本最长能跑多久，单位毫秒（1000–600000）；留空用 studio 默认值。',
	'skills.example.runtimeTimeoutMs': '例：60000',
	'skills.help.status': '已发布的技能才能绑定到智能体并注入提示词；草稿不参与注入。',
	'skills.help.enabled': '停用的技能即使被绑定也不会生效。',
	'skills.example.enabled': '例：正文还没写完时先停用',
	'skills.code.hint': '编码就是 SKILL.md 的 name，创建后不能改。',
	'skills.origin.import': '导入',
	'skills.origin.manual': '手工创建',
	'skills.column.origin': '来源',
	'skills.resources.empty': '还没有资源文件。',
	'skills.resources.path': '路径',
	'skills.resources.pathHelp': '相对技能根目录的路径；只能用字母、数字、点、下划线、连字符与斜杠。',
	'skills.resources.pathExample': 'references/guide.md',
	'skills.resources.file': '文件',
	'skills.resources.upload': '上传资源',
	'skills.resources.text': '文本',
	'skills.resources.binary': '二进制',
	'skills.resources.deleteTitle': '删除资源 {path}',
	'skills.resources.deleteDesc': '该文件会从技能里移除；会保留一条修订快照供回滚。',
	'skills.confirm.archiveTitle': '归档技能 {code}',
	'skills.confirm.archiveDesc': '归档后技能停用，已引用它的智能体将无法加载该技能。',
	'skills.confirm.archiveLabel': '归档',
	'skills.confirm.discardTitle': '丢弃未保存的编辑？',
	'skills.confirm.discardDesc': '当前编辑表单里有未保存的修改，继续这个操作会把它们丢弃。',
	'skills.confirm.discardLabel': '继续',
	'toast.imported': '技能包已导入',
	'skills.import.title': '上传技能包（zip）',
	'skills.import.hint': '上传标准的 Agent Skills 技能包：一个以技能名命名的目录，里面有 SKILL.md，以及可选的 scripts/、references/、assets/。',
	'skills.import.structure': '<技能名>/SKILL.md + scripts/ + references/ + assets/',
	'skills.import.selected': '已选：{name}（{size} 字节）',
	'skills.import.preview': '解析并预览',
	'skills.import.reparse': '重新解析',
	'skills.import.confirm': '导入技能',
	'skills.import.overwrite': '覆盖已有的同名技能',
	'skills.import.overwriteHint': '覆盖前会先给旧内容留修订快照，资源整体替换。',
	'skills.import.conflict': '已存在同编码的技能：v{version} {status}。',
	'skills.import.conflictArchived': '同编码的技能已被归档；覆盖导入会把它恢复成草稿。',
	'skills.import.previewTitle': '包内容预览',
	'skills.import.bodyChars': '正文：{count} 字符',
	'skills.import.resources': '资源（{count}）',
	'skills.import.noResources': '包里没有资源文件。',
	'skills.import.totalBytes': '共 {count} 字节',
	'skills.import.warnings': '风险提示',
	'skills.import.noWarnings': '没有检测到风险提示。',
	'skills.import.draftNote': '导入的技能默认是草稿 + 停用：先在下面看过正文，再发布并启用。',
	'skills.import.fileField': '技能包（zip）',
	'skills.import.noFile': '请先选择一个 zip 文件。',
	'err.invalid_skill_package': '技能包未通过校验：请检查 zip 结构与 SKILL.md 的 frontmatter 后重试。',
	'err.payload_too_large': '上传内容超过允许的大小上限。',
	'mcp.title': 'MCP 服务器',
	'mcp.description': '注册 MCP 服务器并刷新它的工具目录。',
	'mcp.column.transport': '传输方式',
	'mcp.column.tools': '工具',
	'mcp.field.code': '编码',
	'mcp.field.name': '名称',
	'mcp.field.transport': '传输方式',
	'mcp.field.url': '地址',
	'mcp.field.command': '命令',
	'mcp.field.args': '启动参数',
	'mcp.help.url': 'http 传输的 Streamable HTTP 端点；内网与回环地址默认拒绝，需加入白名单。',
	'mcp.example.url': 'https://mcp.example.com/mcp',
	'mcp.help.command': 'stdio 传输的可执行文件路径，必须落在 MCP_ALLOWED_COMMAND_PREFIXES 白名单内，否则拒绝注册。',
	'mcp.example.command': '/usr/local/bin/python',
	'mcp.help.args': '仅 stdio 传输使用：每行一个参数，逐行作为 argv 传给启动命令（不经过 shell 解析）。',
	'mcp.example.args': 'scripts/e2e_mcp_server.py',
	'mcp.field.timeout': '超时（秒）',
	'mcp.field.enabled': '启用',
	'mcp.transport.stdio': 'stdio',
	'mcp.transport.http': 'HTTP',
	'mcp.sort.default': '默认',
	'mcp.sort.name': '名称',
	'mcp.sort.code': '编码',
	'mcp.sort.created': '最新',
	'common.back': '返回',
	'workflows.title': '工作流',
	'workflows.canvas.title': '工作流画布',
	'oauth.title': 'OAuth 身份提供方',
	'oauth.description': '每个 OIDC 提供方只配一次，再决定谁能用它登录。客户端密钥只写不回显。',
	'oauth.column.issuer': 'Issuer',
	'oauth.column.loginScopes': '登录范围',
	'oauth.column.roleSync': '角色同步',
	'oauth.column.state': '状态',
	'oauth.field.code': '提供方编码',
	'oauth.field.displayName': '显示名称',
	'oauth.field.issuer': 'Issuer',
	'oauth.field.clientId': '客户端 ID',
	'oauth.field.clientSecret': '客户端密钥',
	'oauth.field.discoveryUrl': '发现地址',
	'oauth.field.authorizationEndpoint': '授权端点',
	'oauth.field.tokenEndpoint': '令牌端点',
	'oauth.field.jwksUri': 'JWKS 地址',
	'oauth.field.tokenAuthMethod': '令牌认证方式',
	'oauth.field.scopes': '授权范围',
	'oauth.field.usernameClaim': '用户名声明字段',
	'oauth.field.roleClaim': '角色声明字段',
	'oauth.field.roleSyncMaxAge': '角色同步最长间隔（秒）',
	'oauth.field.clientLogin': '允许客户端登录',
	'oauth.field.adminLogin': '允许管理员登录',
	'oauth.field.roleClaimRequired': '必须带角色声明',
	'oauth.field.autoCreate': '自动创建客户端用户',
	'oauth.field.enabled': '启用该提供方',
	'oauth.secret.configured': '密钥已配置',
	'oauth.secret.missing': '未配置密钥',
	'oauth.secret.hint': '只写字段：留空表示保持当前密钥。',
	'oauth.secret.clear': '清除已保存的密钥',
	'oauth.tokenAuth.basic': '客户端密钥（basic）',
	'oauth.tokenAuth.post': '客户端密钥（post）',
	'workflows.description': '工作流图在画布上编排；这一页只管理它的元信息。',
	'workflows.column.nodes': '节点数',
	'workflows.field.code': '编码',
	'workflows.field.name': '名称',
	'workflows.field.description': '描述',
	'workflows.field.agent': '初始智能体',
	'workflows.field.template': '工作流模板',
	'workflows.template.hint': '模板会生成可直接运行的多节点骨架，创建后仍可在画布上逐个节点调整。',
	'workflows.field.enabled': '启用',
	'workflows.sort.default': '默认',
	'workflows.sort.name': '名称',
	'workflows.sort.code': '编码',
	'common.search': '搜索',
	'common.sort': '排序方式',
	'common.apply': '应用',
	'common.prev': '上一页',
	'common.next': '下一页',
	'common.total': '共 {count} 项',
	'common.actions': '操作',
	'common.enabled': '已启用',
	'common.disabled': '已停用',
	'common.code': '编码',
	'common.name': '名称',
	'common.model': '模型',
	'common.created': '创建时间',
	'common.empty': '尚未配置资源。',
	'common.save': '保存变更',
	'common.cancel': '取消',
	'common.create': '新建',
	'common.edit': '编辑',
	'common.delete': '删除',
	'common.confirmDelete': '确认删除这条记录？',
	'toast.saved': '已保存',
	'toast.created': '已创建',
	'toast.deleted': '已删除',
	'toast.toggled': '已更新状态',
	'toast.actionFailed': '操作失败',
	'err.unauthorized': '请先登录管理后台。',
	'err.invalid_origin': '请求来源无效。',
	'err.invalid_csrf': '会话已过期或校验失败，请刷新页面后重试。',
	'err.not_found': '记录不可用，或你没有查看权限。',
	'err.invalid_json': '请求体不是合法 JSON。',
	'err.invalid_input': '提交未通过校验，请检查下方标出的字段。',
	'err.duplicate': '已存在相同编码的记录，请换一个编码。',
	'err.missing': '缺少必填字段。',
	'err.forbidden': '当前角色没有权限执行该操作。',
	'err.in_use': '该资源仍被引用，不能直接移除。',
	'err.agent_in_use': '该智能体被工作流或其它智能体绑定，暂时不能删除。',
	'err.endpoint_in_use': '该模型配置仍被智能体使用。',
	'err.tool_in_use': '该工具仍被引用，不能移除。',
	'err.mcp_tools_in_use': '该 MCP 服务器提供的工具仍在使用中。',
	'err.tool_unavailable': '该工具当前不可用。',
	'err.workflow_in_use': '该工作流正被智能体设为编排，不能移除。',
	'err.required': '此字段为必填项。',
	'err.base_url_required': '请先填写 Base URL。',
	'err.llm_endpoint_required': '请先配置一个启用的模型配置。',
	'err.agent_not_enabled': '请选择一个已启用的智能体。',
	'err.template_not_found': '请选择一个有效的工作流模板。',
	'err.invalid_definition': '工作流定义不合法。',
	'err.critical_page_locked': '关键页面不能被完全关闭。',
	'err.invalid_type': '必须是权限值数组。',
	'err.invalid_value': '取值不合法。',
	'err.url_required': '请填写该服务器的 HTTP URL。',
	'err.command_required': '请填写该服务器的 stdio 命令。',
	'err.timeout_invalid': '超时秒数必须是整数。',
	'err.stdio_start_failed': 'stdio 命令无法启动。',
	'err.http_url_invalid': 'HTTP URL 校验失败。',
	'err.connection_invalid': '连接校验失败。',
	'err.invalid_llm_endpoint': '请选择一个已启用的模型连接。',
	'err.llm_model_required': '该连接没有默认模型，请手动填写。',
	'err.invalid_skill_binding': '所选技能中有已不存在的项。',
	'err.invalid_tool_binding': '所选工具中有停用或不可用的项，请刷新后重选。',
	'err.invalid_response_format': '请选择纯文本或 JSON 输出。',
	'err.invalid_response_schema': 'JSON Schema 必须是合法的 schema 对象。',
	'err.invalid_workflow_binding': '请选择一个存在的工作流作为编排。',
	'err.operation_failed': '操作失败，请稍后重试。',
	'err.invalid_generic': '请求未通过校验（{code}）。',
	'err.string_too_short': '内容过短。',
	'err.string_too_long': '内容过长。',
	'err.too_short': '条目数量不足。',
	'err.too_long': '条目数量过多。',
	'err.int_parsing': '请输入整数。',
	'err.bool_parsing': '请输入 true 或 false。',
	'agents.title': '智能体',
	'agents.description': '每个智能体选择一项模型配置，并明确绑定技能和工具。',
	'agents.column.endpoint': '模型配置',
	'agents.column.response': '输出',
	'agents.column.workflow': '编排工作流',
	'agents.field.code': '编码',
	'agents.field.name': '名称',
	'agents.field.description': '描述',
	'agents.field.systemPrompt': '系统提示词',
	'agents.field.model': '模型',
	'agents.field.temperature': '温度',
	'agents.field.maxTokens': '最大输出 token',
	'agents.field.maxToolRounds': '工具轮次上限',
	'agents.field.skillMode': '技能加载方式',
	'agents.maxToolRounds.hint': '单个节点最多调用模型的次数；留空则沿用全局默认。',
	'agents.skillMode.progressive': '渐进披露（先目录，按需读正文）',
	'agents.skillMode.eager': '整篇注入（兼容旧行为）',
	'agents.skillMode.hint': '渐进披露只先给技能名称与描述，模型需要时调用 skill_read 读取正文。',
	'agents.field.endpoint': '模型配置',
	'agents.field.tools': '工具',
	'agents.field.skills': '技能',
	'agents.field.responseFormat': '输出格式',
	'agents.field.responseSchema': 'JSON Schema',
	'agents.field.workflow': '编排工作流',
	'agents.field.enabled': '启用',
	'agents.responseFormat.text': '纯文本',
	'agents.responseFormat.json': 'JSON',
	'agents.responseSchema.hint': '留空表示只要求是 JSON，不限定结构。',
	'agents.workflow.none': '不绑定编排工作流',
	'agents.workflow.hint':
		'以这个智能体为入口开会话时，实际执行的是它绑定的工作流；工作流节点仍可按编码引用它。',
	'agents.sort.default': '默认',
	'agents.sort.name': '名称',
	'agents.sort.code': '编码',
	'agents.sort.created': '最新',

	'common.reset': '重置',
	'common.undo': '撤销删除',
	'common.unsaved': '有未保存的修改',
	'common.resetPassword': '重置密码',
	'common.scope': '生效范围',
	'common.permissions': '权限',
	'common.recommended': '推荐权限',
	'common.description': '描述',
	'common.parents': '继承',
	'common.members': '成员数',
	'common.references': '引用数',
	'common.builtin': '内置',
	'common.claim': '声明字段',
	'common.externalValue': '外部值',
	'common.role': '角色',
	'common.provider': '供应商',
	'common.advanced': '高级设置',
	'common.autoGenerated': '留空由系统自动生成',
	'agents.endpoint.none': '还没有启用的模型配置，请先到「模型配置」创建一个。',
	'agents.model.autoHint': '留空使用模型配置的默认模型',
	'skills.field.name': '技能名称',
	'skills.field.nameHint': '同时作为技能编码（自动转小写字母 / 数字 / 连字符）。',
	'workflows.field.nameHint': '留空则与自动生成的编码一致',
	'common.deleteHint': '确认删除这条记录？',
	'access.workspace.title': '权限管理',
	'access.workspace.description':
		'一张「角色 × 权限树」：给角色授权，并配置每个页面 / 组件需要哪些权限。',
	'access.workspace.tab.roles': '角色权限',
	'access.workspace.tab.bindings': '所需权限',
	'access.workspace.critical': '关键',
	'access.workspace.otherPermissions': '其他权限',
	'access.workspace.roles.heading': '角色',
	'access.workspace.roles.search': '搜索角色编码',
	'access.workspace.roles.create': '新建角色',
	'access.workspace.roles.code': '角色编码',
	'access.workspace.roles.createSubmit': '创建',
	'access.workspace.roles.copyFrom': '复制权限自',
	'access.workspace.roles.members': '{count} 个成员',
	'access.workspace.roles.mappings': '{count} 条映射',
	'access.workspace.editor.select': '在左侧选择一个角色来配置权限。',
	'access.workspace.editor.permissions': '权限',
	'access.workspace.editor.selected': '已授予 {count} 条权限',
	'access.workspace.editor.save': '保存权限',
	'access.workspace.editor.inheritance': '继承关系',
	'access.workspace.editor.saveInheritance': '保存继承',
	'access.workspace.editor.delete': '删除角色',
	'access.workspace.editor.locked': '以下权限当前账号无权修改，保存时保持原样：{permissions}',
	'access.workspace.editor.noParents': '没有其它角色可供继承',
	'access.workspace.bindings.scope': '生效范围',
	'access.workspace.bindings.hint':
		'勾选页面 / 组件需要的权限；全部取消 = 该节点不要求任何权限。',
	'access.workspace.bindings.save': '保存所需权限',
	'access.workspace.bindings.selected': '已选 {count} 条绑定',
	'access.mappings.title': 'OAuth 角色映射',
	'access.mappings.description': '把外部 IdP 的角色值映射到 Casbin 角色。',
	'access.mappings.column.provider': '供应商',
	'access.mappings.column.claim': '声明字段',
	'access.mappings.column.externalValue': '外部值',
	'access.mappings.column.role': '角色',
	'access.mappings.field.provider': '供应商',
	'access.mappings.field.claim': '声明字段',
	'access.mappings.field.externalValue': '外部值',
	'access.mappings.field.role': '角色',
	'platformAdmins.title': '平台超级管理员',
	'platformAdmins.description': '只有 owner 账号可以管理平台超级管理员。',
	'platformAdmins.column.username': '用户名',
	'platformAdmins.column.contact': '联系方式',
	'platformAdmins.column.status': '状态',
	'platformAdmins.field.username': '用户名',
	'platformAdmins.field.email': '邮箱',
	'platformAdmins.field.phone': '手机号',
	'platformAdmins.create': '新建超级管理员',
	'platformAdmins.protected': 'owner 账号不能删除。',
	'platformAdmins.resetDone': '新的随机密码已发送到登记渠道。',
	'preferences.title': '外观偏好',
	'preferences.description': '主题、色温与密度按管理员分别保存。',
	'preferences.field.theme': '主题',
	'preferences.field.colorMode': '色温',
	'preferences.field.density': '密度',
	'preferences.theme.fluent': 'Fluent',
	'preferences.theme.cloudscape': 'Cloudscape',
	'preferences.theme.material': 'Material',
	'preferences.colorMode.light': '浅色',
	'preferences.colorMode.dark': '深色',
	'preferences.colorMode.system': '跟随系统',
	'preferences.density.comfortable': '宽松',
	'preferences.density.compact': '紧凑',
	'preferences.previewHint': '更改会立即预览并自动保存，无需手动保存。',
	'preferences.saving': '保存中…',
	'preferences.themeHint.fluent': 'Fluent — Windows 11 风格：冷蓝灰底，中等圆角。',
	'preferences.themeHint.cloudscape': 'Cloudscape — AWS 控制台风格：中性灰底，小圆角。',
	'preferences.themeHint.material': 'Material — Material 3 风格：淡紫底，大圆角。',
	'audit.title': '工具审计',
	'audit.description': '每次工具执行都会连同结果一起记录。',
	'audit.column.tool': '工具',
	'audit.column.run': '运行',
	'audit.column.source': '来源',
	'audit.column.result': '结果',
	'audit.column.duration': '耗时',
	'audit.column.time': '时间',
	'audit.field.runId': '运行 ID',
	'audit.field.toolName': '工具名',
	'audit.field.source': '来源',
	'audit.field.result': '结果',
	'audit.result.ok': '成功',
	'audit.result.failed': '失败',
	'audit.source.builtin': '内置',
	'audit.source.skill': '技能',
	'audit.source.mcp': 'MCP',
	'audit.source.studio': 'Studio',
	'llm.preset.label': '服务商预设',
	'llm.preset.placeholder': '选择预设以填入编码、名称与接口地址',
	'llm.preset.hint': '选择预设只会填编码、名称和接口地址，不会填 API Key 与模型。',
	'llm.probe.models': '获取模型列表',
	'llm.probe.test': '测试连接',
	'llm.probe.busy': '正在探测…',
	'llm.probe.modelsFound': '已获取 {count} 个模型',
	'llm.probe.passed': '通过 · {latency} ms · {model}',
	'llm.probe.limited': '连接正常，对话受限 · {reason}',
	'llm.probe.failed': '失败 · {reason}',
	'llm.probe.error.http': '端点返回了 HTTP {status}。',
	'llm.probe.error.http_400': '端点拒绝了这次请求，请检查模型名。',
	'llm.probe.error.http_401': 'API 密钥被拒绝，请检查密钥及其所属账号。',
	'llm.probe.error.http_402': '该端点的账号没有剩余额度。',
	'llm.probe.error.http_403': '端点拒绝了这次请求，密钥可能缺少所需权限。',
	'llm.probe.error.http_404': '路径不存在，请检查基础 URL。',
	'llm.probe.error.http_408': '端点超时。',
	'llm.probe.error.http_429': '端点正在限流这个密钥，请稍后再试。',
	'llm.probe.error.http_500': '端点返回了服务端错误。',
	'llm.probe.error.http_502': '上游网关返回了无效响应。',
	'llm.probe.error.http_503': '端点暂时不可用。',
	'llm.probe.error.http_504': '上游网关超时。',
	'llm.probe.error.network': '连不上端点，请检查基础 URL 与网络。',
	'llm.probe.error.invalid_response': '端点返回了无法解析的响应。',
	'llm.probe.error.no_models': '端点没有返回任何模型。',
	'llm.probe.error.model_required': '请先填写模型名。',
	'llm.probe.error.invalid_base_url': '基础 URL 不是合法的 http(s) 地址。',
	'llm.probe.error.unknown': '探测失败。',

	'common.help': '字段说明',
	'common.select': '请选择…',
	'common.selectedCount': '已选 {count} 项',
	'common.noMatch': '没有匹配的选项',
	'common.remove': '移除',
	'common.unavailableValue': '当前不可选，请先移除或在对应页面启用',
	'agents.section.basic': '基本信息',
	'agents.section.basicHint': '这个智能体是谁；编码会按名称自动生成。',
	'agents.section.prompt': '系统提示词',
	'agents.section.promptHint': '模型每次都会先看到的指令，用来定义角色、语气与边界。',
	'agents.section.model': '模型与参数',
	'agents.section.modelHint': '调用哪个模型，以及回答的发挥空间。',
	'agents.section.capabilities': '能力绑定',
	'agents.section.capabilitiesHint': '这个智能体能做什么：编排工作流、技能与工具，都从已有配置里选。',
	'agents.section.output': '输出',
	'agents.section.outputHint': '返回给调用方的回复形状。',
	'agents.section.runtime': '运行状态',
	'agents.section.runtimeHint': '新会话是否可以使用这个智能体。',
	'agents.help.name': '在管理端列表与控制台里显示的名称。',
	'agents.example.name': '例如：订单查询助手',
	'agents.help.description': '给管理员看的简短备注，不会发给模型。',
	'agents.example.description': '例如：回答订单与物流相关问题。',
	'agents.help.systemPrompt': '定义智能体的角色、语气与边界，每次对话都会放在最前面发给模型。',
	'agents.example.systemPrompt': '例如：你是网店客服助手，用用户的语言回答，不要编造订单信息。',
	'agents.help.endpoint': '这个智能体调用哪一项模型配置；可在「模型配置」页维护。',
	'agents.example.endpoint': '例如：MiniMax M3.1 Flash（MiniMax-M3.1-Flash）',
	'agents.help.model': '要使用的模型 ID；留空则沿用所选模型配置的默认模型。',
	'agents.example.model': '例如：MiniMax-M3.1-Flash',
	'agents.help.temperature': '回复的随机程度：越低越稳定，越高越有创造性，常用起点是 0.7。',
	'agents.example.temperature': '例如：查资料用 0.2，闲聊用 0.7',
	'agents.help.maxTokens': '单次模型回复的长度上限（以 token 计）。',
	'agents.example.maxTokens': '例如：2048',
	'agents.help.maxToolRounds': '涉及工具调用时，单个节点最多调用模型的次数；留空则沿用全局默认。',
	'agents.example.maxToolRounds': '例如：6',
	'agents.help.skillMode': '渐进披露只先给模型技能名称与描述，需要时再读正文；整篇注入会在一开始就放入全部技能正文。',
	'agents.example.skillMode': '例如：技能较多时选「渐进披露」',
	'agents.help.skills': '这个智能体可以使用的技能；只有已启用且已发布的技能可选，在「技能」页维护。',
	'agents.example.skills': '例如：web-search、data-analysis',
	'agents.help.tools': '这个智能体可以调用的工具；只有「工具配置」页里对智能体启用的工具可选，内置工具与 MCP 工具都在这里。',
	'agents.example.tools': '例如：calc、now、mcp__weather__forecast',
	'agents.help.workflow': '以这个智能体为入口开会话时执行的编排工作流；工作流节点仍可按编码引用它。',
	'agents.example.workflow': '例如：客服主流程',
	'agents.help.responseFormat': '纯文本返回自由文本；JSON 要求模型输出一个 JSON 值。',
	'agents.example.responseFormat': '例如：后续程序要解析回复时选 JSON',
	'agents.help.responseSchema': '可选的 JSON Schema，用来限定回复结构；留空表示任意 JSON，仅在输出格式为 JSON 时生效。',
	'agents.example.responseSchema': '{"type":"object","properties":{"answer":{"type":"string"}},"required":["answer"]}',
	'agents.help.enabled': '停用后，新会话不会把它作为入口；已有引用不受影响。',
	'agents.example.enabled': '例如：提示词还没定稿时可以先停用',
	'agents.code.auto': '智能体编码会按名称自动生成（例如 order-assistant），创建后不再变更。',
	'agents.tool.groupBuiltin': '内置工具',
	'agents.tool.groupStudio': 'Studio 代码执行',
	'agents.tool.groupMcp': 'MCP 工具',
	'agents.tool.disabledBadge': '已对智能体停用',
	'agents.tool.serverDisabledBadge': 'MCP 服务器已停用',
	'agents.tool.studioUnavailableBadge': 'Studio 未就绪',
	'agents.skill.disabledBadge': '已停用',
	'agents.skill.draftBadge': '草稿',
	'agents.link.tools': '前往「工具配置」页管理工具',
	'agents.link.skills': '前往「技能」页管理技能',
	'agents.skills.empty': '还没有技能。',
	'agents.tools.empty': '工具目录还是空的。',
	'tools.title': '工具配置',
	'tools.description': '配置智能体可以使用哪些工具。工具本身来自内置注册表、studio 代码执行与 MCP 服务器目录，这里只控制「智能体是否可选」。',
	'tools.summary': '共 {total} 个工具，其中 {enabled} 个对智能体开放',
	'tools.filter.placeholder': '按名称或描述筛选工具',
	'tools.group.builtin': '内置工具',
	'tools.group.studio': 'Studio 代码执行',
	'tools.group.mcp': 'MCP 工具',
	'tools.column.tool': '工具',
	'tools.column.source': '来源',
	'tools.column.availability': '智能体可用',
	'tools.column.usedBy': '引用它的智能体',
	'tools.source.builtin': '内置',
	'tools.source.studio': 'Studio',
	'tools.source.mcpServer': 'MCP · {server}',
	'tools.state.available': '已开放',
	'tools.state.disabled': '已停用',
	'tools.state.serverDisabled': '所属 MCP 服务器已停用',
	'tools.state.studioUnavailable': 'Studio 未就绪',
	'tools.action.enable': '启用',
	'tools.action.disable': '停用',
	'tools.action.enableBlocked': '请先到「MCP 服务器」页启用所属服务器',
	'tools.action.enableBlockedStudio': 'studio 未就绪（未配置或连不上），先修好 studio 再启用',
	'tools.inUseHint': '仍被智能体引用，先在那些智能体里解除绑定才能停用。',
	'tools.params.none': '无参数',
	'tools.params.count': '{count} 个参数',
	'tools.params.toggle': '查看参数 Schema',
	'tools.mcp.empty': '还没有发现任何 MCP 工具；先到「MCP 服务器」页添加或刷新服务器。',
	'tools.link.mcp': '前往 MCP 服务器',
	'tools.studio.hint': '这些工具把代码交给 studio 沙箱容器执行：模型写的代码不会在主服务进程里跑；studio 就绪时才可选。',
	'tools.studio.unavailable': 'studio 未就绪（未配置或连不上）：以下工具仍会列出，但现在不能启用，也不能绑定给智能体。',
	'tools.help.availability': '停用后，智能体表单里不能再选这个工具；仍绑定它的智能体保存时会被后端拒绝。',
	'tools.noMatch': '没有符合筛选条件的工具。',
};

/** 各语言的词典。 */
export const DICTIONARIES: Record<Locale, Record<MessageKey, string>> = {
	en: EN,
	'zh-CN': ZH_CN
};

/** 把任意输入归一成受支持的语言。 */
export function normalizeLocale(raw: string | null | undefined): Locale {
	const text = (raw ?? '').trim();
	if (text.toLowerCase().startsWith('zh')) return 'zh-CN';
	return DEFAULT_LOCALE;
}

/**
 * 取一条文案。
 *
 * 支持 `{name}` 占位符：`t('zh-CN', 'common.total', { count: 3 })` 得到
 * 「共 3 项」。没给对应参数时占位符原样保留——这比静默替换成空串更容易
 * 被发现。
 */
export function t(
	locale: Locale,
	key: MessageKey,
	params?: Record<string, string | number>
): string {
	const raw = DICTIONARIES[locale][key] ?? DICTIONARIES[DEFAULT_LOCALE][key] ?? key;
	if (!params) return raw;
	return raw.replace(/\{(\w+)\}/g, (match, name: string) =>
		name in params ? String(params[name]) : match
	);
}

/** 探测失败分类 → 词条键（`http_<status>` 的兜底走 `llm.probe.error.http`）。 */
const PROBE_ERROR_KEYS: Record<string, MessageKey> = {
	http_400: 'llm.probe.error.http_400',
	http_401: 'llm.probe.error.http_401',
	http_402: 'llm.probe.error.http_402',
	http_403: 'llm.probe.error.http_403',
	http_404: 'llm.probe.error.http_404',
	http_408: 'llm.probe.error.http_408',
	http_429: 'llm.probe.error.http_429',
	http_500: 'llm.probe.error.http_500',
	http_502: 'llm.probe.error.http_502',
	http_503: 'llm.probe.error.http_503',
	http_504: 'llm.probe.error.http_504',
	network: 'llm.probe.error.network',
	invalid_response: 'llm.probe.error.invalid_response',
	no_models: 'llm.probe.error.no_models',
	model_required: 'llm.probe.error.model_required',
	invalid_base_url: 'llm.probe.error.invalid_base_url',
	unknown: 'llm.probe.error.unknown'
};

/**
 * 把服务端的探测失败分类翻成当前语言的说明。
 *
 * 服务端只给稳定分类（`http_401` / `network` / …）加一句英文原文；中文
 * 界面按分类给中文说明，不把英文原文直接贴到页面上（UX-37）。认不出的分类
 * 退回 `fallback` 原文，再不行才用「探测失败」。
 */
export function probeErrorText(locale: Locale, code: string | undefined, fallback = ''): string {
	const key = code ? PROBE_ERROR_KEYS[code] : undefined;
	if (key) return t(locale, key);
	if (code && code.startsWith('http_')) {
		return t(locale, 'llm.probe.error.http', { status: code.slice(5) });
	}
	return fallback || t(locale, 'llm.probe.error.unknown');
}

/**
 * 管理面 API 错误码 → 词典键（P2「机器码 + 前端词典」）。
 *
 * 后端 `ApiError` 响应的 `code` 与 `fieldErrors` 的值都是稳定机器码；
 * 服务端 `detail` 只承载无法枚举的兜底内容（动态资源名等），词典命中时
 * 不参与渲染。键名与 `services/admin_web` 各抛出点同步维护，新增错误码
 * 但忘了登记这里时，`errorText` 会用带码号的通用兜底而不是漏显。
 */
const API_ERROR_KEYS: Record<string, MessageKey> = {
	unauthorized: 'err.unauthorized',
	invalid_origin: 'err.invalid_origin',
	invalid_csrf: 'err.invalid_csrf',
	not_found: 'err.not_found',
	invalid_json: 'err.invalid_json',
	invalid_input: 'err.invalid_input',
	duplicate: 'err.duplicate',
	missing: 'err.missing',
	forbidden: 'err.forbidden',
	in_use: 'err.in_use',
	agent_in_use: 'err.agent_in_use',
	endpoint_in_use: 'err.endpoint_in_use',
	tool_in_use: 'err.tool_in_use',
	mcp_tools_in_use: 'err.mcp_tools_in_use',
	tool_unavailable: 'err.tool_unavailable',
	workflow_in_use: 'err.workflow_in_use',
	required: 'err.required',
	base_url_required: 'err.base_url_required',
	llm_endpoint_required: 'err.llm_endpoint_required',
	agent_not_enabled: 'err.agent_not_enabled',
	template_not_found: 'err.template_not_found',
	invalid_definition: 'err.invalid_definition',
	critical_page_locked: 'err.critical_page_locked',
	invalid_type: 'err.invalid_type',
	invalid_value: 'err.invalid_value',
	url_required: 'err.url_required',
	command_required: 'err.command_required',
	timeout_invalid: 'err.timeout_invalid',
	stdio_start_failed: 'err.stdio_start_failed',
	http_url_invalid: 'err.http_url_invalid',
	connection_invalid: 'err.connection_invalid',
	invalid_llm_endpoint: 'err.invalid_llm_endpoint',
	llm_model_required: 'err.llm_model_required',
	invalid_skill_binding: 'err.invalid_skill_binding',
	invalid_tool_binding: 'err.invalid_tool_binding',
	invalid_response_format: 'err.invalid_response_format',
	invalid_response_schema: 'err.invalid_response_schema',
	invalid_workflow_binding: 'err.invalid_workflow_binding',
	operation_failed: 'err.operation_failed',
	string_too_short: 'err.string_too_short',
	string_too_long: 'err.string_too_long',
	too_short: 'err.too_short',
	too_long: 'err.too_long',
	int_parsing: 'err.int_parsing',
	bool_parsing: 'err.bool_parsing',
	invalid_skill_package: 'err.invalid_skill_package',
	payload_too_large: 'err.payload_too_large'
};

/**
 * 把管理面错误码翻成当前语言的说明。
 *
 * 已知码走词典；未知机器码走通用兜底并带上码号（方便报障）；不像机器码的
 * 入参（旧服务端的自然语言文案）原样返回，兜底文本优先。
 */
export function errorText(locale: Locale, code: string, fallback = ''): string {
	const key = code ? API_ERROR_KEYS[code] : undefined;
	if (key) return t(locale, key);
	if (code && /^[a-z][a-z0-9_]*$/.test(code)) {
		return t(locale, 'err.invalid_generic', { code: code.replaceAll('_', ' ') });
	}
	return fallback || code;
}

/** 页面 code 到导航文案的映射（导航标题来自服务端注册表，这里只做兜底翻译）。 */
const PAGE_KEYS: Record<string, MessageKey> = {
	dashboard: 'nav.overview',
	access: 'nav.access',
	'access_mappings': 'nav.access.mappings',
	workflows: 'nav.workflows',
	agents: 'nav.agents',
	tools: 'nav.tools',
	skills: 'nav.skills',
	mcp: 'nav.mcp',
	llm: 'nav.llm',
	oauth_providers: 'nav.oauth',
	platform_admins: 'nav.platformAdmins',
	preferences: 'nav.preferences',
	audit: 'nav.audit'
};

/** 导航分组到分组标题的映射。 */
const GROUP_KEYS: Record<string, MessageKey> = {
	Overview: 'nav.group.overview',
	'Access control': 'nav.group.access',
	Resources: 'nav.group.resources',
	Security: 'nav.group.security',
	Settings: 'nav.group.settings',
	Operations: 'nav.group.operations'
};

/** 取页面导航标题；没有登记时退回服务端给的标题。 */
export function pageTitle(locale: Locale, code: string, fallback: string): string {
	const key = PAGE_KEYS[code];
	return key ? t(locale, key) : fallback;
}

/** 取导航分组标题。 */
export function groupTitle(locale: Locale, group: string, fallback: string): string {
	const key = GROUP_KEYS[group];
	return key ? t(locale, key) : fallback;
}