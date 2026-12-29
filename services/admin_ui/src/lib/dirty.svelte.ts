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

/** 放弃未保存修改并放行离开：清掉表单标志与外部探针（如画布），供确认后跳转使用。 */
export function clearDirty(): void {
	flag = false;
	probe = null;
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
