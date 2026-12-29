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

/**
 * 程序化关闭 <dialog> 的计数：宿主每次主动 close() 前加一，onclose 时优先消费。
 * 避免 resolveConfirm(true) → close() → onclose 把排队中的下一个请求误判为取消。
 */
let programmaticCloses = 0;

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
	if (!resolver) return;
	const done = resolver;
	resolver = null;
	current = null;
	done(value);
	const next = queue.shift();
	if (next) {
		current = next.options;
		resolver = next.resolve;
	}
}

/** 宿主在因队列变化/清空而主动关闭 dialog 之前调用，标记这次 close 不是用户操作。 */
export function markProgrammaticClose(): void {
	programmaticCloses += 1;
}

/** 宿主的 <dialog onclose> 入口：程序化关闭忽略；用户 Esc/关闭视为取消当前请求。 */
export function handleDialogClose(): void {
	if (programmaticCloses > 0) {
		programmaticCloses -= 1;
		return;
	}
	resolveConfirm(false);
}
