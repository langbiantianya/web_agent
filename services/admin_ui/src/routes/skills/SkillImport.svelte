<script lang="ts">
	/**
	 * 技能包上传（V4.25）。
	 *
	 * 标准 Agent Skills 包：一个以技能名命名的目录，里面是 SKILL.md 与可选的
	 * scripts/、references/、assets/。流程分两步走：先「解析并预览」——后端只
	 * 解析不落库，把 frontmatter、正文、资源清单、风险提示与「是否撞码」都摆出来；
	 * 管理员看过之后再点「导入技能」。撞码时必须显式勾选「覆盖已有的同名技能」，
	 * 避免手滑覆盖线上技能。
	 */
	import { goto } from '$app/navigation';
	import Button from '../../lib/components/Button.svelte';
	import { AdminApiError, importSkill, previewSkillImport } from '#lib/api';
	import { errorText, t, type Locale } from '#lib/i18n';
	import { pushToast } from '#lib/toast.svelte';
	import { appPath } from '#lib/paths';
	import type { SkillImportPreview } from '#lib/types';

	interface Props {
		locale: Locale;
	}

	let { locale }: Props = $props();

	let file = $state<File | null>(null);
	let preview = $state<SkillImportPreview | null>(null);
	let error = $state<{ title: string; detail: string } | null>(null);
	let busy = $state(false);
	let overwrite = $state(false);

	/** 把一次失败翻成「词典标题 + 服务端具体原因」。 */
	function describe(cause: unknown): { title: string; detail: string } {
		if (cause instanceof AdminApiError) {
			return {
				title: errorText(locale, cause.code, cause.message),
				detail: cause.message
			};
		}
		return { title: errorText(locale, 'operation_failed'), detail: '' };
	}

	function onPick(event: Event): void {
		const input = event.currentTarget as HTMLInputElement;
		file = input.files?.[0] ?? null;
		// 换了文件，上一次的预览与覆盖勾选就作废。
		preview = null;
		overwrite = false;
		error = null;
	}

	async function onPreview(): Promise<void> {
		if (!file || busy) return;
		busy = true;
		error = null;
		preview = null;
		overwrite = false;
		try {
			preview = await previewSkillImport(file);
		} catch (cause) {
			error = describe(cause);
		} finally {
			busy = false;
		}
	}

	async function onImport(): Promise<void> {
		if (!file || busy) return;
		busy = true;
		error = null;
		try {
			const result = await importSkill(file, overwrite);
			pushToast({ kind: 'success', message: t(locale, 'toast.imported') });
			await goto(`${appPath('/skills')}?edit=${encodeURIComponent(result.item.code)}`, {
				invalidateAll: true
			});
		} catch (cause) {
			error = describe(cause);
		} finally {
			busy = false;
		}
	}
</script>

