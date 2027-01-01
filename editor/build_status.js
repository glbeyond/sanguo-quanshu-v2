/* 顶部网站更新状态 */
(function () {
  const badge = document.getElementById('buildStatus');
  let latest = null, timer = null, seq = 0, wasBusy = false, manual = false;

  function render(s) {
    if (!s || !s.state) return;
    latest = s;
    if (s.state === 'pending' || s.state === 'building') {
      wasBusy = true;
      badge.dataset.state = 'updating';
      badge.textContent = '网站更新中…';
      badge.title = s.state === 'pending' ? '修改已保存，即将在后台更新网站。' : '正在后台更新网站，可以继续编辑。';
    } else if (s.error) {
      wasBusy = false;
      badge.dataset.state = 'error';
      badge.textContent = '上次更新失败（查看原因）';
      badge.title = s.error;
    } else {
      badge.dataset.state = 'idle';
      badge.textContent = '网站已是最新';
      const t = s.last_finished ? new Date(s.last_finished).toLocaleTimeString('zh-CN', {hour12:false}) : '';
      badge.title = t ? '上次更新：' + t + '，耗时 ' + s.duration + ' 秒' : '网站已是最新';
      if (wasBusy) {
        wasBusy = false;
        if (manual) {
          manual = false;
          setStatus('全量建站完成（耗时 ' + s.duration + 's）');
        }
        window.dispatchEvent(new CustomEvent('site-build-finished'));
        if (TYPES.some(([k]) => k === curType) && curType !== 'queue' && curType !== 'sgz_review') {
          const t0 = curType;
          fetch('/api/entities/' + t0).then(r => r.json()).then(rows => {
            if (curType === t0 && Array.isArray(rows)) { ALL = rows; renderList(); }
          }).catch(() => {});
        }
      }
    }
    const detail = document.getElementById('buildErrorDetail');
    if (detail) detail.textContent = s.error ? (s.error_detail || s.error) : '网站已经重新更新成功。';
    if (s.error && s.state === 'idle' && manual) {
      manual = false;
      setStatus('网站更新失败，请点击顶部状态查看原因。');
    }
  }

  async function poll() {
    clearTimeout(timer);
    const n = ++seq;
    try {
      const r = await fetch('/api/build_status', {cache:'no-store'});
      if (r.ok) {
        const s = await r.json();
        if (n === seq) render(s);
      }
    } catch (e) {
      if (n === seq) {
        badge.dataset.state = 'error';
        badge.textContent = '无法连接编辑台';
        badge.title = '请确认编辑台窗口仍在运行。';
      }
    }
    if (n === seq) {
      const busy = latest && latest.state !== 'idle';
      timer = setTimeout(poll, busy ? 700 : 2500);
    }
  }

  window.buildQueued = function (b, isManual) {
    if (isManual) manual = true;
    if (b && b.queued) {
      // 忽略保存前发出的旧状态响应。
      ++seq;
      render(Object.assign({}, latest || {}, {state:'pending'}));
      poll();
    }
  };

  badge.addEventListener('click', function () {
    if (!latest || (!latest.error && badge.dataset.state !== 'error')) return;
    const old = document.getElementById('buildErrorModal');
    if (old) old.remove();
    const d = document.createElement('div');
    d.id = 'buildErrorModal';
    d.className = 'build-error-overlay';
    d.innerHTML = '<div class="build-error-dialog" role="dialog" aria-modal="true" aria-label="网站更新失败原因">' +
      '<h3>上次网站更新失败</h3><p>你的修改已经保存在本地编辑台。处理后可以重新生成网站。</p>' +
      '<pre id="buildErrorDetail"></pre><div style="display:flex;justify-content:flex-end;gap:8px">' +
      '<button class="btn light" id="buildErrorClose">关闭</button>' +
      '<button class="btn ok" id="buildErrorRetry">重新生成网站</button></div></div>';
    document.body.appendChild(d);
    document.getElementById('buildErrorDetail').textContent = latest.error_detail || latest.error || badge.title;
    d.querySelector('#buildErrorClose').onclick = () => d.remove();
    d.querySelector('#buildErrorRetry').onclick = () => { d.remove(); rebuildNow(); };
    d.addEventListener('click', e => { if (e.target === d) d.remove(); });
  });

  const origFetch = window.fetch;
  window.fetch = function (input, opts) {
    const promise = origFetch.apply(this, arguments);
    try {
      const method = (opts && opts.method || 'GET').toUpperCase();
      const url = typeof input === 'string' ? input : (input && input.url) || '';
      if (method === 'POST' && url.startsWith('/api/') && !url.startsWith('/api/publish/')) {
        promise.then(r => {
          r.clone().json().then(j => {
            if (j && j.build && j.build.queued) window.buildQueued(j.build, url === '/api/rebuild');
          }).catch(() => {});
        }).catch(() => {});
      }
    } catch (e) {}
    return promise;
  };
  poll();
})();
