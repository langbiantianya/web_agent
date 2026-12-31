import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vitest/config';

export default defineConfig({
	plugins: [sveltekit()],
	test: {
		include: ['tests/**/*.test.ts'],
		environment: 'node',
		// 客户端验证台的交互逻辑全部在浏览器侧（src/lib/verification.js 的
		// mountVerification 闭包里），Node 侧没有可单测的网关/转发代码了；
		// 保留 vitest 入口，后续加纯函数用例时直接放 tests/*.test.ts。
		passWithNoTests: true
	}
});