// 全站统一导航、页脚与跨类型即时搜索（宣纸朱砂）
// 发布后自动读取最新内容：每次打开页面先获取不缓存的 version.json。
(function () {
  const nativeFetch = window.fetch.bind(window);
  let version = '';
  let fallback = false;

  function pendingImages() {
    document.querySelectorAll('img[data-site-src]').forEach(img => {
      const src = img.getAttribute('data-site-src');
      img.removeAttribute('data-site-src');
      img.setAttribute('src', window.siteUrl(src));
    });
  }

  const ready = (async () => {
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), 5000) : null;
    try {
      const options = { cache: 'no-store' };
      if (controller) options.signal = controller.signal;
      const r = await nativeFetch('version.json', options);
      if (!r.ok) throw new Error('version.json ' + r.status);
      const doc = await r.json();
      if (!doc || typeof doc.v !== 'string' || !/^[A-Za-z0-9_-]+$/.test(doc.v)) {
        throw new Error('version.json 格式错误');
      }
      version = doc.v;
    } catch (e) {
      fallback = true;
      version = 't' + Math.floor(Date.now() / 60000).toString(36);
    } finally {
      if (timer) clearTimeout(timer);
    }
  })();

  window.siteUrl = function (url) {
    if (!url || !version) return url;
    url = String(url);
    if (/^(?:[a-z][a-z0-9+.-]*:|\/\/|\/)/i.test(url)) return url;
    const hashAt = url.indexOf('#');
    const base = hashAt < 0 ? url : url.slice(0, hashAt);
    const hash = hashAt < 0 ? '' : url.slice(hashAt);
    return base + (base.includes('?') ? '&' : '?') + 'v=' + encodeURIComponent(version) + hash;
  };

  window.siteFetch = async function (url, options) {
    await ready;
    const opts = fallback ? Object.assign({ cache: 'no-cache' }, options || {}) : options;
    return nativeFetch(window.siteUrl(url), opts);
  };

  window.siteImageAttr = function (url) {
    if (!url) return '';
    if (version) return 'src="' + window.siteUrl(url) + '"';
    return 'data-site-src="' + url + '"';
  };

  ready.then(() => {
    pendingImages();
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', pendingImages, { once: true });
    }
  });

  // 从浏览器后退缓存恢复页面时，若期间发布过新版本，则重新加载。
  window.addEventListener('pageshow', async event => {
    if (!event.persisted) return;
    try {
      const r = await nativeFetch('version.json', { cache: 'no-store' });
      if (r.ok) {
        const doc = await r.json();
        if (doc && typeof doc.v === 'string' && doc.v && doc.v !== version) location.reload();
      }
    } catch (e) { /* 保留当前页面 */ }
  });
})();

(function () {
  const LINKS = [
    ['person', '人物', 'persons.html'],
    ['place', '地点', 'list.html?type=place'],
    ['event', '事件', 'list.html?type=event'],
    ['item', '器物', 'list.html?type=item'],
    ['faction', '势力', 'list.html?type=faction'],
    ['lore', '典故', 'list.html?type=lore'],
    ['graph', '关系图', 'graph.html'],
    ['timeline', '时间线', 'timeline.html'],
    ['campaigns', '战役', 'campaigns.html'],
    ['map', '地图', 'map.html'],
    ['chapter', '回目/卷目', 'chapters.html'],
    ['fields', '字段说明', 'fields.html'],
  ];
  const TYPE_CN = { person: '人物', place: '地点', event: '事件', item: '器物', faction: '势力', lore: '典故' };
  const SEARCH_SVG = '<svg class="gsearch-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><line x1="20" y1="20" x2="16.2" y2="16.2"/></svg>';

  window.renderTopbar = function (activeKey) {
    const hdr = document.querySelector('header.topbar');
    if (!hdr) return;
    hdr.innerHTML =
      '<div class="topbar-inner">' +
        '<a class="brand" href="index.html">三国全书<img class="brand-seal" ' + window.siteImageAttr('assets/seal-quan.webp') + ' alt="全" width="22" height="22"></a>' +
        '<nav aria-label="主导航">' + LINKS.map(([k, lbl, href]) =>
          '<a href="' + href + '" class="' + (k === activeKey ? 'active' : '') + '">' + lbl + '</a>'
        ).join('') + '</nav>' +
        '<div class="gsearch">' + SEARCH_SVG +
          '<input id="gsearchIn" type="search" placeholder="全站搜索..." autocomplete="off" aria-label="全站搜索">' +
          '<div id="gsearchDd" class="gsearch-dd"></div>' +
        '</div>' +
      '</div>';

    let cache = null;
    const inp = document.getElementById('gsearchIn');
    const dd = document.getElementById('gsearchDd');
    async function ensureData() {
      if (!cache) cache = await (await siteFetch('data/search_all.json')).json();
      return cache;
    }
    function entityHref(t, id) {
      return t === 'person' ? 'person.html?id=' + id : 'entity.html?type=' + t + '&id=' + id;
    }
    function esc(s) { return String(s || '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
    inp.addEventListener('input', async () => {
      const q = inp.value.trim().toLowerCase();
      if (!q) { dd.classList.remove('open'); dd.innerHTML = ''; return; }
      const data = await ensureData();
      const hits = [];
      for (const r of data) {
        if (r.n.toLowerCase().includes(q) || r.id.toLowerCase() === q || (r.a && r.a.some(x => x.toLowerCase().includes(q)))) {
          hits.push(r);
          if (hits.length >= 24) break;
        }
      }
      dd.innerHTML = hits.length ? hits.map(r =>
        '<a class="gsearch-item" href="' + entityHref(r.t, r.id) + '">' +
        '<span class="gt">' + (TYPE_CN[r.t] || r.t) + '</span><span>' + esc(r.n) + '</span><span class="gm">' + esc(r.m || '') + '</span></a>'
      ).join('') : '<div style="padding:12px;color:#746C60;font-size:13px">未找到匹配词条</div>';
      dd.classList.add('open');
    });
    document.addEventListener('click', e => { if (!hdr.contains(e.target)) dd.classList.remove('open'); });

    // Auto-append classical footer if not already present
    if (!document.querySelector('footer.site-footer')) {
      const ft = document.createElement('footer');
      ft.className = 'site-footer';
      ft.innerHTML = '<div class="site-footer-inner">三国全书　以《三国演义》为纲，《三国志》导入后并列校注。</div>';
      document.body.appendChild(ft);
    }
  };

  window.escHtml = function (s) {
    return String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  };
  window.huiLink = function (hui) {
    if (!hui) return '';
    const m = String(hui).match(/第(d+)回/);
    if (!m) return escHtml(hui);
    return '<a href="chapter.html?num=' + parseInt(m[1], 10) + '">' + escHtml(hui) + '</a>';
  };
  window.REL_COLORS = {
    '亲属': '#8E2B23',
    '君臣': '#8F6A2E',
    '同僚': '#2C4C78',
    '同盟': '#2C683C',
    '敌对': '#5E231D',
    '师徒': '#6B4E71',
    '其他': '#746C60',
  };
})();
