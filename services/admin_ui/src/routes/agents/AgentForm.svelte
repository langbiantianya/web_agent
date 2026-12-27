<script lang="ts">
	/**
	 * 智能体配置表单（新建 / 编辑共用，V4.22）。
	 *
	 * 旧页面把新建与编辑两套表单各自内联写了一遍，「高级设置」折叠起来以后
	 * 一半字段既看不见、也没有一句说明。这里重新排成六个小节（基本信息 /
	 * 系统提示词 / 模型与参数 / 能力绑定 / 输出 / 运行状态），每个输入旁边
	 * 挂一个「?」：指针悬浮或键盘聚焦时显示「这个字段是什么 + 一个例子」。
	 *
	 * 能力绑定里的工具与技能不再是原生 `<select multiple>`，而是带搜索的
	 * 下拉多选（`MultiSelect.svelte`），候选项只来自已有配置：技能来自技能
	 * 库，工具来自「工具配置」页的目录（内置 + MCP）。
	 *
	 * 表单本身不校验任何业务规则——数值范围、跨表引用、Schema 合法性都由
	 * 后端完成，这里只负责回填与收集字段（`name` 与 API 字段名一致，
	 * 提交时由页面里的 `readInput` 统一读走）。
	 */
	import { untrack } from 'svelte';
	import Field from '../../lib/components/Field.svelte';
	import HelpTip from '../../lib/components/HelpTip.svelte';
	import MultiSelect, { type SelectOption } from '../../lib/components/MultiSelect.svelte';
	import SelectField from '../../lib/components/SelectField.svelte';
	import { t, type Locale } from '#lib/i18n';
	import { appPath } from '#lib/paths';
	import type { AdminAgent, AgentOptions } from '#lib/types';

	interface Props {
		locale: Locale;
		/** create = 新建；edit = 编辑（按 values 回填）。 */
		mode: 'create' | 'edit';
		options: AgentOptions;
		/** 编辑时的当前值；新建时不传。 */
		values?: AdminAgent | null;
		/** 后端返回的字段级错误（字段名是 snake_case）。 */
		errors?: Record<string, string>;
	}

	let { locale, mode, options, values = null, errors = {} }: Props = $props();

	const v = $derived(values);

	// 多选框的已选值。页面在切换编辑对象时会 `{#key}` 重建本组件，
	// 所以这里用 `untrack` 明确只取一次初始值（新建时为空）——之后的增删
	// 由 MultiSelect 的 `bind:value` 写回本地 state，不再跟着 props 重算。
	let skills = $state<string[]>(untrack(() => values?.skills ?? []));
	let tools = $state<string[]>(untrack(() => values?.tools ?? []));

	/** 模型配置下拉：停用的配置置灰（保存期后端同样会拒绝）。 */
	const endpointOptions = $derived(
		options.llmEndpoints.map((endpoint) => ({
			value: endpoint.code,
			label: `${endpoint.name} · ${endpoint.model}${
				endpoint.enabled ? '' : ` (${t(locale, 'common.disabled')})`
			}`,
			disabled: !endpoint.enabled
		}))
	);
	const defaultEndpoint = $derived(
		v?.llmEndpointCode ??
			options.llmEndpoints.find((endpoint) => endpoint.enabled)?.code ??
			options.llmEndpoints[0]?.code ??
			''
	);

	/** 编排工作流下拉：第一项是「不绑定」。 */
	const workflowOptions = $derived([
		{ value: '', label: t(locale, 'agents.workflow.none') },
		...options.workflows.map((workflow) => ({
			value: workflow.code,
			label: `${workflow.name} · ${workflow.code}${
				workflow.enabled ? '' : ` (${t(locale, 'common.disabled')})`
			}`
		}))
	]);

	/** 技能下拉：保存期只接受「已启用且已发布」的技能。 */
	const skillOptions = $derived<SelectOption[]>(
		options.skills.map((skill) => {
			const selectable = skill.enabled && skill.status === 'published';
			return {
				value: skill.code,
				label: `${skill.name} · ${skill.code}`,
				disabled: !selectable,
				badge: selectable
					? undefined
					: skill.status !== 'published'
						? t(locale, 'agents.skill.draftBadge')
						: t(locale, 'agents.skill.disabledBadge')
			};
		})
	);

	/**
	 * 工具下拉：内置工具、studio 代码执行与各台 MCP 服务器分组；停用或来源
	 * 不可用的置灰（V4.22 / V4.23）。
	 */
	const toolOptions = $derived<SelectOption[]>(
		options.tools.map((tool) => {
			const selectable = tool.enabled && tool.available;
			const group =
				tool.source === 'builtin'
					? t(locale, 'agents.tool.groupBuiltin')
					: tool.source === 'studio'
						? t(locale, 'agents.tool.groupStudio')
						: `${t(locale, 'agents.tool.groupMcp')} · ${tool.serverName ?? tool.serverCode ?? ''}`;
			const badge = !tool.available
				? t(
						locale,
						tool.source === 'studio'
							? 'agents.tool.studioUnavailableBadge'
							: 'agents.tool.serverDisabledBadge'
					)
				: !tool.enabled
					? t(locale, 'agents.tool.disabledBadge')
					: undefined;
			return {
				value: tool.name,
				label: tool.name,
				group,
				hint: tool.description,
				disabled: !selectable,
				badge
			};
		})
	);

	const skillModeOptions = $derived([
		{ value: 'progressive', label: t(locale, 'agents.skillMode.progressive') },
		{ value: 'eager', label: t(locale, 'agents.skillMode.eager') }
	]);
	const responseFormatOptions = $derived([
		{ value: 'text', label: t(locale, 'agents.responseFormat.text') },
		{ value: 'json', label: t(locale, 'agents.responseFormat.json') }
	]);

	/** 把可空值转成输入框里的字符串（null / undefined 回落到默认值）。 */
	function str(value: string | number | null | undefined, fallback = ''): string {
		return value === null || value === undefined ? fallback : String(value);
	}

	const maxToolRoundsValue = $derived(
		v ? (v.maxToolRounds === null ? '' : String(v.maxToolRounds)) : ''
	);
	const responseSchemaValue = $derived(
		v?.responseSchema ? JSON.stringify(v.responseSchema, null, 2) : ''
	);
