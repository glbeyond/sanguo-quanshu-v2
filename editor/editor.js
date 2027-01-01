const TYPES = [
  ['queue', '待审草稿'],
  ['person', '人物'], ['place', '地点'], ['event', '事件'],
  ['item', '器物'], ['faction', '势力'], ['lore', '典故'],
];
let curType = 'queue', ALL = [], DRAFTS = { stats: {}, items: [] }, curId = null, curData = null;
const $ = id => document.getElementById(id);
function esc(s) { return String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
function setStatus(msg) { $('status').textContent = msg; }
function mediaDir(t) { return t === 'person' ? 'avatars' : t; }

function statusBadge(st) {
  if (st === '已通过' || st === '已修改' || st === '已核') return '<span class="badge ok">' + esc(st) + '</span>';
  if (st === '已驳回') return '<span class="badge rej">' + esc(st) + '</span>';
  return '<span class="badge pend">' + esc(st || '待审') + '</span>';
}

function renderTypeTabs() {
  const pend = DRAFTS.stats?.pending ?? '';
  $('typeTabs').innerHTML = TYPES.map(([k, lbl]) => {
    const cls = (k === curType ? 'active ' : '') + (k === 'queue' ? 'queue-btn' : '');
    const extra = (k === 'queue' && pend !== '') ? ' (' + pend + ')' : '';
    return '<button class="' + cls + '" onclick="switchType(\'' + k + '\')">' + lbl + extra + '</button>';
  }).join('');
}

async function switchType(t) {
  curType = t; curId = null; curData = null;
  $('search').value = '';
  renderSubFilters();
  renderTypeTabs();
  $('main').innerHTML = '<div class="placeholder">请在左侧选择词条。</div>';
  await loadList();
}

function renderSubFilters() {
  if (curType === 'queue') {
    $('subFilters').innerHTML =
      '<select id="fTier" onchange="renderList()"><option value="">全部等级</option><option value="核心">核心</option><option value="重要">重要</option></select>' +
      '<select id="fState" onchange="renderList()"><option value="pending">仅看有待审</option><option value="all">全部草稿</option><option value="done">已全部审完</option></select>';
  } else if (curType === 'person') {
    $('subFilters').innerHTML =
      '<select id="fTier" onchange="renderList()"><option value="core_imp">核心+重要</option><option value="">全部等级</option><option value="核心">核心</option><option value="重要">重要</option><option value="次要">次要</option><option value="龙套">龙套</option></select>' +
      '<select id="fState" onchange="renderList()"><option value="">全部核验状态</option><option value="待核">待核</option><option value="已核">已核</option></select>';
  } else {
    $('subFilters').innerHTML =
      '<select id="fState" onchange="renderList()"><option value="">全部核验状态</option><option value="待核">待核</option><option value="已核">已核</option></select>';
  }
}

async function loadDrafts() {
  DRAFTS = await (await fetch('/api/drafts')).json();
  renderTypeTabs();
}

async function loadList() {
  if (curType === 'queue') {
    await loadDrafts();
    renderList();
  } else {
    ALL = await (await fetch('/api/entities/' + curType)).json();
    renderList();
  }
}

function renderList() {
  const q = $('search').value.trim().toLowerCase();
  if (curType === 'queue') {
    const ft = $('fTier')?.value || '', fs = $('fState')?.value || 'pending';
    const rows = (DRAFTS.items || []).filter(it => {
      if (ft && it.tier !== ft) return false;
      if (fs === 'pending' && !it.has_pending) return false;
      if (fs === 'done' && it.has_pending) return false;
      if (q && !it.name.toLowerCase().includes(q) && !it.id.toLowerCase().includes(q)) return false;
      return true;
    });
    const st = DRAFTS.stats || {};
    $('count').textContent = '队列 ' + rows.length + ' 人 · 字段进度：已审 ' + ((st.approved||0)+(st.modified||0)+(st.rejected||0)) + ' / ' + (st.total_fields||0);
    $('list').innerHTML = rows.map(it => {
      const pendCnt = Object.values(it.fields).filter(f => f.状态 === '待审').length;
      return '<div class="item ' + (it.id === curId ? 'active' : '') + '" onclick="selectDraft(\'' + it.type + '\',\'' + it.id + '\')">' +
        '<div class="nm"><span>' + esc(it.name) + ' <small class="muted">' + it.id + '</small></span>' + statusBadge(pendCnt ? '待审 ' + pendCnt : '已审完') + '</div>' +
        '<div class="sub">' + esc(it.tier) + ' · 整条：' + esc(it.审核状态) + '</div></div>';
    }).join('') || '<div class="muted" style="padding:12px">当前筛选下没有条目</div>';
    return;
  }

  const ft = $('fTier')?.value || '', fs = $('fState')?.value || '';
  const rows = ALL.filter(p => {
    if (curType === 'person') {
      if (ft === 'core_imp' && p.tier !== '核心' && p.tier !== '重要') return false;
      else if (ft && ft !== 'core_imp' && p.tier !== ft) return false;
    }
    if (fs && (p.status || '待核') !== fs) return false;
    if (!q) return true;
    return p.name.toLowerCase().includes(q) || p.id.toLowerCase().includes(q) || (p.aliases || []).some(a => a.toLowerCase().includes(q));
  });
  $('count').textContent = '显示 ' + rows.length + ' / ' + ALL.length + ' 条';
  $('list').innerHTML = rows.slice(0, 220).map(p => {
    const sub = curType === 'person' ? (p.id + ' · ' + (p.tier || '') + ' · 出场' + p.ch + '回')
      : curType === 'event' ? (p.id + ' · ' + esc(p.hui || '') + ' · ' + esc(p.sub || ''))
      : (p.id + ' · ' + esc(p.sub || '') + ' · 出场' + (p.ch || 0) + '回');
    return '<div class="item ' + (p.id === curId ? 'active' : '') + '" onclick="selectItem(\'' + p.id + '\')">' +
      '<div class="nm"><span>' + esc(p.name) + '</span>' + statusBadge(p.status || '待核') + '</div><div class="sub">' + sub + '</div></div>';
  }).join('');
}

function selectDraft(etype, id) {
  curId = id;
  renderList();
  const it = DRAFTS.items.find(x => x.id === id && x.type === etype);
  if (!it) return;
  const st = DRAFTS.stats || {};
  const prog = '<div class="card"><div class="prog-bar">' +
    '<b>审核总进度：</b>' +
    '<span>已审完词条 <b>' + (st.done_entities||0) + ' / ' + (st.total_entities||0) + '</b></span>' +
    '<span class="badge pend">待审字段 ' + (st.pending||0) + '</span>' +
    '<span class="badge ok">已通过 ' + (st.approved||0) + '</span>' +
    '<span class="badge ok">已修改 ' + (st.modified||0) + '</span>' +
    '<span class="badge rej">已驳回 ' + (st.rejected||0) + '</span>' +
    '</div></div>';

  const fieldCards = Object.entries(it.fields).map(([fname, f]) => {
    const isLong = fname === '人物小传';
    const defVal = f.当前人工值 ?? f.草稿 ?? '';
    const cites = (f.出处 || []).map(c => '<div class="cite"><b>' + esc(c.回目) + '</b>：' + esc(c.原文引句) + '</div>').join('')
      || '<div class="muted">' + esc(f.备注 || '演义原文未载（留空或由你自行补充）') + '</div>';
    const inp = isLong
      ? '<textarea id="df_' + fname + '" style="width:100%;min-height:92px;padding:8px;border:1px solid #d8ccb8;border-radius:6px;font-family:inherit;font-size:14px">' + esc(defVal) + '</textarea>'
      : '<input id="df_' + fname + '" value="' + esc(defVal) + '" placeholder="' + esc(f.备注 || '留空或手动填写') + '" style="width:100%;padding:7px 10px;border:1px solid #d8ccb8;border-radius:6px;font-size:14px">';
    return '<div class="draft-box">' +
      '<div class="draft-head"><b>' + esc(fname) + '</b><div>' + statusBadge(f.状态) + (f.当前人工值 ? ' <span class="muted">（已采用：' + esc(String(f.当前人工值).slice(0,20)) + '）</span>' : '') + '</div></div>' +
      inp +
      '<div style="margin:8px 0">' + cites + '</div>' +
      '<div style="display:flex;gap:8px;flex-wrap:wrap">' +
        (f.草稿 ? '<button class="btn ok" onclick="reviewField(\'' + etype + '\',\'' + id + '\',\'' + fname + '\',\'approve\')">通过原文草稿</button>' : '') +
        '<button class="btn warn" onclick="reviewField(\'' + etype + '\',\'' + id + '\',\'' + fname + '\',\'modify\')">修改后通过</button>' +
        '<button class="btn danger" onclick="reviewField(\'' + etype + '\',\'' + id + '\',\'' + fname + '\',\'reject\')">驳回（不展示）</button>' +
      '</div></div>';
  }).join('');

  $('main').innerHTML = prog +
    '<div class="card"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;flex-wrap:wrap;gap:8px">' +
      '<h2 style="margin:0;font-size:20px">' + esc(it.name) + ' <small class="muted">' + it.id + ' · ' + esc(it.tier) + '</small></h2>' +
      '<div style="display:flex;gap:8px"><a class="btn light" href="/site/person.html?id=' + it.id + '" target="_blank">在网站查看</a>' +
      '<button class="btn light" onclick="openInEditor(\'' + it.type + '\',\'' + it.id + '\')">完整表单编辑</button></div></div>' +
      fieldCards + '</div>';
}

async function openInEditor(t, id) {
  curType = t; renderSubFilters(); renderTypeTabs();
  await loadList(); await selectItem(id);
}

async function reviewField(etype, eid, field, action) {
  setStatus('正在保存审核决定（增量更新）...');
  const el = document.getElementById('df_' + field);
  const val = el ? el.value : '';
  const r = await (await fetch('/api/draft/' + etype + '/' + eid + '/review', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ field, action, value: val }),
  })).json();
  setStatus('已审核「' + field + '」（增量耗时 ' + r.build.seconds + 's）');
  await loadDrafts();
  renderList();
  selectDraft(etype, eid);
}

