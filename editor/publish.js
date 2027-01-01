/* 发布上线：把本地已审核的内容直接提交到 GitHub 仓库 */
let PUB_CFG = null, PUB_TIMER = null, PUB_PAGES_TIMER = null, PUB_EDIT_TOKEN = false;

function pubEsc(s) { return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

async function pubApi(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  let j = {};
  try { j = await r.json(); } catch (e) { j = { ok: false, error: '编辑台返回异常（HTTP ' + r.status + '）' }; }
  j._status = r.status;
  return j;
}

function pubClose() {
  const d = document.getElementById('pubModal');
  if (d) d.remove();
  if (PUB_TIMER) { clearInterval(PUB_TIMER); PUB_TIMER = null; }
  if (PUB_PAGES_TIMER) { clearInterval(PUB_PAGES_TIMER); PUB_PAGES_TIMER = null; }
}

async function pubOpen() {
  PUB_CFG = await pubApi('/api/publish/config');
  PUB_EDIT_TOKEN = !PUB_CFG.has_token;
  pubClose();
  const d = document.createElement('div');
  d.id = 'pubModal';
  d.className = 'rb-overlay';
  d.innerHTML = '<div class="rb-dialog pub-dialog" id="pubDialog"></div>';
  d.addEventListener('click', e => { if (e.target === d) pubClose(); });
  document.body.appendChild(d);
  pubRender();
  const st = await pubApi('/api/publish/status');
  if (st.running) pubPoll();
  else if (st.result && st.phase !== 'idle') pubShowResult(st);
}

function pubTokenHtml() {
  const c = PUB_CFG;
  if (c.has_token && !PUB_EDIT_TOKEN) {
    return '<div class="pub-token-saved">令牌：<b>已保存，末四位 ' + pubEsc(c.token_tail) + '</b>' +
      '<button class="btn light" onclick="pubEditToken()">更换令牌</button>' +
      '<button class="btn danger" onclick="pubDeleteToken()">删除令牌</button></div>';
  }
  return '<div class="field"><label for="pubToken">GitHub 访问令牌（fine-grained personal access token）</label>' +
    '<input id="pubToken" type="password" autocomplete="off" spellcheck="false" placeholder="粘贴以 github_pat_ 开头的令牌">' +
    '<div class="muted">令牌只保存在本机 <code>config/github_token.json</code>，不会上传到 GitHub，也不会再完整显示。' +
    '需要一个只对 <b>' + pubEsc(c.repo) + '</b> 仓库有 <b>Contents: Read and write</b> 权限的令牌。' +
    '<a href="' + pubEsc(c.token_link) + '" target="_blank" rel="noopener">打开 GitHub 新建令牌页面</a>（已预选 Contents 读写、Pages 只读、90 天有效；还需在 Repository access 中选择 Only select repositories → ' + pubEsc(c.repo) + '）。</div>' +
    '<div class="pub-row"><button class="btn primary" onclick="pubSave(true)">保存令牌</button>' +
    (c.has_token ? '<button class="btn light" onclick="pubCancelToken()">取消</button>' : '') + '</div></div>';
}

function pubRender() {
  const c = PUB_CFG;
  const last = c.last;
  document.getElementById('pubDialog').innerHTML =
    '<h3>发布上线</h3>' +
    '<p class="muted">先在本机全量生成网站，再把有变化的文件直接提交到 GitHub 仓库，约 1–2 分钟后线上网站更新。只有已审核通过的内容会出现在网站上，未审核的草稿不会上传（drafts/、merged/、备份和令牌都不会上传）。</p>' +
    '<div class="pub-sec"><div class="pub-sec-title">1. GitHub 令牌</div>' + pubTokenHtml() + '</div>' +
    '<div class="pub-sec"><div class="pub-sec-title">2. 目标仓库</div><div class="row">' +
      '<div class="field"><label>仓库所有者</label><input id="pubOwner" value="' + pubEsc(c.owner) + '"></div>' +
      '<div class="field"><label>仓库名</label><input id="pubRepo" value="' + pubEsc(c.repo) + '"></div>' +
      '<div class="field"><label>分支</label><input id="pubBranch" value="' + pubEsc(c.branch) + '"></div>' +
    '</div><div class="pub-row"><button class="btn light" onclick="pubSave(false)">保存仓库设置</button>' +
      '<span class="muted">线上地址：<a href="' + pubEsc(c.site_url) + '" target="_blank" rel="noopener">' + pubEsc(c.site_url) + '</a></span></div></div>' +
    '<div class="pub-sec"><div class="pub-sec-title">3. 发布</div>' +
      '<div class="pub-row"><button class="btn publish-btn" id="pubStart" onclick="pubStart()">发布上线</button>' +
      (last ? '<span class="muted">上次发布：' + pubEsc(last.时间) + ' · 提交 ' + pubEsc(String(last.commit).slice(0, 7)) + ' · ' + pubEsc(last.文件数) + ' 个文件</span>' : '<span class="muted">尚未通过编辑台发布过</span>') +
      '</div>' +
      '<div id="pubProgress" class="pub-progress" style="display:none"><div class="pub-bar"><div id="pubBar" class="pub-bar-in"></div></div><div id="pubMsg" class="muted"></div><div id="pubEta" class="muted" style="display:none;margin-top:4px"></div></div>' +
      '<pre id="pubLog" class="pub-log" style="display:none"></pre>' +
      '<div id="pubResult"></div>' +
    '</div>' +
    '<div class="rb-foot"><button class="btn light" onclick="pubClose()">关闭</button></div>';
}

function pubEditToken() { PUB_EDIT_TOKEN = true; pubRender(); }
function pubCancelToken() { PUB_EDIT_TOKEN = false; pubRender(); }

async function pubSave(withToken) {
  const body = {
    owner: document.getElementById('pubOwner').value,
    repo: document.getElementById('pubRepo').value,
    branch: document.getElementById('pubBranch').value,
  };
  if (withToken) {
    const t = document.getElementById('pubToken').value.trim();
    if (!t) { alert('请先粘贴令牌。'); return false; }
    body.token = t;
  }
  const r = await pubApi('/api/publish/config', body);
  if (!r.ok) { alert(r.error || '保存失败'); return false; }
  PUB_CFG = r;
  if (withToken) PUB_EDIT_TOKEN = false;
  pubRender();
  setStatus(withToken ? 'GitHub 令牌已保存（末四位 ' + r.token_tail + '）。' : '发布仓库设置已保存。');
  return true;
}

async function pubDeleteToken() {
  if (!confirm('删除本机保存的 GitHub 令牌？下次发布需要重新填写。')) return;
  PUB_CFG = await pubApi('/api/publish/token/delete', {});
  PUB_EDIT_TOKEN = true;
  pubRender();
}

async function pubStart() {
  if (!PUB_CFG.has_token) {
    const inp = document.getElementById('pubToken');
    if (inp && inp.value.trim()) { if (!(await pubSave(true))) return; }
    else { alert('请先填写并保存 GitHub 令牌。'); return; }
  }
  if (!confirm('将本机当前已审核的内容发布到 ' + PUB_CFG.owner + '/' + PUB_CFG.repo + ' 的 ' + PUB_CFG.branch + ' 分支？')) return;
  const r = await pubApi('/api/publish/start', {});
  if (!r.ok) { alert(r.error || '无法开始发布'); return; }
  document.getElementById('pubResult').innerHTML = '';
  pubPoll();
}

function pubPoll() {
  const btn = document.getElementById('pubStart');
  if (btn) btn.disabled = true;
  const pr = document.getElementById('pubProgress');
  if (pr) pr.style.display = 'block';
  if (PUB_TIMER) clearInterval(PUB_TIMER);
  const tick = async () => {
    const st = await pubApi('/api/publish/status');
    const msg = document.getElementById('pubMsg');
    if (!msg) { clearInterval(PUB_TIMER); PUB_TIMER = null; return; }
    msg.textContent = st.message || '';
    const eta = document.getElementById('pubEta');
    if (eta) {
      const show = !!(st.running && st.eta && (st.phase === 'upload' || st.phase === 'commit'));
      eta.style.display = show ? 'block' : 'none';
      eta.textContent = show ? st.eta : '';
    }
    const bar = document.getElementById('pubBar');
    if (st.phase === 'upload' && st.total) bar.style.width = Math.round(100 * st.done / st.total) + '%';
    else if (st.running) bar.style.width = st.phase === 'build' ? '10%' : '25%';
    const log = document.getElementById('pubLog');
    if (st.log && st.log.length) { log.style.display = 'block'; log.textContent = st.log.join('\n'); log.scrollTop = log.scrollHeight; }
    if (!st.running) {
      clearInterval(PUB_TIMER); PUB_TIMER = null;
      bar.style.width = '100%';
      const b = document.getElementById('pubStart'); if (b) b.disabled = false;
      pubShowResult(st);
    }
  };
  PUB_TIMER = setInterval(tick, 600);
  tick();
}

function pubShowResult(st) {
  const box = document.getElementById('pubResult');
  if (!box) return;
  const r = st.result || {};
  const log = document.getElementById('pubLog');
  if (log && st.log && st.log.length) { log.style.display = 'block'; log.textContent = st.log.join('\n'); }
  if (!r.ok) {
    box.innerHTML = '<div class="pub-err"><b>发布失败</b><br>' + pubEsc(r.error || '未知错误') +
      (r.detail ? '<div class="muted">' + pubEsc(r.detail) + '</div>' : '') + '</div>';
    setStatus('发布失败：' + (r.error || ''));
    return;
  }
  if (!r.changed) {
    box.innerHTML = '<div class="rb-done"><b>线上已是最新</b>，没有需要发布的改动。<br>' + (r.ignored_newlines ? '仅换行符不同已忽略 ' + pubEsc(r.ignored_newlines) + ' 个文件。<br>' : '') + '<a href="' + pubEsc(r.site_url) + '" target="_blank" rel="noopener">打开线上网站</a></div>';
    setStatus('线上已是最新。');
    return;
  }
  box.innerHTML = '<div class="rb-done"><b>发布成功</b>：提交 ' + pubEsc(r.commit.slice(0, 7)) + '，共 ' + r.files + ' 个文件（修改 ' + r.modified + '，新增 ' + r.added + (r.ignored_newlines ? '，仅换行符不同已忽略 ' + pubEsc(r.ignored_newlines) + ' 个' : '') + '）。' +
    (r.summary ? '<br>' + pubEsc(r.summary) : '') +
    '<br><a href="' + pubEsc(r.commit_url) + '" target="_blank" rel="noopener">查看这次提交</a> · <a href="' + pubEsc(r.site_url) + '" target="_blank" rel="noopener">打开线上网站</a>' +
    '<br>约 1–2 分钟后线上更新，浏览器按 Ctrl+F5。' +
    '<div id="pubPages" class="muted"></div><div class="muted">' + pubEsc(r.note || '') + '</div></div>';
  setStatus('发布成功：' + r.files + ' 个文件已提交到 GitHub。');
  pubWatchPages(r.commit, 0);
}

function pubWatchPages(commit, n) {
  if (PUB_PAGES_TIMER) clearTimeout(PUB_PAGES_TIMER);
  if (n > 24) return;
  PUB_PAGES_TIMER = setTimeout(async () => {
    const p = await pubApi('/api/publish/pages');
    const el = document.getElementById('pubPages');
    if (!el) return;
    if (!p.available) { el.textContent = ''; return; }
    const names = { building: '线上网站正在更新…', built: '线上网站已更新完成，按 Ctrl+F5 查看。', errored: '线上网站更新出错：' + (p.error || '') };
    el.textContent = 'GitHub Pages 状态：' + (names[p.status] || p.status || '');
    if (p.status === 'building' || (p.commit && commit && p.commit !== commit && p.status !== 'errored')) pubWatchPages(commit, n + 1);
  }, n === 0 ? 1500 : 8000);
}
