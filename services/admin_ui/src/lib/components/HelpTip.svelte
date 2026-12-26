<script lang="ts">
	/**
	 * 字段说明的「?」提示（V4.22）。
	 *
	 * 指针悬停或键盘聚焦到 `?` 上时弹出一小块浮层：一句话说明这个字段控制什么，
	 * 再给一个填写示例。纯 CSS（`group-hover` / `group-focus-within`）实现，
	 * 不挂全局监听；浮层 `pointer-events-none`，不挡住下面的输入控件。
	 *
	 * 关于 `group/help` 命名分组：表单里可能出现嵌套的 `group`（例如外层卡片），
	 * 命名分组保证 `group-hover/help` 只认这一层的悬浮，不会被外层带起来。
	 */
	interface Props {
		/** 字段说明：这个字段控制什么。 */
		text: string;
		/** 填写示例（可选）。 */
		example?: string;
		/** 按钮的无障碍名称；默认用说明本身。 */
		label?: string;
	}

	let { text, example, label }: Props = $props();
</script>

<span class="group/help relative inline-flex shrink-0 align-middle">
	<button
		type="button"
		class="inline-flex h-4 w-4 cursor-help items-center justify-center rounded-full border border-line text-[10px] font-semibold leading-none text-ink-muted focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
		aria-label={label ?? text}
	>
		?
	</button>
	<span
		role="tooltip"
		class="pointer-events-none invisible absolute left-0 top-full z-30 mt-1.5 block w-72 max-w-[min(20rem,80vw)] rounded-card border border-line bg-surface p-3 text-left text-xs font-normal leading-relaxed text-ink opacity-0 shadow-lg transition-opacity duration-100 group-hover/help:visible group-hover/help:opacity-100 group-focus-within/help:visible group-focus-within/help:opacity-100"
	>
		<span class="block">{text}</span>
		{#if example}
			<span
				class="mt-2 block rounded-card bg-surface-2 px-2 py-1.5 font-mono text-[11px] break-words whitespace-pre-wrap text-ink"
				>{example}</span
			>
		{/if}
	</span>
</span>
