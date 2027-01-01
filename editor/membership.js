let pendingBasis = null;
// 势力归属编辑 + 人工字段「出处依据」（update14）
(function () {
  let OPTS = null;
  const esc2 = s => esc(s);

  async function getOpts(force) {
    if (!OPTS || force) OPTS = await (await fetch('/api/membership/options')).json();
    return OPTS;
  }
  window.addEventListener('site-build-finished', () => { OPTS = null; });

  function srcBadge(r) {
    if (r.类别 === 'AI') return '<span class="mb-badge ai">原文 · AI 提取</span>';
    if (r.出处类型 === '原文') return '<span class="mb-badge text">人工补充 · 原文</span>';
    return '<span class="mb-badge editor">编者整理</span>';
  }

  function huiText(r) {
    if (!r.回目) return '<span class="muted">未注明回目</span>';
    return esc2(r.回目) + (r.止回目 ? ' – ' + esc2(r.止回目) : '');
  }

  function rowHtml(r, view) {
    const who = view === 'person'
      ? '<a href="#" onclick="mbJump(\'faction\',\'' + esc2(r.势力编号) + '\');return false"><b>' + esc2(r.势力) + '</b></a> <small class="muted">' + esc2(r.势力编号) + '</small>'
      : (r.人物编号 ? '<a href="#" onclick="mbJump(\'person\',\'' + esc2(r.人物编号) + '\');return false"><b>' + esc2(r.人物) + '</b></a> <small class="muted">' + esc2(r.人物编号) + '</small>' : '<b>' + esc2(r.人物) + '</b>');
    const detail = [r.职务 ? '职务：' + esc2(r.职务) : '', r.动作 ? '动作：' + esc2(r.动作) : ''].filter(Boolean).join(' · ');
    let src = '';
    if (r.类别 === 'AI') {
      src = r.原文依据 ? '<div class="cite">' + esc2(r.原文依据) + '</div>' : '';
    } else if (r.出处类型 === '原文') {
      src = r.原文引句 ? '<div class="cite">' + esc2(r.原文引句) + '</div>' : '';
    } else if (r.依据) {
      src = '<div class="cite">依据：' + esc2(r.依据) + '</div>';
    }
    if (r.类别 === '人工' && r.备注) src += '<div class="muted">备注：' + esc2(r.备注) + '</div>';
    let ops = '';
    if (r.类别 === 'AI') {
      ops = r.已隐藏
        ? '<button class="btn light mb-restore" data-hide="' + esc2(r.隐藏编号) + '">恢复</button>'
        : '<button class="btn danger mb-hide" data-key="' + esc2(r.AI行键) + '">隐藏</button>';
    } else {
      ops = '<button class="btn light mb-edit" data-id="' + esc2(r.归属编号) + '">修改</button>' +
        '<button class="btn danger mb-del" data-id="' + esc2(r.归属编号) + '">删除</button>';
    }
    const hiddenNote = r.已隐藏 ? '<div class="mb-hidden-note">已隐藏（网站不显示）· 原因：' + esc2(r.隐藏原因 || '') + '</div>' : '';
    const search = [r.人物, r.人物编号, r.势力, r.势力编号, r.职务, r.动作, r.回目, r.依据, r.说明].join(' ').toLowerCase();
    return '<tr class="mb-row ' + (r.已隐藏 ? 'is-hidden ' : '') + (r.类别 === '人工' ? 'is-manual' : '') + '" data-kind="' + r.类别 + '" data-hidden="' + (r.已隐藏 ? 1 : 0) + '" data-search="' + esc2(search) + '">' +
      '<td class="mb-hui">' + huiText(r) + '</td><td>' + who + (detail ? '<div class="muted">' + detail + '</div>' : '') + hiddenNote + src + '</td>' +
      '<td>' + srcBadge(r) + (r.类别 === '人工' ? '<div class="muted">' + esc2(r.归属编号) + '</div>' : '') + '</td>' +
      '<td class="mb-ops">' + ops + '</td></tr>';
  }

  window.mbJump = async function (t, id) { await openInEditor(t, id); };

  async function mountMembership() {
    if (curType !== 'person' && curType !== 'faction') return;
    const main = $('main');
    if (!main || !curData || !curData.merged) return;
    const view = curType, eid = curId;
    const data = await (await fetch('/api/membership/' + view + '/' + eid)).json();
    if (curId !== eid || curType !== view) return;
    const rows = data.rows || [];
    const title = view === 'person' ? '所属势力' : '成员';
    const nHidden = rows.filter(r => r.已隐藏).length;
    const nManual = rows.filter(r => r.类别 === '人工').length;
    const card = document.createElement('div');
    card.className = 'card';
    card.id = 'mbCard';
    card.innerHTML =
      '<div class="mb-head"><h3 style="margin:0">' + title + '（' + rows.filter(r => !r.已隐藏).length + ' 条' + (nManual ? '，其中人工 ' + nManual + ' 条' : '') + (nHidden ? '，已隐藏 ' + nHidden + ' 条' : '') + '）</h3>' +
      '<button class="btn primary" id="mbAdd">+ 添加归属</button></div>' +
      '<div class="muted" style="margin:6px 0 10px">一条归属只保存一次，人物页的「所属势力」和势力页的「成员」会同时显示。人工添加的归属直接上线，不需要审核；AI 提取错误的记录可以「隐藏」（须写原因），之后可「恢复」。' +
      (view === 'person' ? '一个人可以先后归属多个势力，按回目顺序排列。' : '') + '</div>' +
      (view === 'faction' || rows.length > 8
        ? '<div class="mb-filters"><input id="mbSearch" type="search" placeholder="筛选：' + (view === 'faction' ? '成员姓名 / 编号 / ' : '势力 / ') + '职务 / 回目...">' +
          '<select id="mbKind"><option value="">全部来源</option><option value="AI">AI 提取</option><option value="人工">人工添加</option><option value="hidden">已隐藏</option></select>' +
          '<span class="muted" id="mbCount"></span></div>'
        : '') +
      '<div id="mbFormSlot"></div>' +
      (rows.length
        ? '<table class="mb-table"><thead><tr><th>回目</th><th>' + (view === 'person' ? '势力' : '成员') + ' · 职务</th><th>出处</th><th>操作</th></tr></thead><tbody>' +
          rows.map(r => rowHtml(r, view)).join('') + '</tbody></table>'
        : '<div class="muted">暂无归属记录。</div>');
    const alias = main.querySelector('.card:nth-child(2)');
    if (alias && alias.nextSibling) main.insertBefore(card, alias.nextSibling); else main.appendChild(card);
    card._rows = rows;
    card._view = view;

    const applyFilter = () => {
      const q = ($('mbSearch')?.value || '').trim().toLowerCase();
      const k = $('mbKind')?.value || '';
      let n = 0;
      card.querySelectorAll('tr.mb-row').forEach(tr => {
        let ok = true;
        if (q && !tr.dataset.search.includes(q)) ok = false;
        if (k === 'hidden') { if (tr.dataset.hidden !== '1') ok = false; }
        else if (k && tr.dataset.kind !== k) ok = false;
        tr.style.display = ok ? '' : 'none';
        if (ok) n++;
      });
      if ($('mbCount')) $('mbCount').textContent = '显示 ' + n + ' / ' + rows.length + ' 条';
    };
    $('mbSearch')?.addEventListener('input', applyFilter);
    $('mbKind')?.addEventListener('change', applyFilter);
    applyFilter();

    $('mbAdd').onclick = () => openForm(card, view, eid, null);
    card.querySelectorAll('.mb-hide').forEach(b => b.onclick = async () => {
      const reason = prompt('请填写隐藏原因（必填），例如：AI 把此人误归入该势力');
      if (reason === null) return;
      if (!reason.trim()) { alert('隐藏 AI 记录必须填写原因。'); return; }
      await post('/api/membership/hide', { 'AI行键': b.dataset.key, '原因': reason.trim() }, '已隐藏');
    });
    card.querySelectorAll('.mb-restore').forEach(b => b.onclick = async () => {
      await post('/api/membership/restore', { '隐藏编号': b.dataset.hide }, '已恢复');
    });
    card.querySelectorAll('.mb-del').forEach(b => b.onclick = async () => {
      if (!confirm('删除这条人工归属？人物页和势力页都会同时移除。')) return;
      await post('/api/membership/delete', { '编号': b.dataset.id }, '已删除');
    });
    card.querySelectorAll('.mb-edit').forEach(b => b.onclick = () => {
      openForm(card, view, eid, rows.find(r => r.归属编号 === b.dataset.id));
    });
  }

  async function post(url, body, msg) {
    setStatus('正在保存...');
    const r = await (await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json();
    if (!r.ok) { alert(r.error || '操作失败'); setStatus(''); return false; }
    setStatus(msg + '（已保存）');
    await loadList();
    await selectItem(curId);
    return true;
  }

  function pickerHtml(kind, fixedId, fixedName, preset) {
    if (fixedId) return '<input type="hidden" id="mb_' + kind + '_id" value="' + esc2(fixedId) + '"><div class="mb-fixed">' + esc2(fixedName) + ' <small class="muted">' + esc2(fixedId) + '</small></div>';
    return '<div class="mb-picker"><input id="mb_' + kind + '_q" autocomplete="off" value="' + esc2(preset ? preset.name : '') + '" placeholder="' + (kind === 'person' ? '输入姓名 / 别名 / 编号搜索人物，如 马忠（吴）' : '输入势力名 / 别名 / 编号搜索，如 蜀汉') + '">' +
      '<input type="hidden" id="mb_' + kind + '_id" value="' + esc2(preset ? preset.id : '') + '"><div class="mb-picked muted" id="mb_' + kind + '_picked">' + (preset ? '已选：' + esc2(preset.name) + '（' + esc2(preset.id) + '）' : '尚未选择') + '</div><div class="mb-suggest" id="mb_' + kind + '_list"></div></div>';
  }

  function bindPicker(kind, opts) {
    const q = $('mb_' + kind + '_q');
    if (!q) return;
    const list = $('mb_' + kind + '_list');
    const render = () => {
      const s = q.value.trim().toLowerCase();
      if (!s) { list.innerHTML = ''; return; }
      let items = [];
      if (kind === 'person') {
        items = opts.people.filter(p => p.name.toLowerCase().includes(s) || p.id.toLowerCase().includes(s) || (p.aliases || []).some(a => String(a).toLowerCase().includes(s)))
          .slice(0, 30).map(p => ({ id: p.id, label: p.name + ' <small class="muted">' + p.id + (p.tier ? ' · ' + p.tier : '') + '</small>', name: p.name }));
      } else {
        items = opts.factions.filter(f => f.name.toLowerCase().includes(s) || f.id.toLowerCase().includes(s) || (f.aliases || []).some(a => String(a).toLowerCase().includes(s)))
          .slice(0, 30).map(f => ({ id: f.id, label: f.name + ' <small class="muted">' + f.id + ((f.aliases || []).length ? ' · 别名：' + esc2(f.aliases.join('、')) : '') + '</small>', name: f.name }));
        (opts.merged_factions || []).filter(f => f.id.toLowerCase() === s || (f.name && f.name.toLowerCase().includes(s))).slice(0, 5).forEach(f => {
          items.push({ id: f.survivor, label: esc2(f.name) + ' <small class="muted">' + f.id + '</small> → 已合并入 ' + esc2(f.survivor_name) + ' ' + f.survivor, name: f.survivor_name });
        });
      }
      list.innerHTML = items.map(it => '<div class="mb-opt" data-id="' + esc2(it.id) + '" data-name="' + esc2(it.name) + '">' + it.label + '</div>').join('') || '<div class="muted" style="padding:6px">没有匹配</div>';
      list.querySelectorAll('.mb-opt').forEach(o => o.onclick = () => {
        $('mb_' + kind + '_id').value = o.dataset.id;
        $('mb_' + kind + '_picked').textContent = '已选：' + o.dataset.name + '（' + o.dataset.id + '）';
        q.value = o.dataset.name;
        list.innerHTML = '';
      });
    };
    q.addEventListener('input', () => { $('mb_' + kind + '_id').value = ''; $('mb_' + kind + '_picked').textContent = '尚未选择'; render(); });
  }

  async function openForm(card, view, eid, rec) {
    const opts = await getOpts();
    const m = curData.merged;
    const slot = $('mbFormSlot');
    const v = rec || {};
    const stype = v.出处类型 || '编者整理';
    const chapters = '<datalist id="mbChapters">' + opts.chapters.map(c => '<option value="' + esc2(c.hui) + '">').join('') + '</datalist>';
    slot.innerHTML = '<div class="mb-form" id="mbForm"><h4 style="margin:0 0 8px">' + (rec ? '修改人工归属 ' + esc2(rec.归属编号) : '添加归属') + '</h4>' + chapters +
      '<div class="row"><div class="field"><label>人物</label>' + pickerHtml('person', view === 'person' ? eid : null, m.显示名, rec ? { id: rec.人物编号, name: rec.人物 } : null) + '</div>' +
      '<div class="field"><label>势力（已合并的势力会自动归入保留的势力）</label>' + pickerHtml('faction', view === 'faction' ? eid : null, m.显示名, rec ? { id: rec.势力编号, name: rec.势力 } : null) + '</div></div>' +
      '<div class="row"><div class="field"><label>职务（可选）</label><input id="mb_role" value="' + esc2(v.职务 || '') + '" placeholder="如：大将军"></div>' +
      '<div class="field"><label>动作 / 阶段（可选）</label><input id="mb_action" list="mbActions" value="' + esc2(v.动作 || '') + '" placeholder="加入 / 离开 / 任职 ..."><datalist id="mbActions">' + opts.actions.map(a => '<option value="' + a + '">').join('') + '</datalist></div></div>' +
      '<div class="row"><div class="field"><label>起回目（可选）</label><input id="mb_start" list="mbChapters" value="' + esc2(v.起回目 || '') + '" placeholder="如：第九十三回 或 93"></div>' +
      '<div class="field"><label>止回目（可选）</label><input id="mb_end" list="mbChapters" value="' + esc2(v.止回目 || '') + '" placeholder="如：第一百零五回"></div>' +
      '<div class="field"><label>排序（可选，仅用于没有回目的记录）</label><input id="mb_order" value="' + esc2(v.排序 ?? '') + '" placeholder="数字，小的在前"></div></div>' +
      '<div class="row"><div class="field"><label>出处类型</label><select id="mb_stype"><option value="编者整理" ' + (stype !== '原文' ? 'selected' : '') + '>编者整理（原文没有直接记载，由编者整理补充）</option><option value="原文" ' + (stype === '原文' ? 'selected' : '') + '>原文（演义有记载）</option></select></div>' +
      '<div class="field" id="mb_basis_wrap"><label>依据（可选）</label><input id="mb_basis" value="' + esc2(v.依据 || '') + '" placeholder="如：据《三国志·蜀书·姜维传》"></div>' +
      '<div class="field" id="mb_quote_wrap"><label>原文引句（可选）</label><input id="mb_quote" value="' + esc2(v.原文引句 || '') + '"></div></div>' +
      '<div class="field"><label>备注（可选，仅编辑器可见）</label><input id="mb_note" value="' + esc2(v.备注 || '') + '"></div>' +
      '<div style="display:flex;gap:8px;margin-top:10px"><button class="btn primary" id="mbSave">' + (rec ? '保存修改' : '保存归属') + '</button><button class="btn light" id="mbCancel">取消</button><span class="muted" id="mbErr"></span></div></div>';
    bindPicker('person', opts);
    bindPicker('faction', opts);
    const syncType = () => {
      const t = $('mb_stype').value;
      $('mb_basis_wrap').style.display = t === '编者整理' ? '' : 'none';
      $('mb_quote_wrap').style.display = t === '原文' ? '' : 'none';
    };
    $('mb_stype').onchange = syncType; syncType();
    $('mbCancel').onclick = () => { slot.innerHTML = ''; };
    $('mbSave').onclick = async () => {
      const body = {
        '人物编号': $('mb_person_id').value, '势力编号': $('mb_faction_id').value,
        '职务': $('mb_role').value, '动作': $('mb_action').value,
        '起回目': $('mb_start').value, '止回目': $('mb_end').value, '排序': $('mb_order').value,
        '出处类型': $('mb_stype').value, '依据': $('mb_basis').value, '原文引句': $('mb_quote').value, '备注': $('mb_note').value,
      };
      if (!body.人物编号 || !body.势力编号) { $('mbErr').textContent = '请从候选列表中选择人物和势力。'; return; }
      if (rec) body.编号 = rec.归属编号;
      const ok = await post(rec ? '/api/membership/update' : '/api/membership/add', body, rec ? '已修改归属' : '已添加归属');
      if (!ok) return;
    };
    slot.scrollIntoView({ block: 'nearest' });
  }

  // ---------- 人工字段出处依据 ----------
  const BASIS_FIELDS = {
    person: [['字', '字'], ['籍贯', '籍贯'], ['人物小传', '人物小传']],
    place: [['今地名', '今地名'], ['所属州', '所属州'], ['坐标', '坐标'], ['简介', '简介']],
    other: [['简介', '简介']],
  };
  function mountBasis() {
    if (!curData || !curData.edit || curType === 'queue') return;
    const main = $('main');
    const anchor = $('f_name') && $('f_name').closest('.card');
    if (!anchor || $('basisCard')) return;
    const list = BASIS_FIELDS[curType] || BASIS_FIELDS.other;
    const b = curData.edit.字段依据 || {};
    const card = document.createElement('div');
    card.className = 'card';
    card.id = 'basisCard';
    card.innerHTML = '<h3>人工字段出处依据（可选）</h3>' +
      '<div class="muted" style="margin-bottom:8px">人工填写或审核通过的字段，网站上默认标注「编者整理」。这里可以补充依据：若依据写的是回目（如「第六十回」），网站显示该回目；否则显示「编者整理 · 依据」。留空则只显示「编者整理」。</div>' +
      '<div class="row">' + list.map(([k, lbl]) => '<div class="field"><label>' + lbl + ' 依据</label><input class="basis-inp" data-field="' + k + '" value="' + esc2(b[k] || '') + '" placeholder="如：第六十回 或 据《三国志》"></div>').join('') + '</div>';
    anchor.after(card);
  }

  const _renderForm = renderForm;
  renderForm = function () {
    _renderForm();
    try { mountBasis(); } catch (e) { console.error(e); }
    mountMembership().catch(e => console.error(e));
  };

  const _saveEntity = saveEntity;
  saveEntity = async function () {
    const inputs = document.querySelectorAll('.basis-inp');
    if (!inputs.length) return _saveEntity();
    const basis = {};
    inputs.forEach(inp => { basis[inp.dataset.field] = inp.value.trim(); });
    pendingBasis = basis;
    try { await _saveEntity(); } finally { pendingBasis = null; }
  };
})();
