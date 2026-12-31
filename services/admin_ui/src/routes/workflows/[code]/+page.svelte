<script lang="ts">
	import { onMount } from 'svelte';
	import '../../../lib/workflow-editor.css';
	import { ADMIN_BASE, appPath } from '#lib/paths';
	import { t, type Locale } from '#lib/i18n';
	import { notifyDirtyChange, setDirtyProbe } from '#lib/dirty.svelte';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const locale = $derived(data.locale as Locale);
	const workflow = $derived(data.workflow);
	function l(zh: string, en: string): string {
		return locale === 'zh-CN' ? zh : en;
	}

	const editorState = $derived(
		JSON.stringify({
			code: workflow.code,
			name: workflow.name,
			description: workflow.description,
			version: workflow.version,
			enabled: workflow.enabled,
			canWrite: data.canWrite,
			definition: workflow.definition,
			agents: data.agents
		})
	);

	/** 画布保存/校验直连 admin-web；CSRF 令牌来自根布局的会话摘要。 */
	const csrfToken = $derived(data.session?.csrfToken ?? '');

	interface EditorWindow extends Window {
		WorkflowEditor?: {
			mount: () => void;
			destroy?: () => void;
			state?: { dirty?: boolean };
		};
		WorkflowEditorCore?: unknown;
		__WORKFLOW_EDITOR_DISABLE_AUTO_INIT__?: boolean;
	}

	/** 顺序加载两份画布脚本；脚本直接调用 admin-web 的 JSON API（带会话 CSRF）。 */
	function loadScript(src: string, marker: string): Promise<void> {
		return new Promise((resolve, reject) => {
			const existing = document.querySelector<HTMLScriptElement>(
				`script[data-workflow-editor="${marker}"]`
			);
			if (existing) {
				if (existing.dataset.loaded === 'true') {
					resolve();
					return;
				}
				existing.addEventListener('load', () => resolve(), { once: true });
				existing.addEventListener('error', () => reject(new Error(`load ${src}`)), { once: true });
				return;
			}
			const script = document.createElement('script');
			script.src = src;
			script.async = false;
			script.dataset.workflowEditor = marker;
			script.addEventListener(
				'load',
				() => {
					script.dataset.loaded = 'true';
					resolve();
				},
				{ once: true }
			);
			script.addEventListener('error', () => reject(new Error(`load ${src}`)), { once: true });
			document.head.appendChild(script);
		});
	}

	async function ensureEditorScripts(): Promise<void> {
		const w = window as EditorWindow;
		if (w.WorkflowEditor?.mount) return;
		w.__WORKFLOW_EDITOR_DISABLE_AUTO_INIT__ = true;
		await loadScript(`${ADMIN_BASE}/workflow-editor-core.js`, 'core');
		await loadScript(`${ADMIN_BASE}/workflow-editor.js`, 'editor');
	}

	onMount(() => {
		let cancelled = false;
		let cleanup: (() => void) | undefined;
		ensureEditorScripts()
			.then(() => {
				if (cancelled) return;
				const w = window as EditorWindow;
				w.WorkflowEditor?.mount();
				// P2 未保存徽标：编辑器 `state.dirty` 是普通对象字段、无响应性。
				// 把它包成访问器，画布拖拽/撤销/保存等任何翻转都能实时通知徽标；
				// 脏判定与离开拦截仍以 `state.dirty` 为单一来源。
				const st = w.WorkflowEditor?.state;
				if (st) {
					let dirtyValue = Boolean(st.dirty);
					Object.defineProperty(st, 'dirty', {
						get: () => dirtyValue,
						set: (next: boolean) => {
							const v = Boolean(next);
							if (v !== dirtyValue) {
								dirtyValue = v;
								notifyDirtyChange();
							}
						},
						configurable: true
					});
				}
				setDirtyProbe(() => Boolean(w.WorkflowEditor?.state?.dirty));
				// 评审盲区①：底部保存小表单的名称/描述/启停不在画布撤销体系里，
				// 改动不会置 state.dirty。这里监听并写回编辑器状态，脏判定保持单一
				// 来源——保存成功后编辑器自己清零，不会有残留误报。
				const saveForm = document.querySelector<HTMLFormElement>('form.workflow-editor-save-form');
				const markFormDirty = () => {
					const st = w.WorkflowEditor?.state;
					if (st) st.dirty = true;
				};
				if (saveForm) {
					saveForm.addEventListener('input', markFormDirty);
					saveForm.addEventListener('change', markFormDirty);
				}
				cleanup = () => {
					if (saveForm) {
						saveForm.removeEventListener('input', markFormDirty);
						saveForm.removeEventListener('change', markFormDirty);
					}
					w.WorkflowEditor?.destroy?.();
				};
			})
			.catch((cause) => console.error('[workflow-editor]', cause));
		return () => {
			cancelled = true;
			setDirtyProbe(null);
			cleanup?.();
		};
	});
</script>

<svelte:head>
	<title>{workflow.name} · {t(locale, 'workflows.canvas.title')}</title>
</svelte:head>

