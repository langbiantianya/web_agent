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
