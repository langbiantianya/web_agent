// @ts-nocheck
/** 客户端功能验证台：从 web/index.html 迁入 SvelteKit 的客户端模块。 */
export function mountVerification() {
'use strict';
const $ = id => document.getElementById(id);
const API = location.origin;

const S = {
  convId: null, runId: null, es: null, ticket: null,
  lastSeq: 0, count: 0, tokens: 0, nodes: 0, reconn: 0,
  seqOk: true, pings: 0, streaming: false, testMode: false,
  pendingText: 0, nodeEls: new Map(), lastSeqSeen: 0,
  // 审批卡片（V3.1）：同一时刻只有一张待决策的卡片
  approvalEl: null,
  // 用户交互卡片（V4.33）：同一时刻只有一张待回答的卡片
  interactEl: null,
};

// 卸载清理：EventSource、重连定时器与键盘监听都挂在这个页面实例上。组件卸载后
// 必须收掉，否则页面已经销毁，定时器还会继续打接口、改 DOM。
let disposed = false;
const timers = new Set();

/** 登记一个可被卸载清掉的定时器（回调前再看一眼是否已卸载）。 */
function later(fn, ms) {
  if (disposed) return 0;
  const id = setTimeout(() => { timers.delete(id); if (!disposed) fn(); }, ms);
  timers.add(id);
  return id;
}

// ---------------------------------------------------------------- 工具
function log(ev, seq, data) {
  if (disposed) return;
  const box = $('log');
  const row = document.createElement('div');
  const d = JSON.stringify(data ?? {});
  row.innerHTML = `<span class="sq">${seq ?? ''}</span><span class="st ${ev}">${ev}</span><span class="sd">${d.length > 120 ? d.slice(0, 120) + '…' : d}</span>`;
  box.appendChild(row);
  while (box.children.length > 400) box.removeChild(box.firstChild);
  box.scrollTop = box.scrollHeight;
}

function banner(text, kind = 'warn') {
  if (disposed) return;
  const b = $('banner');
  if (!text) { b.className = 'banner'; return; }
  b.className = 'banner show ' + kind;
  b.textContent = text;
}

function setState(t) { if (disposed) return; $('mState').textContent = t; }

// 统一错误出口：不用 alert()——它会阻塞整个页面
function fail(e) {
  const msg = e && e.message ? e.message : String(e);
  banner('操作失败：' + msg, 'warn');
  console.error('[验证台]', msg);
}

function enableConv(on) {
  if (disposed) return;
  $('btnSend').disabled = !on;
  $('btnNewConv').disabled = !on;
  $('btnResume').disabled = !on;
  $('input').disabled = !on;
  if (on) { $('btnCancel').disabled = true; $('btnReconnect').disabled = true; }
}

function enableRun(on) {
  if (disposed) return;
  $('btnCancel').disabled = !on;
  $('btnReconnect').disabled = !on;
}

function syncMeta() {
  if (disposed) return;
  $('mSeq').textContent = S.lastSeq;
  $('mCount').textContent = S.count;
  $('sTokens').textContent = S.tokens;
  $('sNodes').textContent = S.nodes;
  $('sReconn').textContent = S.reconn;
  $('sPing').textContent = S.pings;
  $('sSeqOk').textContent = S.seqOk ? '✓ 无重复/乱序' : '✗ 异常';
  $('sSeqOk').style.color = S.seqOk ? 'var(--green)' : 'var(--red)';
}

async function api(path, method = 'GET', body) {
  const opt = { method, headers: {}, credentials: 'same-origin' };
  if (body) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method.toUpperCase())) {
    const csrf = cookie('wa_csrf') || cookie('__Host-wa_csrf');
    if (csrf) opt.headers['X-CSRF-Token'] = csrf;
  }
  const r = await fetch(API + path, opt);
  const txt = await r.text();
  let data = null;
  try { data = txt ? JSON.parse(txt) : null; } catch { data = txt; }
  if (!r.ok) {
    const msg = (data && (data.message || data.detail)) || ('HTTP ' + r.status);
    const err = new Error(msg);
    err.status = r.status;
    err.code = data && data.code;
    if (r.status === 401 && path !== '/api/auth/me') {
      // 只有「本来登录过、现在掉线」才回登录页。**没登录时**（首屏加载
      // catalog / selfcheck 都会 401）不能 reload——否则页面每 500ms 自己
      // 刷新一次，既刷屏又刷请求。
      if (AUTH_USER) {
        banner('登录已过期，正在返回登录页…', 'warn');
        later(() => location.reload(), 500);
      }
    }
    throw err;
  }
  return data;
}

function cookie(name) {
  const prefix = name + '=';
  const part = document.cookie.split(';').map(v => v.trim()).find(v => v.startsWith(prefix));
  return part ? decodeURIComponent(part.slice(prefix.length)) : '';
}

let AUTH_USER = null;

async function login() {
  const provider = $('providerSelect').value;
  if (!provider) return fail('没有可用的登录供应商，请让管理员先配置 OIDC');
  const returnTo = location.pathname + location.search;
  const started = await api(
    `/api/auth/oauth/${encodeURIComponent(provider)}/start`,
    'POST',
    { return_to: returnTo },
  );
  location.href = started.authorization_url;
}

/** 模拟 SSO 登录（V4.31）：账号口令交给后端比对，成功后整页重走首屏。 */
async function mockLogin(e) {
  if (e) e.preventDefault();
  const username = ($('mockUser').value || '').trim();
  const password = $('mockPass').value || '';
  if (!username || !password) return fail(new Error('请输入模拟 SSO 的账号与口令'));
  await api('/api/auth/mock/login', 'POST', { username, password });
  $('mockPass').value = '';
  location.reload();
}

async function logout() {
  await api('/api/auth/logout', 'POST');
  AUTH_USER = null;
  // 整页重来：登录框 / 供应商下拉 / 模拟 SSO 表单都按「未登录」重新渲染。
  location.reload();
}

