/**
 * 运行期配置（服务端专用）。
 *
 * 与 admin-ui 一样直接读 `process.env`：这些地址是**容器启动时**由编排
 * 注入的，不是构建期常量，也不该被打进客户端产物。
 */

/** 客户端服务（Python）基础地址。 */
export function clientApiBaseUrl(): string {
	const raw = process.env.CLIENT_API_BASE_URL ?? 'http://127.0.0.1:8000';
	return raw.replace(/\/+$/, '');
}
