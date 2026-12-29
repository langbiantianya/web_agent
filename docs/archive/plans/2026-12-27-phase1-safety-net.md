# 阶段 1：P0 安全网 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 管理端不再有任何一击生效的破坏性操作，不再静默丢弃未保存的输入，提交有进行中与成功反馈。

**Architecture:** 新增五个共享能力（`Button` 组件、toast 栈、promise 式确认框、脏状态守卫、结构守卫测试），挂到根布局；然后逐页把破坏性操作接上确认、把表单接上脏状态与提交状态、把撤销条换成持久 toast。前端不新增依赖：vitest 环境是 `node`（`vitest.config.ts`），所以组件行为用「纯逻辑模块 + Python 源码结构守卫」来钉，不引入 jsdom / testing-library。

**Tech Stack:** SvelteKit 3、Svelte 5（runes，`.svelte.ts` 命名才能用 `$state`）、TypeScript 6、Tailwind 4、vitest 5、pytest（结构守卫）。

**设计文档：** `docs/superpowers/specs/2026-12-27-admin-ui-usability-and-tenant-removal-design.md`（§6）

**前置：** 阶段 0（去多租户）已完成——本阶段会改 `routes/access/+page.svelte`，那个文件在阶段 0 里已经动过。

## Global Constraints

- 不新增 npm 依赖，不改 `vitest.config.ts` 的 `environment: 'node'`。
- 状态模块必须命名 `*.svelte.ts`（Svelte 5 的 runes 在 `.ts` 里不会被编译）。
- 组件只用现有 Tailwind 令牌（`rounded-card`、`bg-surface`、`border-line`、`text-danger`、`bg-accent`、`text-accent-ink`），不改 `src/app.css`。
- 确认文案必须写清**资源名 + 后果**，不允许只写"确定吗？"。
- 提交成功后必须 `setDirty(false)`，否则守卫会拦下保存后的跳转。
- 不提交 `git commit`，除非用户明确要求。

---

### Task 1: toast 栈

**Files:**
- Create: `services/admin_ui/src/lib/toast.svelte.ts`
- Create: `services/admin_ui/src/lib/components/ToastHost.svelte`
- Modify: `services/admin_ui/src/routes/+layout.svelte`
- Test: `services/admin_ui/tests/toast.test.ts`

**Interfaces:**
- Produces:
  - `type ToastKind = 'success' | 'error' | 'info'`
  - `interface ToastItem { id: number; kind: ToastKind; message: string; timeout: number; action?: { label: string; run: () => void | Promise<void> } }`
  - `pushToast(input: { kind?: ToastKind; message: string; timeout?: number; action?: ToastItem['action'] }): number`（默认 `kind: 'info'`、`timeout: 6000`；`timeout: 0` 表示不自动消失）
  - `dismissToast(id: number): void`
  - `toasts: { readonly items: ToastItem[] }`

- [ ] **Step 1: 写失败测试**

```ts
// services/admin_ui/tests/toast.test.ts
import { beforeEach, describe, expect, it } from 'vitest';
import { dismissToast, pushToast, toasts } from '../src/lib/toast.svelte';

describe('toast 栈', () => {
	beforeEach(() => {
		for (const item of [...toasts.items]) dismissToast(item.id);
	});

	it('push 后进入列表，dismiss 后移除', () => {
		const id = pushToast({ kind: 'success', message: '已保存' });
		expect(toasts.items.map((t) => t.id)).toContain(id);
		dismissToast(id);
		expect(toasts.items.map((t) => t.id)).not.toContain(id);
	});

	it('默认 kind 为 info、timeout 为 6000', () => {
		pushToast({ message: '提示' });
		const last = toasts.items.at(-1)!;
		expect(last.kind).toBe('info');
		expect(last.timeout).toBe(6000);
	});

	it('timeout 为 0 时不自动消失', () => {
		const id = pushToast({ message: '常驻', timeout: 0 });
		expect(toasts.items.find((t) => t.id === id)?.timeout).toBe(0);
	});
});
```

- [ ] **Step 2: 运行确认失败**

Run: `cd services/admin_ui && npm run test -- toast`
Expected: FAIL（`Cannot find module '../src/lib/toast.svelte'`）

