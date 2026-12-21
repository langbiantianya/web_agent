import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
	allowedOrigins,
	forwardOrigin,
	isOriginAllowed,
	pythonOrigin
} from '#lib/server/origin';

describe('isOriginAllowed', () => {
	const original = process.env.CLIENT_ALLOWED_ORIGINS;

	beforeEach(() => {
		process.env.CLIENT_ALLOWED_ORIGINS = '';
	});

	afterEach(() => {
		if (original === undefined) delete process.env.CLIENT_ALLOWED_ORIGINS;
		else process.env.CLIENT_ALLOWED_ORIGINS = original;
	});

	it('同源放行', () => {
		expect(isOriginAllowed('https://app.example.com', 'https://app.example.com')).toBe(true);
	});

	it('同源比较忽略结尾斜杠', () => {
		expect(isOriginAllowed('https://app.example.com/', 'https://app.example.com')).toBe(true);
	});

	it('跨源拒绝', () => {
		expect(isOriginAllowed('https://evil.example.com', 'https://app.example.com')).toBe(false);
	});

	it('没有 Origin 头时放行（非浏览器写请求）', () => {
		expect(isOriginAllowed(null, 'https://app.example.com')).toBe(true);
	});

	it('白名单里的跨源放行', () => {
		process.env.CLIENT_ALLOWED_ORIGINS = 'https://ops.example.com, https://qa.example.com';
		expect(isOriginAllowed('https://ops.example.com', 'https://app.example.com')).toBe(true);
		expect(isOriginAllowed('https://qa.example.com', 'https://app.example.com')).toBe(true);
		expect(isOriginAllowed('https://evil.example.com', 'https://app.example.com')).toBe(false);
	});
});

describe('allowedOrigins', () => {
	const original = process.env.CLIENT_ALLOWED_ORIGINS;

	afterEach(() => {
		if (original === undefined) delete process.env.CLIENT_ALLOWED_ORIGINS;
		else process.env.CLIENT_ALLOWED_ORIGINS = original;
	});

	it('空配置返回空数组', () => {
		process.env.CLIENT_ALLOWED_ORIGINS = '';
		expect(allowedOrigins()).toEqual([]);
	});

	it('去掉空项与结尾斜杠', () => {
		process.env.CLIENT_ALLOWED_ORIGINS = ' https://a.example.com/ , ,https://b.example.com ';
		expect(allowedOrigins()).toEqual(['https://a.example.com', 'https://b.example.com']);
	});
});

describe('pythonOrigin', () => {
	it('取客户端服务地址的 origin', () => {
		expect(pythonOrigin('http://api:8000')).toBe('http://api:8000');
		expect(pythonOrigin('http://api:8000/')).toBe('http://api:8000');
	});

	it('地址带路径时只保留 origin', () => {
		expect(pythonOrigin('http://api:8000/api')).toBe('http://api:8000');
	});

	it('地址写坏时退回空串', () => {
		expect(pythonOrigin('not-a-url')).toBe('');
	});
});

describe('forwardOrigin', () => {
	it('白名单模式原样转发浏览器的 Origin', () => {
		// 白名单里的都是客户端服务的公开地址；浏览器发来的就是它，原样转发
		// 才能过 Python 的白名单校验。
		expect(
			forwardOrigin(
				'https://app.example.com',
				{ mode: 'allowlist', origins: ['https://app.example.com'] },
				'http://api:8000'
			)
		).toBe('https://app.example.com');
	});

	it('Host 模式改写成客户端服务自己的 origin', () => {
		// Python 拿 Origin 与自己看到的 scheme://Host 比，转发时它看到的是
		// 内部地址，所以要改写成内部地址。
		expect(
			forwardOrigin('https://app.example.com', { mode: 'host', origins: [] }, 'http://api:8000')
		).toBe('http://api:8000');
	});

	it('没有 Origin 头时不带 Origin', () => {
		expect(forwardOrigin(null, { mode: 'host', origins: [] }, 'http://api:8000')).toBeNull();
	});

	it('Host 模式但服务地址写坏时退回浏览器 Origin', () => {
		expect(forwardOrigin('https://app.example.com', { mode: 'host', origins: [] }, '')).toBe(
			'https://app.example.com'
		);
	});
});
