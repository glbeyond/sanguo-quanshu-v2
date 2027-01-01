// 词条详情页通用：顶部概览 + 选项卡 + 列表折叠。无外部依赖。
(function () {
  const E = s => escHtml(s);
  const A = v => Array.isArray(v) ? v : (v ? [v] : []);
  const ORDER = ['亲属', '君臣', '同僚', '同盟', '敌对', '师徒', '其他'];
  const TYPE_CN = { place: '地点', event: '事件', item: '器物', faction: '势力', lore: '典故' };

  let activeBook = 'yanyi';
  function huiNum(h) {
    if (h == null || h === '') return 9999;
    if (typeof h === 'object') return h.章号 || huiNum(h.回目);
    const s = String(h);
    const m = s.match(/第(.+?)回/) || s.match(/卷(.+?)(?:·|$)/);
    const t = m ? m[1] : s;
    if (/^\d+$/.test(t)) return parseInt(t, 10);
    const digits = { '零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9 };
    let n = 0, cur = 0, ok = false;
    for (const ch of t) {
      if (ch in digits) { cur = digits[ch]; ok = true; }
      else if (ch === '十' || ch === '百') { n += (cur || 1) * (ch === '十' ? 10 : 100); cur = 0; ok = true; }
      else return 9999;
    }
    return ok ? n + cur : 9999;
  }
  function H(h) {
    if (!h) return '';
    if (Array.isArray(h)) return h.map(H).join('、');
    const n = huiNum(h);
    if (n === 9999) return E(h);
    const qs = activeBook === 'sanguozhi' ? 'book=sanguozhi&num=' + n : 'num=' + n;
    return '<a href="chapter.html?' + qs + '">' + E(h) + '</a>';
  }
  function sortCh(list) {
    return A(list).map((x, i) => [x, i]).sort((a, b) => {
      const ca = a[0] && typeof a[0] === 'object' && a[0].章号 ? Number(a[0].章号) : huiNum(a[0] && typeof a[0] === 'object' ? a[0].回目 : a[0]);
      const cb = b[0] && typeof b[0] === 'object' && b[0].章号 ? Number(b[0].章号) : huiNum(b[0] && typeof b[0] === 'object' ? b[0].回目 : b[0]);
      return ca - cb || a[1] - b[1];
    }).map(x => x[0]);
  }
  function href(t, id) {
    return t === 'person' ? 'person.html?id=' + encodeURIComponent(id) : 'entity.html?type=' + encodeURIComponent(t) + '&id=' + encodeURIComponent(id);
  }
  function L(t, id, name, cls) {
    if (!id) return cls ? '<span class="' + cls + '">' + E(name) + '</span>' : E(name);
    return '<a ' + (cls ? 'class="' + cls + '" ' : '') + 'href="' + href(t, id) + '">' + (cls ? E(name) : '<b>' + E(name) + '</b>') + '</a>';
  }
  // 网站上凡是「人工」来源，一律显示为「编者整理」；内部数据值仍为「人工」。
  function srcLabel(v) {
    return String(v).replace('同名拆分（人工层）', '编者整理 · 同名拆分').replace('AI（人工删改）', 'AI（编者删改）').replace('人工修改', '编者整理').replace(/人工/g, '编者整理');
  }
  function src(v) { return v ? '<span class="src-tag ' + (String(v).includes('人工') ? 'human' : '') + '">' + (String(v).includes('人工') ? '' : '来源：') + E(srcLabel(v)) + '</span>' : ''; }

  // 人工字段的出处：依据写明回目时显示该回目，否则显示「编者整理」（可附依据）。
  function basisHui(b) {
    if (!b) return '';
    const m = String(b).trim().match(/^(?:见|据|出自|参见)?\s*(第[零〇一二两三四五六七八九十百\d]+回)$/);
    return m ? m[1] : '';
  }
  function editorTag(D, field) {
    const b = ((D && D.字段依据) || {})[field] || '';
    const h = basisHui(b);
    if (h) return '<span class="pill eb-hui" title="编者依据">' + H(h) + '</span>';
    return '<span class="editor-tag" title="此内容由编者整理，非原文直接记载">编者整理' + (b ? '<span class="editor-basis"> · ' + E(b) + '</span>' : '') + '</span>';
  }
  function humanField(D, field) {
    const fs = (D && D.字段来源) || {};
    return fs[field] === '人工';
  }
  // 势力归属行的出处：人工归属按出处类型显示；AI 行沿用回目 + 原文依据。
  function memberSrc(x) {
    if (x && x.人工归属) {
      const range = x.止回目 ? ' <span class="dt-muted">至' + H(x.止回目) + '</span>' : '';
      if (x.出处类型 === '原文') return pill(x.回目) + range;
      return (x.回目 ? '<span class="pill gray" title="起回目">' + H(x.回目) + '</span> ' : '') + range + (range ? ' ' : '') +
        '<span class="editor-tag">编者整理' + (x.依据 ? '<span class="editor-basis"> · ' + E(x.依据) + '</span>' : '') + '</span> ';
    }
    return pill(x && x.回目);
  }
  function memberEvidence(x) {
    if (x && x.人工归属 && x.出处类型 !== '原文') return '';
    return evidence(x);
  }
  function muted(s) { return '<span class="dt-muted">' + s + '</span>'; }
  function pill(h) { return h && (!Array.isArray(h) || h.length) ? '<span class="pill">' + H(h) + '</span> ' : ''; }
  function row(main, extra) { return '<div class="ev-row">' + main + (extra || '') + '</div>'; }

  // 每个条目的原文依据默认收起；没有原文引句时显示说明与出处。
  function evidence(x, extraItems) {
    const parts = [];
    A(x && x.原文依据).forEach(q => { if (q) parts.push('<div class="quote">' + E(q) + '</div>'); });
    (extraItems || []).forEach(q => { if (q) parts.push(q); });
    if (!parts.length) return '';
    return '<details class="dt-evidence"><summary>原文依据</summary>' + parts.join('') + '</details>';
  }
  function chips(list, limit) {
    list = A(list);
    if (!list.length) return muted('无');
    return '<div class="chip-list">' + list.slice(0, limit || list.length).join('') + '</div>';
  }
  function aliasHtml(a) { return '<span class="chip">' + E(typeof a === 'object' ? (a.name || a.别名 || '') : a) + '</span>'; }
  function statsHtml(st) {
    st = st || {};
    if (!st.出场章数 && !st.首次出场) return '';
    return '<span><b>出场：</b>' + (st.出场章数 || 0) + ' 回</span>' +
      (st.首次出场 ? '<span><b>首次出场：</b>' + H(st.首次出场.回目) + '</span>' : '') +
      (st.最后出场 ? '<span><b>最后出场：</b>' + H(st.最后出场.回目) + '</span>' : '');
  }
  function line(label, content) {
    return '<div class="dt-line"><div class="dt-label">' + label + '</div><div class="dt-value">' + content + '</div></div>';
  }
  function mergedHtml(D) {
    return (D.合并来源 || []).length ? '<div class="dt-merged">已合并来源：' + D.合并来源.map(m => '<span class="pill gray">' + E(m.id) + ' ' + E(m.原AI名) + '</span>').join(' ') + '</div>' : '';
  }
  function headHtml(D, imgField, folder, extraPills) {
    const c = D.自定义字段 || {};
    const srcs = D.字段来源 || {};
    // 网站数据中的自定义字段只来自人工审核层；草稿不会进入网站。
    const img = c[imgField] && srcs[imgField] !== '待填' ? c[imgField] : null;
    const av = img ? '<img class="avatar-lg" src="' + siteUrl('media/' + E(folder) + '/' + encodeURIComponent(img)) + '" alt="' + E(D.显示名) + '">'
                   : '<div class="avatar-lg" aria-hidden="true">' + E(String(D.显示名 || '').slice(0, 1)) + '</div>';
    return '<div class="dt-head">' + av + '<div class="dt-headtext"><h1>' + E(D.显示名) +
      ' <span class="pill gray">' + E(D.id) + '</span> ' + (extraPills || '') +
      ' <span class="pill ' + (D.审核状态 === '已核' ? 'green' : 'gray') + '">' + E(D.审核状态 || '待核') + '</span>' +
      (srcs.显示名 && String(srcs.显示名).includes('人工') ? ' ' + editorTag(D, '显示名') : '') + '</h1>';
  }

  function relCat(r) {
    const k = String(r.关系大类 || '其他');
    if (ORDER.includes(k)) return k;
    if (k.includes('亲属')) return '亲属';
    if (k === '结拜') return '亲属';
    if (k.includes('君臣') || k === '主从') return '君臣';
    if (k.includes('师')) return '师徒';
    if (k.includes('同僚') || k === '朋友-社交') return '同僚';
    if (k.includes('同盟')) return '同盟';
    if (k.includes('敌对')) return '敌对';
    return '其他';
  }

  function ego(D, rels) {
    const top = A(rels).slice(0, 16);
    if (!top.length) return '<div class="empty">暂无人物关系记录。</div>';
    const W = 480, Hgt = 280, cx = W / 2, cy = Hgt / 2;
    let edges = '', nodes = '';
    const used = new Set();
    top.forEach((r, i) => {
      const ang = 2 * Math.PI * i / top.length - Math.PI / 2;
      const ring = i % 2 === 0 ? 1 : 0.72;
      const x = cx + Math.cos(ang) * 190 * (top.length > 8 ? ring : 0.88);
      const y = cy + Math.sin(ang) * 112 * (top.length > 8 ? ring : 0.88);
      const cat = relCat(r), col = REL_COLORS[cat] || REL_COLORS['其他'];
      used.add(cat);
      const name = String(r.对方 || '');
      const short = name.length > 5 ? name.slice(0, 5) + '…' : name;
      const w = Math.max(42, short.length * 13 + 14);
      edges += '<line x1="' + cx + '" y1="' + cy + '" x2="' + x.toFixed(1) + '" y2="' + y.toFixed(1) + '" stroke="' + col + '" stroke-width="1.5" opacity=".7"/>';
      const inner = '<rect x="' + (x - w / 2).toFixed(1) + '" y="' + (y - 11).toFixed(1) + '" width="' + w + '" height="22" rx="3" fill="#FFFDF7" stroke="' + col + '" stroke-width="1.4"/>' +
        '<text x="' + x.toFixed(1) + '" y="' + (y + 4).toFixed(1) + '" text-anchor="middle" font-size="12" fill="#2B2622">' + E(short) + '</text>' +
        '<title>' + E(name + ' · ' + cat) + '</title>';
      nodes += r.对方编号 ? '<a href="' + href('person', r.对方编号) + '">' + inner + '</a>' : '<g>' + inner + '</g>';
    });
    const center = String(D.显示名 || '');
    const cs = center.length > 6 ? center.slice(0, 6) + '…' : center;
    const cw = Math.max(60, cs.length * 15 + 20);
    const mid = '<rect x="' + (cx - cw / 2) + '" y="' + (cy - 17) + '" width="' + cw + '" height="34" rx="4" fill="#8E2B23" stroke="#8F6A2E" stroke-width="1.8"/>' +
      '<text x="' + cx + '" y="' + (cy + 5) + '" text-anchor="middle" font-size="14" fill="#FBF7EE" font-weight="700">' + E(cs) + '</text>';
    const legend = ORDER.filter(k => used.has(k)).map(k => '<span><i style="background:' + REL_COLORS[k] + '"></i>' + k + '</span>').join('');
    return '<div class="dt-graph"><div class="dt-graph-head"><b>人物关系图</b><a href="graph.html">全局关系网 →</a></div>' +
      '<svg viewBox="0 0 ' + W + ' ' + Hgt + '" role="img" aria-label="' + E(D.显示名) + '的人物关系图">' + edges + nodes + mid + '</svg>' +
      '<div class="dt-legend">' + legend + '<span class="dt-muted">前 ' + top.length + ' 位关联人物</span></div></div>';
  }

  // 折叠列表
  let lists = [];
  function addList(items, renderItem, opts) {
    opts = opts || {};
    const id = lists.length;
    lists.push({ items: A(items), renderItem, limit: opts.limit || 10, kind: opts.kind || 'rows', expanded: false, title: opts.title || '' });
    return '<div class="dt-list" data-list="' + id + '"></div>';
  }
  function drawList(id) {
    const el = document.querySelector('.dt-list[data-list="' + id + '"]');
    const l = lists[id];
    if (!el || !l) return;
    const shown = l.expanded ? l.items : l.items.slice(0, l.limit);
    const content = shown.map(l.renderItem).join('');
    const more = l.items.length > l.limit
      ? '<div class="dt-more-wrap"><button type="button" class="btn dt-more" data-toggle="' + id + '" aria-expanded="' + l.expanded + '">' +
        (l.expanded ? '收起' : '展开全部（共 ' + l.items.length + ' 条）') + '</button></div>' : '';
    el.innerHTML = '<div class="' + (l.kind === 'chips' ? 'chip-list' : l.kind === 'grid' ? 'dt-grid' : 'dt-rows') + '">' + content + '</div>' + more;
  }

  function chip(t, id, name, suffix) {
    if (!id) return '<span class="chip">' + E(name) + (suffix || '') + '</span>';
    return '<a class="chip" href="' + href(t, id) + '">' + E(name) + (suffix ? ' ' + suffix : '') + '</a>';
  }
  function small(s) { return s ? '<small class="dt-muted">' + s + '</small>' : ''; }

  let state = null;
  const SLUG = {
    '人物关系':'relations','经历事件':'events','相关器物':'items','到过的地点':'places','出场回目':'chapters',
    '所属势力记录':'factions','外貌描写':'appearance','发生事件':'events','到访人物':'visitors','下级地点':'children',
    '周边空间关系':'spatial','地点描述':'descriptions','参与人物':'participants','原文依据':'sources','关联战役':'campaigns',
    '流转与使用记录':'transfers','相关人物':'people','成员与职务记录':'member-records','成员':'members',
    '势力关系':'relations','释义与出处':'definitions','关联条目':'related'
  };
  let compareRenderer = null;

  function readRoute() {
    const h = location.hash.replace(/^#/, '');
    const p = new URLSearchParams(h);
    return { book: p.get('book') || '', tab: p.get('tab') || '' };
  }
  function routeHash(book, tab) {
    return '#book=' + encodeURIComponent(book) + (tab ? '&tab=' + encodeURIComponent(SLUG[tab] || tab) : '');
  }
  function imported(D, bc) {
    const bd = (D.分书资料 || {})[bc];
    const meta = state && state.meta ? state.meta[bc] : null;
    return !!bd && bd.状态 === '已对应' && (!meta || meta.状态 !== '未导入');
  }
  function approvedValue(D, k) {
    const c = D.自定义字段 || {}, fs = D.字段来源 || {};
    return c[k] && fs[k] !== '待填' ? c[k] : '';
  }
  function valueHtml(v) {
    if (Array.isArray(v)) return E(v.map(x => typeof x === 'object' ? JSON.stringify(x) : x).join('、'));
    if (v && typeof v === 'object') return E(Object.entries(v).map(([k,x]) => k + '：' + x).join('；'));
    return E(v);
  }
  function overridesHtml(D, type, bd) {
    const c = bd.自定义字段 || {};
    const rows = Object.keys(c).filter(k => c[k] !== null && c[k] !== undefined && c[k] !== '' && !(Array.isArray(c[k]) && !c[k].length)).map(k => {
      let val;
      if (k === '头像' || k === '图片') {
        const folder = k === '头像' ? 'avatars' : type;
        val = '<img class="dt-book-image" src="' + siteUrl('media/' + E(folder) + '/' + encodeURIComponent(c[k])) + '" alt="' + E(D.显示名) + '">';
      } else val = '<span class="dt-pre">' + valueHtml(c[k]) + '</span>';
      return line(E(k), val);
    });
    return rows.length ? '<div class="dt-overrides"><div class="dt-subhead">本书编者整理</div>' + rows.join('') + '</div>' : '';
  }

  function mount(D, type, overview, buildBook, meta) {
    state = { D, type, buildBook, meta: meta || {}, tabs: [], book: null };
    document.getElementById('app').innerHTML = overview +
      '<nav class="dt-books" id="dtBooks" aria-label="选择书目"></nav><div id="dtBookArea"></div>';
    setSticky();
    showTab();
  }

  function listTab(name, items, renderItem, opts) {
    opts = opts || {};
    items = A(items);
    if (opts.sort) items = sortCh(items);
    return { name, title: opts.title, count: items.length, render: () =>
      '<div class="section-title dt-first">' + E(opts.title || name) + (opts.source ? ' ' + src(opts.source) : '') + '</div>' +
      addList(items, renderItem, opts) };
  }

  function chaptersTab(chs, titleMap) {
    const seen = new Set();
    const list = sortCh(A(chs).filter(h => h && !seen.has(h) && seen.add(h)));
    const tabTitle = activeBook === 'sanguozhi' ? '出场卷目' : '出场回目';
    return listTab(tabTitle, list, h => {
      const n = huiNum(h);
      if (activeBook === 'sanguozhi') return row(n !== 9999 ? '<a href="chapter.html?book=sanguozhi&num=' + n + '"><b>' + E(h) + '</b></a>' : '<b>' + E(h) + '</b>');
      if (activeBook !== 'yanyi') return row('<b>' + E(h) + '</b>');
      const title = titleMap && titleMap[n] ? titleMap[n] : '';
      const rest = title && title.startsWith(h) ? title.slice(String(h).length).trim() : title;
      return row('<a href="chapter.html?num=' + n + '"><b>' + E(h) + '</b></a>' + (rest ? ' <span>' + E(rest) + '</span>' : ''));
    });
  }

  function defaultCompare(D, codes) {
    return '<section class="card dt-compare">' + codes.map(bc => {
      const bd = D.分书资料[bc];
      activeBook = bc;
      const content = state.buildBook(bc);
      const counts = content.tabs.filter(t => t.count > 0).map(t =>
        '<div class="ev-row">' + E(t.title || t.name) + '：' + t.count + '</div>').join('');
      return '<div><div class="section-title dt-first">《' + E(bd.书名 || bc) + '》</div>' +
        '<div class="kv">' + statsHtml(bd.统计) + '</div>' +
        (A(bd.别名).length ? line('别名', chips(A(bd.别名).map(aliasHtml))) : '') +
        overridesHtml(D, state.type, bd) + '<div style="margin-top:10px">' + counts + '</div></div>';
    }).join('') + '</section>';
  }

  function showTab() {
    if (!state) return;
    const D = state.D, books = D.分书资料 || {};
    const codes = Object.keys(books);
    const available = codes.filter(bc => imported(D, bc));
    const route = readRoute();
    let book = route.book;
    if (book === 'compare') {
      if (available.length < 2) book = '';
    } else if (!codes.includes(book)) book = '';
    if (!book) book = available[0] || codes[0] || '';

    const nav = document.getElementById('dtBooks');
    let buttons = codes.map(bc => {
      const bd = books[bc] || {}, meta = state.meta[bc] || {};
      const ok = available.includes(bc);
      const label = '《' + (bd.书名 || meta.书名 || bc) + '》' + (ok ? '' : '（' + (bd.状态 || '未导入') + '）');
      const currentTab = state.book === book ? '' : (route.tab || '');
      const target = ok ? routeHash(bc, '') + (currentTab ? '&tab=' + encodeURIComponent(currentTab) : '') : routeHash(bc, '');
      return '<a class="dt-book-btn' + (bc === book ? ' active' : '') + (ok ? '' : ' unavailable') + '" href="' + E(target) + '"' +
        (bc === book ? ' aria-current="true"' : '') + '>' + E(label) +
        (meta.类别 || meta.作者 ? '<small>' + E([meta.类别, meta.作者].filter(Boolean).join(' · ')) + '</small>' : '') + '</a>';
    }).join('');
    if (available.length >= 2) {
      buttons += '<a class="dt-book-btn' + (book === 'compare' ? ' active' : '') + '" href="#book=compare">' +
        (available.length === 2 ? '两书对照' : '多书对照') + '<small>并排查看各书资料</small></a>';
    }
    nav.innerHTML = buttons;

    const area = document.getElementById('dtBookArea');
    if (book === 'compare') {
      lists = [];
      state.book = book; state.tabs = [];
      area.innerHTML = (compareRenderer || defaultCompare)(D, available);
      activeBook = 'yanyi';
      return;
    }
    if (!book) {
      lists = []; state.tabs = [];
      area.innerHTML = '<section class="card"><div class="empty">暂无书目资料</div></section>';
      return;
    }
    const bd = books[book] || {};
    if (!available.includes(book)) {
      lists = []; state.book = book; state.tabs = [];
      area.innerHTML = '<section class="card dt-book-panel" data-book="' + E(book) + '"><div class="empty dt-unimported">《' +
        E(bd.书名 || book) + '》尚未导入</div></section>';
      return;
    }

    activeBook = book;
    if (state.book !== book || !document.getElementById('dtPanelWrap')) {
      const content = state.buildBook(book);
      state.tabs = content.tabs.filter(t => t.count > 0);
      state.book = book;
      area.innerHTML = '<section class="dt-book-panel" data-book="' + E(book) + '">' +
        '<div class="card dt-book-summary">' + content.summary + '</div>' +
        '<div id="dtPanelWrap"></div></section>';
      const wrap = document.getElementById('dtPanelWrap');
      wrap.innerHTML = state.tabs.length
        ? '<div class="dt-tabs" role="tablist" aria-label="' + E('《' + (bd.书名 || book) + '》内容') + '">' + state.tabs.map((t,i) =>
          '<a role="tab" class="dt-tab" data-i="' + i + '" href="' + E(routeHash(book,t.name)) + '">' + E(t.title || t.name) +
          '<span class="dt-count">' + t.count + '</span></a>').join('') + '</div><section class="card dt-panel" role="tabpanel" id="dtPanel"></section>'
        : '<section class="card"><div class="empty">本书暂无更多记录。</div></section>';
    }
    const tabs = state.tabs;
    if (!tabs.length) { lists = []; return; }
    const want = route.tab;
    let idx = tabs.findIndex(t => (SLUG[t.name] || t.name) === want || t.name === want || t.title === want);
    if (idx < 0) idx = 0;
    const panel = document.getElementById('dtPanel');
    lists = [];
    panel.innerHTML = tabs[idx].render();
    panel.querySelectorAll('.dt-list').forEach(el => drawList(Number(el.dataset.list)));
    document.querySelectorAll('.dt-tab').forEach(a => {
      const on = Number(a.dataset.i) === idx;
      a.classList.toggle('active', on);
      a.setAttribute('aria-selected', on ? 'true' : 'false');
      a.tabIndex = on ? 0 : -1;
      if (on) {
        const bar = a.parentElement;
        if (a.offsetLeft < bar.scrollLeft || a.offsetLeft + a.offsetWidth > bar.scrollLeft + bar.clientWidth) {
          bar.scrollLeft = Math.max(0, a.offsetLeft - 12);
        }
      }
    });
  }

  function setSticky() {
    const hd = document.querySelector('header.topbar');
    document.documentElement.style.setProperty('--dt-top', (hd ? hd.offsetHeight : 0) + 'px');
  }

  document.addEventListener('click', e => {
    const b = e.target.closest('[data-toggle]');
    if (b && lists[Number(b.dataset.toggle)]) {
      const id = Number(b.dataset.toggle), l = lists[id];
      l.expanded = !l.expanded;
      drawList(id);
      const box = document.querySelector('.dt-list[data-list="' + id + '"]');
      const again = box && box.querySelector('[data-toggle]');
      if (again) again.focus({ preventScroll: true });
      if (!l.expanded && box) {
        const top = box.getBoundingClientRect().top;
        const offset = (document.querySelector('.dt-tabs')?.offsetHeight || 0) + (document.querySelector('header.topbar')?.offsetHeight || 0);
        if (top < offset) window.scrollTo(0, window.scrollY + top - offset - 8);
      }
      return;
    }
    const tab = e.target.closest('a.dt-tab, a.dt-book-btn');
    if (tab && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey && e.button === 0) {
      e.preventDefault();
      const target = tab.getAttribute('href');
      if (location.hash !== target) history.pushState(null, '', location.pathname + location.search + target);
      showTab();
    }
  });
  document.addEventListener('keydown', e => {
    const tab = e.target.closest && e.target.closest('a.dt-tab');
    if (!tab || (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft')) return;
    const all = Array.from(document.querySelectorAll('a.dt-tab'));
    const i = all.indexOf(tab);
    const next = all[(i + (e.key === 'ArrowRight' ? 1 : all.length - 1)) % all.length];
    e.preventDefault();
    next.click();
    next.focus({ preventScroll: true });
  });
  window.addEventListener('hashchange', showTab);
  window.addEventListener('popstate', showTab);
  window.addEventListener('resize', setSticky);

  function titles(chapters) {
    const m = {};
    A(chapters).forEach(c => { m[c.num] = c.title; });
    return m;
  }

  function manualAliases(D) {
    const c = D.自定义字段 || {};
    return A(D.人工别名 || c.别名 || []);
  }

  function renderPerson(D, placesByBook, chapters, meta) {
    const approved = k => approvedValue(D, k);
    const basics = [];
    if (approved('字')) basics.push('<span><b>字：</b>' + E(approved('字')) + ' ' + editorTag(D, '字') + '</span>');
    if (approved('籍贯')) basics.push('<span><b>籍贯：</b>' + E(approved('籍贯')) + ' ' + editorTag(D, '籍贯') + '</span>');
    const bio = approved('人物小传');
    const split = D.拆分 && A(D.拆分.同名人物).length
      ? line('同名人物', '<div class="chip-list">' + D.拆分.同名人物.map(x => chip('person', x.编号, x.显示名)).join('') + '</div>') : '';
    const ma = manualAliases(D);
    const overview = '<section class="card dt-overview">' +
      headHtml(D, '头像', 'avatars', D.等级 ? '<span class="pill gold">' + E(D.等级) + '</span>' : '') +
      (basics.length ? '<div class="kv">' + basics.join('') + '</div>' : '') +
      (bio ? '<p class="dt-bio">' + E(bio) + '</p><div class="eb-line"><span class="dt-muted">人物小传出处：</span>' + editorTag(D, '人物小传') + '</div>' : '') +
      (ma.length ? line('别名', chips(ma.map(aliasHtml))) : '') +
      split + mergedHtml(D) + '</div></div></section>';

    mount(D, 'person', overview, book => {
      const previous = activeBook;
      activeBook = book;
      try { return personBook(D, book, (placesByBook[book] || {})[D.id] || (D.分书资料[book] || {}).到过的地点 || [], book === 'yanyi' ? chapters : []); }
      finally { activeBook = previous; }
    }, meta);
  }

  function personBook(D, book, places, chapters) {
    const bd = (D.分书资料 || {})[book] || {};
    const fs = bd.字段来源 || {};
    const st = bd.统计 || {};
    const rels = A(bd.人物关系);
    const fac = new Map();
    A(bd.所属势力).forEach(f => {
      const k = f.势力编号 || f.势力;
      if (!fac.has(k)) fac.set(k, { id: f.势力编号, name: f.势力, roles: [], n: 0 });
      const x = fac.get(k); x.n++;
      if (f.职务 && !x.roles.includes(f.职务)) x.roles.push(f.职务);
    });
    const facList = Array.from(fac.values()).map(f => chip('faction', f.id, f.name,
      small(E(f.roles.slice(0, 2).join('、')) + (f.roles.length > 2 ? '等' : ''))));
    const statCells = [
      st.出场章数 != null ? [st.出场章数, '出场回目'] : null,
      [rels.length, '关系人数'],
      [A(bd.经历事件).length, '经历事件'],
      [A(bd.相关器物).length, '相关器物'],
      [A(places).length, '到过地点'],
    ].filter(Boolean).map(([n, lbl]) => '<div class="dt-stat-cell"><div class="dt-stat-num">' + E(n) + '</div><div class="dt-stat-lbl">' + E(lbl) + '</div></div>').join('');
    const spanLine = [
      st.首次出场 ? '<span><b>首次出场：</b>' + H(typeof st.首次出场 === 'object' ? st.首次出场.回目 : st.首次出场) + '</span>' : '',
      st.最后出场 ? '<span><b>最后出场：</b>' + H(typeof st.最后出场 === 'object' ? st.最后出场.回目 : st.最后出场) + '</span>' : '',
    ].filter(Boolean).join('');
    const summary = '<div class="dt-person"><div class="dt-person-main">' +
      '<div class="dt-book-title">《' + E(bd.书名 || book) + '》</div>' +
      '<div class="dt-stats-row">' + statCells + '</div>' +
      (spanLine ? '<div class="kv">' + spanLine + '</div>' : '') +
      overridesHtml(D, 'person', bd) +
      (A(bd.别名).length ? line('别名', chips(A(bd.别名).map(aliasHtml))) : '') +
      (facList.length ? line('所属势力', chips(facList)) : '') +
      '</div><div class="dt-person-side">' + ego(D, rels) + '</div></div>';

    const groups = {};
    rels.forEach(r => { (groups[relCat(r)] ||= []).push(r); });
    const relItem = r => {
      const stages = A(r.阶段);
      const main = stages.map(sg => {
        const hs = A(sg.回目);
        return '<div class="rstage"><span class="pill">' + E(sg.关系) + '</span> ' +
          small(H(hs.slice(0, 4)) + (hs.length > 4 ? ' 等' + hs.length + '回' : '')) + '</div>';
      }).join('');
      const qs = [];
      stages.forEach(sg => A(sg.原文依据).forEach(q => {
        qs.push('<div class="quote"><b>' + E(sg.关系) + '：</b>' + E(q) + '</div>');
      }));
      const extra = stages.filter(sg => A(sg.回目).length > 4).map(sg =>
        '<div class="quote"><b>' + E(sg.关系) + '全部回目：</b>' + H(sg.回目) + '</div>');
      return '<div class="rel-item"><div class="rhead">' + L('person', r.对方编号, r.对方) + '<span class="dt-muted dt-id">' + E(r.对方编号 || '') + '</span></div>' +
        main + evidence(null, qs.concat(extra)) + '</div>';
    };

    const tabs = [];
    tabs.push({ name: '人物关系', count: rels.length, render: () =>
      '<div class="section-title dt-first">人物关系 ' + src(fs.人物关系) + '</div>' +
      ORDER.filter(k => groups[k] && groups[k].length).map(k =>
        '<div class="rel-group"><h4><i class="dt-dot" style="background:' + REL_COLORS[k] + '"></i>' + k + '（' + groups[k].length + '）</h4>' +
        addList(groups[k], relItem, { limit: 4, kind: 'grid' }) + '</div>').join('') });
    tabs.push(listTab('经历事件', bd.经历事件, ex => {
      const place = ex.地点 ? ' · ' + (ex.地点编号 ? L('place', ex.地点编号, ex.地点, 'pill gray') : '<span class="pill gray">' + E(ex.地点) + '</span>') : '';
      return row(pill(ex.回目) + (ex.事件编号 ? '<a href="' + href('event', ex.事件编号) + '">' + E(ex.事件) + '</a>' : E(ex.事件)) + place, evidence(ex));
    }, { sort: true, source: fs.经历事件 }));
    tabs.push(listTab('相关器物', bd.相关器物, it =>
      row(pill(it.回目) + L('item', it.器物编号, it.器物) + (it.动作 ? ' · ' + E(it.动作) : '') +
        (it.类型 ? ' ' + small(E(it.类型)) : '') + (it.说明 ? '<span class="dt-desc"> — ' + E(it.说明) + '</span>' : ''),
        evidence(it)), { sort: true, source: fs.相关器物 }));
    tabs.push(listTab('到过的地点', places, p => {
      const hs = sortCh(p.回目);
      return row(L('place', p.地点编号, p.地点) + ' ' + small('（' + hs.length + ' 回）') + '<div class="dt-sub">' +
        H(hs.slice(0, 8)) + (hs.length > 8 ? ' <details class="dt-inline"><summary>其余 ' + (hs.length - 8) + ' 回</summary>' + H(hs.slice(8)) + '</details>' : '') + '</div>');
    }));
    tabs.push(chaptersTab(st.出场回目, titles(chapters)));
    // 构建时已按回目排好（无回目的人工归属排在最后），这里保持该顺序
    tabs.push(listTab('所属势力记录', bd.所属势力, f =>
      row(memberSrc(f) + L('faction', f.势力编号, f.势力) + (f.职务 ? ' · ' + E(f.职务) : '') + (f.动作 ? ' · ' + small(E(f.动作)) : ''), memberEvidence(f)),
      { source: fs.所属势力 }));
    // 外貌描写是原文摘录，保留为单独选项卡
    tabs.push(listTab('外貌描写', bd.外貌描写, a =>
      row(pill(a.回目) + '<details class="dt-evidence dt-evidence-inline"><summary>查看外貌原文</summary><div class="quote">' + E(a.原文描写) + '</div></details>'),
      { source: fs.外貌描写 }));
    return { summary, tabs };
  }


  let _miniGeoPromise = null;
  function renderPlaceMiniMap(D) {
    const svgEl = document.getElementById('placeMiniSvg');
    if (!svgEl || !D.坐标) return;
    if (!_miniGeoPromise) {
      _miniGeoPromise = Promise.all([
        siteFetch('geo/china_base.json').then(r => r.json()),
        siteFetch('geo/zhou_13.json').then(r => r.json()),
      ]);
    }
    _miniGeoPromise.then(([base, zhou]) => {
      // Equirectangular projection centered on Han China (95..126E, 18..43N)
      const W = 300, H = 195;
      const projPt = ([lng, lat]) => [
        ((lng - 93.5) / 33.5) * W,
        ((44.0 - lat) / 26.5) * H,
      ];
      const ringsToD = (rings) => rings.map(r => 'M' + r.map(p => projPt(p).map(v => v.toFixed(1)).join(',')).join('L') + 'Z').join('');
      const geomToD = (g) => {
        if (!g) return '';
        if (g.type === 'Polygon') return ringsToD(g.coordinates);
        if (g.type === 'MultiPolygon') return g.coordinates.map(ringsToD).join('');
        if (g.type === 'LineString') return 'M' + g.coordinates.map(p => projPt(p).map(v => v.toFixed(1)).join(',')).join('L');
        if (g.type === 'MultiLineString') return g.coordinates.map(l => 'M' + l.map(p => projPt(p).map(v => v.toFixed(1)).join(',')).join('L')).join('');
        return '';
      };
      const chinaD = base.china.features.map(f => geomToD(f.geometry)).join('');
      const zhouD = zhou.features.map(f => geomToD(f.geometry)).join('');
      const rivD = base.rivers.features.filter(f => f.properties.rank <= 2).map(f => geomToD(f.geometry)).join('');
      const [px, py] = projPt([D.坐标.lng, D.坐标.lat]);
      svgEl.innerHTML =
        '<defs><clipPath id="mmClip"><path d="' + chinaD + '"/></clipPath></defs>' +
        '<rect width="300" height="195" fill="#E5E0D5"/>' +
        '<path d="' + chinaD + '" fill="#F6F0E4" stroke="#8A7E6B" stroke-width="0.9"/>' +
        '<g clip-path="url(#mmClip)">' +
          '<path d="' + zhouD + '" fill="none" stroke="#9C8D75" stroke-width="0.55" stroke-dasharray="3 2" opacity="0.6"/>' +
          '<path d="' + rivD + '" fill="none" stroke="#758D9D" stroke-width="0.9" opacity="0.75"/>' +
        '</g>' +
        '<circle cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" r="8.5" fill="rgba(142,43,35,0.18)" stroke="#8E2B23" stroke-width="1"/>' +
        '<circle cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" ' + (D.坐标可信度 === 'low' ? 'r="2.6" fill="#FBF8F1" stroke="#8E2B23" stroke-width="1.2" stroke-dasharray="1.5 1" opacity="0.65"' : 'r="3.8" fill="#8E2B23" stroke="#FBF8F1" stroke-width="1.2"') + '/>' +
        '<text x="' + (px + 10).toFixed(1) + '" y="' + (py + 3.5).toFixed(1) + '" font-size="11" font-weight="700" fill="#8E2B23" style="paint-order:stroke;stroke:#F6F0E4;stroke-width:2.5px">' + E(D.显示名) + '</text>';
    }).catch(() => {});
  }

  function renderEntity(D, type, chapters, meta) {
    const c = D.自定义字段 || {};
    let kv = '<span><b>类型：</b>' + E(TYPE_CN[type] || type) + '</span>';
    if (type === 'place' && approvedValue(D, '今地名')) kv += '<span><b>今地名：</b>' + E(approvedValue(D, '今地名')) + (humanField(D, '今地名') ? ' ' + editorTag(D, '今地名') : '') + '</span>';
    const ma = manualAliases(D);
    const intro = approvedValue(D, '简介');
    const hasCoord = type === 'place' && D.坐标 && D.坐标可信度 !== 'none';
    const miniSlot = hasCoord
      ? '<div class="place-minimap-wrap" id="placeMiniMap"><div class="place-minimap-head"><span>三国舆图定位' + (D.所属州 ? ' · ' + E(D.所属州) : '') + (D.坐标可信度 === 'low' ? ' · 位置待核' : '') + '</span><a href="map.html?focus=' + encodeURIComponent(D.id) + '">打开交互舆图 →</a></div><svg class="place-minimap-svg" viewBox="0 0 300 195" id="placeMiniSvg"></svg></div>'
      : '';
    const overview = '<section class="card dt-overview">' + headHtml(D, '图片', type, '') +
      '<div class="kv">' + kv + '</div>' +
      (intro ? '<p class="dt-bio">' + E(intro) + '</p><div class="eb-line"><span class="dt-muted">简介出处：</span>' + editorTag(D, '简介') + '</div>' : '') +
      (ma.length ? line('别名', chips(ma.map(aliasHtml))) : '') +
      mergedHtml(D) + miniSlot + '</div></div></section>';
    mount(D, type, overview, book => {
      const previous = activeBook;
      activeBook = book;
      try { return entityBook(D, type, book, book === 'yanyi' ? chapters : []); }
      finally { activeBook = previous; }
    }, meta);
    if (hasCoord) renderPlaceMiniMap(D);
  }

  function entityBook(D, type, book, chapters) {
    const bd = (D.分书资料 || {})[book] || {};
    const st = bd.统计 || {};
    let kv = '';
    const tabs = [];
    if (type === 'place') {
      const confMap = { high: '高可信', medium: '中可信', low: '低可信·待核', none: '未定位' };
      kv += '<span><b>地点类型：</b>' + E(bd.地点类型 || '—') + '</span>' +
        (D.所属州 ? '<span><b>所属州：</b><span class="pill gold">' + E(D.所属州) + '</span>' + (book === 'yanyi' && humanField(D, '所属州') ? ' ' + editorTag(D, '所属州') : '') + '</span>' : '') +
        '<span><b>上级地点：</b>' + (bd.上级地点 ? L('place', bd.上级地点编号, bd.上级地点) : '无（顶层/未归属）') + '</span>';
      const coord = bd.坐标 || (book === 'yanyi' ? D.坐标 : null);
      if (coord && D.坐标可信度 !== 'none') {
        kv += '<span><b>坐标：</b>' + coord.lat.toFixed(2) + '°N, ' + coord.lng.toFixed(2) + '°E（' + E(confMap[D.坐标可信度] || '已定位') + '）' + (book === 'yanyi' && humanField(D, '坐标') ? ' ' + editorTag(D, '坐标') : '') + '</span>' +
          '<span><a class="pill gold" href="map.html?focus=' + encodeURIComponent(D.id) + '">在三国舆图上查看 →</a></span>';
      } else {
        kv += '<span><b>坐标：</b>未定位（泛称/营寨或待核）</span>';
      }
      tabs.push(listTab('发生事件', bd.发生事件, ev =>
        row(pill(ev.回目) + (ev.事件编号 ? '<a href="' + href('event', ev.事件编号) + '">' + E(ev.事件) + '</a>' : E(ev.事件)), evidence(ev)), { sort: true }));
      tabs.push(listTab('到访人物', bd.到访人物, v => chip('person', v.人物编号, v.人物, small('(' + E(v.出场章数) + '回)')), { kind: 'chips' }));
      tabs.push(listTab('下级地点', bd.下级地点, x => chip('place', x.编号, x.名称), { kind: 'chips' }));
      tabs.push(chaptersTab(st.出场回目, titles(chapters)));
      tabs.push(listTab('周边空间关系', bd.空间关系, sp =>
        row(chip('place', sp.对方编号, sp.对方) + ' ' + E(sp.关系) + (sp.方向 ? small('（' + E(sp.方向) + '）') : '') +
          (sp.说明 ? '<span class="dt-desc"> — ' + E(sp.说明) + '</span>' : ''), evidence(sp))));
      tabs.push(listTab('地点描述', bd.原文描述, x => row(pill(x.回目) + E(x.描述), evidence(x)), { sort: true }));
    } else if (type === 'event') {
      kv += '<span><b>回目：</b>' + H(bd.回目) + '</span>' +
        (bd.年号 ? '<span><b>演义年号：</b><span class="pill gold">' + E(bd.年号) + '</span></span>' : '') +
        '<span><b>分类：</b>' + E(bd.事件类型 || '—') + '</span>' +
        '<span><b>重要程度：</b>' + E(bd.重要程度 || '—') + '</span>' +
        '<span><b>发生地点：</b>' + (bd.地点 ? L('place', bd.地点编号, bd.地点) : '未标明具体地点') + '</span>';
      if (A(bd.关联战役).length) kv += '<span>' + bd.关联战役.map(cp => '<a class="pill" href="campaigns.html?id=' + encodeURIComponent(cp.id) + '">战役路线：' + E(cp.name) + ' →</a>').join(' ') + '</span>';
      tabs.push(listTab('参与人物', bd.参与人物, p => chip('person', p.人物编号, p.人物), { kind: 'chips' }));
      const srcRows = bd.原文依据 ? [bd] : [];
      tabs.push(listTab('原文依据', srcRows, x => row(pill(x.回目) + '<details class="dt-evidence dt-evidence-inline"><summary>查看原文</summary><div class="quote">' + E(x.原文依据) + '</div></details>')));
      tabs.push(listTab('关联战役', bd.关联战役, cp => '<a class="chip" href="campaigns.html?id=' + encodeURIComponent(cp.id) + '">' + E(cp.name) + '</a>', { kind: 'chips' }));
    } else if (type === 'item') {
      kv += '<span><b>器物类型：</b>' + E(bd.器物类型 || '—') + '</span>';
      const fl = sortCh(bd.流转记录);
      tabs.push(listTab('流转与使用记录', fl, r =>
        row(pill(r.回目) + pOr(r.相关人物编号, r.相关人物) + ' · ' + E(r.动作 || '—') +
          (r.接收人物 ? ' → ' + L('person', r.接收人物编号, r.接收人物) : '') +
          (r.说明 ? '<span class="dt-desc"> — ' + E(r.说明) + '</span>' : ''), evidence(r))));
      const people = new Map();
      fl.forEach(r => {
        [[r.相关人物编号, r.相关人物], [r.接收人物编号, r.接收人物]].forEach(([id, name]) => {
          if (name && !people.has(id || name)) people.set(id || name, { id, name });
        });
      });
      tabs.push(listTab('相关人物', Array.from(people.values()), p => chip('person', p.id, p.name), { kind: 'chips' }));
      tabs.push(chaptersTab(st.出场回目 || fl.map(r => r.回目), titles(chapters)));
    } else if (type === 'faction') {
      const mems = A(bd.成员记录);
      const uniq = new Map();
      mems.forEach(m => { const k = m.成员编号 || m.成员; if (k && !uniq.has(k)) uniq.set(k, m); });
      kv += '<span><b>势力类型：</b>' + E(bd.势力类型 || '—') + '</span><span><b>成员人数：</b>' + (st.成员人数 || uniq.size || 0) + ' 人</span>';
      // 构建时已按回目排好（无回目的人工归属排在最后），这里保持该顺序
      tabs.push(listTab('成员与职务记录', mems, r =>
        row(memberSrc(r) + pOr(r.成员编号, r.成员) + (r.职务 ? ' · ' + E(r.职务) : '') + (r.动作 ? ' · ' + small(E(r.动作)) : '') +
          (r.说明 ? '<span class="dt-desc"> — ' + E(r.说明) + '</span>' : ''), memberEvidence(r))));
      tabs.push(listTab('成员', Array.from(uniq.values()), m => chip('person', m.成员编号, m.成员), { kind: 'chips' }));
      tabs.push(listTab('势力关系', bd.势力关系, r =>
        row(pill(A(r.回目)) + chip('faction', r.对方势力编号, r.对方势力) + ' ' + E(r.关系), evidence(r))));
      tabs.push(chaptersTab(st.出场回目 || mems.map(r => r.回目), titles(chapters)));
    } else if (type === 'lore') {
      kv += '<span><b>典故分类：</b>' + E(bd.分类 || '—') + '</span>';
      tabs.push(listTab('释义与出处', bd.释义, x => row(pill(x.回目) + E(x.释义), evidence(x)), { sort: true }));
      tabs.push(listTab('关联条目', bd.关联条目, r => {
        if (r.人物编号) return chip('person', r.人物编号, '人物：' + r.名称);
        if (r.地点编号) return chip('place', r.地点编号, '地点：' + r.名称);
        if (r.器物编号) return chip('item', r.器物编号, '器物：' + r.名称);
        return '<span class="chip">' + E(r.名称) + '</span>';
      }, { kind: 'chips' }));
      tabs.push(chaptersTab(st.出场回目 || A(bd.释义).map(x => x.回目), titles(chapters)));
    }
    kv += statsHtml(st);
    const summary = '<div class="dt-book-title">《' + E(bd.书名 || book) + '》</div>' +
      '<div class="kv">' + kv + '</div>' + overridesHtml(D, type, bd) +
      (A(bd.别名).length ? line('别名', chips(bd.别名.map(aliasHtml))) : '');
    return { summary, tabs };
  }
  function pOr(id, name) { return name ? L('person', id, name) : '—'; }

  async function getJson(url) {
    const r = await siteFetch(url);
    if (!r.ok) throw new Error(url + ' ' + r.status);
    return r.json();
  }
  async function start(type) {
    const params = new URLSearchParams(location.search);
    const app = document.getElementById('app');
    const id = params.get('id');
    if (!id) { app.innerHTML = '<div class="card">缺少' + (type === 'person' ? '人物' : '词条') + '编号。</div>'; return; }
    if (type !== 'person' && !TYPE_CN[type]) { app.innerHTML = '<div class="card">未知的词条类型。</div>'; return; }
    const redirects = await getJson('data/redirects.json');
    if (redirects[id]) { location.replace(href(type, redirects[id]) + location.hash); return; }
    const res = await siteFetch('data/' + type + '/' + encodeURIComponent(id) + '.json');
    if (!res.ok) { app.innerHTML = '<div class="card">未找到' + (type === 'person' ? '人物 ' : '词条 ') + E(id) + '。</div>'; return; }
    const D = await res.json();
    document.title = D.显示名 + ' · ' + (type === 'person' ? '' : TYPE_CN[type] + ' · ') + '三国全书';
    const chapters = await getJson('data/chapters.json');
    const meta = await getJson('data/books.json');
    if (type === 'person') {
      const pp = await getJson('data/person_places.json');
      renderPerson(D, pp, chapters, meta);
    } else renderEntity(D, type, chapters, meta);
  }
  window.DetailPage = { start, setCompareRenderer(fn) { compareRenderer = typeof fn === 'function' ? fn : null; if (state) showTab(); } };
  window.DetailPage = { start };
})();
