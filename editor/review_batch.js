/* 待审批量核对：导出待审表、导入核对结果、一键通过、撤销上一次批量操作 */
let RB = null;
const RB_OUTCOME = {
  apply: ['将写入', 'ok'], override: ['将覆盖已审核', 'warn'], same: ['已处理，结果相同', 'muted'],
  reviewed: ['冲突：已被审核', 'rej'], changed: ['草稿已变更', 'rej'], empty_modify: ['修改内容为空', 'rej'],
  unknown: ['找不到对应条目', 'rej'], invalid: ['无法识别', 'rej'], duplicate: ['重复行', 'muted'],
  disagree: ['表内结果不一致', 'rej'],
};
const RB_TYPE = { person: '人物', place: '地点' };

async function rbSummary() {
  RB = await (await fetch('/api/review/summary')).json();
  return RB;
}

function rbPanelHtml() {
  const c = (RB && RB.categories) || {};
  const pp = c.person || {}, pl = c.place || {};
  const last = RB && RB.last_batch;
  return '<div class="card rb-panel" id="rbPanel">' +
    '<div class="rb-title"><h3 style="margin:0">批量核对（多方分工）</h3>' +
      '<span class="muted">导出待审表分给多人填写，收回后逐个导入；批量操作前自动备份，可撤销。</span></div>' +
    '<div class="prog-bar" style="margin:8px 0 10px">' +
      '<span class="badge pend">人物草稿待审 <b>' + (pp.pending || 0) + '</b></span>' +
      '<span class="badge pend">地点坐标待核 <b>' + (pl.pending || 0) + '</b>（低/中可信）</span>' +
      '<span class="badge ok">已审 ' + ((pp.reviewed || 0) + (pl.reviewed || 0)) + '</span>' +
    '</div>' +
    '<div class="rb-actions">' +
      '<button class="btn primary" onclick="rbOpenExport()">导出待审…</button>' +
      '<button class="btn warn" onclick="rbOpenImport()">导入核对结果…</button>' +
      '<button class="btn ok" onclick="rbOpenOneClick()">一键通过…</button>' +
      '<button class="btn light" onclick="abOpen()">批量上传头像</button>' +
      '<button class="btn light" onclick="rbUndo(false)" ' + (last ? '' : 'disabled') + '>撤销上一次批量操作</button>' +
      (last ? '<span class="muted">上次批量：' + esc(last.操作) + ' · ' + esc(last.时间) + ' · ' + esc(last.说明 || '') + '</span>' : '<span class="muted">暂无可撤销的批量操作</span>') +
    '</div>' +
    '<div id="rbResult"></div>' +
  '</div>';
}

async function rbEnsurePanel() {
  if (curType !== 'queue') return;
  await rbSummary();
  const main = $('main');
  const old = $('rbPanel');
  if (old) old.outerHTML = rbPanelHtml();
  else main.insertAdjacentHTML('afterbegin', rbPanelHtml());
}

function rbModal(html) {
  rbCloseModal();
  const d = document.createElement('div');
  d.id = 'rbModal';
  d.className = 'rb-overlay';
  d.innerHTML = '<div class="rb-dialog">' + html + '</div>';
  d.addEventListener('click', e => { if (e.target === d) rbCloseModal(); });
  document.body.appendChild(d);
}
function rbCloseModal() { const d = $('rbModal'); if (d) d.remove(); }

function rbChecks(name, opts) {
  return '<div class="rb-checks">' + opts.map(([v, l]) =>
    '<label><input type="checkbox" name="' + name + '" value="' + v + '"> ' + l + '</label>').join('') + '</div>';
}
function rbChecked(name) {
  return Array.from(document.querySelectorAll('input[name="' + name + '"]:checked')).map(x => x.value);
}

async function rbOpenExport() {
  await rbSummary();
  rbModal('<h3>导出待审</h3>' +
    '<p class="muted">不勾选表示“全部”。默认只导出仍为「待审」的内容。导出的 Excel 含填写说明页、「审核结果」下拉框，以及隐藏的稳定键与草稿指纹。</p>' +
    '<div class="field"><label>类型</label>' + rbChecks('exType', [['person', '人物草稿'], ['place', '地点坐标（低/中可信）']]) + '</div>' +
    '<div class="field"><label>字段</label>' + rbChecks('exField', [['字', '字'], ['籍贯', '籍贯'], ['人物小传', '人物小传'], ['地理坐标', '地理坐标']]) + '</div>' +
    '<div class="field"><label>等级</label>' + rbChecks('exTier', [['核心', '核心'], ['重要', '重要'], ['次要', '次要'], ['龙套', '龙套'], ['低可信', '低可信地点'], ['中可信', '中可信地点']]) + '</div>' +
    '<div class="field"><label>状态</label><select id="exStatus"><option value="待审">仅待审（默认）</option><option value="全部">全部状态</option><option value="已审">已审核</option><option value="已通过">已通过</option><option value="已修改">已修改</option><option value="已驳回">已驳回</option></select></div>' +
    '<div class="field"><label>格式</label><select id="exFmt"><option value="xlsx">Excel .xlsx</option><option value="csv">CSV（UTF-8）</option></select></div>' +
    (RB && RB.xlsx === false ? '<p class="rb-warn">未找到 Excel 读写组件，将导出为 CSV。</p>' : '') +
    '<div class="rb-foot"><button class="btn light" onclick="rbCloseModal()">取消</button><button class="btn primary" onclick="rbDoExport()">导出</button></div>');
}