async function loadSession() {
  try {
    AUTH_USER = await api('/api/auth/me');
  } catch (e) {
    if (e.status !== 401) throw e;
    const providers = await api('/api/auth/providers');
    // kind=mock 是后端「模拟 SSO」（V4.31）的合成供应商：它不走 OIDC 跳转，
    // 走下面的账号口令表单；其余供应商才是 OIDC 下拉。
    const oauth = providers.filter(p => p.kind !== 'mock');
    const mock = providers.some(p => p.kind === 'mock');
    $('providerSelect').innerHTML = oauth.map(p =>
      `<option value="${escapeHtml(p.code)}">${escapeHtml(p.display_name)}</option>`
    ).join('');
    $('providerSelect').hidden = oauth.length === 0;
    $('btnLogin').hidden = oauth.length === 0;
    $('btnLogin').disabled = oauth.length === 0;
    $('mockForm').hidden = !mock;
    if (mock && !$('mockUser').value) $('mockUser').value = 'user01';
    $('btnLogout').hidden = true;
    banner(
      providers.length ? '请先登录：可用模拟 SSO，或选择身份提供商' : '尚未配置登录供应商',
      'warn',
    );
    return false;
  }
  $('userName').textContent = AUTH_USER.username;
  $('btnLogin').hidden = true;
  $('btnLogout').hidden = false;
  $('providerSelect').hidden = true;
  $('mockForm').hidden = true;
  return true;
}

async function loadConversationList() {
  const rows = await api('/api/conversations?limit=50');
  $('convList').innerHTML = rows.map(c =>
    `<div data-id="${c.id}"><span>${escapeHtml(c.title || c.session_id.slice(0, 12))}</span>` +
    `<span class="tag">${escapeHtml(c.status)}</span></div>`
  ).join('') || '<div class="muted" style="padding:10px">暂无历史会话</div>';
  $('convList').querySelectorAll('[data-id]').forEach(el => {
    el.style.cursor = 'pointer';
    el.onclick = () => openConversation(Number(el.dataset.id));
  });
}

function escapeHtml(value) {
  const el = document.createElement('span');
  el.textContent = String(value || '');
  return el.innerHTML;
}

async function openConversation(id) {
  S.convId = id;
  $('mConv').textContent = id;
  $('convInfo').textContent = '已从历史恢复会话 #' + id;
  await restore();
  await loadConversationList();
}

// ---------------------------------------------------------------- 渲染
function addMsg(who, text, cls = '') {
  const chat = $('chat');
  if (chat.querySelector('.muted')) chat.innerHTML = '';
  const el = document.createElement('div');
  el.className = 'msg ' + cls;
  el.innerHTML = `<div class="who"><span>${who}</span></div><div class="txt"></div>`;
  el.querySelector('.txt').textContent = text;
  chat.appendChild(el);
  chat.scrollTop = chat.scrollHeight;
  return el;
}

function openNode(node, agentCode, model) {
  let el = S.nodeEls.get(node);
  if (!el) {
    const chat = $('chat');
    if (chat.querySelector('.muted')) chat.innerHTML = '';
    el = document.createElement('div');
    el.className = 'node live';
    el.innerHTML =
      `<div class="hd"><span class="nm">${node}</span><span class="tag">${agentCode || ''}</span>` +
      `<span class="tag">${model || ''}</span><span class="tag">进行中</span></div><div class="bd caret"></div>`;
    chat.appendChild(el);
    S.nodeEls.set(node, el);
    S.nodes++;
  }
  chat.scrollTop = chat.scrollHeight;
  return el.querySelector('.bd');
}

function appendToken(node, content) {
  const bd = openNode(node);
  // 文本与工具行**混排在同一条流里**：末尾还是文本节点就接着写，否则新起一个
  // 文本节点。这样「模型先问工具、拿到结果才继续答」的先后顺序不会乱。
  const last = bd.lastChild;
  if (last && last.nodeType === Node.TEXT_NODE) last.data += content;
  else bd.appendChild(document.createTextNode(content));
  S.tokens++;
  $('chat').scrollTop = $('chat').scrollHeight;
}

/** 在节点的输出流里插一条工具行。

    工具行不是消息也不是节点产出，是「这个节点中途调了什么工具」的痕迹。
    插在流里（而不是另开一块）才能看出它发生在哪两段文字之间。

    @param {string} node 节点 id
    @param {string} tag 行首标签，如「⚙ 调用」「↩ 返回」
    @param {string} name 工具名
    @param {string} detail 补充信息（参数 / 结果摘要）
    @param {boolean} isErr 是否是失败结果
    @param {boolean} isOk 是否是成功结果
*/
function addToolLine(node, tag, name, detail, isErr, isOk) {
  const bd = openNode(node);
  const el = document.createElement('div');
  el.className = 'tool-line' + (isErr ? ' err' : (isOk ? ' ok' : ''));
  const t = document.createElement('span');
  t.className = 't-tag';
  t.textContent = `${tag} ${name}`;
  el.appendChild(t);
  if (detail) {
    const d = document.createElement('span');
    d.className = 't-arg';
    d.textContent = detail;
    el.appendChild(d);
  }
  bd.appendChild(el);
  $('chat').scrollTop = $('chat').scrollHeight;
}

function closeNode(node) {
  const el = S.nodeEls.get(node);
  if (!el) return;
  el.className = 'node done';
  el.classList.remove('caret');
  const tags = el.querySelectorAll('.hd .tag');
  if (tags.length) tags[tags.length - 1].textContent = '完成';
}

// ------------------------------------------------------------ 审批（V3.1）

/** 渲染审批卡片。

    卡片插在对话流末尾：流程挂起的位置就是人要做决定的位置。

    同一个节点只保留一张卡——断线重连会把 ``approval_required`` 回放一遍，
    重画一张新的会让人以为要批两次。
 */
function showApproval(node, prompt) {
  const chat = $('chat');
  if (chat.querySelector('.muted')) chat.innerHTML = '';
  if (S.approvalEl && S.approvalEl.dataset.node === node) return S.approvalEl;

  const el = document.createElement('div');
  el.className = 'approval';
  el.dataset.node = node;
  el.innerHTML =
    `<div class="hd"><span class="nm">人工审批 · ${node}</span>` +
    `<span class="tag warn">等待决策</span></div>` +
    `<div class="bd"><div class="prompt"></div>` +
    `<div class="acts"><input type="text" class="ap-comment" placeholder="审批意见（驳回时建议写清原因）">` +
    `<button class="primary ap-ok">批准</button>` +
    `<button class="danger ap-no">驳回</button></div></div>`;
  el.querySelector('.prompt').textContent = prompt || '（该节点没有写审批提示）';
  chat.appendChild(el);
  chat.scrollTop = chat.scrollHeight;
  S.approvalEl = el;

  el.querySelector('.ap-ok').onclick = () => submitApproval(el, true);
  el.querySelector('.ap-no').onclick = () => submitApproval(el, false);
  return el;
}

/** 提交审批决策。

    决策走接口而不是本地改状态：审批是**服务端事实**（run 可能被别人批了），
    本地自说自话会出现「页面显示已批准、其实 run 还在等」。
 */
