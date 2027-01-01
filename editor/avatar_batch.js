/* 批量上传头像：按文件名匹配人物，预览确认后整批保存。 */
(function () {
  const EXT = ['jpg','jpeg','png','webp','gif','bmp','tif','tiff','ico','avif','svg','heic','heif','jfif','apng'];
  let S = null;
  const E = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

  async function post(path, body) {
    const resp = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
    let r;
    try { r = await resp.json(); } catch (e) { throw new Error('服务器返回异常（' + resp.status + '）'); }
    if (!resp.ok || r.ok === false) {
      const err = new Error(r.error || ('请求失败（' + resp.status + '）'));
      err.data = r;
      throw err;
    }
    return r;
  }

  function supported(f) {
    const n = f.name.trim(), i = n.lastIndexOf('.');
    return (i > 0 && EXT.includes(n.slice(i + 1).toLowerCase())) || (f.type || '').toLowerCase().startsWith('image/');
  }
  function norm(s) { return String(s || '').normalize('NFKC').trim().toLowerCase(); }
  function person(id) { return S && S.people.get(id); }
  function personLink(p) {
    return '<a href="/?person=' + encodeURIComponent(p.id) + '" target="_blank" rel="noopener" title="在新标签页打开人物编辑页">' + E(p.name) + ' <small>' + E(p.id) + '</small></a>';
  }
  function factionText(p) {
    if (p.factions && p.factions.length) return p.factions.slice(0, 4).join('、') + (p.factions.length > 4 ? '等' : '');
    if (p.disambiguation) return p.disambiguation;
    return '未知';
  }
  function detail(p) {
    return [p.tier || '未分级', (p.first || '未知') + ' — ' + (p.last || '未知'), ((p.factions && p.factions.length) || !p.disambiguation ? '势力：' + factionText(p) : '区分：' + p.disambiguation)].join(' · ');
  }
  function describe(p) { return p.id + ' ' + p.name + ' · ' + detail(p) + (p.avatar ? ' · 已有头像' : ''); }
  function currentSrc(p) {
    return '/api/avatars/current?name=' + encodeURIComponent(p.avatar) + '&t=' + encodeURIComponent(p.signature);
  }

  function fresh() {
    return {rows:[], people:new Map(), seq:0, phase:'edit', adding:0, queue:Promise.resolve(), ignored:0,
            filter:'all', result:null, token:null, error:''};
  }
  function release(st) {
    if (st) st.rows.forEach(r => { if (r.url) URL.revokeObjectURL(r.url); });
  }

  window.abOpen = function () {
    if ($('abOverlay')) return;
    S = fresh();
    const o = document.createElement('div');
    o.id = 'abOverlay';
    o.className = 'ab-overlay';
    o.setAttribute('role', 'dialog');
    o.setAttribute('aria-modal', 'true');
    o.setAttribute('aria-label', '批量上传头像');
    o.innerHTML =
      '<div class="ab-dialog">' +
        '<div class="ab-head"><div><h2>批量上传人物头像</h2>' +
        '<div class="muted">按图片文件名匹配人物。支持人物姓名、编号、原名和别名，例如「刘备.jpg」「P0001.png」「马忠（吴）.jpg」。</div></div>' +
        '<button class="btn light" data-act="close" id="abClose">关闭</button></div>' +
        '<div class="ab-body" id="abBody">' +
          '<div class="ab-drop" id="abDrop">' +
            '<div><b>将图片或文件夹拖到这里</b><div class="muted">支持 JPG、JPEG、PNG、WebP、GIF 等图片格式。上传前可逐张核对。</div></div>' +
            '<div class="ab-drop-buttons"><button class="btn primary" data-act="files" id="abFilesBtn">选择多张图片</button>' +
            '<button class="btn light" data-act="folder" id="abFolderBtn">选择文件夹</button>' +
            '<button class="btn light" data-act="clear" id="abClear">清空列表</button></div>' +
            '<input type="file" id="abFiles" multiple hidden accept="image/*,' + EXT.map(x => '.' + x).join(',') + '">' +
            '<input type="file" id="abFolder" multiple webkitdirectory directory hidden>' +
          '</div>' +
          '<div id="abNotice" class="ab-notice" hidden></div>' +
          '<div id="abSummary" class="ab-summary"></div>' +
          '<div id="abResult"></div>' +
          '<div id="abTable"></div>' +
        '</div>' +
        '<div class="ab-foot"><div class="ab-progress-wrap"><div id="abProgressText" class="muted"></div>' +
          '<div class="pub-bar" id="abProgress" hidden><div class="pub-bar-in" id="abProgressBar"></div></div></div>' +
          '<div class="ab-foot-actions" id="abFootActions"></div></div>' +
      '</div>';
    document.body.appendChild(o);
    $('abFiles').addEventListener('change', e => {
      const fs = Array.from(e.target.files).map(f => ({file:f, path:f.name}));
      e.target.value = '';
      addFiles(fs);
    });
    $('abFolder').addEventListener('change', e => {
      const fs = Array.from(e.target.files).map(f => ({file:f, path:f.webkitRelativePath || f.name}));
      e.target.value = '';
      addFiles(fs);
    });
    const dlg = o.querySelector('.ab-dialog');
    dlg.addEventListener('dragenter', e => { e.preventDefault(); $('abDrop').classList.add('over'); });
    dlg.addEventListener('dragover', e => { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; });
    dlg.addEventListener('dragleave', e => { if (!dlg.contains(e.relatedTarget)) $('abDrop').classList.remove('over'); });
    dlg.addEventListener('drop', onDrop);
    o.addEventListener('click', onClick);
    o.addEventListener('change', onChange);
    o.addEventListener('input', onInput);
    render();
  };

  async function readEntry(entry, out) {
    if (entry.isFile) {
      const f = await new Promise((resolve, reject) => entry.file(resolve, reject));
      out.push({file:f, path:(entry.fullPath || f.name).replace(/^\//, '')});
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      while (true) {
        const batch = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
        if (!batch.length) break;
        for (const child of batch) await readEntry(child, out);
      }
    }
  }

  async function onDrop(e) {
    e.preventDefault();
    $('abDrop').classList.remove('over');
    if (!S || S.phase !== 'edit') return;
    const dt = e.dataTransfer;
    const entries = [], files = [];
    if (dt.items && dt.items.length) {
      for (const item of Array.from(dt.items)) {
        if (item.kind !== 'file') continue;
        const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
        if (entry) entries.push(entry);
        else { const f = item.getAsFile(); if (f) files.push({file:f, path:f.name}); }
      }
    } else {
      for (const f of Array.from(dt.files || [])) files.push({file:f, path:f.name});
    }
    try {
      for (const entry of entries) await readEntry(entry, files);
      addFiles(files);
    } catch (err) {
      notice('读取拖入的文件失败：' + err.message);
      if (files.length) addFiles(files);
    }
  }

  function notice(msg) {
    const n = $('abNotice');
    if (!n) return;
    n.hidden = !msg;
    n.textContent = msg || '';
  }

  function addFiles(files) {
    if (!S || S.phase !== 'edit' || !files.length) return;
    const st = S;
    st.adding++;
    renderFooter();
    st.queue = st.queue.then(async () => {
      try {
        const good = [], bad = [];
        for (const x of files) (supported(x.file) ? good : bad).push(x);
        st.ignored += bad.length;
        notice(st.ignored ? '已忽略 ' + st.ignored + ' 个非图片文件。' : '');
        if (!good.length) return;
        const r = await post('/api/avatars/preview', {
          files:good.map(x => ({filename:x.path || x.file.name, mime:x.file.type || ''}))
        });
        if (S !== st) return;
        st.people = new Map(r.people.map(p => [p.id, p]));
        good.forEach((x, i) => {
          const m = r.rows[i];
          st.rows.push({
            key:++st.seq, file:x.file, path:x.path || x.file.name,
            url:URL.createObjectURL(x.file), initial:m.status,
            matchType:m.match_type, level:m.level || '', alias:!!m.alias,
            candidates:m.candidates || [], person:m.person || null,
            skipped:false, picking:m.status === 'unmatched', confirmed:false, query:''
          });
        });
      } catch (err) {
        if (S === st) notice('匹配失败：' + err.message);
      } finally {
        st.adding--;
        if (S === st) render();
      }
    });
  }

  function groups() {
    const g = new Map();
    for (const r of S.rows) {
      if (r.skipped || !r.person) continue;
      if (!g.has(r.person)) g.set(r.person, []);
      g.get(r.person).push(r);
    }
    return g;
  }

  function stateOf(r, g) {
    if (r.skipped) return 'skipped';
    if (r.initial === 'confirm' && !r.person) return 'confirm';
    if (!r.person) return 'unmatched';
    if ((g.get(r.person) || []).length > 1) return 'conflict';
    return r.initial === 'auto' && r.matchType !== '手动' ? 'auto' : 'confirmed';
  }

  function search(q) {
    q = norm(q);
    if (!q) return [];
    const scored = [];
    for (const p of S.people.values()) {
      const names = [p.id, p.name, p.ai_name, p.zi, ...(p.aliases || []), ...(p.merged_names || [])].map(norm).filter(Boolean);
      let score = 9;
      if (names.includes(q)) score = 0;
      else if (norm(p.name).startsWith(q) || norm(p.id).startsWith(q)) score = 1;
      else if (names.some(n => n.includes(q))) score = 2;
      if (score < 9) scored.push([score, p]);
    }
    scored.sort((a, b) => a[0] - b[0] || a[1].id.localeCompare(b[1].id));
    return scored.slice(0, 30).map(x => x[1]);
  }

  function pickerResults(r) {
    if (!norm(r.query)) return '<div class="muted ab-pick-hint">输入姓名、别名或编号进行搜索</div>';
    const found = search(r.query);
    if (!found.length) return '<div class="muted ab-pick-hint">没有找到符合条件的人物</div>';
    return found.map(p => '<button type="button" class="ab-pick-option" data-act="pick" data-person="' + E(p.id) + '">' +
      '<b>' + E(p.name) + '</b> <span>' + E(p.id) + '</span><small>' + E(detail(p)) + (p.avatar ? ' · 已有头像' : '') + '</small></button>').join('');
  }

  function matchesFilter(r, g) {
    if (S.filter === 'all') return true;
    if (S.filter === 'replace') { const p = person(r.person); return !r.skipped && p && !!p.avatar; }
    return stateOf(r, g) === S.filter;
  }

  function render() {
    if (!S || !$('abOverlay')) return;
    const g = groups();
    const counts = {auto:0, confirmed:0, confirm:0, unmatched:0, conflict:0, skipped:0};
    let replace = 0;
    for (const r of S.rows) {
      counts[stateOf(r, g)]++;
      const p = person(r.person);
      if (!r.skipped && p && p.avatar) replace++;
    }
    const sum = $('abSummary');
    sum.hidden = !S.rows.length;
    if (S.rows.length) {
      const chip = (key, text, cls) => '<button type="button" class="ab-chip ' + (cls || '') + (S.filter === key ? ' active' : '') +
        '" data-act="filter" data-filter="' + key + '">' + text + '</button>';
      sum.innerHTML = '<b id="abSummaryText">共 ' + S.rows.length + ' 张：自动 ' + counts.auto +
        (counts.confirmed ? '，已手动确认 ' + counts.confirmed : '') +
        '，需确认 ' + counts.confirm + '，未匹配 ' + counts.unmatched +
        '，冲突 ' + counts.conflict + '，将替换 ' + replace +
        (counts.skipped ? '，跳过 ' + counts.skipped : '') + '</b>' +
        '<div class="ab-filters">' + chip('all', '全部') + chip('auto', '自动匹配') +
        chip('confirm', '需确认') + chip('unmatched', '未匹配') + chip('conflict', '冲突') +
        chip('replace', '将替换') + chip('skipped', '已跳过') +
        (S.phase === 'edit' && counts.unmatched ? '<button type="button" class="ab-linkbtn" data-act="skip-unmatched">跳过全部未匹配</button>' : '') +
        '</div>';
    }

    const editable = S.phase === 'edit';
    $('abDrop').hidden = !editable;
    $('abClear').disabled = !S.rows.length || S.adding > 0;
    const resultMap = new Map((S.result ? S.result.results : []).map(x => [x.key, x]));
    const visible = S.rows.filter(r => matchesFilter(r, g));
    if (!S.rows.length) {
      $('abTable').innerHTML = '<div class="ab-empty">尚未选择图片。选择后会在这里显示匹配预览。</div>';
    } else {
      const rows = visible.map(r => {
        const st = stateOf(r, g), p = person(r.person);
        let target = '';
        if (r.candidates.length > 1 && r.initial === 'confirm') {
          target += '<select class="ab-candidate" data-change="candidate" ' + (editable ? '' : 'disabled') + '>' +
            '<option value="">请选择人物（' + r.candidates.length + ' 位候选）</option>' +
            r.candidates.map(id => {
              const c = person(id);
              return '<option value="' + E(id) + '"' + (!r.skipped && r.person === id ? ' selected' : '') + '>' + E(describe(c)) + '</option>';
            }).join('') +
            (p && !r.candidates.includes(p.id) ? '<option value="' + E(p.id) + '" selected>' + E(describe(p)) + '（手动）</option>' : '') +
            '<option value="__skip"' + (r.skipped ? ' selected' : '') + '>跳过</option></select>';
          if (!r.skipped && !r.person) {
            target += '<div class="ab-candidates">' + r.candidates.map(id => {
              const c = person(id);
              return '<div>' + personLink(c) + ' <span class="muted">' + E(detail(c)) + '</span>' +
                (c.identity ? '<div class="muted ab-identity" title="' + E(c.identity) + '">' + E(c.identity) + '</div>' : '') + '</div>';
            }).join('') + '</div>';
          }
        }
        if (p) {
          if (!(r.initial === 'confirm' && r.skipped)) {
            if (r.initial === 'confirm') {
              target += '<div class="ab-selected">已选：' + personLink(p) + '</div>';
            } else {
              target += '<div class="ab-person">' + personLink(p) + '</div><div class="muted">' + E(detail(p)) + '</div>';
            }
          }
        }
        if (editable && !r.skipped) {
          if (r.picking) {
            target += '<div class="ab-picker"><input type="search" data-search="' + r.key + '" value="' + E(r.query) +
              '" placeholder="搜索姓名 / 别名 / 编号" aria-label="搜索人物"><div class="ab-pick-results">' + pickerResults(r) + '</div></div>';
            if (r.initial !== 'unmatched' || r.person) target += '<button type="button" class="ab-linkbtn" data-act="cancel-pick">取消更改</button>';
          } else {
            target += '<button type="button" class="ab-linkbtn" data-act="change">更改人物</button>';
          }
        }
        const type = r.matchType ? E(r.matchType) : '—';
        const alias = r.alias && r.matchType === '别名' ? '<div class="ab-alias">按别名匹配</div>' : '';
        let status = '';
        if (S.phase === 'done') {
          const res = resultMap.get(r.key);
          if (r.skipped || !r.person) status = '<span class="badge">已跳过</span>';
          else if (res && res.ok) status = '<span class="badge ok">' + (S.undone ? '已撤销' : res.replaced ? '已替换' : '已上传') + '</span>';
          else if (res) status = '<span class="badge rej">失败</span><div class="rb-warn">' + E(res.error) + '</div>';
        } else if (S.phase === 'uploading' && r.result) {
          status = r.result.ok ? '<span class="badge ok">已保存</span>' : '<span class="badge rej">失败</span><div class="rb-warn">' + E(r.result.error) + '</div>';
        } else {
          const labels = {auto:['自动匹配','ok'], confirmed:['已确认','ok'], confirm:['需确认','pend'],
                          unmatched:['未匹配','rej'], conflict:['冲突','rej'], skipped:['已跳过','']};
          const l = labels[st];
          status = '<span class="badge ' + l[1] + '">' + l[0] + '</span>';
          if (st === 'conflict') {
            status += '<div class="rb-warn ab-conflict-text">' + g.get(r.person).length + ' 张图片对应同一人物</div>' +
              (editable ? '<button type="button" class="btn light ab-small" data-act="keep">保留这张</button>' : '');
          }
          if (!r.skipped && p && p.avatar) {
            status += '<div class="ab-replace"><img loading="lazy" src="' + E(currentSrc(p)) + '" alt="当前头像"><span class="badge pend">将替换现有头像</span></div>';
          }
        }
        const include = '<select class="ab-include" data-change="include" aria-label="上传或跳过" ' + (editable ? '' : 'disabled') + '>' +
          '<option value="include"' + (!r.skipped ? ' selected' : '') + '>上传</option>' +
          '<option value="skip"' + (r.skipped ? ' selected' : '') + '>跳过</option></select>';
        const dir = r.path.includes('/') ? r.path.slice(0, r.path.lastIndexOf('/') + 1) : '';
        return '<tr data-row="' + r.key + '" class="ab-row ab-' + st + '">' +
          '<td><img class="ab-thumb" loading="lazy" src="' + r.url + '" alt=""></td>' +
          '<td class="ab-filename">' + (dir ? '<div class="muted">' + E(dir) + '</div>' : '') + E(r.file.name) + '</td>' +
          '<td class="ab-target">' + target + '</td>' +
          '<td>' + type + alias + '</td><td>' + status + '</td><td>' + include + '</td></tr>';
      }).join('');
      const body = $('abBody'), top = body.scrollTop;
      $('abTable').innerHTML = '<table class="ab-table"><thead><tr><th>预览</th><th>文件名</th><th>匹配人物</th><th>匹配方式</th><th>状态</th><th>上传 / 跳过</th></tr></thead><tbody>' +
        (rows || '<tr><td colspan="6" class="ab-empty">当前筛选下没有图片</td></tr>') + '</tbody></table>';
      body.scrollTop = top;
    }
    renderFooter();
  }

  function renderFooter() {
    if (!S || !$('abOverlay')) return;
    const g = groups();
    let blocked = 0, ready = 0, unmatched = 0, replace = 0;
    for (const r of S.rows) {
      const st = stateOf(r, g);
      if (st === 'confirm' || st === 'conflict') blocked++;
      else if (st === 'auto' || st === 'confirmed') {
        ready++;
        if (person(r.person).avatar) replace++;
      } else if (st === 'unmatched') unmatched++;
    }
    const act = $('abFootActions');
    if (S.phase === 'edit') {
      let msg = S.error || '';
      if (!msg) {
        if (S.adding) msg = '正在匹配图片…';
        else if (blocked) msg = '还有 ' + blocked + ' 张图片需要确认或解决冲突。';
        else if (unmatched) msg = unmatched + ' 张未匹配的图片不会上传。';
        else if (S.rows.length) msg = '将上传 ' + ready + ' 张' + (replace ? '，其中 ' + replace + ' 张会替换现有头像（替换前自动备份）' : '') + '。';
        else msg = '保存后直接生效；发布上线后才会出现在公开网站。';
      }
      $('abProgressText').textContent = msg;
      $('abProgress').hidden = true;
      act.innerHTML = '<button class="btn light" data-act="close">取消</button>' +
        '<button class="btn primary" id="abConfirm" data-act="upload" ' +
        (!ready || blocked || S.adding ? 'disabled' : '') + '>确认上传' + (ready ? '（' + ready + ' 张）' : '') + '</button>';
    } else if (S.phase === 'uploading') {
      act.innerHTML = '<button class="btn primary" id="abConfirm" disabled>正在上传…</button>';
      $('abClose').disabled = true;
      return;
    } else if (S.phase === 'retry') {
      act.innerHTML = '<button class="btn primary" data-act="retry">重试完成上传</button>';
    } else {
      act.innerHTML = (S.result && S.result.backup && !S.undone ?
        '<button class="btn danger" id="abUndo" data-act="undo">撤销上一次批量操作</button>' : '') +
        '<button class="btn light" data-act="again">继续上传其他图片</button>' +
        '<button class="btn primary" data-act="close">完成</button>';
    }
    $('abClose').disabled = false;
  }

  function progress(pct, text) {
    $('abProgress').hidden = false;
    $('abProgressBar').style.width = Math.max(0, Math.min(100, pct)) + '%';
    $('abProgressText').textContent = text;
  }

  function readFile(file) {
    return new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(fr.result);
      fr.onerror = () => reject(new Error('无法读取本地文件'));
      fr.readAsDataURL(file);
    });
  }

  function xhrUpload(payload, onProgress) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open('POST', '/api/avatars/upload');
      x.setRequestHeader('Content-Type', 'application/json');
      x.upload.onprogress = e => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
      x.onload = () => {
        try {
          const r = JSON.parse(x.responseText);
          if (x.status >= 200 && x.status < 300 && r.ok) resolve(r);
          else reject(new Error(r.error || ('上传失败（' + x.status + '）')));
        } catch (e) { reject(new Error('服务器返回异常（' + x.status + '）')); }
      };
      x.onerror = () => reject(new Error('与编辑台的连接中断'));
      x.send(JSON.stringify(payload));
    });
  }

  async function uploadAll() {
    if ($('abConfirm').disabled) return;
    const st = S;
    st.error = '';
    st.uploading = st.rows.filter(r => !r.skipped && r.person);
    const skipped = st.rows.filter(r => r.skipped || !r.person).map(r => ({
      filename:r.path, reason:r.skipped ? '手动跳过' : '未匹配人物'
    }));
    st.phase = 'uploading';
    render();
    try {
      const start = await post('/api/avatars/start', {
        items:st.uploading.map(r => ({
          person:r.person, filename:r.path, mime:r.file.type || '',
          match_type:r.matchType, signature:person(r.person).signature
        })),
        skipped
      });
      st.token = start.token;
    } catch (err) {
      st.phase = 'edit';
      st.error = err.message;
      render();
      return;
    }
    const total = st.uploading.length;
    for (let i = 0; i < total; i++) {
      const r = st.uploading[i];
      const label = '正在上传 ' + (i + 1) + ' / ' + total + '：' + r.file.name;
      progress(i / total * 90, label);
      try {
        const data = await readFile(r.file);
        const out = await xhrUpload({token:st.token, index:i, data_url:data},
          f => progress((i + f) / total * 90, label));
        r.result = out.result;
      } catch (err) {
        r.result = {ok:false, error:err.message};
        try {
          const out = await post('/api/avatars/fail', {token:st.token, index:i, error:err.message});
          r.result = out.result;
        } catch (_) { /* 结束时服务器会记录未上传的图片 */ }
      }
      if (i === total - 1 || (i + 1) % 10 === 0) render();
    }
    await finish();
  }

  async function finish() {
    const st = S;
    st.phase = 'uploading';
    renderFooter();
    progress(93, '正在重建网站，请稍候…');
    try {
      const res = await post('/api/avatars/finish', {token:st.token});
      res.results.forEach(r => { r.key = st.uploading[r.index].key; });
      st.result = res;
      st.phase = 'done';
      st.filter = 'all';
      const text = '成功 ' + res.success + ' 张（新增 ' + res.added + ' 张，替换 ' + res.replaced + ' 张），失败 ' +
        res.failed + ' 张，跳过 ' + res.skipped + ' 张。';
      let html = '<div class="ab-result ' + (res.failed || res.build_error ? 'has-error' : '') + '"><b>批量上传完成：</b>' + E(text);
      if (res.build_error) html += '<div class="rb-warn">头像已保存，但网站重建失败：' + E(res.build_error) + '。请关闭此窗口后点击「全量重建网站」。</div>';
      else if (res.success) html += '<div>网站已重建（' + E(res.build.seconds) + ' 秒）。需要发布到公开网站时，点击「发布上线」。</div>';
      if (res.backup) html += '<div class="muted">备份：backups/' + E(res.backup) + '</div>';
      if (res.log_error) html += '<div class="rb-warn">日志写入失败：' + E(res.log_error) + '</div>';
      else html += '<div class="muted">日志：' + E(res.log) + '</div>';
      html += '</div>';
      $('abResult').innerHTML = html;
      progress(100, text);
      render();
      await refreshEditor(res.results.filter(r => r.ok).map(r => r.id));
      setStatus('批量上传头像完成：' + text);
    } catch (err) {
      st.phase = 'retry';
      $('abProgressText').textContent = '完成上传时出错：' + err.message;
      renderFooter();
    }
  }

  async function refreshEditor(ids) {
    try {
      await loadList();
      if (curType === 'queue') await rbEnsurePanel();
      if (curType === 'person' && curId && ids.includes(curId)) {
        const d = await (await fetch('/api/entity/person/' + encodeURIComponent(curId))).json();
        const av = d.merged && d.merged.自定义字段 && d.merged.自定义字段.头像;
        if (curData && curData.merged && curData.merged.id === curId) {
          curData.merged.自定义字段.头像 = av;
          if (curData.edit && curData.edit.自定义字段) curData.edit.自定义字段.头像 = av;
          const box = document.querySelector('#main .img-box');
          if (box && box.firstElementChild) {
            box.firstElementChild.outerHTML = av
              ? '<img src="/site/media/avatars/' + encodeURIComponent(av) + '?t=' + Date.now() + '">'
              : '<div class="ph">' + E(d.merged.显示名.slice(0, 1)) + '</div>';
          }
        }
      }
    } catch (e) { console.error(e); }
  }

  async function undo(force) {
    const st = S;
    const summary = await rbSummary();
    const last = summary && summary.last_batch;
    if (!last || last.backup !== st.result.backup) {
      alert('之后又进行了其他批量操作，请在「待审草稿」的批量核对面板中查看「撤销上一次批量操作」。');
      return;
    }
    if (!force && !confirm('撤销这次批量上传头像，将还原 ' + last.文件数 + ' 个文件到上传前的状态。继续吗？')) return;
    $('abUndo').disabled = true;
    st.phase = 'uploading';
    renderFooter();
    progress(50, '正在撤销并重建网站…');
    try {
      let r = null;
      try { r = await post('/api/review/undo', {force:!!force}); }
      catch (err) {
        if (err.data && err.data.needs_force && confirm(err.message + '\n\n仍要撤销吗？')) {
          st.phase = 'done';
          return undo(true);
        }
        throw err;
      }
      st.undone = true;
      st.phase = 'done';
      $('abResult').innerHTML = '<div class="ab-result"><b>已撤销这次批量上传。</b>还原 ' + E(r.restored) + ' 个文件，网站已更新。</div>';
      progress(100, '已撤销');
      render();
      await refreshEditor(st.result.results.filter(x => x.ok).map(x => x.id));
      setStatus('已撤销批量上传头像。');
    } catch (err) {
      st.phase = 'done';
      progress(100, '撤销失败：' + err.message);
      renderFooter();
    }
  }

  function close() {
    if (!S || S.phase === 'uploading') return;
    if (S.phase === 'retry' && !confirm('上传尚未完成，关闭窗口可能导致网站没有更新。仍要关闭吗？')) return;
    if (S.phase === 'edit' && S.rows.length && !confirm('关闭后本次选择不会保存。确定关闭吗？')) return;
    release(S);
    S = null;
    $('abOverlay').remove();
  }

  async function onClick(e) {
    const b = e.target.closest('[data-act]');
    if (!b || !S) return;
    const act = b.dataset.act;
    if (act === 'close') { close(); return; }
    if (act === 'filter') { S.filter = b.dataset.filter; render(); return; }
    if (act === 'retry') { finish(); return; }
    if (act === 'undo') { undo(false); return; }
    if (act === 'again') {
      release(S); S = fresh();
      $('abResult').innerHTML = '';
      notice('');
      render(); return;
    }
    if (S.phase !== 'edit') return;
    S.error = '';
    if (act === 'files') { $('abFiles').click(); return; }
    if (act === 'folder') { $('abFolder').click(); return; }
    if (act === 'upload') { uploadAll(); return; }
    if (act === 'clear') {
      if (S.adding) return;
      if (S.rows.length && !confirm('清空当前预览列表吗？')) return;
      release(S); S = fresh(); notice(''); render(); return;
    }
    if (act === 'skip-unmatched') {
      S.rows.forEach(r => { if (!r.skipped && !r.person && r.initial === 'unmatched') r.skipped = true; });
      render(); return;
    }
    const tr = b.closest('[data-row]');
    if (!tr) return;
    const r = S.rows.find(x => x.key === Number(tr.dataset.row));
    if (!r) return;
    if (act === 'pick') {
      r.person = b.dataset.person;
      r.matchType = '手动';
      r.alias = false;
      r.picking = false;
      r.query = '';
    } else if (act === 'change') {
      r.picking = true;
    } else if (act === 'cancel-pick') {
      r.picking = false;
      r.query = '';
    } else if (act === 'keep') {
      S.rows.forEach(x => { if (x !== r && !x.skipped && x.person === r.person) x.skipped = true; });
    } else return;
    render();
    if (act === 'change') {
      const input = document.querySelector('[data-search="' + r.key + '"]');
      if (input) input.focus();
    }
  }

  function onChange(e) {
    if (!S || S.phase !== 'edit') return;
    const el = e.target.closest('[data-change]');
    if (!el) return;
    const tr = el.closest('[data-row]');
    const r = S.rows.find(x => x.key === Number(tr.dataset.row));
    if (!r) return;
    S.error = '';
    if (el.dataset.change === 'include') {
      r.skipped = el.value === 'skip';
    } else if (el.dataset.change === 'candidate') {
      const v = el.value;
      if (v === '__skip') r.skipped = true;
      else if (!v) {
        r.skipped = false;
        r.person = null;
        r.matchType = r.alias ? '别名' : (r.level === '编号' ? '编号' : '姓名');
      } else if (r.candidates.includes(v)) {
        r.skipped = false;
        r.person = v;
        r.matchType = r.initial === 'confirm' ? originalType(r) : '手动';
        r.alias = r.matchType === '别名';
        r.picking = false;
      }
    }
    render();
  }

  function originalType(r) {
    if (r.level === '编号') return '编号';
    if (r.level === '别名') return '别名';
    return '姓名';
  }

  function onInput(e) {
    const el = e.target;
    if (!S || !el.matches('[data-search]')) return;
    const r = S.rows.find(x => x.key === Number(el.dataset.search));
    if (!r) return;
    r.query = el.value;
    el.parentElement.querySelector('.ab-pick-results').innerHTML = pickerResults(r);
  }

  window.addEventListener('beforeunload', e => {
    if (S && S.phase === 'uploading') { e.preventDefault(); e.returnValue = ''; }
  });

  const entry = $('avatarBatchEntry');
  const originalFilters = renderSubFilters;
  renderSubFilters = function () {
    originalFilters();
    entry.hidden = curType !== 'person';
  };
  entry.innerHTML = '<button class="btn primary" id="abOpenBtn" data-ab-open="1">批量上传头像</button>';
  entry.querySelector('button').addEventListener('click', () => abOpen());
  entry.hidden = curType !== 'person';
})();
