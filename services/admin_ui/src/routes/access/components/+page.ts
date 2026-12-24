import { redirect } from '@sveltejs/kit';
import type { PageLoad } from './$types';
import { appPath } from '#lib/paths';

/** 旧入口已并入合并后的「权限管理」页（V4.18）。 */
export const load: PageLoad = () => {
	redirect(307, appPath('/access'));
};