async function submitApproval(el, approved) {
  if (!S.runId) return fail('还没有 run');
  const comment = (el.querySelector('.ap-comment').value || '').trim();
  el.querySelectorAll('.acts button').forEach(b => { b.disabled = true; });
  try {
    // 409 的重试是兜底：服务端已经会等编排器把 run 状态落上（见
    // app/api/routes/run.py 的 _await_waiting），正常路径第一次就成功。
    // 万一审批被别人并发决策掉，409 是该有的答案——重试几次也省得让人
    // 再点一次。
    let r = null;
    let lastError = null;
    for (let attempt = 0; attempt < 8; attempt++) {
      try {
        r = await api(`/api/runs/${S.runId}/approval`, 'POST', { approved, comment });
        break;
      } catch (e) {
        lastError = e;
        if (e.status !== 409) break;
        await new Promise(res => setTimeout(res, 300));
      }
    }
    if (!r) throw lastError;
    settleApproval(el, approved, r.comment || comment);
    banner(approved ? '已批准，流程从审批处继续往下跑' : '已驳回，本次 run 就此终止', approved ? 'ok' : 'warn');
  } catch (e) {
    // 失败就把按钮放开：人还能再试一次（比如刚被别人批了，服务端会返回 409）
    el.querySelectorAll('.acts button').forEach(b => { b.disabled = false; });
    fail(e);
  }
}

/** 把审批卡片就地变成「已决策」。

    不关卡片：人需要看到自己的决定被采纳了，而不是卡片凭空消失。

    必须是**幂等**的：本地提交成功后服务端会再推一条 ``approved``/``rejected``
    事件，两处都会调到这里。追加两次意见就会看到两行一样的字，所以意见只留一条。
 */
function settleApproval(el, approved, comment) {
  if (!el) return;
  el.classList.add('settled');
  if (!approved) el.classList.add('rejected');
  const tag = el.querySelector('.hd .tag');
  if (tag) {
    tag.textContent = approved ? '已批准' : '已驳回';
    tag.className = 'tag ' + (approved ? 'ok' : 'warn');
  }
  const acts = el.querySelector('.acts');
  if (acts) acts.remove();
  let note = el.querySelector('.done-note');
  if (!note) {
    note = document.createElement('div');
    note.className = 'done-note';
    el.querySelector('.bd').appendChild(note);
  }
  note.textContent = comment ? `审批意见：${comment}` : '';
}

/** 按节点找到审批卡片并结算——服务端事件回来时用（可能是别处做的决策）。 */
function settleApprovalByNode(node, approved, comment) {
  const el = document.querySelector(`.approval[data-node="${node}"]`);
  if (el) settleApproval(el, approved, comment);
}

// ------------------------------------------------------------ 用户交互（V4.33）

/** 渲染用户交互卡片：一句提问 + 若干选项按钮 + （可选）自定义输入框。

    与审批卡片同构（同一个 ``.approval`` 外壳样式），卡片插在对话流末尾：
    流程挂在哪就画在哪。回答走 ``POST /api/runs/{id}/interaction``——服务端
    事实，本地自说自话会出现「页面显示已答、其实 run 还在等」。

    同一个节点只保留一张卡：断线重连会把 ``interact_required`` 回放一遍。
 */
function showInteraction(node, prompt, options, allowFreeText) {
  const chat = $('chat');
  if (chat.querySelector('.muted')) chat.innerHTML = '';
  if (S.interactEl && S.interactEl.dataset.node === node) return S.interactEl;

  const el = document.createElement('div');
  el.className = 'approval interaction';
  el.dataset.node = node;
  el.innerHTML =
    `<div class="hd"><span class="nm">需要你的选择 · ${node}</span>` +
    `<span class="tag warn">等待回答</span></div>` +
    `<div class="bd"><div class="prompt"></div>` +
    `<div class="opts"></div>` +
    `<div class="acts"><input type="text" class="it-text" placeholder="也可以自己填一段话">` +
    `<button class="primary it-send">提交</button></div></div>`;
  el.querySelector('.prompt').textContent = prompt || '（该节点没有写提问）';
  const opts = el.querySelector('.opts');
  const list = Array.isArray(options) ? options : [];
  list.forEach(opt => {
    if (!opt || opt.value === undefined || opt.value === null) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'opt';
    btn.dataset.value = String(opt.value);
    btn.textContent = opt.label || opt.value;
    if (opt.description) btn.title = opt.description;
    btn.onclick = () => submitInteraction(el, String(opt.value), opt.label || String(opt.value));
    opts.appendChild(btn);
  });
  if (!list.length) opts.remove();
  const acts = el.querySelector('.acts');
  if (allowFreeText === false && acts) acts.remove();
  chat.appendChild(el);
  chat.scrollTop = chat.scrollHeight;
  S.interactEl = el;

  const input = el.querySelector('.it-text');
  const send = el.querySelector('.it-send');
  if (input && send) {
    send.onclick = () => submitInteraction(el, input.value.trim(), '');
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter') submitInteraction(el, input.value.trim(), '');
    });
  }
  return el;
}

/** 提交交互回答：走接口，成功后就地结算卡片。 */
async function submitInteraction(el, value, label) {
  if (!S.runId) return fail('还没有 run');
  const text = String(value || '').trim();
  if (!text) {
    banner('请选择一个选项，或自己填一段话', 'warn');
    return;
  }
  el.querySelectorAll('button').forEach(b => { b.disabled = true; });
  try {
    const r = await api(`/api/runs/${S.runId}/interaction`, 'POST', { value: text, label: label || '' });
    settleInteraction(el, r.value || text, r.label || label || text);
    banner('回答已提交，流程继续往下跑', 'ok');
  } catch (e) {
    // 失败就把按钮放开：人还能再试（比如刚在另一个窗口答过了，服务端会返回 409）
    el.querySelectorAll('button').forEach(b => { b.disabled = false; });
    fail(e);
  }
}

/** 把交互卡片就地变成「已回答」（幂等：本地提交与服务端事件两处都会调）。 */
function settleInteraction(el, value, label) {
  if (!el) return;
  el.classList.add('settled');
  const tag = el.querySelector('.hd .tag');
  if (tag) { tag.textContent = '已回答'; tag.className = 'tag ok'; }
  const opts = el.querySelector('.opts');
  if (opts) opts.remove();
  const acts = el.querySelector('.acts');
  if (acts) acts.remove();
  let note = el.querySelector('.done-note');
  if (!note) {
    note = document.createElement('div');
    note.className = 'done-note';
    el.querySelector('.bd').appendChild(note);
  }
  note.textContent = label && label !== value
    ? `你的回答：${label}（${value}）`
    : `你的回答：${value}`;
}

