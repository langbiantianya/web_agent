<script lang="ts">
	/**
	 * 技能配置表单（新建 / 编辑共用，V4.25）。
	 *
	 * 字段按 SKILL.md 的结构分五节：基本信息（frontmatter 的 name / description /
	 * license / compatibility）、指令正文、能力声明（allowed-tools）、运行档
	 * （metadata 的 runtime-* 三个键）、状态。每个输入旁边挂一个「?」：悬浮显示
	 * 「这个字段是什么 + 一个例子」。
	 *
	 * 这里不校验任何业务规则：字段上限、运行档组合、code 规则都由后端判定，
	 * 表单只负责回填与收集（name 属性与提交时的 readInput 对应）。
	 */
	import Field from '../../lib/components/Field.svelte';
	import HelpTip from '../../lib/components/HelpTip.svelte';
	import SelectField from '../../lib/components/SelectField.svelte';
	import { t, type Locale } from '#lib/i18n';
	import type { AdminSkill } from '#lib/types';

	interface Props {
		locale: Locale;
		/** create = 新建；edit = 编辑（按 values 回填）。 */
		mode: 'create' | 'edit';
		/** 编辑时的当前值；新建时不传。 */
		values?: AdminSkill | null;
		/** 后端返回的字段级错误（字段名与 API 字段名一致）。 */
		errors?: Record<string, string>;
	}

	let { locale, mode, values = null, errors = {} }: Props = $props();

	const v = $derived(values);
	const runtimeProfileOptions = $derived([
		{ value: 'fast', label: t(locale, 'skills.runtime.fast') },
		{ value: 'isolated', label: t(locale, 'skills.runtime.isolated') }
	]);
	const statusOptions = $derived([
		{ value: 'published', label: t(locale, 'skills.status.published') },
		{ value: 'draft', label: t(locale, 'skills.status.draft') }
	]);
	const runtimeTimeoutValue = $derived(
		v?.runtime?.timeoutMs != null ? String(v.runtime.timeoutMs) : ''
	);
</script>