- [ ] **Step 3: 实现状态模块**

```ts
// services/admin_ui/src/lib/toast.svelte.ts
export type ToastKind = 'success' | 'error' | 'info';

export interface ToastItem {
	id: number;
	kind: ToastKind;
	message: string;
	timeout: number;
	action?: { label: string; run: () => void | Promise<void> };
}

let nextId = 1;
let items = $state<ToastItem[]>([]);

export const toasts = {
	get items(): ToastItem[] {
		return items;
	}
};

export function pushToast(input: {
	kind?: ToastKind;
	message: string;
	timeout?: number;
	action?: ToastItem['action'];
}): number {
	const id = nextId++;
	items = [
		...items,
		{
			id,
			kind: input.kind ?? 'info',
			message: input.message,
			timeout: input.timeout ?? 6000,
			action: input.action
		}
	];
	return id;
}

export function dismissToast(id: number): void {
	items = items.filter((item) => item.id !== id);
}
```

- [ ] **Step 4: 实现宿主组件并挂载**

```svelte
<!-- services/admin_ui/src/lib/components/ToastHost.svelte -->
<script lang="ts">
	import { dismissToast, toasts, type ToastItem } from '#lib/toast.svelte';

	function startTimer(item: ToastItem): void {
		if (item.timeout <= 0) return;
		setTimeout(() => dismissToast(item.id), item.timeout);
	}

	async function runAction(item: ToastItem): Promise<void> {
		await item.action?.run();
		dismissToast(item.id);
	}
</script>

<div class="fixed right-4 bottom-4 z-50 flex w-80 flex-col gap-2" aria-live="polite">
	{#each toasts.items as item (item.id)}
		<div
			class="flex items-start gap-3 rounded-card border bg-surface px-3 py-2 text-sm shadow-sm {item.kind ===
			'error'
				? 'border-danger text-danger'
				: 'border-line text-ink'}"
			role={item.kind === 'error' ? 'alert' : 'status'}
		>
			<span class="min-w-0 flex-1">{item.message}</span>
			{#if item.action}
				<button
					class="shrink-0 rounded-card border border-line px-2 py-1 text-xs"
					type="button"
					onclick={() => runAction(item)}
				>
					{item.action.label}
				</button>
			{/if}
			<button
				class="shrink-0 rounded-card border border-line px-2 py-1 text-xs"
				type="button"
				aria-label="关闭提示"
				onclick={() => dismissToast(item.id)}
			>
				×
			</button>
		</div>
	{/each}
</div>
```

在 `routes/+layout.svelte` 的 `{#if data.bare}` 与 `{:else}` 两个分支之后（`</div>` 之后、`{/if}` 之后）各渲染一次 `<ToastHost />`（登录页也要能提示），并 import。

- [ ] **Step 5: 运行测试与类型检查**

Run: `cd services/admin_ui && npm run test -- toast && npm run check`
Expected: PASS

---

### Task 2: promise 式确认框

**Files:**
- Create: `services/admin_ui/src/lib/confirm.svelte.ts`
- Create: `services/admin_ui/src/lib/components/ConfirmHost.svelte`
- Modify: `services/admin_ui/src/routes/+layout.svelte`
- Test: `services/admin_ui/tests/confirm.test.ts`

**Interfaces:**
- Consumes: `pushToast`（确认框异常时提示）。
- Produces:
  - `interface ConfirmOptions { title: string; description: string; confirmLabel: string; cancelLabel?: string; danger?: boolean }`
  - `askConfirm(options: ConfirmOptions): Promise<boolean>`
  - `resolveConfirm(value: boolean): void`
  - `pendingConfirm: { readonly current: ConfirmOptions | null }`

- [ ] **Step 1: 写失败测试**

