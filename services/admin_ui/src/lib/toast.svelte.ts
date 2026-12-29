export type ToastKind = 'success' | 'error' | 'info';

export interface ToastItem {
	id: number;
	kind: ToastKind;
	message: string;
	timeout: number;
	action?: { label: string; run: () => void | Promise<void>; failedMessage?: string };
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
