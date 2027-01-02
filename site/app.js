const PAGE_SIZE = 48;

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function sourceBadge(src) {
  if (!src) return '';
  const cls = src.includes('人工') ? 'manual' : (src === 'AI' ? 'ai' : '');
  return '<span class="tag ' + cls + '">' + esc(src) + '</span>';
}
function avatarHtml(name, avatar, large) {
  const cls = large ? 'avatar avatar-lg' : 'avatar';
  if (avatar) {
    return '<div class="' + cls + '"><img src="' + siteUrl('media/avatars/' + esc(avatar)) + '" alt="' + esc(name) + '"></div>';
  }
  return '<div class="' + cls + '">' + esc((name || '?').slice(0, 1)) + '</div>';
}

async function initIndexPage() {
  const [idx, books] = await Promise.all([
    siteFetch('data/index.json').then(r => r.json()),
    siteFetch('data/books.json').then(r => r.json()),
  ]);
  const qEl = document.getElementById('q');
  const bookEl = document.getElementById('bookFilter');
  const scopeEl = document.getElementById('scopeFilter');
  const sortEl = document.getElementById('sortBy');
  const grid = document.getElementById('grid');
  const countInfo = document.getElementById('countInfo');
  const pageInfo = document.getElementById('pageInfo');
  const pagerNum = document.getElementById('pagerNum');
  const prevBtn = document.getElementById('prevBtn');
  const nextBtn = document.getElementById('nextBtn');

  let page = 1;
  let filtered = idx;

  function apply() {
    const q = qEl.value.trim().toLowerCase();
    const bk = bookEl.value;
    const sc = scopeEl.value;
    const sb = sortEl.value;

    filtered = idx.filter(r => {
      if (bk !== 'all' && !(r.books || []).includes(bk)) return false;
      if (sc === 'ch5' && r.ch < 5) return false;
      if (sc === 'ch10' && r.ch < 10) return false;
      if (sc === 'manual' && !r.avatar && !r.has_bio) return false;
      if (q) {
        const hit = r.name.toLowerCase().includes(q)
          || r.id.toLowerCase().includes(q)
          || (r.zi && r.zi.toLowerCase().includes(q))
          || (r.aliases || []).some(a => a.toLowerCase().includes(q));
        if (!hit) return false;
      }
      return true;
    });

    filtered.sort((a, b) => {
      if (q) {
        const aExact = a.name.toLowerCase() === q || a.id.toLowerCase() === q ? 0 : (a.aliases || []).some(x => x.toLowerCase() === q) ? 1 : 2;
        const bExact = b.name.toLowerCase() === q || b.id.toLowerCase() === q ? 0 : (b.aliases || []).some(x => x.toLowerCase() === q) ? 1 : 2;
        if (aExact !== bExact) return aExact - bExact;
      }
      if (sb === 'rels') return b.rels - a.rels || b.ch - a.ch;
      if (sb === 'id') return a.id.localeCompare(b.id);
      return b.ch - a.ch || b.rels - a.rels;
    });

    const maxPage = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
    if (page > maxPage) page = maxPage;
    const slice = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

    countInfo.textContent = '共收录 ' + idx.length + ' 位人物，当前显示 ' + filtered.length + ' 位';
    pageInfo.textContent = '第 ' + page + ' / ' + maxPage + ' 页';
    pagerNum.textContent = page + ' / ' + maxPage;
    prevBtn.disabled = page <= 1;
    nextBtn.disabled = page >= maxPage;

    if (!slice.length) {
      grid.innerHTML = '<div class="empty-note" style="grid-column:1/-1">没有符合条件的人物。</div>';
      return;
    }
    grid.innerHTML = slice.map(r => {
      const aliasStr = (r.aliases || []).slice(0, 5).join('、');
      const bookTags = (r.books || []).map(c => '<span class="tag book">' + esc(books[c]?.书名 || c) + '</span>').join('');
      return '<a class="card" href="person.html?id=' + esc(r.id) + '">'
        + avatarHtml(r.name, r.avatar, false)
        + '<div class="card-body">'
        + '<div class="card-top"><span class="card-name">' + esc(r.name) + (r.zi ? ' <small style="color:var(--muted);font-weight:400">字' + esc(r.zi) + '</small>' : '') + '</span><span class="card-id">' + esc(r.id) + '</span></div>'
        + '<div class="card-meta">出场 ' + r.ch + ' 回 · 关系 ' + r.rels + ' 人' + (r.first ? ' · ' + esc(r.first) : '') + '</div>'
        + (aliasStr ? '<div class="card-aliases" title="' + esc((r.aliases || []).join('、')) + '">别名：' + esc(aliasStr) + '</div>' : '')
        + '<div class="tags">' + bookTags + (r.has_bio ? '<span class="tag manual">有小传</span>' : '') + '</div>'
        + '</div></a>';
    }).join('');
  }

  [qEl, bookEl, scopeEl, sortEl].forEach(el => el.addEventListener('input', () => { page = 1; apply(); }));
  prevBtn.addEventListener('click', () => { if (page > 1) { page--; apply(); window.scrollTo(0, 0); } });
  nextBtn.addEventListener('click', () => { page++; apply(); window.scrollTo(0, 0); });
  apply();
}