<section class="workflow-editor-page flex flex-col gap-3" data-csrf={csrfToken}>
	<header class="flex flex-wrap items-center justify-between gap-3">
		<div class="flex flex-wrap items-baseline gap-3">
			<a class="text-sm text-ink-muted hover:underline" href={appPath('/workflows')}>
				← {t(locale, 'common.back')}
			</a>
			<h1 class="text-2xl font-semibold">{workflow.name}</h1>
			<span class="font-mono text-xs text-ink-muted">{workflow.code}</span>
		</div>
		<span class="status-badge">
			{workflow.enabled ? t(locale, 'common.enabled') : t(locale, 'common.disabled')}
		</span>
	</header>

	{#if data.notice === 'updated'}
		<div class="rounded-card border border-line bg-surface px-4 py-2 text-sm text-ink-muted">
			{l('已保存修改', 'Changes saved')}
		</div>
	{:else if data.notice === 'invalid'}
		<div class="rounded-card border border-danger bg-surface px-4 py-2 text-sm text-danger">
			{l(
				'保存失败：工作流定义未通过校验，请修改后重试。',
				'Save failed: the workflow definition is invalid. Fix it and try again.'
			)}
		</div>
	{/if}

	<section class="surface workflow-editor-toolbar">
		<div class="workflow-editor-toolbar-actions">
			<button class="btn btn-secondary btn-small" type="button" id="workflow-editor-undo" disabled={!data.canWrite}>
				{l('撤销', 'Undo')}
			</button>
			<button class="btn btn-secondary btn-small" type="button" id="workflow-editor-redo" disabled={!data.canWrite}>
				{l('重做', 'Redo')}
			</button>
			<button class="btn btn-secondary btn-small" type="button" id="workflow-editor-layout" disabled={!data.canWrite}>
				{l('自动布局', 'Auto layout')}
			</button>
			<button class="btn btn-secondary btn-small" type="button" id="workflow-editor-fit" disabled={!data.canWrite}>
				{l('适应画布', 'Fit canvas')}
			</button>
			<button class="btn btn-secondary btn-small" type="button" id="workflow-editor-json-toggle">
				JSON
			</button>
		</div>
	</section>

	<div class="workflow-editor-layout">
		<aside class="surface workflow-editor-palette-panel">
			<h2>{l('节点面板', 'Node palette')}</h2>
			<div class="workflow-palette">
				<button class="btn btn-secondary workflow-palette-item" type="button" data-node-type="agent">
					{l('Agent 节点', 'Agent node')}
				</button>
				<button class="btn btn-secondary workflow-palette-item" type="button" data-node-type="approval">
					{l('审批节点', 'Approval node')}
				</button>
				<button class="btn btn-secondary workflow-palette-item" type="button" data-node-type="interact">
					{l('用户交互节点', 'User-interact node')}
				</button>
				<button class="btn btn-secondary workflow-palette-item" type="button" data-node-type="dispatcher">
					{l('调度智能体节点', 'Dispatcher node')}
				</button>
				<button class="btn btn-secondary workflow-palette-item" type="button" data-node-type="parallel">
					{l('并行节点', 'Parallel node')}
				</button>
			</div>
			<h3>{l('可用 Agent', 'Available agents')}</h3>
			<ul>
				{#each data.agents as agent (agent.code)}
					<li class="workflow-agent-item">
						<span>{agent.name} </span>
						<small class="block-muted">{agent.code}</small>
					</li>
				{/each}
			</ul>
		</aside>

		<div class="workflow-editor-canvas-wrap">
			<div id="workflow-editor-canvas" class="workflow-editor-canvas"></div>
		</div>

		<aside class="surface workflow-editor-inspector-panel">
			<h2>{l('属性检查器', 'Inspector')}</h2>
			<div id="workflow-editor-inspector" class="workflow-editor-inspector"></div>
		</aside>
	</div>

	<div id="workflow-editor-errorbar" class="workflow-editor-errorbar" hidden>
		<ul id="workflow-editor-errors" class="workflow-editor-errors"></ul>
	</div>

	<div id="workflow-editor-json-panel" class="surface workflow-editor-json-panel" hidden>
		<pre id="workflow-editor-json" class="workflow-editor-json">{JSON.stringify(workflow.definition, null, 2)}</pre>
	</div>

	<textarea
		id="workflow-editor-state"
		name="workflow_editor_state"
		rows="1"
		readonly
		class="workflow-editor-state"
	>{editorState}</textarea>

	{#if data.canWrite}
		<form class="workflow-editor-save-form" data-code={workflow.code}>
			<label>
				<span>{t(locale, 'common.name')}</span>
				<input name="name" value={workflow.name} required />
			</label>
			<label>
				<span>{t(locale, 'common.description')}</span>
				<input name="description" value={workflow.description} />
			</label>
			<label>
				<span>{t(locale, 'common.enabled')}</span>
				<select name="enabled">
					<option value="1" selected={workflow.enabled}>{l('是', 'Yes')}</option>
					<option value="0" selected={!workflow.enabled}>{l('否', 'No')}</option>
				</select>
			</label>
			<input
				type="hidden"
				name="definition"
				id="workflow-editor-definition"
				value={JSON.stringify(workflow.definition)}
			/>
			<input type="hidden" name="next" id="workflow-editor-next" value={appPath(`/workflows/${workflow.code}`)} />
			<button class="btn btn-primary" type="submit">{l('保存工作流', 'Save workflow')}</button>
		</form>
	{:else}
		<div class="workflow-editor-save-form">
			<span class="status-badge">{l('只读', 'Read only')}</span>
		</div>
	{/if}
</section>