async function selectItem(id) {
  curId = id; renderList();
  curData = await (await fetch('/api/entity/' + curType + '/' + id)).json();
  renderForm();
}

function renderForm() {
  const m = curData.merged, ed = curData.edit;
  const c = m.自定义字段 || {};
  const imgName = curType === 'person' ? c.头像 : c.图片;
  const imgEl = imgName
    ? '<img src="/site/media/' + mediaDir(curType) + '/' + encodeURIComponent(imgName) + '?t=' + Date.now() + '">'
    : '<div class="ph">' + esc(m.显示名.slice(0, 1)) + '</div>';
  const viewHref = curType === 'person' ? '/site/person.html?id=' + m.id : '/site/entity.html?type=' + curType + '&id=' + m.id;

  let extraFields = '';
  if (curType === 'person') {
    const tVal = ed.等级 || '';
    extraFields =
      '<div class="row">' +
        '<div class="field"><label>人物等级（AI 计算：' + esc(m.等级) + '）</label><select id="f_tier">' +
          '<option value="" ' + (!tVal ? 'selected' : '') + '>跟随 AI 自动分级</option>' +
          ['核心', '重要', '次要', '龙套'].map(x => '<option value="' + x + '" ' + (tVal === x ? 'selected' : '') + '>' + x + '</option>').join('') +
        '</select></div>' +
        '<div class="field"><label>字</label><input id="f_zi" value="' + esc(c.字 || '') + '"></div>' +
        '<div class="field"><label>籍贯</label><input id="f_jg" value="' + esc(c.籍贯 || '') + '"></div></div>' +
      '<div class="field"><label>人物小传（跨书共享）</label><textarea id="f_bio">' + esc(c.人物小传 || '') + '</textarea></div>';
  } else if (curType === 'place') {
    const zhouOpts = ['', '司隶', '豫州', '兖州', '徐州', '青州', '冀州', '幽州', '并州', '凉州', '益州', '荆州', '扬州', '交州'];
    const confOpts = [['', '跟随 AI 核定'], ['high', '高（已核定）'], ['medium', '中（大致范围）'], ['low', '低（待复核）'], ['none', '无（不绘点）']];
    const curLat = c.纬度 != null ? c.纬度 : '';
    const curLng = c.经度 != null ? c.经度 : '';
    const aiCoord = m.坐标 ? (m.坐标.lat + ', ' + m.坐标.lng) : '未定位';
    extraFields =
      '<div class="row">' +
        '<div class="field"><label>今地名（留空沿用 AI：' + esc(m.今地名 || '无') + '）</label><input id="f_modern" value="' + esc(c.今地名 || '') + '" placeholder="' + esc(m.今地名 || '如：河南省许昌市') + '"></div>' +
        '<div class="field"><label>所属州（当前：' + esc(m.所属州 || '—') + '）</label><select id="f_zhou">' +
          zhouOpts.map(z => '<option value="' + z + '" ' + ((c.所属州 || '') === z ? 'selected' : '') + '>' + (z || '跟随 AI 核定') + '</option>').join('') +
        '</select></div>' +
      '</div>' +
      '<div class="row">' +
        '<div class="field"><label>纬度 lat（WGS84，当前：' + esc(aiCoord) + '）</label><input id="f_lat" value="' + esc(curLat) + '" placeholder="' + esc(m.坐标 ? m.坐标.lat : '') + '"></div>' +
        '<div class="field"><label>经度 lng（WGS84）</label><input id="f_lng" value="' + esc(curLng) + '" placeholder="' + esc(m.坐标 ? m.坐标.lng : '') + '"></div>' +
        '<div class="field"><label>坐标可信度（当前：' + esc(m.坐标可信度 || 'none') + '）</label><select id="f_conf">' +
          confOpts.map(([v, l]) => '<option value="' + v + '" ' + ((c.坐标可信度 || '') === v ? 'selected' : '') + '>' + l + '</option>').join('') +
        '</select></div>' +
      '</div>' +
      '<div class="field"><label>地点简介（跨书共享）</label><textarea id="f_intro">' + esc(c.简介 || '') + '</textarea></div>';
  } else {
    extraFields = '<div class="field"><label>简介 / 备注（跨书共享）</label><textarea id="f_intro">' + esc(c.简介 || '') + '</textarea></div>';
  }

  let aliasCard = '';
  if (curType === 'person') {
    const yy = (m.分书资料 || {}).yanyi || {};
    const ah = ((ed.分书修改 || {}).yanyi || {}).别名处理 || { 补充: [], 删除: [] };
    aliasCard = '<div class="card"><h3>《三国演义》别名管理</h3>' +
      '<div>' + ((yy.别名 || []).map(a => '<span class="chip">' + esc(a) + '<button onclick="delAlias(\'' + esc(a) + '\')">×</button></span>').join('') || '<span class="muted">无别名</span>') + '</div>' +
      ((ah.删除 || []).length ? '<div style="margin-top:8px"><span class="muted">已删除：</span>' + ah.删除.map(d => {
        const nm = typeof d === 'string' ? d : d.别名;
        return '<span class="chip del">' + esc(nm) + '<button onclick="restoreAlias(\'' + esc(nm) + '\')">↩</button></span>';
      }).join('') + '</div>' : '') +
      '<div class="row" style="margin-top:10px;align-items:center"><input id="newAlias" placeholder="输入要补充的别名..." style="padding:6px 10px;border:1px solid #d8ccb8;border-radius:6px"><button class="btn light" onclick="addAlias()">+ 添加别名</button></div></div>';
  }

  const revSt = m.审核状态 || '待核';
  $('main').innerHTML =
    '<div class="card"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;flex-wrap:wrap;gap:8px">' +
      '<h2 style="margin:0;font-size:20px">' + esc(m.显示名) + ' <small class="muted">' + m.id + '（原 AI 名：' + esc(m.原AI名) + '）</small></h2>' +
      '<div style="display:flex;gap:8px;align-items:center">' +
        '<select id="f_status" style="padding:6px 9px;border:1px solid #d8ccb8;border-radius:6px;font-size:13px"><option value="待核" ' + (revSt === '待核' ? 'selected' : '') + '>审核状态：待核</option><option value="已核" ' + (revSt === '已核' ? 'selected' : '') + '>审核状态：已核</option></select>' +
        '<a class="btn light" href="' + viewHref + '" target="_blank">在网站查看此页</a>' +
        '<button class="btn primary" onclick="saveEntity()">保存（增量更新）</button></div></div>' +
      '<div class="img-box">' + imgEl + '<div><input type="file" id="imgFile" accept="image/*" onchange="uploadImage()">' +
      '<div class="muted" style="margin-top:4px">上传图片会自动缩放为 WebP 并存入 <code>media/' + mediaDir(curType) + '/' + m.id + '.webp</code></div></div></div></div>' +
    '<div class="card"><h3>基本资料与自定义字段</h3>' +
      '<div class="row"><div class="field"><label>显示名（留空恢复 AI 原名）</label><input id="f_name" value="' + esc(ed.显示名 || m.显示名) + '"></div></div>' +
      extraFields + '</div>' +
    aliasCard +
    '<div class="card"><h3>合并重复词条（同类合并，将触发全量重建）</h3>' +
      '<div>' + ((m.合并来源 || []).length ? m.合并来源.map(x => '<span class="chip">' + esc(x.id) + ' ' + esc(x.原AI名) + '<button onclick="unmerge(\'' + x.id + '\')">撤销</button></span>').join('') : '<span class="muted">当前无合并来源</span>') + '</div>' +
      '<div class="row" style="margin-top:10px;align-items:center">' +
        '<input id="mergeId" placeholder="输入要并入此词条的编号" style="padding:6px 10px;border:1px solid #d8ccb8;border-radius:6px;width:220px">' +
        '<input id="mergeReason" placeholder="合并原因（可选）" style="padding:6px 10px;border:1px solid #d8ccb8;border-radius:6px;flex:1">' +
        '<button class="btn light" onclick="doMerge()">并入此词条</button></div></div>';
}