```ts
// services/admin_ui/tests/confirm.test.ts
import { describe, expect, it } from 'vitest';
import { askConfirm, pendingConfirm, resolveConfirm } from '../src/lib/confirm.svelte';

describe('askConfirm', () => {
	it('resolveConfirm(true) 让 Promise 兑现为 true', async () => {
		const pending = askConfirm({ title: '删除 Agent', description: '不可撤销', confirmLabel: '删除' });
		expect(pendingConfirm.current?.title).toBe('删除 Agent');
		resolveConfirm(true);
		await expect(pending).resolves.toBe(true);
		expect(pendingConfirm.current).toBeNull();
	});

	it('resolveConfirm(false) 让 Promise 兑现为 false', async () => {
		const pending = askConfirm({ title: '归档技能', description: '被引用的智能体会失效', confirmLabel: '归档' });
		resolveConfirm(false);
		await expect(pending).resolves.toBe(false);
	});

	it('同时只保留一个待确认请求', async () => {
		const first = askConfirm({ title: 'A', description: 'a', confirmLabel: 'a' });
		const second = askConfirm({ title: 'B', description: 'b', confirmLabel: 'b' });
		resolveConfirm(false);
		resolveConfirm(false);
		await expect(first).resolves.toBe(false);
		await expect(second).resolves.toBe(false);
	});
});
```

- [ ] **Step 2: 运行确认失败**

Run: `cd services/admin_ui && npm run test -- confirm`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现状态模块**

```ts
// services/admin_ui/src/lib/confirm.svelte.ts
export interface ConfirmOptions {
	title: string;
	description: string;
	confirmLabel: string;
	cancelLabel?: string;
	danger?: boolean;
}

type Resolver = (value: boolean) => void;

let current = $state<ConfirmOptions | null>(null);
let resolver: Resolver | null = null;
let queue: { options: ConfirmOptions; resolve: Resolver }[] = [];

export const pendingConfirm = {
	get current(): ConfirmOptions | null {
		return current;
	}
};

export function askConfirm(options: ConfirmOptions): Promise<boolean> {
	return new Promise<boolean>((resolve) => {
		if (resolver) {
			queue.push({ options, resolve });
			return;
		}
		current = options;
		resolver = resolve;
	});
}

export function resolveConfirm(value: boolean): void {
	const done = resolver;
	resolver = null;
	current = null;
	done?.(value);
	const next = queue.shift();
	if (next) {
		current = next.options;
		resolver = next.resolve;
	}
}
```

- [ ] **Step 4: 实现宿主组件并挂载**

```svelte
<!-- services/admin_ui/src/lib/components/ConfirmHost.svelte -->
<script lang="ts">
	import { pendingConfirm, resolveConfirm } from '#lib/confirm.svelte';

	let dialog = $state<HTMLDialogElement | null>(null);

	$effect(() => {
		if (pendingConfirm.current && dialog && !dialog.open) dialog.showModal();
		if (!pendingConfirm.current && dialog?.open) dialog.close();
	});
</script>

<dialog
	bind:this={dialog}
	class="rounded-card border border-line bg-surface p-5 text-ink backdrop:bg-black/40"
	onclose={() => resolveConfirm(false)}
>
	{#if pendingConfirm.current}
		<h2 class="text-lg font-medium">{pendingConfirm.current.title}</h2>
		<p class="mt-2 text-sm text-ink-muted">{pendingConfirm.current.description}</p>
		<div class="mt-4 flex justify-end gap-2">
			<button
				class="rounded-card border border-line px-3 py-2 text-sm"
				type="button"
				onclick={() => resolveConfirm(false)}
			>
				{pendingConfirm.current.cancelLabel ?? '取消'}
			</button>
			<button
				class="rounded-card px-3 py-2 text-sm {pendingConfirm.current.danger
					? 'border border-danger text-danger'
					: 'bg-accent text-accent-ink'}"
				type="button"
				onclick={() => resolveConfirm(true)}
			>
				{pendingConfirm.current.confirmLabel}
			</button>
		</div>
	{/if}
</dialog>
```

在 `routes/+layout.svelte` 挂 `<ConfirmHost />`（与 `ToastHost` 同级，两个分支各一次）。

- [ ] **Step 5: 运行测试与类型检查**

Run: `cd services/admin_ui && npm run test -- confirm && npm run check`
Expected: PASS

---

### Task 3: 脏状态守卫

**Files:**
- Create: `services/admin_ui/src/lib/dirty.svelte.ts`
- Create: `services/admin_ui/src/lib/components/DirtyGuard.svelte`
- Modify: `services/admin_ui/src/routes/+layout.svelte`
- Modify: `services/admin_ui/static/workflow-editor.js:2128-2134`（保存成功后清 dirty）
- Test: `services/admin_ui/tests/dirty.test.ts`