/** 按节点结算交互卡片（服务端 interact_answered 事件回来时用）。 */
function settleInteractionByNode(node, value, label) {
  const el = document.querySelector(`.approval.interaction[data-node="${node}"]`);
  if (el) settleInteraction(el, value, label || value);
}

function handle(ev, seq, data) {
  switch (ev) {
    case 'node_start':
      openNode(data.node, data.agentCode, data.model);
      break;
    case 'token':
      appendToken(data.node, data.content || '');
      break;
    case 'reasoning':
      appendToken(data.node, data.content || '');
      break;
    case 'tool_call':
      // 模型要调工具了：把调了什么、参数是什么显示出来
      (data.toolCalls || []).forEach(tc => {
        const fn = tc.function || {};
        addToolLine(data.node, '⚙ 调用', fn.name || '?', fn.arguments || '', false, false);
      });
      break;
    case 'tool_result':
      // 服务端执行完了：成功给结果，失败把错误也亮出来（模型据此自我纠正）
      addToolLine(
        data.node, data.ok ? '↩ 返回' : '✗ 失败',
        data.tool || '?', data.summary || '', !data.ok, !!data.ok
      );
      break;
    case 'node_end':
      closeNode(data.node);
      break;
    case 'approval_required':
      // 流程挂起等人决策：run 还没结束，SSE 流继续开着，批准后接着吐字
      showApproval(data.node, data.prompt);
      setState('waiting');
      banner('流程已挂起，等待人工审批（批准后同一条流会接着往下跑）', 'warn');
      break;
    case 'approved':
      settleApprovalByNode(data.node, true, data.comment);
      banner('审批通过，流程继续', 'ok');
      break;
    case 'rejected':
      settleApprovalByNode(data.node, false, data.comment);
      banner(
        data.rejectTarget
          ? `审批被驳回，已打回节点「${data.rejectTarget}」重新处理`
          : '审批被驳回，本次 run 终止',
        'warn'
      );
      break;
    case 'interact_required':
      // 用户交互节点（V4.33）：run 挂着等你选一个选项或自己填，回答后同一条流继续
      showInteraction(data.node, data.prompt, data.options, data.allowFreeText !== false);
      setState('waiting');
      banner('流程在等你回答一个问题：选一个选项，或自己填一段话', 'warn');
      break;
    case 'interact_answered':
      settleInteractionByNode(data.node, data.value || '', data.label || '');
      banner('回答已收到，流程继续', 'ok');
      break;
    case 'error':
      banner('服务端错误：' + (data.message || JSON.stringify(data)), 'warn');
      break;
    case 'done':
      if (data.status === 'rejected') {
        banner('run 已因审批驳回而终止' + (data.message ? '：' + data.message : ''), 'warn');
        setState('rejected');
      }
      break;
    case 'ticket_expired':
      // ticket 与登录态只在短期连接内信任；换一张新 ticket 并重新校验 session。
      S.streaming = true;
      if (S.es) { S.es.close(); S.es = null; }
      later(() => { if (S.streaming && !S.finished) connect(); }, 100);
      break;
  }
}

// ---------------------------------------------------------------- SSE
function onEvent(ev, seq, data) {
  // 动态探测靠这些事件打分：先把原始事件存下来。
  if (SC.probe) SC.probe.events.push({ ev, seq, data });
  // seq 连续性自检：续传不该出现重复或乱序
  if (seq != null) {
    if (seq <= S.lastSeqSeen) { S.seqOk = false; }
    S.lastSeqSeen = seq;
    if (seq > S.lastSeq) S.lastSeq = seq;
  }
  S.count++;
  log(ev, seq, data);
  handle(ev, seq, data);
  syncMeta();

  // done / error 表示流正常结束。此刻必须自己关掉 EventSource：服务端在发完
  // done 后会关闭连接，浏览器会因此触发 onerror，若不置位就会陷入
  // 「断了就重连 → 服务端已结束 → 又断开」的死循环。
  if (ev === 'done' || ev === 'error') {
    S.streaming = false;
    S.finished = true;
    enableRun(false);
    if (S.es) { S.es.close(); S.es = null; }
    setState(ev === 'done' ? 'done' : 'error');
  }
}

async function connect() {
  if (!S.runId) return;
  await disconnect(false);

  // EventSource 不能带请求头，所以每次重连都换一张 60s 有效的新 ticket
  S.ticket = (await api('/api/auth/sse-ticket', 'POST', { run_id: S.runId })).ticket;
  if (disposed) return;

  const url = `/api/runs/${S.runId}/stream?ticket=${encodeURIComponent(S.ticket)}&last_seq=${S.lastSeq}`;
  const es = new EventSource(url);
  S.es = es;
  setState('connecting');

  // approval_* 也要订阅：审批是「人要做决定」的时刻，卡片靠这些事件亮起/结算
  for (const ev of ['node_start', 'node_end', 'token', 'reasoning', 'tool_call',
                    'tool_result', 'approval_required', 'approved', 'rejected',
                    'interact_required', 'interact_answered',
                    'error', 'done', 'ticket_expired']) {
    es.addEventListener(ev, e => {
      let data = {};
      try { data = JSON.parse(e.data); } catch {}
      onEvent(ev, e.lastEventId ? Number(e.lastEventId) : null, data);
    });
  }

  es.onopen = () => { if (S.es === es) { setState('streaming'); banner('', 'ok'); } };

  es.onerror = async () => {
    // ticket 过期 / 网络抖动 → 关掉自己重连（不能依赖浏览器自带重连，它会复用旧 ticket）。
    // **不能**写 `S.es.readyState = 2`：readyState 是只读 getter，严格模式下赋值
    // 直接抛 TypeError，重连根本走不到。要断就 close()，disconnect() 正是这么做的。
    if (disposed || S.es !== es) return;
    await disconnect(false);
    if (S.streaming && !S.finished) {
      setState('reconnecting');
      banner('连接中断，正在用 last_seq=' + S.lastSeq + ' 重连…');
      later(() => { if (S.streaming && !S.finished) connect(); }, 800);
    }
  };
}

function disconnect(markDone = true) {
  if (S.es) { S.es.close(); S.es = null; }
  if (markDone) { S.streaming = false; setState('idle'); }
  return Promise.resolve();
}

// ---------------------------------------------------------------- 动作
async function newConversation() {
  const wfCode = $('wfSelect').value;
  if (!wfCode) return fail('还没有可用 workflow，请先执行 python -m scripts.seed');
  const conv = await api('/api/conversations', 'POST', { workflow_code: wfCode });
  S.convId = conv.id;
  $('mConv').textContent = conv.id;
  $('convInfo').innerHTML = `session_id <code>${conv.session_id.slice(0, 12)}…</code><br>workflow_id ${conv.workflow_id}`;
  $('chat').innerHTML = '<div class="muted">会话已就绪，发送一条消息开始。</div>';
  S.nodeEls.clear();
  S.approvalEl = null; S.interactEl = null;
  banner('会话已创建 #' + conv.id, 'ok');
  await loadConversationList();
}

