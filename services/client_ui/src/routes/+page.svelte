<script lang="ts">
	import { onMount } from 'svelte';
	import '../app.css';
	import { mountVerification } from '#lib/verification';

	onMount(() => {
		// mountVerification 返回卸载清理：关 EventSource、清重连定时器、摘监听。
		return mountVerification();
	});
</script>

<svelte:head>
	<title>多 Agent 协作服务 · 功能验证台</title>
</svelte:head>
<header>
  <span class="dot" id="healthDot"></span>
  <h1>多 Agent 协作服务 · 功能验证台</h1>
  <div class="authbox">
    <span class="user" id="userName">未登录</span>
    <select id="providerSelect" hidden></select>
    <button class="primary sm" id="btnLogin">登录</button>
    <!-- 模拟 SSO（V4.31）：后端 MOCK_SSO_ENABLED 打开时由 verification.js 显示 -->
    <form id="mockForm" class="mock-login" hidden>
      <input id="mockUser" type="text" name="username" placeholder="账号" autocomplete="username" />
      <input id="mockPass" type="password" name="password" placeholder="口令（默认 666666）" autocomplete="current-password" />
      <button class="primary sm" type="submit">模拟 SSO 登录</button>
    </form>
    <button class="sm" id="btnLogout" hidden>退出</button>
  </div>
  <div class="meta">
    <span>会话 <b id="mConv">-</b></span>
    <span>Run <b id="mRun">-</b></span>
    <span>seq <b id="mSeq">0</b></span>
    <span>事件 <b id="mCount">0</b></span>
    <span>状态 <b id="mState">idle</b></span>
  </div>
</header>

<main>
  <!-- 左栏 -->
  <div class="stack">
    <div class="card">
      <h2>① 会话</h2>
      <div class="body stack">
        <select id="wfSelect"><option value="">加载中…</option></select>
        <div class="row">
          <button class="primary" id="btnNewConv" disabled>新建会话</button>
          <button class="sm" id="btnResume" disabled title="页面级恢复">恢复进度</button>
        </div>
        <div class="muted" id="convInfo">未创建会话</div>
        <div class="list" id="convList"></div>
      </div>
    </div>

    <div class="card">
      <h2>② 已配置 Agent</h2>
      <div class="body">
        <div class="list" id="agentList"></div>
        <div class="muted" style="margin-top:8px">
          Agent 全部存 MySQL，改配置无需改代码。
        </div>
      </div>
    </div>

    <div class="card">
      <h2>③ 模型端点</h2>
      <div class="body">
        <div class="list" id="llmList"></div>
        <div class="muted" style="margin-top:8px">
          模型地址与密钥只存在库里，页面不回显密钥。
        </div>
      </div>
    </div>

    <div class="card">
      <h2>④ 技能</h2>
      <div class="body">
        <div class="list" id="skillList"></div>
        <div class="muted" style="margin-top:8px">
          技能正文会作为独立的 system 消息注入提示词。
        </div>
      </div>
    </div>

    <div class="card">
      <h2>⑤ MCP 服务器</h2>
      <div class="body">
        <div class="list" id="mcpList"></div>
        <div class="muted" style="margin-top:8px">
          工具名以 mcp__服务器__工具 的限定名展示。
        </div>
      </div>
    </div>

    <div class="card">
      <h2>⑥ 工作流</h2>
      <div class="body"><div class="list" id="wfList"></div></div>
    </div>
  </div>

  <!-- 右栏 -->
  <div class="stack">
    <div class="card">
      <h2>⑦ 链路自检（模型 → 智能体 → 技能 → MCP → 工作流）</h2>
      <div class="body stack">
        <div class="row">
          <button class="primary" id="btnSelfCheck" disabled>运行自检</button>
          <button id="btnExport" disabled>导出报告</button>
          <span class="muted" id="scSummary">未运行</span>
        </div>
        <div class="muted">
          自检分两段：<b>配置自检</b>核对库里每一段配置是否接得上；
          <b>动态探测</b>真的跑一次会话，看模型有没有吐字、模型有没有调 MCP 工具、
          工作流节点有没有按序执行、审批挂起后能不能继续。
        </div>
        <div id="scStages"><div class="muted">点击「运行自检」开始。</div></div>
      </div>
    </div>

    <div class="card">
      <h2>⑧ 对话与流式输出</h2>
      <div class="chat" id="chat"><div class="muted">创建会话后发送一条消息，这里会按节点实时显示吐字。</div></div>

      <div class="banner warn" id="banner"></div>

      <div class="body stack" style="border-top:1px solid var(--border)">
        <textarea id="input" placeholder="输入问题后回车发送…" disabled></textarea>
        <div class="row">
          <button class="primary" id="btnSend" disabled>发送</button>
          <button class="danger" id="btnCancel" disabled>取消生成</button>
          <button id="btnReconnect" disabled>断开并重连</button>
          <label class="muted" style="display:flex;align-items:center;gap:6px;margin-left:auto">
            <input type="checkbox" id="autoTest" checked style="width:auto">
            自动断线测试（吐 5 字断开，1.5s 后带 last_seq 重连）
          </label>
        </div>
        <div class="stats">
          <div>已渲染 token <b id="sTokens">0</b></div>
          <div>节点数 <b id="sNodes">0</b></div>
          <div>重连次数 <b id="sReconn">0</b></div>
          <div>seq 连续性 <b id="sSeqOk">-</b></div>
          <div>心跳 <b id="sPing">0</b></div>
        </div>
      </div>
    </div>

    <div class="card">
      <h2>⑨ 事件日志（id 即 seq，续传锚点）</h2>
      <div id="log"></div>
    </div>
  </div>
</main>