**Interfaces:**
- Consumes: `askConfirm`。
- Produces:
  - `setDirty(value: boolean): void`
  - `isDirty(): boolean`（= 本地标记 || 外部探针）
  - `setDirtyProbe(probe: (() => boolean) | null): void`（画布用：读 `window.WorkflowEditor?.state?.dirty`）
  - `trackFormDirty(form: HTMLFormElement): () => void`（监听 `input` / `change`，返回清理函数）

- [ ] **Step 1: 写失败测试**

```ts
// services/admin_ui/tests/dirty.test.ts
import { beforeEach, describe, expect, it } from 'vitest';
import { isDirty, setDirty, setDirtyProbe } from '../src/lib/dirty.svelte';

describe('脏状态', () => {
	beforeEach(() => {
		setDirty(false);
		setDirtyProbe(null);
	});

	it('默认不脏', () => {
		expect(isDirty()).toBe(false);
	});

	it('setDirty(true) 后为脏', () => {
		setDirty(true);
		expect(isDirty()).toBe(true);
	});

	it('外部探针为真时也为脏', () => {
		setDirtyProbe(() => true);
		expect(isDirty()).toBe(true);
	});

	it('setDirty(false) 且探针为假时恢复干净', () => {
		setDirty(true);
		setDirtyProbe(() => false);
		setDirty(false);
		expect(isDirty()).toBe(false);
	});
});
```

- [ ] **Step 2: 运行确认失败**

Run: `cd services/admin_ui && npm run test -- dirty`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现状态模块**

```ts
// services/admin_ui/src/lib/dirty.svelte.ts
let flag = $state(false);
let probe: (() => boolean) | null = null;

export function setDirty(value: boolean): void {
	flag = value;
}

export function setDirtyProbe(next: (() => boolean) | null): void {
	probe = next;
}

export function isDirty(): boolean {
	return flag || (probe?.() ?? false);
}

/** 监听表单输入；返回清理函数。 */
export function trackFormDirty(form: HTMLFormElement): () => void {
	const mark = () => setDirty(true);
	form.addEventListener('input', mark);
	form.addEventListener('change', mark);
	return () => {
		form.removeEventListener('input', mark);
		form.removeEventListener('change', mark);
	};
}
```

- [ ] **Step 4: 实现守卫组件并挂载**

```svelte
<!-- services/admin_ui/src/lib/components/DirtyGuard.svelte -->
<script lang="ts">
	import { beforeNavigate, goto } from '$app/navigation';
	import { askConfirm } from '#lib/confirm.svelte';
	import { isDirty, setDirty } from '#lib/dirty.svelte';

	beforeNavigate((nav) => {
		if (!isDirty()) return;
		if (nav.type === 'leave') {
			nav.cancel();
			return;
		}
		nav.cancel();
		const target = nav.to?.url;
		if (!target) return;
		void askConfirm({
			title: '放弃未保存的修改？',
			description: '当前页有未保存的改动，离开后这些改动会丢失。',
			confirmLabel: '放弃并离开',
			cancelLabel: '留在这里',
			danger: true
		}).then((ok) => {
			if (!ok) return;
			setDirty(false);
			void goto(target, { invalidateAll: true });
		});
	});

	$effect(() => {
		const handler = (event: BeforeUnloadEvent) => {
			if (!isDirty()) return;
			event.preventDefault();
			event.returnValue = '';
		};
		window.addEventListener('beforeunload', handler);
		return () => window.removeEventListener('beforeunload', handler);
	});
</script>
```

在 `routes/+layout.svelte` 挂 `<DirtyGuard />`（两个分支各一次；登录页无表单改动也无妨）。

- [ ] **Step 5: 画布保存成功后清 dirty**

`static/workflow-editor.js` 的保存成功分支（约 2128-2133 行）在 `globalThis.location.href = ...` 之前加一行：

```js
    state.dirty = false;
```

否则保存触发的整页跳转会先被 `beforeunload` 拦下。

- [ ] **Step 6: 运行测试与类型检查**