async function send() {
  if (!S.convId) return fail('请先新建会话');
  const text = $('input').value.trim();
  if (!text) return fail('消息不能为空');

  // 状态复位
  S.lastSeq = 0; S.lastSeqSeen = 0; S.count = 0; S.tokens = 0; S.nodes = 0;
  S.reconn = 0; S.seqOk = true; S.nodeEls.clear(); S.testMode = $('autoTest').checked;
  S.finished = false; autoFired = false;
  S.approvalEl = null; S.interactEl = null;
  addMsg('我', text, 'user');
  $('input').value = '';

  const sent = await api(`/api/conversations/${S.convId}/messages`, 'POST', { content: text });
  S.runId = sent.run_id;
  $('mRun').textContent = sent.run_id;
  localStorage.setItem(`run:${sent.run_id}:seq`, '0');
  S.streaming = true;
  setState('running');
  enableRun(true);
  banner('已创建 run #' + sent.run_id + '，正在订阅事件流…', 'warn');
  await connect();

  // 等生成结束后把 run 详情拉回来核对
  pollRun();
}

async function pollRun() {
  let announcedWaiting = false;
  for (let i = 0; i < 600; i++) {
    if (!S.runId) return;
    let run;
    try { run = await api(`/api/runs/${S.runId}`); } catch { return; }
    if (['done', 'error', 'cancelled', 'rejected'].includes(run.status)) {
      S.streaming = false;
      setState(run.status);
      enableRun(false);
      if (run.status === 'done') {
        const steps = run.steps.map(s => `${s.node_id}:${s.status}`).join('  ');
        banner(`run #${run.id} 完成 · last_seq=${run.last_seq} · ${steps}`, 'ok');
      } else {
        banner(`run #${run.id} 状态：${run.status}${run.error_msg ? ' · ' + run.error_msg : ''}`, 'warn');
      }
      localStorage.removeItem(`run:${S.runId}:seq`);
      return;
    }
    // waiting 是**非终态**：run 挂在审批节点上等人决策，既不能当完成、也不能当失败。
    // 这里只提示一次，别把横幅刷成屏保。
    if (run.status === 'waiting' && !announcedWaiting) {
      announcedWaiting = true;
      setState('waiting');
      banner(`run #${run.id} 挂在节点「${run.current_node || '?'}」上，等人处理（审批 / 回答）`, 'warn');
    }
    await new Promise(r => setTimeout(r, 500));
  }
}

async function cancel() {
  if (!S.runId) return fail('还没有 run');
  const r = await api(`/api/runs/${S.runId}/cancel`, 'POST');
  banner('取消请求已发送：' + JSON.stringify(r));
  await disconnect();
}

async function reconnectNow() {
  if (!S.runId) return fail('还没有 run');
  S.reconn++;
  banner(`手动断开，1 秒后用 last_seq=${S.lastSeq} 重连…`);
  await disconnect();
  await new Promise(r => setTimeout(r, 1000));
  if (S.streaming) { await connect(); syncMeta(); }
}

async function restore() {
  if (!S.convId) return fail('请先新建会话');
  // 会话级别恢复：先看有没有进行中的 run
  const active = await api(`/api/conversations/${S.convId}/active-run`);
  const msgs = await api(`/api/conversations/${S.convId}/messages`);
  $('chat').innerHTML = '';
  for (const m of msgs) {
    if (m.role === 'user') addMsg('我', m.content || '', 'user');
    else if (m.role === 'assistant') {
      const el = addMsg(m.agent_code || 'assistant', '');
      el.querySelector('.txt').textContent = m.content || '';
    }
  }
  if (active) {
    S.runId = active.run_id;
    $('mRun').textContent = active.run_id;
    S.lastSeq = 0; S.lastSeqSeen = 0;
    S.streaming = true;
    S.finished = false;
    enableRun(true);
    setState('restoring');
    banner(`发现进行中的 run #${active.run_id}（node=${active.current_node}），重新订阅并回放`, 'ok');
    await connect();
    pollRun();
    // 刷新页面不能让审批 / 提问丢失：run 还挂着等人，事件流里未必重放过
    // approval_required / interact_required，所以直接问服务端要一次待办。
    await loadPendingApproval(active.run_id);
    await loadPendingInteraction(active.run_id);
  } else {
    banner('没有进行中的 run，会话历史已刷新', 'ok');
    enableRun(false);
    setState('idle');
  }
}

/** 问服务端要当前 run 的待审批项；有就把卡片补上。

    没有这一步的话，刷新页面后审批卡片会凭空消失，而 run 还在那儿等着——
    人会以为流程卡死了。
 */
async function loadPendingApproval(runId) {
  let a;
  try { a = await api(`/api/runs/${runId}/approval`); } catch { return; }
  if (!a) return;
  S.approvalEl = null; S.interactEl = null;
  showApproval(a.node_id, a.prompt);
  setState('waiting');
}

/** 问服务端要当前 run 的待回答交互项；有就把卡片补上（V4.33）。 */
async function loadPendingInteraction(runId) {
  let q;
  try { q = await api(`/api/runs/${runId}/interaction`); } catch { return; }
  if (!q) return;
  S.interactEl = null;
  showInteraction(q.node_id, q.prompt, q.options, q.allow_free_text !== false);
  setState('waiting');
}

// ---------------------------------------------------------------- 链路自检

// 自检分两段：**配置自检**核对库里每一段配置接不接得上（静态，快）；
// **动态探测**真的跑一次会话（动态，贵但有说服力）。两者分开显示，
// 出问题时一眼能分清是「没配好」还是「配好了但跑不动」。
const SC = {
  report: null,   // 配置自检报告（/api/selfcheck）
  probe: null,    // 动态探测结果
  running: false,
};

const SC_MARK = { pass: 'PASS', fail: 'FAIL', warn: 'WARN', run: 'RUN', skip: 'SKIP' };

// 探测用的固定问题：技能正文里写明了「必须先调 MCP 工具」，
// 所以模型一旦调了工具，就同时证明了「技能注入生效」与「工具链路通」。
const PROBE_TEXT = '请按技能说明完成一次端到端自检。';