<div class="flex flex-col gap-4">
	<!-- ① 基本信息：SKILL.md frontmatter -->
	<fieldset class="flex flex-col gap-3 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">{t(locale, 'skills.section.basic')}</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'skills.section.basicHint')}</p>
		{#if mode === 'create'}
			<Field
				label={t(locale, 'skills.field.name')}
				name="name"
				required
				help={t(locale, 'skills.field.nameHint')}
				example={t(locale, 'skills.example.name')}
				error={errors.name ?? errors.code}
			/>
		{:else}
			<div class="flex flex-col gap-1 text-sm">
				<span class="font-medium">{t(locale, 'skills.field.code')}</span>
				<span class="font-mono text-xs">{v?.code ?? ''}</span>
				<span class="text-xs text-ink-muted">{t(locale, 'skills.code.hint')}</span>
			</div>
		{/if}
		<Field
			label={t(locale, 'skills.field.description')}
			name="description"
			textarea
			rows={3}
			required
			value={v?.description ?? ''}
			help={t(locale, 'skills.help.description')}
			example={t(locale, 'skills.example.description')}
			error={errors.description}
		/>
		<div class="grid grid-cols-1 gap-3 md:grid-cols-2">
			<Field
				label={t(locale, 'skills.field.license')}
				name="license"
				value={v?.license ?? ''}
				help={t(locale, 'skills.help.license')}
				example={t(locale, 'skills.example.license')}
				error={errors.license}
			/>
			<Field
				label={t(locale, 'skills.field.compatibility')}
				name="compatibility"
				value={v?.compatibility ?? ''}
				help={t(locale, 'skills.help.compatibility')}
				example={t(locale, 'skills.example.compatibility')}
				error={errors.compatibility}
			/>
		</div>
	</fieldset>

	<!-- ② 指令正文 -->
	<fieldset class="flex flex-col gap-3 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">{t(locale, 'skills.section.body')}</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'skills.section.bodyHint')}</p>
		<Field
			label={t(locale, 'skills.field.body')}
			name="body"
			textarea
			rows={14}
			value={v?.body ?? ''}
			help={t(locale, 'skills.help.body')}
			example={t(locale, 'skills.example.body')}
			error={errors.body}
		/>
	</fieldset>

	<!-- ③ 能力声明 -->
	<fieldset class="flex flex-col gap-3 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">{t(locale, 'skills.section.capability')}</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'skills.section.capabilityHint')}</p>
		<Field
			label={t(locale, 'skills.field.allowedTools')}
			name="allowedTools"
			value={v?.allowedTools.join(', ') ?? ''}
			help={t(locale, 'skills.help.allowedTools')}
			example={t(locale, 'skills.example.allowedTools')}
			error={errors.allowed_tools}
		/>
	</fieldset>

	<!-- ④ 运行档：metadata 的 runtime-* 键 -->
	<fieldset class="flex flex-col gap-3 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">{t(locale, 'skills.section.runtime')}</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'skills.section.runtimeHint')}</p>
		<div class="grid grid-cols-1 gap-3 md:grid-cols-3">
			<SelectField
				label={t(locale, 'skills.field.runtimeProfile')}
				name="runtimeProfile"
				options={runtimeProfileOptions}
				value={v?.runtime?.profile ?? 'fast'}
				help={t(locale, 'skills.help.runtimeProfile')}
				example={t(locale, 'skills.example.runtimeProfile')}
				error={errors.runtimeProfile}
			/>
			<Field
				label={t(locale, 'skills.field.runtimeImage')}
				name="runtimeImage"
				value={v?.runtime?.image ?? ''}
				help={t(locale, 'skills.help.runtimeImage')}
				example={t(locale, 'skills.example.runtimeImage')}
				error={errors.runtimeImage}
			/>
			<Field
				label={t(locale, 'skills.field.runtimeTimeoutMs')}
				name="runtimeTimeoutMs"
				value={runtimeTimeoutValue}
				help={t(locale, 'skills.help.runtimeTimeoutMs')}
				example={t(locale, 'skills.example.runtimeTimeoutMs')}
				error={errors.runtimeTimeoutMs}
			/>
		</div>
		<div class="grid grid-cols-1 gap-3 md:grid-cols-3">
			<div class="md:col-span-3">
				<Field
					label={t(locale, 'skills.field.cliEntry')}
					name="cliEntry"
					value={v?.cliEntry ?? ''}
					help={t(locale, 'skills.help.cliEntry')}
					example={t(locale, 'skills.example.cliEntry')}
					error={errors.cliEntry}
				/>
			</div>
		</div>
	</fieldset>

	<!-- ⑤ 状态 -->
	<fieldset class="flex flex-col gap-3 rounded-card border border-line p-4">
		<legend class="px-1 text-sm font-semibold">{t(locale, 'skills.section.status')}</legend>
		<p class="text-xs text-ink-muted">{t(locale, 'skills.section.statusHint')}</p>
		<div class="grid grid-cols-1 items-end gap-3 md:grid-cols-2">
			<SelectField
				label={t(locale, 'skills.field.status')}
				name="status"
				options={statusOptions}
				value={v?.status ?? 'published'}
				help={t(locale, 'skills.help.status')}
				example={t(locale, 'skills.example.status')}
				error={errors.status}
			/>
			<div class="flex items-center gap-2 pb-2 text-sm">
				<label class="flex items-center gap-2">
					<input type="checkbox" name="enabled" checked={v?.enabled ?? true} />
					<span>{t(locale, 'skills.field.enabled')}</span>
				</label>
				<HelpTip
					text={t(locale, 'skills.help.enabled')}
					example={t(locale, 'skills.example.enabled')}
				/>
			</div>
		</div>
	</fieldset>
</div>