Run: `cd services/admin_ui && npm run test -- dirty && npm run check`
Expected: PASS

---

### Task 4: Button 组件

**Files:**
- Create: `services/admin_ui/src/lib/components/Button.svelte`
- Modify: `services/admin_ui/src/routes/**/*.svelte`（12 个文件里重复的按钮类名）
- Test: 无单测（纯展示）；由 Task 9 的结构守卫覆盖

**Interfaces:**
- Produces: `Button` props：`variant?: 'primary' | 'secondary' | 'danger'`（默认 `secondary`）、`type?: 'button' | 'submit'`（默认 `button`）、`busy?: boolean`、`disabled?: boolean`、`busyLabel?: string`、`onclick?: (event: MouseEvent) => void`、`children: Snippet`。

- [ ] **Step 1: 实现组件**

```svelte
<!-- services/admin_ui/src/lib/components/Button.svelte -->
<script lang="ts">
	import type { Snippet } from 'svelte';

	interface Props {
		variant?: 'primary' | 'secondary' | 'danger';
		type?: 'button' | 'submit';
		busy?: boolean;
		disabled?: boolean;
		busyLabel?: string;
		onclick?: (event: MouseEvent) => void;
		children: Snippet;
	}

	let {
		variant = 'secondary',
		type = 'button',
		busy = false,
		disabled = false,
		busyLabel = '处理中…',
		onclick,
		children
	}: Props = $props();

	const base = 'rounded-card px-3 py-2 text-sm disabled:opacity-60';
	const variants = {
		primary: 'bg-accent text-accent-ink',
		secondary: 'border border-line bg-surface',
		danger: 'border border-danger text-danger'
	};
</script>

<button
	class="{base} {variants[variant]}"
	{type}
	disabled={disabled || busy}
	aria-busy={busy}
	{onclick}
>
	{#if busy}{busyLabel}{:else}{@render children()}{/if}
</button>
```

- [ ] **Step 2: 逐页替换**

Run: `cd services/admin_ui && grep -rn "rounded-card bg-accent\|rounded-card border border-line px-3 py-2\|rounded-card border border-danger" src/routes src/lib/components`
把每个 `<button class="…">` 换成 `<Button variant="…">`，保留原有 `type` / `onclick` / `disabled`。行内小按钮（`px-2 py-1 text-xs`）保持原样，不强行统一尺寸。

- [ ] **Step 3: 校验**

Run: `cd services/admin_ui && npm run check && npm run build`
Expected: PASS

---

### Task 5: 破坏性操作接确认

**Files:**
- Modify: `services/admin_ui/src/routes/agents/+page.svelte:90-93`（delete）
- Modify: `services/admin_ui/src/routes/llm/+page.svelte`、`mcp/+page.svelte`、`workflows/+page.svelte`（各自 delete 分支）
- Modify: `services/admin_ui/src/routes/skills/+page.svelte:145-150`（归档）
- Modify: `services/admin_ui/src/routes/oauth-providers/+page.svelte:83-85`（删除）
- Modify: `services/admin_ui/src/routes/access/+page.svelte:223-227`（删角色）
- Modify: `services/admin_ui/src/routes/access/mappings/+page.svelte:135-143`（删映射）
- Modify: `services/admin_ui/src/routes/platform-admins/+page.svelte:56-59,156-164`（重置口令、删除）
- Test: `tests/test_admin_ui_safety_guards.py`（Task 9 写）

**Interfaces:**
- Consumes: `askConfirm`（Task 2）。

- [ ] **Step 1: 统一接入方式**

每个页面的提交处理里，在执行破坏性动作前插入确认。以 Agent 页为例（`routes/agents/+page.svelte` 的 `onSubmit`）：

```ts
			} else if (action === 'delete') {
				const code = fieldText(fd, 'code');
				const ok = await askConfirm({
					title: `删除 Agent「${code}」`,
					description: '删除后该智能体不再可用，引用它的会话入口会失效。可在删除后的提示里撤销。',
					confirmLabel: '删除',
					danger: true
				});
				if (!ok) return;
				const undoId = await deleteAgent(code);
```

其余页面按同样形状接入，文案按下表：

