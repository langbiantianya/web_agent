<script lang="ts">
	import { onDestroy } from 'svelte';
	import { dismissToast, pushToast, toasts, type ToastItem } from '../toast.svelte';

	/** 每个 toast 只挂一个自动消失定时器，按 id 去重，避免列表变化时重开计时。 */
	const timers = new Map<number, ReturnType<typeof setTimeout>>();

	function startTimer(item: ToastItem): void {
		if (item.timeout <= 0) return;
		if (timers.has(item.id)) return;
		const timer = setTimeout(() => {
			timers.delete(item.id);
			dismissToast(item.id);
		}, item.timeout);
		timers.set(item.id, timer);
	}

	$effect(() => {
		const live = new Set<number>();
		for (const item of toasts.items) {
			live.add(item.id);
			startTimer(item);
		}
		for (const [id, timer] of timers) {
			if (!live.has(id)) {
				clearTimeout(timer);
				timers.delete(id);
			}
		}
	});

	onDestroy(() => {
		for (const timer of timers.values()) clearTimeout(timer);
		timers.clear();
	});

	let runningId = $state<number | null>(null);

	async function runAction(item: ToastItem): Promise<void> {
		if (runningId !== null) return;
		runningId = item.id;
		try {
			await item.action?.run();
			dismissToast(item.id);
		} catch {
			// 动作失败：关掉原 toast，并用错误 toast 反馈（文案由调用方通过 failedMessage 传入）。
			dismissToast(item.id);
			const message = item.action?.failedMessage;
			if (message) pushToast({ kind: 'error', message });
		} finally {
			runningId = null;
		}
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
					disabled={runningId === item.id}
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
