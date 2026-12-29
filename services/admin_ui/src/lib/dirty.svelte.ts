let flag = $state(false);
/** 探针（如画布 `state.dirty`）是普通对象字段，不具备响应性：外部改动后
 * bump 这个计数，`isDirty()` 读它来让派生/副作用重新求值（P2 未保存徽标）。 */
let version = $state(0);
let probe: (() => boolean) | null = null;

/** 外部脏源（画布编辑器等）发生变化时手动通知；不改变脏判定结果本身。 */
export function notifyDirtyChange(): void {
	version += 1;
}

export function setDirty(value: boolean): void {
	flag = value;
}

export function setDirtyProbe(next: (() => boolean) | null): void {
	probe = next;
	version += 1;
}

export function isDirty(): boolean {
	void version;
	return flag || (probe?.() ?? false);
}

/** 放弃未保存修改并放行离开：清掉表单标志与外部探针（如画布），供确认后跳转使用。 */
export function clearDirty(): void {
	flag = false;
	probe = null;
	version += 1;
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