async function rbDoExport() {
  const q = new URLSearchParams();
  q.set('type', rbChecked('exType').join(','));
  q.set('field', rbChecked('exField').join(','));
  q.set('tier', rbChecked('exTier').join(','));
  q.set('status', $('exStatus').value);
  q.set('fmt', $('exFmt').value);
  rbCloseModal();
  setStatus('正在导出待审表…');
  try {
    const res = await fetch('/api/review/export?' + q.toString());
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const blob = await res.blob();
    const cd = res.headers.get('Content-Disposition') || '';
    const m = cd.match(/filename\*=UTF-8''([^;]+)/);
    const name = m ? decodeURIComponent(m[1]) : ('待审核对表.' + q.get('fmt'));
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    setStatus('已导出 ' + name + '（' + (res.headers.get('X-Row-Count') || '?') + ' 条），请查看浏览器下载。');
  } catch (e) {
    setStatus('导出失败：' + e.message);
  }
}

let RB_IMPORT = null;
function rbOpenImport() {
  RB_IMPORT = null;
  rbModal('<h3>导入核对结果</h3>' +
    '<p class="muted">选择填写好的核对表（.xlsx 或 CSV）。先预览将要写入的内容和冲突，确认后才写入。</p>' +
    '<input type="file" id="rbFile" accept=".xlsx,.xlsm,.csv,.txt">' +
    '<label class="rb-inline"><input type="checkbox" id="rbOverride"> 覆盖已被审核的条目（默认不覆盖，冲突只列出不写入）</label>' +
    '<div id="rbPreview" class="rb-preview"><div class="muted">尚未选择文件。</div></div>' +
    '<div class="rb-foot"><button class="btn light" onclick="rbCloseModal()">关闭</button>' +
    '<button class="btn primary" id="rbApplyBtn" onclick="rbApplyImport()" disabled>确认写入</button></div>');
  $('rbFile').addEventListener('change', rbPreviewImport);
  $('rbOverride').addEventListener('change', rbPreviewImport);
}

function rbFileB64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(',')[1] || '');
    r.onerror = reject;
    r.readAsDataURL(file);
  });
}

async function rbPreviewImport() {
  const f = $('rbFile').files[0];
  if (!f) return;
  $('rbPreview').innerHTML = '<div class="muted">正在读取并核对…</div>';
  $('rbApplyBtn').disabled = true;
  const data_b64 = await rbFileB64(f);
  const r = await (await fetch('/api/review/import/preview', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename: f.name, data_b64, override: $('rbOverride').checked }),
  })).json();
  if (!r.ok) { $('rbPreview').innerHTML = '<div class="rb-warn">' + esc(r.error || '读取失败') + '</div>'; return; }
  RB_IMPORT = r;
  $('rbPreview').innerHTML = rbPlanHtml(r, false);
  $('rbApplyBtn').disabled = !r.will_apply;
  $('rbApplyBtn').textContent = r.will_apply ? ('确认写入 ' + r.will_apply + ' 条') : '没有可写入的条目';
}