<div class="flex flex-col gap-3">
	<p class="text-sm text-ink-muted">{t(locale, 'skills.import.hint')}</p>
	<p class="rounded-card bg-surface-2 px-3 py-2 font-mono text-xs text-ink-muted">
		{t(locale, 'skills.import.structure')}
	</p>

	<div class="flex flex-wrap items-end gap-3">
		<label class="flex flex-col gap-1 text-sm">
			<span class="font-medium">{t(locale, 'skills.import.fileField')}</span>
			<input type="file" accept=".zip,application/zip" onchange={onPick} />
		</label>
		<Button variant="secondary" onclick={onPreview} busy={busy} busyLabel="解析中…">
			{preview ? t(locale, 'skills.import.reparse') : t(locale, 'skills.import.preview')}
		</Button>
	</div>

	{#if file}
		<p class="text-xs text-ink-muted">
			{t(locale, 'skills.import.selected', { name: file.name, size: file.size })}
		</p>
	{:else}
		<p class="text-xs text-ink-muted">{t(locale, 'skills.import.noFile')}</p>
	{/if}

	{#if error}
		<div class="rounded-card border border-danger bg-surface px-3 py-2 text-sm text-danger">
			<p>{error.title}</p>
			{#if error.detail && error.detail !== error.title}
				<p class="mt-1 text-xs opacity-80">{error.detail}</p>
			{/if}
		</div>
	{/if}

	{#if preview}
		<section class="flex flex-col gap-3 rounded-card border border-line p-4">
			<h3 class="text-sm font-semibold">{t(locale, 'skills.import.previewTitle')}</h3>
			<dl class="grid grid-cols-1 gap-2 text-sm md:grid-cols-2">
				<div>
					<dt class="text-xs text-ink-muted">{t(locale, 'skills.field.code')}</dt>
					<dd class="font-mono text-xs">{preview.package.code}</dd>
				</div>
				<div>
					<dt class="text-xs text-ink-muted">{t(locale, 'skills.field.runtimeProfile')}</dt>
					<dd class="font-mono text-xs">
						{preview.package.runtime.profile}{preview.package.runtime.image
							? ` · ${preview.package.runtime.image}`
							: ''}
					</dd>
				</div>
				<div class="md:col-span-2">
					<dt class="text-xs text-ink-muted">{t(locale, 'skills.field.description')}</dt>
					<dd>{preview.package.description}</dd>
				</div>
				{#if preview.package.cliEntry}
					<div class="md:col-span-2">
						<dt class="text-xs text-ink-muted">{t(locale, 'skills.field.cliEntry')}</dt>
						<dd class="font-mono text-xs">{preview.package.cliEntry}</dd>
					</div>
				{/if}
				{#if preview.package.license}
					<div>
						<dt class="text-xs text-ink-muted">{t(locale, 'skills.field.license')}</dt>
						<dd>{preview.package.license}</dd>
					</div>
				{/if}
				{#if preview.package.compatibility}
					<div>
						<dt class="text-xs text-ink-muted">{t(locale, 'skills.field.compatibility')}</dt>
						<dd>{preview.package.compatibility}</dd>
					</div>
				{/if}
				{#if preview.package.allowedTools.length > 0}
					<div class="md:col-span-2">
						<dt class="text-xs text-ink-muted">{t(locale, 'skills.field.allowedTools')}</dt>
						<dd class="font-mono text-xs">{preview.package.allowedTools.join(', ')}</dd>
					</div>
				{/if}
			</dl>

			<details class="rounded-card border border-line p-3">
				<summary class="cursor-pointer text-sm font-medium">
					{t(locale, 'skills.section.body')} ·
					{t(locale, 'skills.import.bodyChars', { count: preview.package.bodyChars })}
				</summary>
				<pre class="mt-2 max-h-64 overflow-auto whitespace-pre-wrap text-xs">{preview.package.body}</pre>
			</details>

			<div class="flex flex-col gap-1">
				<span class="text-xs font-medium text-ink-muted">
					{t(locale, 'skills.import.resources', { count: preview.package.resources.length })}
					·
					{t(locale, 'skills.import.totalBytes', { count: preview.package.totalResourceBytes })}
				</span>
				{#if preview.package.resources.length === 0}
					<p class="text-xs text-ink-muted">{t(locale, 'skills.import.noResources')}</p>
				{:else}
					<ul class="flex flex-col gap-1 text-xs">
						{#each preview.package.resources as item (item.path)}
							<li class="flex items-center justify-between gap-2 rounded-card bg-surface-2 px-2 py-1">
								<span class="font-mono">{item.path}</span>
								<span class="text-ink-muted">
									{item.isText
										? t(locale, 'skills.resources.text')
										: t(locale, 'skills.resources.binary')}
									· {item.sizeBytes} B
								</span>
							</li>
						{/each}
					</ul>
				{/if}
			</div>

			<div class="flex flex-col gap-1">
				<span class="text-xs font-medium text-ink-muted">{t(locale, 'skills.import.warnings')}</span>
				{#if preview.warnings.length === 0}
					<p class="text-xs text-ink-muted">{t(locale, 'skills.import.noWarnings')}</p>
				{:else}
					<ul class="list-disc pl-5 text-xs">
						{#each preview.warnings as warning (warning)}
							<li>{warning}</li>
						{/each}
					</ul>
				{/if}
			</div>

			<p class="text-xs text-ink-muted">{t(locale, 'skills.import.draftNote')}</p>

			{#if preview.conflict}
				<div class="rounded-card border border-danger bg-surface px-3 py-2 text-sm">
					<p>
						{preview.conflict.archived
							? t(locale, 'skills.import.conflictArchived')
							: t(locale, 'skills.import.conflict', {
									version: preview.conflict.version,
									status: t(
										locale,
										`skills.status.${preview.conflict.status}` as 'skills.status.published'
									)
								})}
					</p>
					<label class="mt-2 flex items-center gap-2">
						<input type="checkbox" bind:checked={overwrite} />
						<span>{t(locale, 'skills.import.overwrite')}</span>
					</label>
					<p class="mt-1 text-xs text-ink-muted">{t(locale, 'skills.import.overwriteHint')}</p>
				</div>
			{/if}

			<div class="flex gap-2">
				<Button
					variant="primary"
					onclick={onImport}
					busy={busy}
					disabled={Boolean(preview.conflict) && !overwrite}
					busyLabel="导入中…"
				>
					{t(locale, 'skills.import.confirm')}
				</Button>
			</div>
		</section>
	{/if}
</div>