| 页面 | 动作 | 标题 | 后果说明 |
|---|---|---|---|
| llm | 删除模型配置 | `删除模型配置「{code}」` | 引用它的 Agent 会回落到其它启用端点；没有可用端点时 Agent 无法运行。 |
| mcp | 删除 MCP 服务器 | `删除 MCP 服务器「{code}」` | 它提供的工具会从工具目录消失，已引用这些工具的 Agent 将无法调用。 |
| workflows | 删除工作流 | `删除工作流「{code}」` | 绑定它的 Agent 会失去编排，运行时按单 Agent 兜底。 |
| skills | 归档技能 | `归档技能「{code}」` | 归档后技能停用，已引用它的 Agent 将无法加载该技能。 |
| oauth-providers | 删除身份提供方 | `删除身份提供方「{code}」` | 使用它登录的用户将无法登录，此操作不可撤销。 |
| access | 删除角色 | `删除角色「{code}」` | 该角色的用户会立刻失去对应权限；角色继承关系一并删除。不可撤销。 |
| access/mappings | 删除映射 | `删除角色映射` | 命中该映射的 OAuth 用户将不再获得「{roleCode}」角色。不可撤销。 |
| platform-admins | 重置口令 | `重置「{username}」的口令` | 新口令会发送到其预留联系方式，原口令立即失效。 |
| platform-admins | 删除管理员 | `删除平台管理员「{username}」` | 该账号立即无法登录管理端。 |

- [ ] **Step 2: 校验**

Run: `cd services/admin_ui && npm run check && npm run build`
Expected: PASS

---

### Task 6: 提交状态与成功提示

**Files:**
- Modify: 上述全部带提交的页面 + `services/admin_ui/src/routes/preferences/+page.svelte`、`login/+page.svelte`
- Test: 由 Task 9 结构守卫覆盖

**Interfaces:**
- Consumes: `Button`（Task 4）、`pushToast`（Task 1）、`setDirty`（Task 3）。

- [ ] **Step 1: 每个提交按钮接 busy**

把提交按钮换成 `<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">保存</Button>`（各页 `busy` 状态已存在，只是没接到按钮上）。行内的启停/删除小按钮在 `busy` 时加 `disabled={busy}`。

- [ ] **Step 2: 成功后提示并清脏**

每个成功分支（`await createX / updateX / toggleX` 之后）加：

```ts
				pushToast({ kind: 'success', message: t(locale, 'common.saved') });
				setDirty(false);
```

`i18n.ts` 补 `common.saved`（中：`已保存` / 英：`Saved`）、`common.created`（`已创建` / `Created`）、`common.deleted`（`已删除` / `Deleted`）、`common.toggled`（`已更新状态` / `Status updated`）四个 key，类型联合同步加。

- [ ] **Step 3: 校验**

Run: `cd services/admin_ui && npm run check && npm run test && npm run build`
Expected: PASS

---

### Task 7: 表单脏状态接入

**Files:**
- Modify: `services/admin_ui/src/routes/agents/+page.svelte`、`llm/+page.svelte`、`mcp/+page.svelte`、`skills/+page.svelte`、`workflows/+page.svelte`、`oauth-providers/+page.svelte`、`access/+page.svelte`、`access/mappings/+page.svelte`、`platform-admins/+page.svelte`、`preferences/+page.svelte`
- Modify: `services/admin_ui/src/routes/workflows/[code]/+page.svelte`（画布探针）
- Test: 由 Task 9 结构守卫覆盖

**Interfaces:**
- Consumes: `trackFormDirty`、`setDirty`、`setDirtyProbe`（Task 3）。

- [ ] **Step 1: 表单接脏状态**

每个页面在编辑/新建表单存在时挂监听。以 Agent 页为例，在 `<script>` 里加：

```ts
	import { setDirty, trackFormDirty } from '#lib/dirty.svelte';

	let editForm = $state<HTMLFormElement | null>(null);

	$effect(() => {
		if (!editForm) return;
		setDirty(false);
		const stop = trackFormDirty(editForm);
		return () => {
			stop();
			setDirty(false);
		};
	});
```

并给编辑与新建 `<form>` 加 `bind:this={editForm}`（两个分支各一个变量名，如 `editForm` / `createForm`，各自一个 `$effect`）。

