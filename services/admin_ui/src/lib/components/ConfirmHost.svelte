<script lang="ts">
	import {
		handleDialogClose,
		markProgrammaticClose,
		pendingConfirm,
		resolveConfirm
	} from '../confirm.svelte';

	let dialog = $state<HTMLDialogElement | null>(null);
	const titleId = 'confirm-dialog-title';

	$effect(() => {
		const current = pendingConfirm.current;
		if (!dialog) return;
		if (current && !dialog.open) {
			dialog.showModal();
		} else if (!current && dialog.open) {
			// 主动关闭前先打标记，避免 onclose 误取消排队中的下一个请求。
			markProgrammaticClose();
			dialog.close();
		}
	});
</script>

<dialog
	bind:this={dialog}
	aria-labelledby={titleId}
	class="rounded-card border border-line bg-surface p-5 text-ink backdrop:bg-black/40"
	onclose={handleDialogClose}
>
	{#if pendingConfirm.current}
		<h2 id={titleId} class="text-lg font-medium">{pendingConfirm.current.title}</h2>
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