function scStage(status, name, detail) {
  const el = document.createElement('div');
  el.className = 'stage ' + status;
  const mark = document.createElement('div');
  mark.className = 'st-mark';
  mark.textContent = SC_MARK[status] || status;
  const body = document.createElement('div');
  body.className = 'st-body';
  const n = document.createElement('div');
  n.className = 'st-name';
  n.textContent = name;
  const d = document.createElement('div');
  d.className = 'st-detail';
  d.textContent = detail || '';
  body.appendChild(n);
  body.appendChild(d);
  el.appendChild(mark);
  el.appendChild(body);
  return el;
}

function scGroup(title) {
  const el = document.createElement('div');
  el.className = 'sc-group';
  el.textContent = title;
  return el;
}

function renderScStages() {
  const box = $('scStages');
  box.innerHTML = '';
  if (!SC.report && !SC.probe) {
    box.innerHTML = '<div class="muted">点击「运行自检」开始。</div>';
    return;
  }
  if (SC.report) {
    box.appendChild(scGroup('配置自检'));
    const chains = SC.report.chains || [];
    if (!chains.length) {
      box.appendChild(scStage('warn', '没有可检的工作流', '库里还没有工作流，先在管理端建一个'));
    }
    for (const chain of chains) {
      for (const st of chain.stages || []) {
        const status = st.status === 'fail' ? 'fail' : (st.status === 'warn' ? 'warn' : 'pass');
        box.appendChild(scStage(status, chain.workflow_code + ' · ' + st.label, st.detail));
      }
    }
  }
  if (SC.report) {
    const studioStages = SC.report.studio_stages || [];
    if (studioStages.length) {
      box.appendChild(scGroup('Studio 脚本执行'));
      for (const st of studioStages) {
        box.appendChild(scStage(st.status, st.label, st.detail));
      }
    }
  }
  if (SC.probe) {
    box.appendChild(scGroup('动态探测'));
    for (const st of SC.probe.stages || []) {
      box.appendChild(scStage(st.status, st.name, st.detail));
    }
  }
}

/** 挑一个适合做探测的工作流。

    优先选「节点绑了 MCP 工具」的那个——只有它能探到工具调用这一段；
    没有就退回下拉框里选的那个。
 */
function pickProbeWorkflow() {
  const chains = (SC.report && SC.report.chains) || [];
  const withTool = chains.find(c =>
    (c.stages || []).some(s => String(s.key || '').endsWith(':mcp') && s.status !== 'fail'));
  if (withTool) return withTool.workflow_code;
  return $('wfSelect').value || '';
}

function scSummaryText() {
  const cfg = (SC.report && SC.report.summary) || {};
  const probe = SC.probe || {};
  const stages = probe.stages || [];
  const failed = stages.filter(s => s.status === 'fail').length;
  const passed = stages.filter(s => s.status === 'pass').length;
  const cfgFailed = cfg.failed_stages || 0;
  const studio = (SC.report && SC.report.studio) || null;
  const studioText = studio
    ? (studio.ready
        ? 'studio ' + (studio.version || '?') + ' 就绪'
        : (studio.configured ? 'studio 未就绪' : 'studio 未配置'))
    : '';
  return '配置自检 ' + (cfgFailed ? cfgFailed + ' 段异常' : '全通') +
    (studioText ? ' · ' + studioText : '') +
    ' · 动态探测 ' + passed + '/' + stages.length + ' 通过' +
    (failed ? '（' + failed + ' 段失败）' : '');
}

/** 更新某一阶段的结论。

    「建立会话」「已触发 run」这两个阶段一开始是 `run`（进度态），跑完
    之后必须落成 pass/fail——不然它们永远停在 RUN，汇总会说「6/8 通过」
    而实际全过，看着像有东西没成。

    Args:
        name: 阶段名。
        status: 新的状态（pass/fail/warn/skip）。
        detail: 新的说明；不给就保留原来的。
 */
function setStage(name, status, detail) {
  const st = ((SC.probe && SC.probe.stages) || []).find(x => x.name === name);
  if (!st) return;
  st.status = status;
  if (detail) st.detail = detail;
  renderScStages();
}

/** 跑一次动态探测：建会话 → 发消息 → 订阅事件流 → 判定。 */
async function runProbe() {
  const wfCode = pickProbeWorkflow();
  const stages = [];
  const push = (status, name, detail) => {
    stages.push({ status, name, detail });
    renderScStages();
  };
  SC.probe = { stages, wf: wfCode, events: [], runId: null, convId: null };

  if (!wfCode) {
    push('skip', '动态探测', '没有可用的工作流，跳过');
    return;
  }
  push('run', '建立会话', '工作流 ' + wfCode);
  const conv = await api('/api/conversations', 'POST', { workflow_code: wfCode });
  SC.probe.convId = conv.id;
  const sent = await api('/api/conversations/' + conv.id + '/messages', 'POST', { content: PROBE_TEXT });
  SC.probe.runId = sent.run_id;
  S.runId = sent.run_id;
  $('mRun').textContent = sent.run_id;
  S.streaming = true;
  S.finished = false;
  enableRun(true);
  push('run', '已触发 run', 'run #' + sent.run_id + '，正在订阅事件流…');
  await connect();
  await waitProbe(sent.run_id);
  await gradeProbe();
}

/** 等这次探测的 run 走到终态。

    「waiting」（挂在审批节点上）**不是**终态：审批要人来点，
    所以这里继续等，等到人批完或者超时。
 */
async function waitProbe(runId) {
  const deadline = Date.now() + 240000;
  while (Date.now() < deadline) {
    let run;
    try { run = await api('/api/runs/' + runId); } catch { return; }
    if (['done', 'error', 'cancelled', 'rejected'].includes(run.status)) {
      SC.probe.status = run.status;
      return;
    }
    await new Promise(r => setTimeout(r, 800));
  }
  SC.probe.status = 'timeout';
}