- [ ] **Step 2: 画布接探针**

`routes/workflows/[code]/+page.svelte` 的 `onMount` 里，在 `w.WorkflowEditor?.mount()` 之后：

```ts
				setDirtyProbe(() => Boolean((w.WorkflowEditor as { state?: { dirty?: boolean } })?.state?.dirty));
```

`onMount` 返回的清理函数里 `setDirtyProbe(null)`。

- [ ] **Step 3: 校验**

Run: `cd services/admin_ui && npm run check && npm run build`
Expected: PASS

---

### Task 8: 撤销条改成持久 toast

**Files:**
- Modify: `services/admin_ui/src/routes/agents/+page.svelte:90-96,122-134`（删 `?undo=` 跳转与撤销条）
- Modify: `llm` / `mcp` / `workflows` / `platform-admins` 中同类 `?undo=` 逻辑
- Test: 由 Task 9 结构守卫覆盖

**Interfaces:**
- Consumes: `pushToast`（Task 1）、`undoDelete`（`#lib/api`）。

- [ ] **Step 1: 改成 toast**

Agent 页删除分支改为：

```ts
				const undoId = await deleteAgent(code);
				pushToast({
					kind: 'success',
					message: t(locale, 'common.deleted'),
					timeout: 0,
					action: undoId
						? {
								label: t(locale, 'common.undo'),
								run: async () => {
									await undoDelete(undoId);
									await invalidateAll();
								}
							}
						: undefined
				});
				await invalidateAll();
```

（`invalidateAll` 从 `$app/navigation` 导入；把原来的 `goto(appPath('/agents') + '?undo=…')` 去掉，撤销条 markup 与 `data.undoId` 分支删除。）

- [ ] **Step 2: 清掉 `?undo=` 残留**

Run: `cd services/admin_ui && grep -rn "undo=\|undoId\|data.undoId" src`
Expected: 只剩 `api.ts` 里的 `undoDelete` 与 toast 的 `action`。

- [ ] **Step 3: 校验**

Run: `cd services/admin_ui && npm run check && npm run test && npm run build`
Expected: PASS

---

### Task 9: 权限页草稿隔离

**Files:**
- Modify: `services/admin_ui/src/routes/access/+page.svelte:124-168`（三个 `$effect`）、`:209-238`
- Test: `services/admin_ui/tests/access-draft.test.ts`（新建，纯逻辑）

**Interfaces:**
- Produces: 草稿状态按标签隔离：`roleDraft` / `parentsDraft` 只在 `tab === 'roles'` 且选中角色变化时重置；`bindingSelection` 只在 `tab === 'bindings'` 且数据刷新时重置；保存角色不再触发 bindings 草稿重置，反之亦然。

- [ ] **Step 1: 写失败测试**

```ts
// services/admin_ui/tests/access-draft.test.ts
import { describe, expect, it } from 'vitest';
import { shouldResetRoleDraft, shouldResetBindingDraft } from '../src/lib/access-draft';

describe('权限页草稿隔离', () => {
	it('切到 bindings 标签时不重置角色草稿', () => {
		expect(shouldResetRoleDraft({ tab: 'bindings', selectedCode: 'viewer', lastCode: 'viewer' })).toBe(false);
	});

	it('选中角色变化时重置角色草稿', () => {
		expect(shouldResetRoleDraft({ tab: 'roles', selectedCode: 'operator', lastCode: 'viewer' })).toBe(true);
	});

	it('保存角色（数据刷新）不重置 bindings 草稿', () => {
		expect(shouldResetBindingDraft({ tab: 'roles', payloadVersion: 2, lastVersion: 1 })).toBe(false);
	});

	it('在 bindings 标签下数据刷新才重置', () => {
		expect(shouldResetBindingDraft({ tab: 'bindings', payloadVersion: 2, lastVersion: 1 })).toBe(true);
	});
});
```

- [ ] **Step 2: 运行确认失败**

Run: `cd services/admin_ui && npm run test -- access-draft`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 抽纯函数并改页面**