function rbPlanHtml(r, done) {
  const c = r.counts || {}, a = r.apply_by_action || {};
  const chips = [
    ['blank', '留空跳过'], ['same', '已处理且相同'], ['reviewed', '冲突：已被审核'], ['changed', '草稿已变更'],
    ['empty_modify', '修改内容为空'], ['unknown', '找不到条目'], ['invalid', '无法识别'], ['duplicate', '重复行'], ['disagree', '表内不一致'],
  ].filter(([k]) => c[k]).map(([k, l]) => '<span class="badge ' + (['same', 'blank', 'duplicate'].includes(k) ? '' : 'rej') + '">' + l + ' ' + c[k] + '</span>').join(' ');
  const head = '<div class="prog-bar" style="margin-bottom:8px">' +
    '<b>' + (done ? '已写入 ' : '将写入 ') + (done ? r.applied : r.will_apply) + ' 条</b>' +
    '<span class="badge ok">通过 ' + (a.approve || 0) + '</span><span class="badge ok">修改 ' + (a.modify || 0) + '</span><span class="badge rej">驳回 ' + (a.reject || 0) + '</span>' +
    (c.override ? '<span class="badge pend">覆盖已审核 ' + c.override + '</span>' : '') + chips + '</div>' +
    '<div class="muted">表内共 ' + r.total_rows + ' 行。' + (done ? '' : '只有“将写入”的行会改动 edits/，其余一律不动。') + '</div>';
  const rows = (r.rows || []).filter(x => done ? ['apply', 'override'].includes(x.outcome) || !['same', 'duplicate'].includes(x.outcome) : true);
  const table = rows.length ? '<table class="rb-table"><thead><tr><th>行</th><th>编号</th><th>名称</th><th>字段</th><th>审核结果</th><th>修改后内容</th><th>审核人</th><th>处理</th></tr></thead><tbody>' +
    rows.slice(0, 400).map(x => {
      const [lbl, cls] = RB_OUTCOME[x.outcome] || [x.outcome, ''];
      return '<tr><td>' + x.row + '</td><td>' + esc(x.id) + '</td><td>' + esc(x.name) + '</td><td>' + esc(x.field) + '</td><td>' + esc(x.result) + '</td>' +
        '<td class="rb-val">' + esc(x.value || '') + '</td><td>' + esc(x.reviewer || '') + '</td>' +
        '<td><span class="badge ' + cls + '">' + lbl + '</span>' + (x.reason ? '<div class="muted">' + esc(x.reason) + '</div>' : '') + '</td></tr>';
    }).join('') + '</tbody></table>' + (rows.length > 400 ? '<div class="muted">仅显示前 400 行。</div>' : '')
    : '<div class="muted">表中没有填写审核结果的行。</div>';
  return head + table;
}

async function rbApplyImport() {
  if (!RB_IMPORT) return;
  if (!confirm('将写入 ' + RB_IMPORT.will_apply + ' 条核对结果。写入前会自动备份，可撤销。继续吗？')) return;
  $('rbApplyBtn').disabled = true;
  setStatus('正在写入核对结果并更新网站…');
  const r = await (await fetch('/api/review/import/apply', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token: RB_IMPORT.token, override: RB_IMPORT.override }),
  })).json();
  if (!r.ok) { alert(r.error || '写入失败'); setStatus(''); return; }
  rbCloseModal();
  await loadDrafts(); renderList();
  await rbEnsurePanel();
  const msg = '导入完成：写入 ' + r.applied + ' 条' + (r.backup ? '，备份 backups/' + r.backup : '') + '；网站（' + rbBuildText(r.build) + '）。';
  setStatus(msg);
  $('rbResult').innerHTML = '<div class="rb-done">' + esc(msg) + '</div>' + rbPlanHtml(r, true);
}

function rbBuildText(b) {
  if (!b) return '';
  if (b.mode === 'queued') return '后台更新中';
  if (b.mode === 'none') return '无改动';
  return (b.mode === 'incremental' ? '增量重建 ' + b.entities + ' 条' : '全量重建') + '，' + b.seconds + 's';
}

async function rbOpenOneClick() {
  rbModal('<h3>一键通过</h3>' +
    '<p class="muted">把所选范围内仍为「待审」的内容按“通过原文草稿”处理。不勾选表示“全部”。草稿为空的条目不会被通过（原文未载，需要你决定补写或驳回）；已有人工填写值的条目默认跳过。</p>' +
    '<div class="field"><label>类型</label>' + rbChecks('ocType', [['person', '人物草稿'], ['place', '地点坐标（低/中可信）']]) + '</div>' +
    '<div class="field"><label>字段</label>' + rbChecks('ocField', [['字', '字'], ['籍贯', '籍贯'], ['人物小传', '人物小传'], ['地理坐标', '地理坐标']]) + '</div>' +
    '<div class="field"><label>等级</label>' + rbChecks('ocTier', [['核心', '核心'], ['重要', '重要'], ['次要', '次要'], ['龙套', '龙套'], ['低可信', '低可信地点'], ['中可信', '中可信地点']]) + '</div>' +
    '<label class="rb-inline"><input type="checkbox" id="ocManual"> 同时覆盖“待审但已有人工填写值”的条目</label>' +
    '<div id="ocCount" class="rb-count">正在统计…</div>' +
    '<div class="rb-foot"><button class="btn light" onclick="rbCloseModal()">取消</button><button class="btn ok" id="ocBtn" onclick="rbApplyOneClick()" disabled>一键通过</button></div>');
  document.querySelectorAll('#rbModal input').forEach(el => el.addEventListener('change', rbCountOneClick));
  rbCountOneClick();
}