</script>

<div class="flex flex-col gap-5">
	<!-- ① 基本信息 -->
	<fieldset class="flex flex-col gap-3 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">{t(locale, 'agents.section.basic')}</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'agents.section.basicHint')}</p>
		<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
			<Field
				label={t(locale, 'agents.field.name')}
				name="name"
				required
				value={v?.name ?? ''}
				help={t(locale, 'agents.help.name')}
				example={t(locale, 'agents.example.name')}
				error={errors.name}
			/>
			<Field
				label={t(locale, 'agents.field.description')}
				name="description"
				value={v?.description ?? ''}
				help={t(locale, 'agents.help.description')}
				example={t(locale, 'agents.example.description')}
				error={errors.description}
			/>
		</div>
		{#if mode === 'create'}
			<p class="text-xs text-ink-muted">{t(locale, 'agents.code.auto')}</p>
		{/if}
	</fieldset>

	<!-- ② 系统提示词 -->
	<fieldset class="flex flex-col gap-3 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">{t(locale, 'agents.section.prompt')}</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'agents.section.promptHint')}</p>
		<Field
			label={t(locale, 'agents.field.systemPrompt')}
			name="systemPrompt"
			value={v?.systemPrompt ?? ''}
			textarea
			rows={7}
			required
			help={t(locale, 'agents.help.systemPrompt')}
			example={t(locale, 'agents.example.systemPrompt')}
			error={errors.systemPrompt}
		/>
	</fieldset>

	<!-- ③ 模型与参数 -->
	<fieldset class="flex flex-col gap-3 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">{t(locale, 'agents.section.model')}</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'agents.section.modelHint')}</p>
		<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
			<div class="flex flex-col gap-1">
				<SelectField
					label={t(locale, 'agents.field.endpoint')}
					name="llmEndpointCode"
					options={endpointOptions}
					value={defaultEndpoint}
					help={t(locale, 'agents.help.endpoint')}
					example={t(locale, 'agents.example.endpoint')}
					error={errors.llm_endpoint_code}
				/>
				{#if options.llmEndpoints.length === 0}
					<span class="text-xs text-danger">{t(locale, 'agents.endpoint.none')}</span>
				{/if}
			</div>
			<Field
				label={t(locale, 'agents.field.model')}
				name="model"
				value={v?.model ?? ''}
				help={t(locale, 'agents.help.model')}
				example={t(locale, 'agents.example.model')}
				error={errors.model}
			/>
		</div>
		<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
			<Field
				label={t(locale, 'agents.field.temperature')}
				name="temperature"
				type="number"
				step="any"
				value={str(v?.temperature, '0.7')}
				help={t(locale, 'agents.help.temperature')}
				example={t(locale, 'agents.example.temperature')}
				error={errors.temperature}
			/>
			<Field
				label={t(locale, 'agents.field.maxTokens')}
				name="maxTokens"
				type="number"
				value={str(v?.maxTokens, '2048')}
				help={t(locale, 'agents.help.maxTokens')}
				example={t(locale, 'agents.example.maxTokens')}
				error={errors.max_tokens}
			/>
		</div>
		<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
			<Field
				label={t(locale, 'agents.field.maxToolRounds')}
				name="maxToolRounds"
				type="number"
				value={maxToolRoundsValue}
				help={t(locale, 'agents.help.maxToolRounds')}
				example={t(locale, 'agents.example.maxToolRounds')}
				error={errors.max_tool_rounds}
			/>
			<SelectField
				label={t(locale, 'agents.field.skillMode')}
				name="skillMode"
				options={skillModeOptions}
				value={v?.skillMode ?? 'progressive'}
				help={t(locale, 'agents.help.skillMode')}
				example={t(locale, 'agents.example.skillMode')}
				error={errors.skill_mode}
			/>
		</div>
	</fieldset>

	<!-- ④ 能力绑定：工作流 / 技能 / 工具 -->
	<fieldset class="flex flex-col gap-3 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">
			{t(locale, 'agents.section.capabilities')}
		</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'agents.section.capabilitiesHint')}</p>
		<SelectField
			label={t(locale, 'agents.field.workflow')}
			name="workflowCode"
			options={workflowOptions}
			value={v?.workflowCode ?? ''}
			help={t(locale, 'agents.help.workflow')}
			example={t(locale, 'agents.example.workflow')}
			error={errors.workflow_code}
		/>
		<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
			<MultiSelect
				label={t(locale, 'agents.field.skills')}
				name="skills"
				options={skillOptions}
				bind:value={skills}
				{locale}
				help={t(locale, 'agents.help.skills')}
				example={t(locale, 'agents.example.skills')}
				error={errors.skills}
				linkLabel={t(locale, 'agents.link.skills')}
				linkHref={appPath('/skills')}
			/>
			<MultiSelect
				label={t(locale, 'agents.field.tools')}
				name="tools"
				options={toolOptions}
				bind:value={tools}
				{locale}
				help={t(locale, 'agents.help.tools')}
				example={t(locale, 'agents.example.tools')}
				error={errors.tools}
				linkLabel={t(locale, 'agents.link.tools')}
				linkHref={appPath('/tools')}
			/>
		</div>
		{#if options.skills.length === 0}
			<p class="text-xs text-ink-muted">{t(locale, 'agents.skills.empty')}</p>
		{/if}
		{#if options.tools.length === 0}
			<p class="text-xs text-ink-muted">{t(locale, 'agents.tools.empty')}</p>
		{/if}
	</fieldset>

	<!-- ⑤ 输出 -->
	<fieldset class="flex flex-col gap-3 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">{t(locale, 'agents.section.output')}</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'agents.section.outputHint')}</p>
		<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
			<SelectField
				label={t(locale, 'agents.field.responseFormat')}
				name="responseFormat"
				options={responseFormatOptions}
				value={v?.responseFormat ?? 'text'}
				help={t(locale, 'agents.help.responseFormat')}
				example={t(locale, 'agents.example.responseFormat')}
				error={errors.response_format}
			/>
			<Field
				label={t(locale, 'agents.field.responseSchema')}
				name="responseSchema"
				value={responseSchemaValue}
				textarea
				rows={4}
				help={t(locale, 'agents.help.responseSchema')}
				example={t(locale, 'agents.example.responseSchema')}
				error={errors.response_schema}
			/>
		</div>
	</fieldset>

	<!-- ⑥ 运行状态 -->
	<fieldset class="flex flex-col gap-2 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">{t(locale, 'agents.section.runtime')}</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'agents.section.runtimeHint')}</p>
		<div class="flex items-center gap-2 text-sm">
			<label class="flex items-center gap-2">
				<input type="checkbox" name="enabled" checked={v?.enabled ?? true} />
				<span>{t(locale, 'agents.field.enabled')}</span>
			</label>
			<HelpTip
				text={t(locale, 'agents.help.enabled')}
				example={t(locale, 'agents.example.enabled')}
			/>
		</div>
	</fieldset>
</div>