async function initPersonPage() {
  const app = document.getElementById('personApp');
  const params = new URLSearchParams(location.search);
  let id = params.get('id') || 'P0001';
  const [books, redirects] = await Promise.all([
    siteFetch('data/books.json').then(r => r.json()),
    siteFetch('data/redirects.json').then(r => r.json()).catch(() => ({})),
  ]);
  if (redirects[id]) {
    id = redirects[id];
    history.replaceState(null, '', 'person.html?id=' + encodeURIComponent(id));
  }
  const res = await siteFetch('data/person/' + encodeURIComponent(id) + '.json');
  if (!res.ok) {
    app.innerHTML = '<div class="empty-note">未找到编号为 ' + esc(id) + ' 的人物。<a href="index.html">返回人物志</a></div>';
    return;
  }
  const p = await res.json();
  document.title = p.显示名 + ' · 三国全书 V2';

  const cf = p.自定义字段 || {};
  const bookKeys = Object.keys(p.分书资料 || {});
  let activeTab = bookKeys.find(k => p.分书资料[k].状态 === '已对应') || bookKeys[0];

  function render() {
    const tabBtns = bookKeys.map(k => {
      const b = p.分书资料[k];
      const lbl = (b.书名 || k) + (b.状态 && b.状态 !== '已对应' ? '（' + b.状态 + '）' : '');
      return '<button class="tab-btn ' + (activeTab === k ? 'active' : '') + '" data-tab="' + esc(k) + '">' + esc(lbl) + '</button>';
    }).join('') + '<button class="tab-btn ' + (activeTab === '_compare' ? 'active' : '') + '" data-tab="_compare">演义 vs 正史</button>';

    let tabBody = '';
    if (activeTab === '_compare') {
      tabBody = '<div class="panel"><h2>演义 vs 正史对照</h2><div class="empty-note">《三国志》尚未导入。导入正史后，这里将按外貌、关系、主要事件并排对照两书说法，并保留各自出处。</div></div>';
    } else {
      const b = p.分书资料[activeTab];
      if (b.状态 !== '已对应') {
        tabBody = '<div class="panel"><h2>' + esc(b.书名) + '</h2><div class="empty-note">当前状态：<strong>' + esc(b.状态) + '</strong>。</div></div>';
      } else {
        const st = b.统计 || {};
        const src = b.字段来源 || {};
        const rels = b.人物关系 || [];
        const exps = b.经历事件 || [];
        const apps = b.外貌描写 || [];
        const items = b.相关器物 || [];
        const bBio = (b.自定义字段 || {}).人物小传;

        tabBody = ''
          + (bBio ? '<div class="panel"><h2>' + esc(b.书名) + ' · 分书小传 ' + sourceBadge('人工') + '</h2><div class="bio-box">' + esc(bBio) + '</div></div>' : '')
          + '<div class="panel"><h2>出场统计 ' + sourceBadge(src.统计) + '</h2><div class="stat-grid">'
          + '<div class="stat-box"><div class="num">' + esc(st.出场章数 ?? 0) + ' 回</div><div class="lbl">出场回数</div></div>'
          + '<div class="stat-box"><div class="num">' + esc(st.首次出场?.回目 || '—') + '</div><div class="lbl">首次出场</div></div>'
          + '<div class="stat-box"><div class="num">' + esc(st.最后出场?.回目 || '—') + '</div><div class="lbl">最后出场</div></div>'
          + '<div class="stat-box"><div class="num">' + esc(st.关系人数 ?? rels.length) + ' 人</div><div class="lbl">关系人数</div></div>'
          + '</div></div>'
          + '<div class="panel"><h2>别名 / 称呼 ' + sourceBadge(src.别名) + '</h2>'
          + ((b.别名 && b.别名.length)
            ? '<div class="alias-list">' + b.别名.map(a => '<span class="alias-chip">' + esc(a) + '</span>').join('') + '</div>'
            : '<div class="bio-empty">无其他固定别名</div>')
          + '</div>'
          + (apps.length ? '<div class="panel"><h2>外貌描写 ' + sourceBadge(src.外貌描写) + '</h2><ul class="item-list">'
            + apps.map(a => '<li>' + esc(a.原文描写) + '<span class="cite">（' + esc(b.书名) + ' ' + esc((a.回目 || []).join('、')) + '）</span></li>').join('')
            + '</ul></div>' : '')
          + '<div class="panel"><h2>人物关系（' + rels.length + '） ' + sourceBadge(src.人物关系) + '</h2>'
          + (rels.length ? '<div class="filter-inline"><input id="relSearch" placeholder="筛选关系对象或关系类型…"></div><ul class="item-list" id="relList">'
            + rels.map(r => {
              const link = r.对方编号 ? '<a href="person.html?id=' + esc(r.对方编号) + '"><strong>' + esc(r.对方) + '</strong></a>' : '<strong>' + esc(r.对方) + '</strong>';
              const stages = (r.阶段 || []).map(s => {
                const evs = (Array.isArray(s.原文依据) ? s.原文依据 : (s.原文依据 ? [s.原文依据] : [])).map(e => '<div>「' + esc(e) + '」</div>').join('');
                const chs = (s.回目 || []).slice(0, 6).join('、') + ((s.回目 || []).length > 6 ? ' 等 ' + s.回目.length + ' 回' : '');
                return '<span>' + esc(s.关系) + '</span><span class="cite">（' + esc(b.书名) + ' ' + esc(chs) + '）</span>'
                  + (evs ? '<details class="ev"><summary>查看原文依据</summary>' + evs + '</details>' : '');
              }).join('<div style="height:4px"></div>');
              return '<li data-k="' + esc((r.对方 + ' ' + (r.阶段 || []).map(s => s.关系).join(' ')).toLowerCase()) + '">' + link + ' · ' + stages + '</li>';
            }).join('') + '</ul>' : '<div class="bio-empty">暂无关系记录</div>')
          + '</div>'
          + '<div class="panel"><h2>经历事件（' + exps.length + '） ' + sourceBadge(src.经历事件) + '</h2>'
          + (exps.length ? '<ul class="item-list">'
            + exps.map(e => '<li><strong>' + esc(e.回目) + '</strong> · ' + esc(e.事件)
              + (e.地点 ? '<span class="cite">[' + esc(e.地点) + ']</span>' : '')
              + '<span class="cite">（' + esc(b.书名) + ' ' + esc(e.回目) + '）</span>'
              + (e.原文依据 ? '<details class="ev"><summary>查看原文依据</summary>「' + esc(e.原文依据) + '」</details>' : '')
              + '</li>').join('') + '</ul>' : '<div class="bio-empty">暂无事件记录</div>')
          + '</div>'
          + (items.length ? '<div class="panel"><h2>相关器物（' + items.length + '） ' + sourceBadge(src.相关器物) + '</h2><ul class="item-list">'
            + items.map(it => '<li><strong>' + esc(it.器物) + '</strong>（' + esc(it.类型 || '器物') + ' · ' + esc(it.动作 || '') + '）' + esc(it.说明 || '')
              + '<span class="cite">（' + esc(b.书名) + ' ' + esc(it.回目) + '）</span></li>').join('')
            + '</ul></div>' : '');
      }
    }

    const mergedNote = (p.合并来源 && p.合并来源.length)
      ? '<div class="kv-row"><span>已合并原条目：' + p.合并来源.map(m => esc(m.原AI名) + ' (' + esc(m.id) + ')').join('、') + '</span></div>'
      : '';

    app.innerHTML = ''
      + '<div class="crumb"><a href="index.html">← 返回人物志</a></div>'
      + '<section class="profile-head">'
      + avatarHtml(p.显示名, cf.头像, true)
      + '<div style="flex:1;min-width:0">'
      + '<div class="profile-title"><h1>' + esc(p.显示名) + '</h1><span class="card-id">' + esc(p.id) + '</span>' + sourceBadge(p.字段来源?.显示名) + '</div>'
      + '<div class="kv-row">'
      + '<span>表字：<strong>' + esc(cf.字 || '待填') + '</strong></span>'
      + '<span>籍贯：<strong>' + esc(cf.籍贯 || '待填') + '</strong></span>'
      + '</div>'
      + mergedNote
      + (cf.人物小传 ? '<div class="bio-box">' + esc(cf.人物小传) + '</div>' : '<div class="bio-empty">人物小传：待人工补充</div>')
      + '</div></section>'
      + '<div class="tabs">' + tabBtns + '</div>'
      + tabBody;

    app.querySelectorAll('.tab-btn').forEach(btn => {
      btn.addEventListener('click', () => { activeTab = btn.dataset.tab; render(); });
    });
    const relInput = document.getElementById('relSearch');
    if (relInput) {
      relInput.addEventListener('input', () => {
        const kw = relInput.value.trim().toLowerCase();
        document.querySelectorAll('#relList li').forEach(li => {
          li.style.display = !kw || li.dataset.k.includes(kw) ? '' : 'none';
        });
      });
    }
  }
  render();
}