function rbOneClickFilter() {
  return { type: rbChecked('ocType').join(','), field: rbChecked('ocField').join(','), tier: rbChecked('ocTier').join(',') };
}

let RB_OC_SEQ = 0;
async function rbCountOneClick() {
  const seq = ++RB_OC_SEQ;
  const r = await (await fetch('/api/review/oneclick/count', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filter: rbOneClickFilter(), include_manual: $('ocManual').checked }),
  })).json();
  if (seq !== RB_OC_SEQ || !$('ocCount')) return;
  RB_OC = r;
  const bf = Object.entries(r.by_field || {}).map(([k, v]) => k + ' ' + v).join('、');
  $('ocCount').innerHTML = '将通过 <b>' + r.eligible + '</b> 条' + (bf ? '（' + esc(bf) + '）' : '') +
    '<div class="muted">范围内待审 ' + r.matched + ' 条' +
    (r.empty_draft ? '；草稿为空 ' + r.empty_draft + ' 条不通过' : '') +
    (r.manual_conflict && !$('ocManual').checked ? '；已有人工填写值 ' + r.manual_conflict + ' 条跳过' : '') + '</div>';
  $('ocBtn').disabled = !r.eligible;
  $('ocBtn').textContent = '一键通过 ' + r.eligible + ' 条';
}
let RB_OC = null;

async function rbApplyOneClick() {
  const n = RB_OC ? RB_OC.eligible : 0;
  if (!confirm('将通过 ' + n + ' 条待审内容（采用原文草稿 / 原坐标）。操作前会自动备份，可撤销。继续吗？')) return;
  $('ocBtn').disabled = true;
  setStatus('正在一键通过并更新网站…');
  const r = await (await fetch('/api/review/oneclick/apply', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filter: rbOneClickFilter(), include_manual: $('ocManual').checked }),
  })).json();
  if (!r.ok) { alert(r.error || '操作失败'); setStatus(''); return; }
  rbCloseModal();
  await loadDrafts(); renderList();
  if (curId && curType === 'queue') { const it = DRAFTS.items.find(x => x.id === curId); if (it) selectDraft(it.type, it.id); }
  await rbEnsurePanel();
  const msg = '一键通过完成：已通过 ' + r.applied + ' 条' + (r.backup ? '，备份 backups/' + r.backup : '') + '；网站（' + rbBuildText(r.build) + '）。';
  setStatus(msg);
  if ($('rbResult')) $('rbResult').innerHTML = '<div class="rb-done">' + esc(msg) + '</div>';
}

async function rbUndo(force) {
  await rbSummary();
  const last = RB && RB.last_batch;
  if (!last) { alert('没有可以撤销的批量操作。'); return; }
  if (!force && !confirm('撤销上一次批量操作：「' + last.操作 + '」（' + last.时间 + '），将还原 ' + last.文件数 + ' 个文件到操作前的状态。继续吗？')) return;
  setStatus('正在撤销并更新网站…');
  const resp = await fetch('/api/review/undo', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ force: !!force }) });
  const r = await resp.json();
  if (!r.ok) {
    if (r.needs_force) {
      if (confirm(r.error + '\n\n仍要撤销吗？')) return rbUndo(true);
      setStatus('已取消撤销。'); return;
    }
    alert(r.error || '撤销失败'); setStatus(''); return;
  }
  if (r.操作 === '批量上传头像' && curType !== 'queue') {
    await loadList();
    if (curId) await selectItem(curId);
  } else {
    await loadDrafts(); renderList();
    if (curId) { const it = DRAFTS.items.find(x => x.id === curId); if (it) selectDraft(it.type, it.id); }
  }
  await rbEnsurePanel();
  const msg = '已撤销「' + r.操作 + '」：还原 ' + r.restored + ' 个文件；网站（' + rbBuildText(r.build) + '）。';
  setStatus(msg);
  if ($('rbResult')) $('rbResult').innerHTML = '<div class="rb-done">' + esc(msg) + '</div>';
}

/* 挂接到现有队列渲染：队列页每次重绘后把批量面板放到顶部 */
(function () {
  const _selectDraft = selectDraft;
  selectDraft = function (etype, id) { _selectDraft(etype, id); rbEnsurePanel(); };
  const _renderList = renderList;
  renderList = function () {
    _renderList();
    if (curType === 'queue' && !$('rbPanel')) rbEnsurePanel();
  };
  const _switchType = switchType;
  switchType = async function (t) { await _switchType(t); if (t === 'queue') rbEnsurePanel(); };
})();

rbEnsurePanel();