function getAliasState() {
  const ah = (((curData.edit.分书修改 || {}).yanyi || {}).别名处理) || { 补充: [], 删除: [] };
  return { add: [...(ah.补充 || [])], del: [...(ah.删除 || [])] };
}
function delAlias(a) { const st = getAliasState(); st.add = st.add.filter(x => x !== a); if (!st.del.some(d => (typeof d === 'string' ? d : d.别名) === a)) st.del.push({ 别名: a, 原因: '人工删除' }); curData.edit.分书修改 = { yanyi: { 别名处理: { 补充: st.add, 删除: st.del } } }; saveEntity(); }
function restoreAlias(a) { const st = getAliasState(); st.del = st.del.filter(d => (typeof d === 'string' ? d : d.别名) !== a); curData.edit.分书修改 = { yanyi: { 别名处理: { 补充: st.add, 删除: st.del } } }; saveEntity(); }
function addAlias() { const v = $('newAlias').value.trim(); if (!v) return; const st = getAliasState(); if (!st.add.includes(v)) st.add.push(v); curData.edit.分书修改 = { yanyi: { 别名处理: { 补充: st.add, 删除: st.del } } }; saveEntity(); }

async function saveEntity() {
  setStatus('正在保存（增量建站）...');
  const payload = { 显示名: $('f_name').value.trim(), 审核状态: $('f_status').value };
  if (curType === 'person') {
    const st = getAliasState();
    payload.等级 = $('f_tier').value;
    payload.字 = $('f_zi').value.trim();
    payload.籍贯 = $('f_jg').value.trim();
    payload.人物小传 = $('f_bio').value.trim();
    payload.别名补充 = st.add;
    payload.别名删除 = st.del;
  } else if (curType === 'place') {
    payload.今地名 = $('f_modern').value.trim();
    payload.所属州 = $('f_zhou').value;
    payload.纬度 = $('f_lat').value.trim();
    payload.经度 = $('f_lng').value.trim();
    payload.坐标可信度 = $('f_conf').value;
    payload.简介 = $('f_intro').value.trim();
  } else {
    payload.简介 = $('f_intro').value.trim();
  }
  if (typeof pendingBasis !== 'undefined' && pendingBasis) payload.字段依据 = pendingBasis;
  const r = await (await fetch('/api/entity/' + curType + '/' + curId, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  })).json();
  curData = { merged: r.merged, edit: r.edit };
  setStatus('已保存（增量耗时 ' + r.build.seconds + 's）');
  await loadList(); renderForm();
}

