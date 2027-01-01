// 三国全书 V2 离线历史地理舆图（宣纸朱砂版，完全离线，零外部请求）
(function () {
  const E = s => (typeof escHtml === 'function' ? escHtml(s) : String(s ?? '').replace(/[&<>"]/g, c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;' }[c])));
  const FACTION_COLOR = { wei: '#2C4C78', shu: '#2C683C', wu: '#783828', '': '#7A6F62' };
  const FACTION_NAME = { wei: '曹魏', shu: '蜀汉', wu: '东吴', '': '其他' };
  const CONF_LABEL = {
    high: ['高可信', 'ok', '依据历史地名词表核定的 WGS84 坐标'],
    medium: ['中可信', 'mid', '历史区域中心或城内名胜位置'],
    low: ['待核', 'low', '近似坐标，尚未核实，可能存在偏差'],
    none: ['未定位', 'none', '泛称、营寨或虚构地点'],
  };
  const MAJOR_CAPITALS = new Set(['洛阳', '许昌', '成都', '建业', '长安', '邺郡', '襄阳', '荆州', '汉中', '寿春', '徐州']);
  const QUICK_PERSONS = ['诸葛亮', '刘备', '曹操', '关羽', '孙权', '赵云', '周瑜', '吕布', '司马懿'];

  const state = {
    book: 'yanyi',
    chMin: 1,
    chMax: 120,
    zhouFilter: '',
    showZhou: true,
    showSanguo: false,
    showLow: true,
    selectedPlaceId: null,
    activePerson: null,      // { id, name, stops: [...] }
    activeCampaign: null,    // campaign object
    drawerMode: null,        // 'place' | 'person' | 'campaign' | 'unplotted'
    drawerTab: 'events',
    zoomK: 1,
    playTimer: null,
    playStep: 0,
  };

  let GEO_BASE, GEO_ZHOU, GEO_SANGUO, MAP_DOC, CAMPAIGNS, PERSON_PLACES, PERSON_INDEX;
  let svg, rootG, proj, pathGen, zoomBehavior, stageW = 1000, stageH = 680;
  let gLand, gZhou, gSanguo, gRivers, gRoutes, gMarkers, gLabels;
  let nodeById = new Map();
  let resizeWatcher = null;

  function activeBookData() {
    return (MAP_DOC && MAP_DOC.books && MAP_DOC.books[state.book]) || { nodes: [], unplotted: [] };
  }

  function filteredEvents(nd) {
    return (nd.events || []).filter(e => e.ch >= state.chMin && e.ch <= state.chMax);
  }

  function nodeVisibleInRange(nd) {
    if (state.zhouFilter && nd.zhou !== state.zhouFilter) return false;
    const maxCh = state.book === 'sanguozhi' ? 65 : 120;
    if (state.chMin === 1 && state.chMax >= maxCh) return true;
    if (nd.chs && nd.chs.length) {
      return nd.chs.some(c => c >= state.chMin && c <= state.chMax);
    }
    return filteredEvents(nd).length > 0;
  }

  function markerRadius(evCount, isCap) {
    const base = evCount > 0 ? (2.6 + Math.sqrt(evCount) * 0.82) : 2.4;
    return Math.min(isCap ? 10.5 : 9.2, Math.max(isCap ? 4.8 : 2.4, base));
  }

  function pointRadius(d, k) {
    const base = markerRadius(d.activeEv, MAJOR_CAPITALS.has(d.nd.name));
    const r = d.nd.conf === 'low' ? Math.min(4.0, Math.max(2.0, base * 0.62)) : base;
    return r / Math.pow(k, 0.55);
  }

  function styleMarkers() {
    const k = state.zoomK;
    const invK = 1 / Math.pow(k, 0.55);
    gMarkers.selectAll('circle.pn-dot')
      .attr('r', d => pointRadius(d, k))
      .attr('fill', d => d.nd.conf === 'low' ? 'rgba(251,248,241,0.25)' :
        ((d.nd.id === state.selectedPlaceId || d.inRoute) ? '#8E2B23' : (FACTION_COLOR[d.nd.faction] || FACTION_COLOR[''])))
      .attr('stroke', d => d.nd.conf === 'low' ?
        ((d.nd.id === state.selectedPlaceId || d.inRoute) ? '#8E2B23' : (FACTION_COLOR[d.nd.faction] || FACTION_COLOR[''])) : '#FBF8F1')
      .attr('stroke-width', d => (d.nd.conf === 'low' ? 1.05 : 1.2) * invK)
      .attr('stroke-dasharray', d => d.nd.conf === 'low' ? (1.8 * invK) + ' ' + (1.2 * invK) : null);
    gMarkers.selectAll('circle.pn-ring')
      .attr('r', d => {
        const r = pointRadius(d, k);
        return d.nd.id === state.selectedPlaceId ? r + 4.5 * invK :
          (MAJOR_CAPITALS.has(d.nd.name) && d.nd.conf !== 'low' ? r + 2.4 * invK : 0);
      })
      .attr('fill', 'none')
      .attr('stroke', d => d.nd.id === state.selectedPlaceId ? '#8E2B23' : 'rgba(43,38,34,0.32)')
      .attr('stroke-width', d => (d.nd.id === state.selectedPlaceId ? 1.6 : 0.8) * invK);
  }

  // --- Init & Data Load ---
  async function init() {
    try {
      const [base, zhou, sanguo, mapDoc, camps, pp, pidx] = await Promise.all([
        siteFetch('geo/china_base.json').then(r => r.json()),
        siteFetch('geo/zhou_13.json').then(r => r.json()),
        siteFetch('geo/sanguo_262.json').then(r => r.json()),
        siteFetch('data/map.json').then(r => r.json()),
        siteFetch('data/campaigns.json').then(r => r.json()),
        siteFetch('data/person_places.json').then(r => r.json()),
        siteFetch('data/index_person.json').then(r => r.json()),
      ]);
      GEO_BASE = base; GEO_ZHOU = zhou; GEO_SANGUO = sanguo;
      MAP_DOC = mapDoc; CAMPAIGNS = camps; PERSON_PLACES = pp; PERSON_INDEX = pidx;
      rebuildNodeIndex();
      setupControls();
      setupSvg();
      renderBaseMap();
      renderDynamic();
      applyUrlParams();
    } catch (err) {
      console.error('Map init error:', err);
      document.getElementById('mapStatsText').textContent = '底图数据加载失败：' + err.message;
    }
  }

  function rebuildNodeIndex() {
    nodeById = new Map();
    const bd = activeBookData();
    for (const nd of bd.nodes) nodeById.set(nd.id, nd);
    document.getElementById('unplottedCnt').textContent = String((bd.unplotted || []).length);
  }

  function setupSvg() {
    const stage = document.getElementById('mapStage');
    stageW = Math.max(1, stage.clientWidth || 1000);
    stageH = Math.max(1, stage.clientHeight || 680);

    svg = d3.select('#mapSvg').attr('viewBox', `0 0 ${stageW} ${stageH}`).attr('preserveAspectRatio', 'xMidYMid meet').attr('width', null).attr('height', null);
    svg.selectAll('*').remove();

    const defs = svg.append('defs');
    // Subtle paper-sea radial wash
    const seaGrad = defs.append('radialGradient').attr('id', 'seaWash').attr('cx', '50%').attr('cy', '48%').attr('r', '65%');
    seaGrad.append('stop').attr('offset', '0%').attr('stop-color', '#ECE7DC');
    seaGrad.append('stop').attr('offset', '100%').attr('stop-color', '#DFD9CA');

    // Arrowhead for routes
    defs.append('marker')
      .attr('id', 'routeArrow').attr('viewBox', '0 -4 8 8').attr('refX', 6).attr('refY', 0)
      .attr('markerWidth', 5.5).attr('markerHeight', 5.5).attr('orient', 'auto')
      .append('path').attr('d', 'M0,-3.5L7,0L0,3.5Z').attr('fill', '#8E2B23');

    // Background sea rect
    svg.append('rect').attr('x', -stageW).attr('y', -stageH).attr('width', stageW * 3).attr('height', stageH * 3).attr('fill', 'url(#seaWash)');

    // Projection centered on Han/Three Kingdoms heartland (108.5E, 33.0N)
    const scale = Math.min(stageW * 1.48, stageH * 1.92);
    proj = d3.geoConicEqualArea()
      .parallels([25, 42])
      .rotate([-108.5, 0])
      .center([0.5, 32.8])
      .scale(scale)
      .translate([stageW * 0.49, stageH * 0.51]);
    pathGen = d3.geoPath().projection(proj);

    // Clip path of exact China landmass so 东汉十三州 & 三国鼎立 hug the real coastline!
    const clip = defs.append('clipPath').attr('id', 'chinaClip');
    clip.selectAll('path').data(GEO_BASE.china.features).join('path').attr('d', pathGen);

    rootG = svg.append('g').attr('class', 'map-root');
    gLand = rootG.append('g').attr('class', 'layer-land');
    gZhou = rootG.append('g').attr('class', 'layer-zhou');
    gSanguo = rootG.append('g').attr('class', 'layer-sanguo');
    gRivers = rootG.append('g').attr('class', 'layer-rivers');
    gRoutes = rootG.append('g').attr('class', 'layer-routes');
    gMarkers = rootG.append('g').attr('class', 'layer-markers');
    gLabels = rootG.append('g').attr('class', 'layer-labels');

    zoomBehavior = d3.zoom()
      .scaleExtent([0.85, 10])
      .on('zoom', (ev) => {
        state.zoomK = ev.transform.k;
        rootG.attr('transform', ev.transform);
        updateZoomDependentStyles();
      });
    svg.call(zoomBehavior);

    // Click empty map to clear tooltip/deselect if needed
    svg.on('click', (ev) => {
      if (ev.target === svg.node() || ev.target.tagName === 'rect') {
        hideTooltip();
      }
    });

    if (!resizeWatcher) {
      let timer = null;
      const onResize = () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          const nw = stage.clientWidth, nh = stage.clientHeight;
          if (nw < 10 || nh < 10 || (nw === stageW && nh === stageH)) return;
          const old = d3.zoomTransform(svg.node());
          const center = proj.invert([(stageW / 2 - old.x) / old.k, (stageH / 2 - old.y) / old.k]);
          svg.interrupt();
          rootG.interrupt();
          hideTooltip();
          svg.call(zoomBehavior.transform, d3.zoomIdentity);
          state.zoomK = 1;
          setupSvg();
          renderBaseMap();
          if (old.k > 1.01 && center) {
            const pt = proj(center);
            const t = d3.zoomIdentity.translate(stageW / 2 - pt[0] * old.k, stageH / 2 - pt[1] * old.k).scale(old.k);
            svg.call(zoomBehavior.transform, t);
          } else {
            svg.call(zoomBehavior.transform, d3.zoomIdentity);
          }
          renderDynamic();
        }, 100);
      };
      if (window.ResizeObserver) {
        resizeWatcher = new ResizeObserver(onResize);
        resizeWatcher.observe(stage);
      } else {
        resizeWatcher = true;
        window.addEventListener('resize', onResize);
      }
    }
  }

  function renderBaseMap() {
    // Faint 5-degree graticule
    const grat = d3.geoGraticule().step([5, 5]).extent([[70, 15], [142, 54]]);
    gLand.append('path').datum(grat()).attr('d', pathGen)
      .attr('fill', 'none').attr('stroke', 'rgba(43,38,34,0.045)').attr('stroke-width', 0.6);

    // Neighboring landmass
    gLand.selectAll('path.neighbor')
      .data(GEO_BASE.neighbors.features).join('path').attr('class', 'neighbor')
      .attr('d', pathGen).attr('fill', '#ECE6D8').attr('stroke', '#D4C9B4').attr('stroke-width', 0.7);

    // Coastal outer ink-wash halo for China
    gLand.selectAll('path.china-halo')
      .data(GEO_BASE.china.features).join('path').attr('class', 'china-halo')
      .attr('d', pathGen).attr('fill', 'none').attr('stroke', 'rgba(130,118,98,0.22)').attr('stroke-width', 4);

    // China landmass in warm Xuanzhi parchment
    gLand.selectAll('path.china')
      .data(GEO_BASE.china.features).join('path').attr('class', 'china')
      .attr('d', pathGen).attr('fill', '#F6F0E4').attr('stroke', '#8A7E6B').attr('stroke-width', 0.95);

    // 东汉十三州 layer (clipped to China landmass)
    const zhouClipped = gZhou.append('g').attr('clip-path', 'url(#chinaClip)');
    const zhouTints = ['#EFE8D8', '#F4EEE0', '#ECE4D3', '#F5EFE2', '#EDE6D6'];
    zhouClipped.selectAll('path.zhou-poly')
      .data(GEO_ZHOU.features).join('path').attr('class', 'zhou-poly')
      .attr('d', pathGen)
      .attr('fill', (_, i) => zhouTints[i % zhouTints.length])
      .attr('fill-opacity', 0.45)
      .attr('stroke', '#9C8D75').attr('stroke-width', 0.85).attr('stroke-dasharray', '4 3');

    gZhou.selectAll('text.zhou-label')
      .data(GEO_ZHOU.features).join('text').attr('class', 'zhou-label')
      .attr('transform', d => {
        const pt = proj(d.properties.label);
        return pt ? `translate(${pt[0]},${pt[1]})` : '';
      })
      .attr('text-anchor', 'middle').attr('dy', '0.35em')
      .text(d => d.properties.name);

    // 三国鼎立 (262年) layer (clipped to China landmass)
    const sgClipped = gSanguo.append('g').attr('clip-path', 'url(#chinaClip)');
    sgClipped.selectAll('path.sanguo-poly')
      .data(GEO_SANGUO.features).join('path').attr('class', 'sanguo-poly')
      .attr('d', pathGen)
      .attr('fill', d => d.properties.color).attr('fill-opacity', 0.16)
      .attr('stroke', d => d.properties.color).attr('stroke-opacity', 0.55)
      .attr('stroke-width', 1.4).attr('stroke-dasharray', '6 3');

    gSanguo.selectAll('text.sanguo-label')
      .data(GEO_SANGUO.features).join('text').attr('class', 'sanguo-label')
      .attr('transform', d => {
        const pt = proj(d.properties.label);
        return pt ? `translate(${pt[0]},${pt[1]})` : '';
      })
      .attr('text-anchor', 'middle').attr('dy', '0.35em')
      .attr('fill', d => d.properties.color)
      .text(d => d.properties.name);

    // Rivers & Lakes (clipped to China)
    const rivClipped = gRivers.append('g').attr('clip-path', 'url(#chinaClip)');
    rivClipped.selectAll('path.river')
      .data(GEO_BASE.rivers.features).join('path').attr('class', 'river')
      .attr('d', pathGen).attr('fill', 'none')
      .attr('stroke', d => d.properties.rank === 1 ? '#6A8496' : (d.properties.rank === 2 ? '#8BA3B2' : '#A8BBC6'))
      .attr('stroke-width', d => d.properties.rank === 1 ? 1.65 : (d.properties.rank === 2 ? 1.05 : 0.65))
      .attr('stroke-linecap', 'round').attr('stroke-linejoin', 'round')
      .attr('opacity', d => d.properties.rank === 1 ? 0.85 : 0.65);

    rivClipped.selectAll('path.lake')
      .data(GEO_BASE.lakes.features).join('path').attr('class', 'lake')
      .attr('d', pathGen).attr('fill', '#C7D6DE').attr('stroke', '#87A0AE').attr('stroke-width', 0.5).attr('opacity', 0.85);

    // Subtle major river labels
    const riverMarks = [
      ['黄河', [111.5, 35.4]], ['长江', [115.4, 30.1]],
      ['汉水', [110.2, 32.6]], ['淮河', [116.4, 32.7]], ['渭水', [108.3, 34.45]],
    ];
    gRivers.selectAll('text.river-label')
      .data(riverMarks).join('text').attr('class', 'river-label')
      .attr('transform', d => { const p = proj(d[1]); return p ? `translate(${p[0]},${p[1]})` : ''; })
      .attr('text-anchor', 'middle').text(d => d[0]);

    gZhou.style('display', state.showZhou ? null : 'none');
    gSanguo.style('display', state.showSanguo ? null : 'none');
  }

  function renderDynamic() {
    const bd = activeBookData();
    const visible = [];
    let totalEv = 0;

    // Determine highlighted route ids if person or campaign active
    const routeIds = new Set();
    if (state.activePerson) state.activePerson.stops.forEach(s => routeIds.add(s.id));
    if (state.activeCampaign) (state.activeCampaign.stops || []).forEach(s => routeIds.add(s.id));

    for (const nd of bd.nodes) {
      if (!state.showLow && nd.conf === 'low') continue;
      if (!nodeVisibleInRange(nd) && !routeIds.has(nd.id) && nd.id !== state.selectedPlaceId) continue;
      const pt = proj([nd.lng, nd.lat]);
      if (!pt) continue;
      const evs = filteredEvents(nd);
      totalEv += evs.length;
      visible.push({ nd, x: pt[0], y: pt[1], activeEv: evs.length, inRoute: routeIds.has(nd.id) });
    }

    // Update cartouche stats
    const zTxt = state.zhouFilter ? ` · ${state.zhouFilter}` : '';
    document.getElementById('mapStatsText').textContent =
      `已定位 ${visible.length} 处 · 事件 ${totalEv} 件${zTxt}`;

    // Render markers (smaller first, larger on top)
    visible.sort((a, b) => (Number(b.nd.conf === 'low') - Number(a.nd.conf === 'low')) || (a.activeEv - b.activeEv) || (a.nd.ch - b.nd.ch));
    const hasRoute = routeIds.size > 0;

    const sel = gMarkers.selectAll('g.place-node').data(visible, d => d.nd.id);
    sel.exit().remove();

    const enter = sel.enter().append('g').attr('class', 'place-node')
      .on('mouseenter', (ev, d) => showTooltip(ev, d))
      .on('mousemove', (ev, d) => moveTooltip(ev))
      .on('mouseleave', () => hideTooltip())
      .on('click', (ev, d) => {
        ev.stopPropagation();
        selectPlace(d.nd.id, false);
      });

    enter.append('circle').attr('class', 'pn-ring');
    enter.append('circle').attr('class', 'pn-dot');

    const merged = enter.merge(sel)
      .attr('transform', d => `translate(${d.x},${d.y})`)
      .classed('selected', d => d.nd.id === state.selectedPlaceId)
      .classed('dimmed', d => hasRoute && !d.inRoute && d.nd.id !== state.selectedPlaceId)
      .classed('in-route', d => d.inRoute)
      .classed('low', d => d.nd.conf === 'low')
      .classed('route-low', d => d.nd.conf === 'low' && d.inRoute)
      .attr('data-id', d => d.nd.id)
      .attr('data-conf', d => d.nd.conf);

    styleMarkers();

    // Render active route (Person trajectory or Campaign)
    renderRoutes();
    // Render decluttered labels
    renderLabels(visible, routeIds);
  }

  function renderRoutes() {
    gRoutes.selectAll('*').remove();
    let stops = [];
    let strokeColor = '#8E2B23';
    if (state.activePerson && state.activePerson.stops.length >= 2) {
      stops = state.activePerson.stops;
    } else if (state.activeCampaign && state.activeCampaign.stops && state.activeCampaign.stops.length >= 2) {
      stops = state.activeCampaign.stops;
      strokeColor = '#8F6A2E';
    }
    if (!stops.length) return;

    const pts = stops.map((s, idx) => {
      const ref = nodeById.get(s.id);
      if (!state.showLow && ref && ref.conf === 'low') return null;
      const p = proj([s.lng, s.lat]);
      return p ? { ...s, x: p[0], y: p[1], idx: idx + 1, low: !!ref && ref.conf === 'low' } : null;
    }).filter(Boolean);
    if (pts.length < 2) return;

    // Build smooth quadratic arcs between consecutive stops
    const segs = [];
    for (let i = 0; i < pts.length - 1; i++) {
      const a = pts[i], b = pts[i + 1];
      const dx = b.x - a.x, dy = b.y - a.y;
      const dist = Math.hypot(dx, dy);
      if (dist < 1) continue;
      const mx = (a.x + b.x) / 2 - dy * 0.14;
      const my = (a.y + b.y) / 2 + dx * 0.14;
      segs.push({ d: `M${a.x},${a.y} Q${mx},${my} ${b.x},${b.y}`, i, dist });
    }

    const invK = 1 / Math.pow(state.zoomK, 0.88);
    const paths = gRoutes.selectAll('path.route-seg')
      .data(segs).join('path').attr('class', 'route-seg')
      .attr('d', d => d.d)
      .attr('fill', 'none')
      .attr('stroke', strokeColor)
      .attr('stroke-width', 2.2 * invK)
      .attr('stroke-opacity', 0.82)
      .attr('stroke-linecap', 'round')
      .attr('marker-end', 'url(#routeArrow)');

    // Animate drawing
    paths.each(function (_, i) {
      const len = this.getTotalLength();
      d3.select(this)
        .attr('stroke-dasharray', `${len} ${len}`)
        .attr('stroke-dashoffset', len)
        .transition().delay(i * 95).duration(320).ease(d3.easeCubicOut)
        .attr('stroke-dashoffset', 0);
    });

    // Numbered stop badges (deduplicated by unique place for long trajectories)
    const uniqPts = [];
    const seenBadge = new Set();
    for (const p of pts) {
      if (!seenBadge.has(p.id)) {
        seenBadge.add(p.id);
        uniqPts.push({ ...p, badgeNum: uniqPts.length + 1 });
      }
    }
    const badgeR = (uniqPts.length > 20 ? 5.2 : 6.4) * invK;
    const badges = gRoutes.selectAll('g.route-stop').data(uniqPts).join('g')
      .attr('class', 'route-stop')
      .attr('transform', d => `translate(${d.x},${d.y})`)
      .style('cursor', 'pointer')
      .on('click', (ev, d) => { ev.stopPropagation(); selectPlace(d.id, false); });

    badges.append('circle')
      .attr('r', d => d.low ? badgeR * 0.72 : badgeR)
      .attr('fill', d => d.low ? '#FBF8F1' : strokeColor)
      .attr('stroke', d => d.low ? strokeColor : '#FBF8F1')
      .attr('stroke-dasharray', d => d.low ? '1.2 1' : null)
      .attr('stroke-width', 1.2 * invK)
      .attr('opacity', d => d.low ? 0.7 : 1);
    badges.append('text')
      .attr('text-anchor', 'middle').attr('dy', '0.35em')
      .attr('fill', d => d.low ? strokeColor : '#FBF8F1').attr('font-size', (uniqPts.length > 20 ? 7.2 : 8.2) * invK).attr('font-weight', 700)
      .text(d => d.badgeNum);
  }

  function renderLabels(visible, routeIds) {
    const k = state.zoomK;
    const tr = svg ? d3.zoomTransform(svg.node()) : d3.zoomIdentity;
    const overview = k < 1.3;
    const maxLabels = overview ? (stageW < 600 ? 13 : 28) : (k < 2.2 ? 55 : (k < 3.5 ? 110 : 220));
    const score = a => (a.nd.id === state.selectedPlaceId ? 10000 : 0) + (a.inRoute ? 5000 : 0)
      - (a.nd.conf === 'low' ? 1200 : 0)
      + (a.nd.name === '洛阳' || a.nd.name === '许昌' ? 1500 : (MAJOR_CAPITALS.has(a.nd.name) ? 800 : 0))
      + a.activeEv * 6 + a.nd.ch * 2;
    const candidates = [...visible].sort((a, b) => score(b) - score(a));
    const placed = [], accepted = [];
    const overlap = (a, b, gap = 0) => a.x1 < b.x2 + gap && a.x2 + gap > b.x1 && a.y1 < b.y2 + gap && a.y2 + gap > b.y1;
    const screen = d => ({ x: d.x * k + tr.x, y: d.y * k + tr.y });

    const stageRect = document.getElementById('mapStage').getBoundingClientRect();
    const obstacles = [];
    for (const id of ['mapCartouche', 'mapLegend', 'zoomCtrls']) {
      const el = document.getElementById(id);
      if (!el || el.hidden) continue;
      const r = el.getBoundingClientRect();
      if (r.width && r.height) obstacles.push({ x1: r.left-stageRect.left, y1: r.top-stageRect.top, x2: r.right-stageRect.left, y2: r.bottom-stageRect.top });
    }
    let rightLimit = stageW, bottomLimit = stageH;
    const drawer = document.getElementById('mapDrawer');
    if (!drawer.hidden) {
      if (window.innerWidth > 900) rightLimit = Math.min(rightLimit, stageW - drawer.offsetWidth);
      else bottomLimit = Math.min(bottomLimit, stageH - drawer.offsetHeight);
    }
    if (overview) {
      rootG.selectAll('text.zhou-label, text.sanguo-label, text.river-label').each(function () {
        const r = this.getBoundingClientRect();
        if (r.width && r.height) obstacles.push({
          x1:r.left-stageRect.left, y1:r.top-stageRect.top, x2:r.right-stageRect.left, y2:r.bottom-stageRect.top, regional:true
        });
      });
    }
    const cityBoxes = visible.filter(d => d.nd.conf !== 'low' && (MAJOR_CAPITALS.has(d.nd.name) || d.nd.id === state.selectedPlaceId || d.activeEv >= 8))
      .map(d => {
        const p = screen(d), r = pointRadius(d, k) * k + 1;
        return { id: d.nd.id, x1: p.x-r, x2: p.x+r, y1: p.y-r, y2: p.y+r };
      });

    const centers = visible.filter(d => d.nd.name === '洛阳' || d.nd.name === '许昌').map(screen);
    for (const item of candidates) {
      const forced = item.nd.id === state.selectedPlaceId;
      if (accepted.length >= maxLabels && !forced) break;
      if (!forced && !item.inRoute && item.nd.conf === 'low' && k < 2.2) continue;
      if (!forced && !item.inRoute && overview && !MAJOR_CAPITALS.has(item.nd.name) && item.activeEv < 3 && item.nd.ch < 10) continue;
      const big = MAJOR_CAPITALS.has(item.nd.name) || forced;
      const fs = big ? 13 : 11;
      const w = item.nd.name.length * fs * 1.03 + 2;
      const h = fs + 2;
      const p = screen(item);
      if (p.x < 0 || p.y < 0 || p.x > rightLimit || p.y > bottomLimit) continue;

      const near = overview && centers.some(q => Math.hypot(p.x-q.x, p.y-q.y) < 85);
      if (near && !forced && !item.inRoute && !big) {
        if (item.activeEv < 8) continue;
        if (placed.some(q => q.central && Math.hypot((q.x1+q.x2)/2-p.x, (q.y1+q.y2)/2-p.y) < 38)) continue;
      }
      const r = pointRadius(item, k) * k + (big ? 3 : 1);
      const positions = {
        right: [p.x + r + 3, p.y - h/2],
        left: [p.x - r - 3 - w, p.y - h/2],
        above: [p.x - w/2, p.y - r - h - 2],
        below: [p.x - w/2, p.y + r + 2],
      };
      const order = item.nd.name === '洛阳' ? ['above','left','right','below']
        : item.nd.name === '许昌' ? ['right','below','left','above']
        : ['right','left','above','below'];
      let chosen = null;
      for (const dir of order) {
        const [x,y] = positions[dir];
        const box = { x1:x, y1:y, x2:x+w, y2:y+h };
        if (box.x1 < 3 || box.y1 < 3 || box.x2 > rightLimit-3 || box.y2 > bottomLimit-3) continue;
        const hit = placed.some(q => overlap(box,q,overview ? 5 : 3))
          || obstacles.some(q => (!q.regional || !big) && overlap(box,q,3))
          || cityBoxes.some(q => q.id !== item.nd.id && overlap(box,q,1));
        if (!hit) { chosen = box; break; }
      }
      // Ensure the two principal cities remain named even in the dense mobile overview.
      if (!chosen && (item.nd.name === '洛阳' || item.nd.name === '许昌')) {
        const extra = [...order.map(d => positions[d]),
          [p.x-w-r, p.y-h-r-8], [p.x+r, p.y-h-r-8],
          [p.x-w-r, p.y+r+8], [p.x+r, p.y+r+8],
          [p.x-w/2, p.y-h-r-22], [p.x-w/2, p.y+r+20]];
        for (const [x,y] of extra) {
          const box={x1:x,y1:y,x2:x+w,y2:y+h};
          if (box.x1>=3 && box.y1>=3 && box.x2<=rightLimit-3 && box.y2<=bottomLimit-3
              && !placed.some(q=>overlap(box,q,1))) { chosen=box; break; }
        }
      }
      if (!chosen && forced) {
        const [x,y] = positions.right;
        chosen = { x1:x, y1:y, x2:x+w, y2:y+h };
      }
      if (!chosen) continue;
      chosen.central = near;
      placed.push(chosen);
      accepted.push({ ...item, lx:(chosen.x1 + 1 - tr.x)/k, ly:(chosen.y1+h/2 + fs*0.35 - tr.y)/k, fs:fs/k });
    }

    const lsel = gLabels.selectAll('text.place-label').data(accepted, d => d.nd.id);
    lsel.exit().remove();
    lsel.enter().append('text').attr('class', 'place-label')
      .merge(lsel)
      .attr('x', d => d.lx).attr('y', d => d.ly)
      .attr('font-size', d => d.fs)
      .attr('font-weight', d => (MAJOR_CAPITALS.has(d.nd.name) || d.nd.id === state.selectedPlaceId || d.inRoute) ? 700 : 500)
      .attr('fill', d => d.nd.id === state.selectedPlaceId ? '#8E2B23' : '#2B2622')
      .attr('opacity', d => d.nd.conf === 'low' ? 0.55 : 1)
      .style('stroke-width', (3.0 / k) + 'px')
      .text(d => d.nd.name);
  }

  function updateZoomDependentStyles() {
    const k = state.zoomK;
    const invK = 1 / Math.pow(k, 0.55);
    styleMarkers();
    gZhou.selectAll('text.zhou-label')
      .attr('font-size', 16 / Math.pow(k, 0.65))
      .attr('opacity', k > 3.5 ? 0.28 : 0.62);
    gSanguo.selectAll('text.sanguo-label')
      .attr('font-size', 24 / Math.pow(k, 0.65));
    gRivers.selectAll('text.river-label')
      .attr('font-size', 10 / Math.pow(k, 0.65))
      .attr('opacity', k > 1.2 ? 0.75 : 0.45);
    const rInv = 1 / Math.pow(k, 0.88);
    gRoutes.selectAll('path.route-seg').attr('stroke-width', 2.2 * rInv);
    gRoutes.selectAll('g.route-stop circle').attr('r', d => (d.low ? 4.4 : 6.0) * rInv).attr('stroke-width', 1.2 * rInv);
    gRoutes.selectAll('g.route-stop text').attr('font-size', 7.6 * rInv);
    // Re-declutter labels on zoom
    const visible = gMarkers.selectAll('g.place-node').data();
    const routeIds = new Set();
    if (state.activePerson) state.activePerson.stops.forEach(s => routeIds.add(s.id));
    if (state.activeCampaign) (state.activeCampaign.stops || []).forEach(s => routeIds.add(s.id));
    renderLabels(visible, routeIds);
  }

  // --- Tooltip ---
  const tipEl = document.getElementById('mapTooltip');
  function showTooltip(ev, d) {
    const nd = d.nd;
    const conf = CONF_LABEL[nd.conf] || CONF_LABEL.low;
    tipEl.innerHTML =
      `<div class="mt-title">${E(nd.name)} ${nd.zhou ? `<span class="mt-zhou">${E(nd.zhou)}</span>` : ''}</div>` +
      (nd.modern ? `<div class="mt-modern">今：${E(nd.modern)}</div>` : '') +
      `<div class="mt-meta">事件 <b>${d.activeEv}</b> 件 · 到访人物 <b>${nd.vis}</b> 位 · ${E(nd.type)} · ${conf[0]}</div>`;
    tipEl.hidden = false;
    moveTooltip(ev);
  }
  function moveTooltip(ev) {
    const stage = document.getElementById('mapStage').getBoundingClientRect();
    let x = ev.clientX - stage.left + 14;
    let y = ev.clientY - stage.top - 12;
    if (x + 240 > stage.width) x = ev.clientX - stage.left - 250;
    if (y + 90 > stage.height) y = stage.height - 96;
    if (y < 8) y = 8;
    tipEl.style.left = x + 'px';
    tipEl.style.top = y + 'px';
  }
  function hideTooltip() { tipEl.hidden = true; }

  // --- Pan / Focus ---
  function panToCoord(lng, lat, targetK) {
    const pt = proj([lng, lat]);
    if (!pt) return;
    const k = Math.max(state.zoomK, targetK || 2.6);
    const drawerOpen = !document.getElementById('mapDrawer').hidden && window.innerWidth > 900;
    const cx = drawerOpen ? (stageW - 380) / 2 : stageW / 2;
    const dr = document.getElementById('mapDrawer');
    const cy = (!dr.hidden && window.innerWidth <= 900) ? (stageH - dr.offsetHeight) / 2 : stageH / 2;
    const t = d3.zoomIdentity.translate(cx - pt[0] * k, cy - pt[1] * k).scale(k);
    svg.transition().duration(480).ease(d3.easeCubicOut).call(zoomBehavior.transform, t);
  }

  function fitStops(stops) {
    const pts = stops.map(s => proj([s.lng, s.lat])).filter(Boolean);
    if (!pts.length) return;
    if (pts.length === 1) { panToCoord(stops[0].lng, stops[0].lat, 3.0); return; }
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const [x, y] of pts) { if (x < x0) x0 = x; if (y < y0) y0 = y; if (x > x1) x1 = x; if (y > y1) y1 = y; }
    const pad = 80;
    const availW = Math.max(240, stageW - (window.innerWidth > 900 ? 400 : 0) - pad * 2);
    const availH = Math.max(220, stageH - pad * 2);
    const k = Math.min(5.2, Math.max(1.05, Math.min(availW / Math.max(40, x1 - x0), availH / Math.max(40, y1 - y0))));
    const mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
    const cx = window.innerWidth > 900 ? (stageW - 380) / 2 : stageW / 2;
    const t = d3.zoomIdentity.translate(cx - mx * k, stageH / 2 - my * k).scale(k);
    svg.transition().duration(520).ease(d3.easeCubicOut).call(zoomBehavior.transform, t);
  }

  // --- Place Drawer ---
  function selectPlace(id, shouldPan) {
    const nd = nodeById.get(id);
    if (!nd) return;
    state.selectedPlaceId = id;
    state.drawerMode = 'place';
    state.drawerTab = 'events';
    renderDynamic();
    renderPlaceDrawer(nd);
    if (shouldPan) panToCoord(nd.lng, nd.lat, 2.8);
  }

  function openDrawer(headHtml, bodyHtml) {
    const dr = document.getElementById('mapDrawer');
    document.getElementById('drawerHeadMain').innerHTML = headHtml;
    document.getElementById('drawerBody').innerHTML = bodyHtml;
    dr.hidden = false;
    document.getElementById('zoomCtrls').classList.add('shifted');
  }

  function closeDrawer() {
    document.getElementById('mapDrawer').hidden = true;
    document.getElementById('zoomCtrls').classList.remove('shifted');
    if (state.drawerMode === 'place') {
      state.selectedPlaceId = null;
      renderDynamic();
    }
    state.drawerMode = null;
  }

  function renderPlaceDrawer(nd) {
    const conf = CONF_LABEL[nd.conf] || CONF_LABEL.low;
    const evs = filteredEvents(nd);
    const vis = nd.visitors || [];
    const chs = (nd.chs || []).filter(c => c >= state.chMin && c <= state.chMax);

    const head =
      `<div class="md-title-row"><h2>${E(nd.name)}</h2><span class="pill gray">${E(nd.type)}</span>` +
      (nd.zhou ? `<span class="pill gold">${E(nd.zhou)}</span>` : '') +
      `<span class="conf-tag ${conf[1]}" title="${E(conf[2])}">${conf[0]}</span></div>` +
      (nd.aliases && nd.aliases.length ? `<div class="md-sub">别名：${E(nd.aliases.join('、'))}</div>` : '') +
      '<div class="md-confidence ' + conf[1] + '"><b>坐标可信度：' + E({high:'高（已核定）',medium:'中（大致位置）',low:'低（待核）',none:'未定位'}[nd.conf] || '低（待核）') + '</b> — ' + E(conf[2]) + '</div>' +
      (nd.modern ? `<div class="md-modern">今地名：${E(nd.modern)}</div>` : '<div class="md-modern muted">今地名：待补充</div>') +
      `<div class="md-coord-row"><span>WGS84：${nd.lat.toFixed(2)}°N, ${nd.lng.toFixed(2)}°E</span>` +
      `<a class="md-detail-link" href="entity.html?type=place&id=${encodeURIComponent(nd.id)}">地点详情页 →</a></div>`;

    const stats =
      `<div class="md-stats">` +
        `<div class="md-stat"><b>${evs.length}</b><span>发生事件${(state.chMin>1||state.chMax<120)?'（区间内）':''}</span></div>` +
        `<div class="md-stat"><b>${nd.vis}</b><span>到访人物</span></div>` +
        `<div class="md-stat"><b>${chs.length}</b><span>出场回目</span></div>` +
      `</div>`;

    const tabs =
      `<div class="md-tabs" role="tablist">` +
        `<button class="md-tab ${state.drawerTab==='events'?'active':''}" data-tab="events">发生事件 (${evs.length})</button>` +
        `<button class="md-tab ${state.drawerTab==='visitors'?'active':''}" data-tab="visitors">到访人物 (${vis.length})</button>` +
        `<button class="md-tab ${state.drawerTab==='more'?'active':''}" data-tab="more">回目与关联</button>` +
      `</div>`;

    let panel = '';
    if (state.drawerTab === 'events') {
      if (!evs.length) {
        panel = '<div class="md-empty">当前回目范围内无记录事件。</div>';
      } else {
        panel = '<div class="md-list">' + evs.map(e =>
          `<div class="md-ev-row"><a class="pill" href="chapter.html?num=${e.ch}">${E(e.hui)}</a>` +
          `<a class="md-ev-name" href="entity.html?type=event&id=${encodeURIComponent(e.id)}">${E(e.n)}</a>` +
          (e.t ? `<span class="md-ev-type">${E(e.t)}</span>` : '') + `</div>`
        ).join('') + '</div>';
      }
    } else if (state.drawerTab === 'visitors') {
      if (!vis.length) {
        panel = '<div class="md-empty">暂无到访人物记录。</div>';
      } else {
        panel = '<div class="md-vis-list">' + vis.map(v =>
          `<div class="md-vis-row">` +
            (v.id ? `<a class="md-vis-name" href="person.html?id=${encodeURIComponent(v.id)}">${E(v.n)}</a>` : `<span>${E(v.n)}</span>`) +
            `<span class="md-vis-cnt">${v.c} 回</span>` +
            (v.id ? `<button class="md-trace-btn" data-pid="${E(v.id)}" type="button" title="在地图上追踪此人行迹">行迹</button>` : '') +
          `</div>`
        ).join('') + '</div>';
      }
    } else {
      const chChips = chs.length
        ? chs.map(c => `<a class="pill" href="chapter.html?num=${c}">第${c}回</a>`).join(' ')
        : '<span class="muted">无</span>';
      const parentHtml = nd.parent
        ? (nd.parent_id && nodeById.has(nd.parent_id)
            ? `<button class="md-link-btn" data-focus="${E(nd.parent_id)}" type="button">${E(nd.parent)}</button>`
            : E(nd.parent))
        : '<span class="muted">顶层 / 未归属</span>';
      const childHtml = (nd.children && nd.children.length)
        ? nd.children.map(c => nodeById.has(c.id)
            ? `<button class="md-link-btn" data-focus="${E(c.id)}" type="button">${E(c.n)}</button>`
            : `<a class="chip" href="entity.html?type=place&id=${encodeURIComponent(c.id)}">${E(c.n)}</a>`).join(' ')
        : '<span class="muted">无</span>';
      const loreHtml = (nd.lore && nd.lore.length)
        ? nd.lore.map(l => `<a class="chip" href="entity.html?type=lore&id=${encodeURIComponent(l.id)}">${E(l.n)}</a>`).join(' ')
        : '';
      const itemHtml = (nd.items && nd.items.length)
        ? nd.items.map(i => `<a class="chip" href="entity.html?type=item&id=${encodeURIComponent(i.id)}">${E(i.n)}</a>`).join(' ')
        : '';

      panel =
        `<div class="md-sec"><h4>上级地点</h4><div>${parentHtml}</div></div>` +
        `<div class="md-sec"><h4>下级地点</h4><div class="chip-list">${childHtml}</div></div>` +
        `<div class="md-sec"><h4>出场回目（${chs.length} 回）</h4><div class="chip-list">${chChips}</div></div>` +
        (loreHtml ? `<div class="md-sec"><h4>关联典故</h4><div class="chip-list">${loreHtml}</div></div>` : '') +
        (itemHtml ? `<div class="md-sec"><h4>关联器物</h4><div class="chip-list">${itemHtml}</div></div>` : '');
    }

    openDrawer(head, stats + tabs + panel);

    // Bind drawer events
    document.querySelectorAll('#drawerBody .md-tab').forEach(btn => {
      btn.addEventListener('click', () => { state.drawerTab = btn.dataset.tab; renderPlaceDrawer(nd); });
    });
    document.querySelectorAll('#drawerBody .md-trace-btn').forEach(btn => {
      btn.addEventListener('click', () => activatePerson(btn.dataset.pid));
    });
    document.querySelectorAll('#drawerBody .md-link-btn').forEach(btn => {
      btn.addEventListener('click', () => selectPlace(btn.dataset.focus, true));
    });
  }

  // --- Person Trajectory ---
  function activatePerson(pid) {
    stopPlay();
    state.activeCampaign = null;
    document.querySelectorAll('#campPills .era-chip').forEach(b => b.classList.remove('active'));
    document.getElementById('btnClearCamp').hidden = true;

    const pinfo = PERSON_INDEX.find(p => p.id === pid);
    const pName = pinfo ? pinfo.name : pid;
    const rawStops = ((PERSON_PLACES[state.book] || {})[pid]) || [];

    // Expand per-chapter chronological sequence across geocoded places
    const chron = [];
    for (const st of rawStops) {
      const nd = nodeById.get(st.地点编号);
      if (!nd) continue;
      const chNums = (st.章号 && st.章号.length) ? st.章号 : [nd.first_ch || 999];
      for (const ch of chNums) {
        if (ch >= state.chMin && ch <= state.chMax) {
          chron.push({ id: nd.id, name: nd.name, lat: nd.lat, lng: nd.lng, ch, hui: `第${ch}回`, modern: nd.modern, zhou: nd.zhou });
        }
      }
    }
    chron.sort((a, b) => a.ch - b.ch);
    // Deduplicate consecutive identical places
    const stops = [];
    for (const s of chron) {
      if (!stops.length || stops[stops.length - 1].id !== s.id) stops.push(s);
    }

    state.activePerson = { id: pid, name: pName, stops };
    state.drawerMode = 'person';
    document.getElementById('personBar').hidden = false;
    document.getElementById('btnPersonMode').classList.add('active');
    document.getElementById('btnPlayTraj').hidden = stops.length < 2;
    document.getElementById('btnClearTraj').hidden = false;

    renderDynamic();
    if (stops.length) fitStops(stops);

    const head =
      `<div class="md-title-row"><h2>${E(pName)} · 行迹图</h2><span class="pill gold">${stops.length} 站</span></div>` +
      `<div class="md-coord-row"><span>按《三国演义》出场回目排序</span><a class="md-detail-link" href="person.html?id=${encodeURIComponent(pid)}">人物详情页 →</a></div>`;

    const body = stops.length
      ? '<div class="md-list">' + stops.map((s, idx) =>
          `<div class="md-stop-row" data-pid="${E(s.id)}">` +
            `<span class="md-stop-num">${idx + 1}</span>` +
            `<a class="pill" href="chapter.html?num=${s.ch}">${E(s.hui)}</a>` +
            `<button class="md-stop-name" type="button" data-focus="${E(s.id)}">${E(s.name)}</button>` +
            (s.zhou ? `<span class="md-ev-type">${E(s.zhou)}</span>` : '') +
          `</div>`
        ).join('') + '</div>'
      : '<div class="md-empty">当前回目范围内该人物无已定位的到访地点。</div>';

    openDrawer(head, body);
    document.querySelectorAll('#drawerBody .md-stop-name').forEach(btn => {
      btn.addEventListener('click', () => selectPlace(btn.dataset.focus, true));
    });
  }

  function clearPerson() {
    stopPlay();
    state.activePerson = null;
    document.getElementById('btnPlayTraj').hidden = true;
    document.getElementById('btnClearTraj').hidden = true;
    if (state.drawerMode === 'person') closeDrawer();
    renderDynamic();
  }

  function stopPlay() {
    if (state.playTimer) { clearInterval(state.playTimer); state.playTimer = null; }
    const btn = document.getElementById('btnPlayTraj');
    if (btn) btn.textContent = '▶ 演示行迹';
  }

  function togglePlayTraj() {
    if (state.playTimer) { stopPlay(); return; }
    if (!state.activePerson || state.activePerson.stops.length < 2) return;
    state.playStep = 0;
    document.getElementById('btnPlayTraj').textContent = '⏸ 暂停演示';
    const stepFn = () => {
      const stops = state.activePerson.stops;
      if (state.playStep >= stops.length) { stopPlay(); return; }
      const s = stops[state.playStep];
      state.selectedPlaceId = s.id;
      renderDynamic();
      panToCoord(s.lng, s.lat, 3.0);
      state.playStep++;
    };
    stepFn();
    state.playTimer = setInterval(stepFn, 1400);
  }

  // --- Campaign Routes ---
  function activateCampaign(cid) {
    stopPlay();
    state.activePerson = null;
    document.getElementById('btnPlayTraj').hidden = true;
    document.getElementById('btnClearTraj').hidden = true;

    const cp = CAMPAIGNS.find(c => c.id === cid);
    if (!cp) return;
    state.activeCampaign = cp;
    state.drawerMode = 'campaign';
    document.getElementById('campBar').hidden = false;
    document.getElementById('btnCampMode').classList.add('active');
    document.getElementById('btnClearCamp').hidden = false;
    document.querySelectorAll('#campPills .era-chip').forEach(b => b.classList.toggle('active', b.dataset.cid === cid));

    // Sync chapter slider to campaign range for clarity
    setChapterRange(cp.ch_start, cp.ch_end, false);
    renderDynamic();
    if (cp.stops && cp.stops.length) fitStops(cp.stops);

    const head =
      `<div class="md-title-row"><h2>${E(cp.name)}</h2><span class="pill gold">第${cp.ch_start}–${cp.ch_end}回</span></div>` +
      `<div class="md-modern">${E(cp.desc)}</div>` +
      `<div class="md-coord-row"><span>${(cp.stops||[]).length} 处主要战地 · ${(cp.events||[]).length} 件战事</span><a class="md-detail-link" href="campaigns.html?id=${encodeURIComponent(cp.id)}">战役专题页 →</a></div>`;

    const stopsHtml = (cp.stops || []).map((s, i) =>
      `<div class="md-stop-row"><span class="md-stop-num gold">${i + 1}</span>` +
      `<a class="pill" href="chapter.html?num=${s.ch}">${E(s.first_hui)}</a>` +
      `<button class="md-stop-name" type="button" data-focus="${E(s.id)}">${E(s.name)}</button></div>`
    ).join('');

    const evsHtml = (cp.events || []).slice(0, 40).map(e =>
      `<div class="md-ev-row"><a class="pill" href="chapter.html?num=${e.ch}">${E(e.hui)}</a>` +
      `<a class="md-ev-name" href="entity.html?type=event&id=${encodeURIComponent(e.id)}">${E(e.name)}</a></div>`
    ).join('');

    openDrawer(head,
      `<div class="md-sec"><h4>行军与交战地点（按先后次序）</h4><div class="md-list">${stopsHtml || '<div class="md-empty">无定位点</div>'}</div></div>` +
      `<div class="md-sec"><h4>相关战事（前 40 件）</h4><div class="md-list">${evsHtml}</div></div>`
    );
    document.querySelectorAll('#drawerBody .md-stop-name').forEach(btn => {
      btn.addEventListener('click', () => selectPlace(btn.dataset.focus, true));
    });
  }

  function clearCampaign() {
    state.activeCampaign = null;
    document.querySelectorAll('#campPills .era-chip').forEach(b => b.classList.remove('active'));
    document.getElementById('btnClearCamp').hidden = true;
    if (state.drawerMode === 'campaign') closeDrawer();
    setChapterRange(1, 120, true);
  }

  // --- Unplotted List Drawer ---
  function openUnplottedDrawer() {
    const list = activeBookData().unplotted || [];
    state.drawerMode = 'unplotted';
    const head =
      `<div class="md-title-row"><h2>未定位地点</h2><span class="pill gray">${list.length} 处</span></div>` +
      `<div class="md-modern">含泛称（如天下、中原）、临时营寨、城内建筑或虚构地名，不绘制于地图，可在本地编辑台手动补录坐标。</div>`;
    const body =
      `<input id="unpFilter" class="map-input" style="width:100%;margin-bottom:10px" placeholder="筛选未定位地点…">` +
      `<div id="unpList" class="md-list"></div>`;
    openDrawer(head, body);

    const renderList = (q) => {
      const ql = (q || '').trim().toLowerCase();
      const rows = ql ? list.filter(x => x.name.toLowerCase().includes(ql) || (x.type || '').includes(ql)) : list;
      document.getElementById('unpList').innerHTML = rows.slice(0, 160).map(x =>
        `<div class="md-ev-row"><a class="md-ev-name" href="entity.html?type=place&id=${encodeURIComponent(x.id)}">${E(x.name)}</a>` +
        `<span class="md-ev-type">${E(x.type)} · ${x.ev}事/${x.ch}回</span></div>`
      ).join('') || '<div class="md-empty">无匹配项。</div>';
    };
    renderList('');
    document.getElementById('unpFilter').addEventListener('input', e => renderList(e.target.value));
  }

  // --- Controls Wiring ---
  function setChapterRange(a, b, doRender) {
    state.chMin = Math.max(1, Math.min(a, b));
    state.chMax = Math.min(120, Math.max(a, b));
    document.getElementById('chMin').value = state.chMin;
    document.getElementById('chMax').value = state.chMax;
    document.getElementById('chRangeText').textContent = `第 ${state.chMin} 回 — 第 ${state.chMax} 回`;
    const p1 = ((state.chMin - 1) / 119) * 100;
    const p2 = ((state.chMax - 1) / 119) * 100;
    const fill = document.getElementById('dualFill');
    fill.style.left = p1 + '%';
    fill.style.width = (p2 - p1) + '%';
    document.querySelectorAll('.map-era-chips .era-chip').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.range === `${state.chMin},${state.chMax}`);
    });
    if (doRender) {
      if (state.activePerson) activatePerson(state.activePerson.id);
      else {
        renderDynamic();
        if (state.drawerMode === 'place' && state.selectedPlaceId) {
          const nd = nodeById.get(state.selectedPlaceId);
          if (nd) renderPlaceDrawer(nd);
        }
      }
    }
  }

  function setupControls() {
    setChapterRange(1, 120, false);

    // Dual slider
    const minEl = document.getElementById('chMin'), maxEl = document.getElementById('chMax');
    const onSlide = () => setChapterRange(parseInt(minEl.value, 10), parseInt(maxEl.value, 10), true);
    minEl.addEventListener('input', onSlide);
    maxEl.addEventListener('input', onSlide);

    document.querySelectorAll('.map-era-chips .era-chip').forEach(btn => {
      btn.addEventListener('click', () => {
        const [a, b] = btn.dataset.range.split(',').map(Number);
        setChapterRange(a, b, true);
      });
    });

    // Zhou filter
    const bookSel = document.getElementById('bookSelect');
    const urlBook = new URLSearchParams(location.search).get('book');
    if (urlBook && (urlBook === 'yanyi' || urlBook === 'sanguozhi') && bookSel) {
      state.book = urlBook;
      bookSel.value = urlBook;
      state.chMax = urlBook === 'sanguozhi' ? 65 : 120;
    }
    if (bookSel) {
      bookSel.addEventListener('change', e => {
        state.book = e.target.value;
        const maxCh = state.book === 'sanguozhi' ? 65 : 120;
        state.chMin = 1; state.chMax = maxCh;
        const rMin = document.getElementById('chMin'), rMax = document.getElementById('chMax');
        if (rMin) { rMin.max = maxCh; rMin.value = 1; }
        if (rMax) { rMax.max = maxCh; rMax.value = maxCh; }
        nodeById = new Map((activeBookData().nodes || []).map(n => [n.id, n]));
        state.selectedPlaceId = null; state.activePerson = null; state.activeCampaign = null;
        renderMap();
      });
    }
    document.getElementById('zhouSelect').addEventListener('change', e => {
      state.zhouFilter = e.target.value;
      renderDynamic();
      if (state.zhouFilter) {
        const f = GEO_ZHOU.features.find(z => z.properties.name === state.zhouFilter);
        if (f) panToCoord(f.properties.label[0], f.properties.label[1], 2.2);
      }
    });

    // Layer toggles
    document.getElementById('btnZhou').addEventListener('click', e => {
      state.showZhou = !state.showZhou;
      e.currentTarget.classList.toggle('active', state.showZhou);
      gZhou.style('display', state.showZhou ? null : 'none');
    });
    document.getElementById('toggleLow').addEventListener('change', e => {
      state.showLow = e.currentTarget.checked;
      hideTooltip();
      renderDynamic();
    });
    document.getElementById('btnSanguo').addEventListener('click', e => {
      state.showSanguo = !state.showSanguo;
      e.currentTarget.classList.toggle('active', state.showSanguo);
      gSanguo.style('display', state.showSanguo ? null : 'none');
    });
    document.getElementById('btnPersonMode').addEventListener('click', e => {
      const bar = document.getElementById('personBar');
      const show = bar.hidden;
      bar.hidden = !show;
      document.getElementById('campBar').hidden = true;
      e.currentTarget.classList.toggle('active', show);
      document.getElementById('btnCampMode').classList.remove('active');
    });
    document.getElementById('btnCampMode').addEventListener('click', e => {
      const bar = document.getElementById('campBar');
      const show = bar.hidden;
      bar.hidden = !show;
      document.getElementById('personBar').hidden = true;
      e.currentTarget.classList.toggle('active', show);
      document.getElementById('btnPersonMode').classList.remove('active');
    });
    document.getElementById('btnUnplotted').addEventListener('click', openUnplottedDrawer);
    document.getElementById('drawerClose').addEventListener('click', closeDrawer);
    document.getElementById('btnPlayTraj').addEventListener('click', togglePlayTraj);
    document.getElementById('btnClearTraj').addEventListener('click', clearPerson);
    document.getElementById('btnClearCamp').addEventListener('click', clearCampaign);

    // Zoom buttons
    document.getElementById('zIn').addEventListener('click', () => svg.transition().duration(260).call(zoomBehavior.scaleBy, 1.45));
    document.getElementById('zOut').addEventListener('click', () => svg.transition().duration(260).call(zoomBehavior.scaleBy, 0.7));
    document.getElementById('zReset').addEventListener('click', () => svg.transition().duration(380).call(zoomBehavior.transform, d3.zoomIdentity));

    // Place search autocomplete
    const pIn = document.getElementById('placeSearch');
    const pSug = document.getElementById('placeSuggest');
    pIn.addEventListener('input', () => {
      const q = pIn.value.trim().toLowerCase();
      if (!q) { pSug.hidden = true; return; }
      const hits = activeBookData().nodes.filter(n =>
        n.name.toLowerCase().includes(q) || (n.modern || '').toLowerCase().includes(q) || (n.aliases || []).some(a => a.toLowerCase().includes(q))
      ).slice(0, 10);
      pSug.innerHTML = hits.length
        ? hits.map(n => `<button class="ms-item" data-id="${E(n.id)}" type="button"><b>${E(n.name)}</b><span>${E(n.zhou || n.type)} · ${n.ev}事</span></button>`).join('')
        : '<div class="ms-empty">未找到已定位地点</div>';
      pSug.hidden = false;
      pSug.querySelectorAll('.ms-item').forEach(b => b.addEventListener('click', () => {
        pSug.hidden = true; pIn.value = '';
        selectPlace(b.dataset.id, true);
      }));
    });
    document.addEventListener('click', e => { if (!e.target.closest('.map-search-wrap')) { pSug.hidden = true; document.getElementById('personSuggest').hidden = true; } });

    // Quick person chips + person autocomplete
    const pq = document.getElementById('personQuick');
    pq.innerHTML = QUICK_PERSONS.map(nm => {
      const p = PERSON_INDEX.find(x => x.name === nm);
      return p ? `<button class="era-chip" data-pid="${E(p.id)}" type="button">${E(nm)}</button>` : '';
    }).join('');
    pq.querySelectorAll('.era-chip').forEach(b => b.addEventListener('click', () => activatePerson(b.dataset.pid)));

    const perIn = document.getElementById('personSearch');
    const perSug = document.getElementById('personSuggest');
    perIn.addEventListener('input', () => {
      const q = perIn.value.trim().toLowerCase();
      if (!q) { perSug.hidden = true; return; }
      const hits = PERSON_INDEX.filter(p => p.name.toLowerCase().includes(q) || (p.aliases || []).some(a => a.toLowerCase().includes(q))).slice(0, 10);
      perSug.innerHTML = hits.length
        ? hits.map(p => `<button class="ms-item" data-pid="${E(p.id)}" type="button"><b>${E(p.name)}</b><span>${E(p.tier || '')} · ${p.ch}回</span></button>`).join('')
        : '<div class="ms-empty">无匹配人物</div>';
      perSug.hidden = false;
      perSug.querySelectorAll('.ms-item').forEach(b => b.addEventListener('click', () => {
        perSug.hidden = true; perIn.value = '';
        activatePerson(b.dataset.pid);
      }));
    });

    // Campaign pills
    const cpEl = document.getElementById('campPills');
    cpEl.innerHTML = CAMPAIGNS.map(c =>
      `<button class="era-chip" data-cid="${E(c.id)}" type="button">${E(c.name)}</button>`
    ).join('');
    cpEl.querySelectorAll('.era-chip').forEach(b => b.addEventListener('click', () => activateCampaign(b.dataset.cid)));
  }

  function applyUrlParams() {
    const sp = new URLSearchParams(location.search);
    const focus = sp.get('focus');
    const person = sp.get('person');
    const camp = sp.get('campaign');
    if (focus && nodeById.has(focus)) selectPlace(focus, true);
    else if (person) activatePerson(person);
    else if (camp) activateCampaign(camp);
  }

  init();
})();