```ts
// services/admin_ui/src/lib/access-draft.ts
export function shouldResetRoleDraft(input: {
	tab: 'roles' | 'bindings';
	selectedCode: string;
	lastCode: string;
}): boolean {
	return input.tab === 'roles' && input.selectedCode !== input.lastCode;
}

export function shouldResetBindingDraft(input: {
	tab: 'roles' | 'bindings';
	payloadVersion: number;
	lastVersion: number;
}): boolean {
	return input.tab === 'bindings' && input.payloadVersion !== input.lastVersion;
}
```

页面里：加 `let lastCode = $state('')`、`let payloadVersion = $state(0)`；把原来无条件重置的 `$effect` 改成用上面两个函数判断；`run()` 成功后 `payloadVersion += 1`（模拟数据刷新）而不是靠 `invalidateAll` 的副作用；切换标签时**不**清草稿，只在切换时用 `setDirty` 标记脏状态。

- [ ] **Step 4: 运行测试与校验**

Run: `cd services/admin_ui && npm run test -- access-draft && npm run check && npm run build`
Expected: PASS

---

### Task 10: 结构守卫测试

**Files:**
- Create: `tests/test_admin_ui_safety_guards.py`
- Modify: `services/admin_ui/README.md`（补一节「安全网」）

**Interfaces:**
- Produces: 以后任何新增删除动作不接确认、或新增表单不接脏状态，`pytest` 直接失败。

- [ ] **Step 1: 写守卫测试**

```python
# tests/test_admin_ui_safety_guards.py
"""admin_ui 安全网结构守卫：破坏性操作必须确认，表单必须接脏状态。"""

from __future__ import annotations

from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "services" / "admin_ui" / "src"
ROUTES = sorted((SRC / "routes").rglob("*.svelte"))
DESTRUCTIVE = ('"/delete"', "'?/delete'", "'?/archive'", "'?/reset'", "removeRole", "deleteMapping")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("path", ROUTES, ids=lambda p: p.name)
def test_destructive_actions_ask_confirm(path: Path) -> None:
    text = _read(path)
    if not any(marker in text for marker in DESTRUCTIVE):
        pytest.skip("该页面没有破坏性操作")
    assert "askConfirm(" in text, f"{path.name} 有破坏性操作但没有 askConfirm"


@pytest.mark.parametrize("path", ROUTES, ids=lambda p: p.name)
def test_no_native_confirm(path: Path) -> None:
    assert "confirm(" not in _read(path).replace("askConfirm(", "").replace("resolveConfirm(", "")


def test_layout_mounts_hosts() -> None:
    layout = _read(SRC / "routes" / "+layout.svelte")
    for host in ("<ToastHost", "<ConfirmHost", "<DirtyGuard"):
        assert host in layout, f"根布局缺少 {host}"


@pytest.mark.parametrize("path", ROUTES, ids=lambda p: p.name)
def test_forms_are_tracked_dirty(path: Path) -> None:
    text = _read(path)
    if 'method="POST"' not in text or "action=\"?/" not in text:
        pytest.skip("该页面没有写表单")
    assert "trackFormDirty(" in text, f"{path.name} 有写表单但没有接脏状态"
```

- [ ] **Step 2: 运行**

Run: `pytest tests/test_admin_ui_safety_guards.py -v`
Expected: PASS（若某页跳过，确认它确实没有破坏性操作/写表单）

- [ ] **Step 3: 补 README**

在 `services/admin_ui/README.md` 加一节「安全网」：说明 `askConfirm` / `pushToast` / `trackFormDirty` 的用法，以及新增破坏性操作必须接确认（由 `tests/test_admin_ui_safety_guards.py` 守卫）。

- [ ] **Step 4: 最终校验**

Run: `pytest -q && cd services/admin_ui && npm run check && npm run test && npm run build`
Expected: 全绿。

---

## 自查记录

- 设计 §6.1 共享组件 → Task 1–4；§6.2 破坏性确认 → Task 5；§6.3 撤销改 toast → Task 8；
  §6.4 DirtyGuard → Task 3、Task 7；§6.5 提交状态 → Task 6；§6.6 权限页草稿隔离 → Task 9；
  验收 → Task 10。
- 未覆盖：设计 §6 里"确认文案写清是否被引用"需要后端提供引用计数接口；本阶段先用固定后果文案，
  引用计数留到阶段 2 与错误契约一起做。