async function initFieldsPage() {
  const app = document.getElementById('fieldsApp');
  const fields = await siteFetch('data/fields.json').then(r => r.json());
  const sections = ['通用', '人物', '自定义字段'];
  app.innerHTML = '<div class="hero"><h1>字段字典说明</h1><p>本页面直接读取 fields.yaml，与本地编辑器共用同一份定义。</p></div>'
    + sections.map(sec => {
      const rows = (fields[sec] || []).map(f =>
        '<tr><td><strong>' + esc(f.中文名) + '</strong><br><small style="color:var(--muted)">' + esc(f.字段) + '</small></td>'
        + '<td>' + esc(f.范围 || '—') + (f.可另设分书内容 === '是' ? '<br><small style="color:var(--muted)">可另设分书内容</small>' : '') + '</td>'
        + '<td>' + esc(f.类型) + '</td>'
        + '<td>' + sourceBadge(f.来源) + '</td>'
        + '<td>' + esc(f.含义) + (f.示例 ? '<br><small style="color:var(--muted)">示例：' + esc(f.示例) + '</small>' : '') + '</td></tr>'
      ).join('');
      return '<div class="panel"><h2>' + esc(sec) + '</h2><table class="tbl"><thead><tr><th>字段</th><th>范围</th><th>类型</th><th>来源</th><th>含义与示例</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
    }).join('');
}