async function uploadImage() {
  const f = $('imgFile').files[0]; if (!f) return;
  setStatus('正在上传图片（增量建站）...');
  const reader = new FileReader();
  reader.onload = async () => {
    const r = await (await fetch('/api/entity/' + curType + '/' + curId + '/image', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ data_url: reader.result }),
    })).json();
    setStatus('图片已保存：' + r.filename + '（' + r.build.seconds + 's）');
    await loadList(); await selectItem(curId);
  };
  reader.readAsDataURL(f);
}

async function doMerge() {
  const sid = $('mergeId').value.trim().toUpperCase(), reason = $('mergeReason').value.trim();
  if (!sid) return;
  setStatus('正在合并 ' + sid + '（全量重建）...');
  const r = await (await fetch('/api/entity/' + curType + '/' + curId + '/merge', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source_id: sid, reason }),
  })).json();
  if (!r.ok) { alert(r.error || '合并失败'); setStatus(''); return; }
  setStatus('已合并 ' + sid + '（' + r.build.seconds + 's）');
  await loadList(); await selectItem(curId);
}

async function unmerge(sid) {
  setStatus('正在撤销合并 ' + sid + '...');
  const r = await (await fetch('/api/entity/' + curType + '/' + curId + '/unmerge', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source_id: sid }),
  })).json();
  setStatus('已撤销合并 ' + sid + '（' + r.build.seconds + 's）');
  await loadList(); await selectItem(curId);
}

async function rebuildNow() {
  setStatus('正在全量重新生成网站...');
  const r = await (await fetch('/api/rebuild', { method: 'POST' })).json();
  setStatus('全量建站完成（耗时 ' + r.build.seconds + 's）');
  await loadList();
}

$('search').addEventListener('input', renderList);
renderSubFilters();
loadDrafts().then(() => { const linked = new URLSearchParams(location.search).get('person'); if (linked && /^P[0-9]+$/.test(linked)) { openInEditor('person', linked); return; } renderList(); if (DRAFTS.items.length) selectDraft(DRAFTS.items[0].type, DRAFTS.items[0].id); });