/** 用收到的事件给动态探测打分。 */
async function gradeProbe() {
  const events = SC.probe.events || [];
  const tokens = events.filter(e => e.ev === 'token');
  const calls = [];
  for (const e of events) {
    if (e.ev !== 'tool_call') continue;
    for (const tc of (e.data.toolCalls || [])) calls.push((tc.function || {}).name || '');
  }
  const results = events.filter(e => e.ev === 'tool_result');
  const started = events.filter(e => e.ev === 'node_start').map(e => e.data.node);
  const ended = events.filter(e => e.ev === 'node_end').map(e => e.data.node);
  const approvals = events.filter(e => e.ev === 'approval_required');
  const approved = events.filter(e => e.ev === 'approved');
  const done = events.filter(e => e.ev === 'done');
  const errors = events.filter(e => e.ev === 'error');
  const stages = SC.probe.stages;

  // 进度阶段要落定：建会话 / 已触发 run 一开始是 run（RUN），跑完之后
  // 不改的话它们会永远停在 RUN，汇总就变成「6/8 通过」，实际却是全过。
  const probeStatus = SC.probe.status || '';
  const convOk = !!SC.probe.convId;
  setStage('建立会话', convOk ? 'pass' : 'fail',
    convOk ? '会话已建立：conv #' + SC.probe.convId : '会话建立失败');
  const runOk = !!SC.probe.runId && probeStatus === 'done';
  setStage('已触发 run', runOk ? 'pass' : 'fail',
    SC.probe.runId
      ? 'run #' + SC.probe.runId + ' 终态：' + (probeStatus || '?')
      : '没有触发 run');

  stages.push({
    status: tokens.length ? 'pass' : 'fail',
    name: '模型调用',
    detail: tokens.length
      ? '收到 ' + tokens.length + ' 个 token 事件'
      : '没有收到任何 token：模型没有响应',
  });

  const mcpCall = calls.find(n => String(n).startsWith('mcp__'));
  if (mcpCall) {
    const matched = results.find(r => String(r.data.tool || '') === mcpCall);
    stages.push({
      status: 'pass',
      name: 'MCP 工具调用',
      detail: '模型调用了 ' + mcpCall +
        (matched ? '，结果：' + String(matched.data.summary || '').slice(0, 80) : '（未收到结果事件）'),
    });
  } else if (calls.length) {
    stages.push({
      status: 'warn', name: 'MCP 工具调用',
      detail: '模型调用了内置工具（' + calls.join('、') + '），没调用 MCP 工具',
    });
  } else {
    stages.push({
      status: 'warn', name: 'MCP 工具调用',
      detail: '本次没有工具调用事件：若该工作流绑了 MCP 工具，说明模型没按技能说明调用',
    });
  }

  stages.push({
    status: started.length && ended.length >= started.length ? 'pass' : 'fail',
    name: '工作流节点',
    detail: started.length
      ? 'node_start：' + started.join(' → ') + '；node_end：' + ended.join(' → ')
      : '没有节点事件',
  });

  if (approvals.length) {
    stages.push({
      status: approved.length ? 'pass' : 'warn',
      name: '人工审批',
      detail: approved.length
        ? '流程在审批节点挂起，批准后继续执行'
        : '流程在审批节点挂起，未见批准事件',
    });
  } else {
    stages.push({
      status: 'skip', name: '人工审批',
      detail: '该工作流没有审批节点',
    });
  }

  let msgDetail = '';
  let msgStatus = 'fail';
  try {
    const msgs = await api('/api/runs/' + SC.probe.runId + '/messages');
    const rows = msgs || [];
    const assistants = rows.filter(m => m.role === 'assistant' && (m.content || '').trim());
    if (assistants.length) {
      msgStatus = 'pass';
      msgDetail = '最终消息 ' + assistants[assistants.length - 1].content.length + ' 字，已落库';
    } else {
      msgDetail = '没有 assistant 消息落库';
    }
  } catch (e) {
    msgDetail = '读取最终消息失败：' + e.message;
  }
  // 脚本执行（studio）：模型在 run 里真的调了 skill_exec，且脚本输出回灌了。
  const execCalls = calls.filter(n => n === 'skill_exec');
  const execResults = results.filter(r => String(r.data.tool || '') === 'skill_exec');
  const execText = execResults
    .map(r => String(r.data.summary || ''))
    .join(' ')
    .trim();
  const hasScriptSkill = (((SC.report && SC.report.studio &&
    SC.report.studio.script_skills) || []).length) > 0;
  if (execCalls.length && execResults.length) {
    stages.push({
      status: 'pass',
      name: '脚本执行（studio）',
      detail: '模型调用了 skill_exec，脚本输出：' + (execText.slice(0, 80) || '（空）'),
    });
  } else if (hasScriptSkill) {
    stages.push({
      status: 'warn',
      name: '脚本执行（studio）',
      detail: execCalls.length
        ? '调了 skill_exec，但没收到工具结果事件'
        : '有技能带脚本，但模型这次没调 skill_exec',
    });
  } else {
    stages.push({
      status: 'skip',
      name: '脚本执行（studio）',
      detail: '没有技能带 scripts/ 下的脚本，本次不涉及 studio',
    });
  }

  stages.push({
    status: done.length && !errors.length ? 'pass' : 'fail',
    name: 'run 终态',
    detail: done.length
      ? 'status=' + (done[done.length - 1].data.status || '?') + (errors.length ? '，有错误事件' : '')
      : '没有收到 done 事件',
  });
  stages.push({ status: msgStatus, name: '最终消息', detail: msgDetail });
  renderScStages();
}

async function runSelfCheck() {
  if (SC.running) return;
  SC.running = true;
  $('btnSelfCheck').disabled = true;
  $('btnExport').disabled = true;
  SC.probe = null;
  SC.report = null;
  $('scSummary').textContent = '运行中…';
  renderScStages();
  try {
    SC.report = await api('/api/selfcheck');
    renderScStages();
    await runProbe();
    $('scSummary').textContent = scSummaryText();
    $('btnExport').disabled = false;
  } catch (e) {
    fail(e);
    $('scSummary').textContent = '自检失败：' + e.message;
  } finally {
    SC.running = false;
    $('btnSelfCheck').disabled = false;
  }
}

