<script lang="ts">
	import { beforeNavigate, goto } from '$app/navigation';
	import { askConfirm } from '../confirm.svelte';
	import { clearDirty, isDirty } from '../dirty.svelte';

	beforeNavigate((nav) => {
		if (!isDirty()) return;
		if (nav.type === 'leave') {
			// 离开应用/关闭标签页：cancel 触发浏览器原生卸载确认，另有 beforeunload 兜底。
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
			// 先清脏（含画布探针）再跳转，避免 goto 再次触发 beforeNavigate 造成循环弹窗。
			clearDirty();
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
