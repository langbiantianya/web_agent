import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

/**
 * 本地开发时把同源 API 路径代理到 Python 客户端服务（默认 8000）。
 *
 * 生产构建是纯静态站点，由 web-client 在同源根路径下托管；只有 `npm run dev`
 * 需要这组代理，让浏览器眼里的 `/api/*` 仍与生产一致。
 */
const CLIENT_API = (process.env.CLIENT_API_BASE_URL ?? 'http://127.0.0.1:8000').replace(/\/+$/, '');

export default defineConfig({
	plugins: [
		sveltekit({
			compilerOptions: {
				// 强制 runes 模式（排除 node_modules 里的库）。Svelte 6 之后可移除。
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},
			// 客户端验证台是纯静态站点（SSG）：页面在构建期预渲染成 HTML 壳，
			// 登录、数据加载与流式输出全部由浏览器直接调用同源的 Python API。
			adapter: adapter({
				pages: 'build',
				assets: 'build',
				fallback: '200.html',
				precompress: false,
				strict: false
			}),
			// 资源一律用绝对路径（/_app/...）：200.html 回退页可能被任意深度的
			// 未预渲染路径命中，相对路径在那里会解析到不存在的子目录。
			paths: { relative: false },
			// 预渲染页自带 `<meta http-equiv="Content-Security-Policy">`（hash 模式），
			// 用 hash 放行 SvelteKit 注入的内联启动脚本。客户端挂在站点根路径（/），
			// 与 web-client 的公开地址一致，没有 paths.base。
			csp: {
				mode: 'auto',
				directives: {
					'default-src': ['self'],
					'script-src': ['self'],
					// 页面模板里有内联 style 属性（SvelteKit 的 #svelte-announcer 等），
					// hash 放行不到属性，只能显式允许；脚本仍由 hash 严格限制。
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
			'/api': CLIENT_API,
			'/auth': CLIENT_API
		}
	}
});