function exportSelfCheck() {
  const payload = {
    generated_at: new Date().toISOString(),
    config: SC.report,
    probe: SC.probe,
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'selfcheck-' + Date.now() + '.json';
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  banner('自检报告已导出为 JSON', 'ok');
}

// ---------------------------------------------------------------- 加载
/** 已登录后的首屏：目录 + 配置自检（未登录不会走到这里，见 initialize）。 */
async function loadConfig() {
  const [catalog, health] = await Promise.all([
    api('/api/catalog'), api('/api/health'),
  ]);
  const { agents, workflows: wfs } = catalog;
  $('healthDot').className = 'dot on';
  $('healthDot').title = `${health.app} ${health.version} · db ${health.db}`;

  // 目录接口的 Agent 没有 version 字段——之前这里渲染成「vundefined」。
  // 真正有用的是「绑的是哪个端点、端点就绪了吗」，那些在自检报告里有。
  renderAgentList(agents.map(a => ({ code: a.code, model: a.model, enabled: a.enabled })));

  $('wfList').innerHTML = wfs.map(w => {
    const ids = (w.nodes || []).join(' → ');
    return `<div><span>${w.code}</span><span class="tag">${ids}</span></div>`;
  }).join('') || '<div class="muted">暂无</div>';

  const enabled = wfs.filter(w => w.enabled);
  $('wfSelect').innerHTML = enabled.map(w => `<option value="${w.code}">${w.name}（${w.code}）</option>`).join('')
    || '<option value="">（没有已启用的 workflow，请先 python -m scripts.seed）</option>';

  enableConv(enabled.length > 0);

  // 链路自检的静态部分：模型端点 / 技能 / MCP 服务器以前在客户端根本看不见。
  $('btnSelfCheck').disabled = false;
  try {
    SC.report = await api('/api/selfcheck');
    renderScStages();
    renderSelfCheckLists(SC.report);
    if (SC.report.agents) renderAgentList(SC.report.agents);
  } catch (e) {
    banner('链路自检数据加载失败：' + e.message, 'warn');
  }
}

/** 渲染 Agent 列表：code + 模型 + 绑定的端点与就绪状态。 */
function renderAgentList(agents) {
  $('agentList').innerHTML = (agents || []).map(a =>
    `<div><span>${escapeHtml(a.code)}</span><span class="tag ${a.enabled && a.llm_ready !== false ? 'ok' : 'warn'}">` +
    `${escapeHtml(a.model || '未选模型')} · ${escapeHtml(a.llm_endpoint_code || '未绑定端点')}</span></div>`
  ).join('') || '<div class="muted">暂无</div>';
}

/** 把自检报告里的三段清单渲染到左栏。 */
function renderSelfCheckLists(report) {
  $('llmList').innerHTML = (report.llm_endpoints || []).map(l =>
    `<div><span>${escapeHtml(l.code)}</span><span class="tag ${l.enabled && l.key_configured ? 'ok' : 'warn'}">` +
    `${escapeHtml(l.model || '未选模型')} · ${escapeHtml(l.host)}</span></div>`
  ).join('') || '<div class="muted">暂无</div>';

  $('skillList').innerHTML = (report.skills || []).map(s =>
    `<div><span>${escapeHtml(s.code)}</span><span class="tag ${s.enabled && s.status === 'published' ? 'ok' : 'warn'}">` +
    `v${s.version} · ${escapeHtml(s.status)}</span></div>`
  ).join('') || '<div class="muted">暂无</div>';

  $('mcpList').innerHTML = (report.mcp_servers || []).map(m =>
    `<div><span>${escapeHtml(m.code)}</span><span class="tag ${m.enabled && m.tool_count ? 'ok' : 'warn'}">` +
    `${escapeHtml(m.transport)} · ${m.tool_count} 工具</span></div>`
  ).join('') || '<div class="muted">暂无</div>';
}

$('btnLogin').onclick = () => login().catch(fail);
$('mockForm').onsubmit = (e) => mockLogin(e).catch(fail);
$('btnLogout').onclick = () => logout().catch(fail);
$('btnNewConv').onclick = () => newConversation().catch(fail);
$('btnSend').onclick = () => send().catch(fail);
$('btnCancel').onclick = () => cancel().catch(fail);
$('btnReconnect').onclick = () => reconnectNow().catch(fail);
$('btnResume').onclick = () => restore().catch(fail);
$('btnSelfCheck').onclick = () => runSelfCheck().catch(fail);
$('btnExport').onclick = () => exportSelfCheck();
function onKeydown(e) {
  if (disposed) return;
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send().catch(fail); }
}
$('input').addEventListener('keydown', onKeydown);

// 自动断线测试：吐够 5 个字就主动断开，稍后带 last_seq 重连
let autoFired = false;
const _onEvent = onEvent;
onEvent = function (ev, seq, data) {
  _onEvent(ev, seq, data);
  if (S.testMode && S.streaming && !autoFired && ev === 'token' && S.tokens >= 5) {
    autoFired = true;
    S.reconn++;
    banner(`自动断线测试：吐到第 ${S.tokens} 字时断开，稍后用 last_seq=${S.lastSeq} 重连…`);
    disconnect(false).then(() => {
      setState('reconnecting');
      later(() => { if (S.streaming) connect(); }, 1500);
    });
  }
};

const input = $('input');
  if (input && !input.value) input.value = '请用三段话解释：什么是 SSE，以及断线续传为什么能做到不丢字。';

/** 未登录时的首屏：只探活，不打需要登录的目录接口。
 *
 * /api/catalog 这类接口一定要登录态：未登录去打，401「请先登录」会被外层
 * catch 包成「后端不可用：请先登录」——把「还没登录」误报成「后端挂了」。
 */
async function showLoggedOut() {
  enableConv(false);
  $('healthDot').className = 'dot';
  $('wfSelect').innerHTML = '<option value="">登录后可选</option>';
  for (const id of ['llmList', 'skillList', 'mcpList']) {
    $(id).innerHTML = '<div class="muted">登录后可见</div>';
  }
  try {
    const health = await api('/api/health');
    $('healthDot').className = 'dot on';
    $('healthDot').title = `${health.app} ${health.version} · db ${health.db}`;
  } catch {
    $('healthDot').className = 'dot off';
  }
}

async function initialize() {
  const params = new URLSearchParams(location.search);
  const authError = params.get('auth_error');
  if (authError) {
    banner('登录未完成：' + authError, 'warn');
    params.delete('auth_error');
    const clean = location.pathname + (params.toString() ? '?' + params.toString() : '');
    history.replaceState(null, '', clean);
  }
  if (disposed) return;
  try {
    const authenticated = await loadSession();
    if (disposed) return;
    if (!authenticated) {
      await showLoggedOut();
      return;
    }
    await loadConfig();
    if (disposed) return;
    await loadConversationList();
  } catch (e) {
    if (disposed) return;
    $('healthDot').className = 'dot off';
    enableConv(false);
    banner('后端不可用：' + e.message, 'warn');
  }
}

initialize();
syncMeta();

/** 组件卸载时清理：关掉 EventSource、清掉定时器、摘掉键盘监听与按钮回调。 */
return function dispose() {
  if (disposed) return;
  disposed = true;
  for (const id of timers) clearTimeout(id);
  timers.clear();
  if (S.es) { S.es.close(); S.es = null; }
  S.streaming = false;
  const inputEl = $('input');
  if (inputEl) inputEl.removeEventListener('keydown', onKeydown);
  for (const id of ['btnLogin', 'btnLogout', 'btnNewConv', 'btnSend', 'btnCancel',
                    'btnReconnect', 'btnResume', 'btnSelfCheck', 'btnExport']) {
    const el = $(id);
    if (el) el.onclick = null;
  }
  const mockForm = $('mockForm');
  if (mockForm) mockForm.onsubmit = null;
};
}
