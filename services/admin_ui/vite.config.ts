import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';

/**
 * 本地开发时把管理端后端路径代理到 admin-web（默认 8001）。
 *
 * 生产构建是纯静态站点，由 admin-web 在同源下托管；只有 `npm run dev`
 * 需要这组代理，让浏览器眼里的 `/admin/api/*` 等路径仍与生产一致。
 */
const ADMIN_API = (process.env.ADMIN_API_BASE_URL ?? 'http://127.0.0.1:8001').replace(/\/+$/, '');

export default defineConfig({
	plugins: [
		tailwindcss(),
		sveltekit({
			compilerOptions: {
				// 强制 runes 模式（排除 node_modules 里的库）。Svelte 6 之后可移除。
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},
			// 后台是纯静态站点（SSG）：页面在构建期预渲染成 HTML 壳，数据加载、
			// 校验与写操作全部由浏览器直接调用 admin-web 的 JSON API。
			adapter: adapter({
				pages: 'build',
				assets: 'build',
				fallback: '200.html',
				precompress: false,
				strict: false
			}),
			// 后台挂在 /admin 下，与 admin-web 的公开路径保持一致。
			paths: { base: '/admin' },
			// 预渲染页面自带 `<meta http-equiv="Content-Security-Policy">`（hash 模式），
			// admin-web 的全局中间件看到 HTML 已带 CSP 就不再覆盖。这里列出的策略
			// 必须覆盖 SvelteKit 注入的内联启动脚本：mode=auto 在预渲染页上用 hash。
			csp: {
				mode: 'auto',
				directives: {
					'default-src': ['self'],
					'script-src': ['self'],
					// 内联 style **属性**（SvelteKit 根组件的 #svelte-announcer 等）没法用
					// hash 放行，只能显式允许；脚本仍由 nonce/hash 严格限制。
					'style-src': ['self', 'unsafe-inline'],
					'img-src': ['self', 'data:'],
					'font-src': ['self'],
					'connect-src': ['self'],
					'object-src': ['none'],
					'base-uri': ['self']
				}
			}
		})
	],
	server: {
		proxy: {
			'/admin/api': ADMIN_API,
			'/admin/health': ADMIN_API,
			'/admin/logout': ADMIN_API,
			'/admin/auth': ADMIN_API,
			'/admin/super-admin': ADMIN_API,
			'/admin/login/super-admin': ADMIN_API,
			'/admin/login/oauth': ADMIN_API
		}
	}
});
