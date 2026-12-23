<script lang="ts">
	import type { CheckState } from '../permission-tree';

	interface Props {
		/** 三态：全选 / 半选 / 未选。 */
		value: CheckState;
		/** 无障碍标签。 */
		label: string;
		disabled?: boolean;
		onchange: (checked: boolean) => void;
	}

	let { value, label, disabled = false, onchange }: Props = $props();

	let node: HTMLInputElement | undefined = $state();

	/** HTML 没有 indeterminate 属性，只能通过 DOM 属性同步。 */
	$effect(() => {
		if (!node) return;
		node.checked = value === 'checked';
		node.indeterminate = value === 'indeterminate';
	});
</script>

<input
	bind:this={node}
	type="checkbox"
	aria-label={label}
	{disabled}
	onchange={(event) => onchange(event.currentTarget.checked)}
/>
