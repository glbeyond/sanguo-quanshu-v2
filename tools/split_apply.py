#!/usr/bin/env python3
"""同名人物拆分：读取人工层 edits/splits.yaml，在建站时把原编号的逐回事实分配给拆分后的各个人物。

- 不改写 base/ 下任何文件：拆分结果只存在于内存，AI 层重新生成后依然生效。
- 原编号保留给拆分决定中标记“保留原编号”的人物；其余人物使用新编号。
- 其他人物、事件、地点、器物、势力、回目中指向原编号的引用，按所在回目改指向正确的人物。
"""
import copy, json, threading
from pathlib import Path
import yaml

_CACHE = {}


def _raw_read(p: Path) -> str:
    """读取磁盘上的原始文件，绕过已安装的拆分覆盖。
    否则同一进程内第二次构建会读到上一次的拆分结果，覆盖表不再包含势力等文件，拆分会在相邻两次构建之间来回失效。"""
    orig = getattr(Path, '_sanguo_orig_read_text', None)
    return orig(p, encoding='utf-8') if orig else p.read_text(encoding='utf-8')


def _hui_maps(root: Path):
    chs = json.loads((root / 'base' / 'yanyi' / 'chapters.json').read_text(encoding='utf-8'))
    return {c['回目']: c['章号'] for c in chs}


def load_splits(root: Path):
    """返回拆分索引；没有 splits.yaml 时返回 None。"""
    p = root / 'edits' / 'splits.yaml'
    if not p.exists():
        return None
    key = (str(p), p.stat().st_mtime)
    if key in _CACHE:
        return _CACHE[key]
    import fast_yaml
    doc = fast_yaml.loads(p.read_text(encoding='utf-8')) or {}
    hui_num = _hui_maps(root)
    groups = []
    by_ch = {}        # (原编号, 章号) -> 新编号
    new_people = {}   # 新编号 -> 信息
    info = {}         # 编号 -> 信息（含保留原编号者）
    warnings = []
    for g in doc.get('人物拆分') or []:
        src = g.get('原编号')
        if not src:
            continue
        members = []
        for m in g.get('人物') or []:
            mid = m.get('编号')
            if not mid:
                continue
            chs = set()
            for h in m.get('回目') or []:
                if h in hui_num:
                    chs.add(hui_num[h])
                else:
                    warnings.append(f'{src}: 未知回目 {h}')
            keep = bool(m.get('保留原编号')) or mid == src
            rec = {'编号': mid, '原编号': src, '原名': g.get('原名'), '显示名': m.get('显示名'),
                   '消歧义': m.get('消歧义'), '身份': m.get('身份'), '保留原编号': keep,
                   '回目': list(m.get('回目') or []), '章号': sorted(chs), '依据': m.get('依据'), '判断': g.get('判断')}
            members.append(rec)
            info[mid] = rec
            if not keep:
                new_people[mid] = rec
            for c in chs:
                if (src, c) in by_ch and by_ch[(src, c)] != mid:
                    warnings.append(f'{src}: 第{c}回同时分给 {by_ch[(src, c)]} 与 {mid}')
                by_ch[(src, c)] = mid
        groups.append({'原编号': src, '原名': g.get('原名'), '判断': g.get('判断'), '人物': members})
    idx = {'groups': groups, 'by_ch': by_ch, 'new_people': new_people, 'info': info,
           'sources': {g['原编号'] for g in groups}, 'hui_num': hui_num, 'warnings': warnings}
    _CACHE.clear()
    _CACHE[key] = idx
    return idx


def target_for(idx, pid, ch=None, hui=None):
    """原编号 pid 在某回对应的人物编号；不属于拆分或该回未分配时返回 pid 本身。"""
    if not idx or pid not in idx['sources']:
        return pid
    if ch is None and hui is not None:
        ch = idx['hui_num'].get(hui)
    if ch is None:
        return pid
    return idx['by_ch'].get((pid, int(ch)), pid)


def _ch_of(idx, obj):
    if obj.get('章号') not in (None, ''):
        try:
            return int(obj['章号'])
        except (TypeError, ValueError):
            pass
    return idx['hui_num'].get(obj.get('回目'))


def _rewrite_person_refs(idx, obj, ch):
    """改写一个带章号的记录里的人物编号字段。"""
    for k in ('人物编号', '成员编号', '相关人物编号', '接收人物编号'):
        if obj.get(k) in idx['sources']:
            obj[k] = target_for(idx, obj[k], ch)
    return obj


def evidence_list(v):
    """原文依据统一为完整引句列表；字符串包装为 [s]，避免 list(s) 拆成单字。"""
    if v is None or v == '':
        return []
    if isinstance(v, str):
        return [v]
    return list(v)


def _split_relation(idx, rel, owner_id):
    """把一条关系按阶段、按回目拆开并改写对方编号。返回若干条关系。"""
    oid = rel.get('对方编号')
    out = {}
    order = []
    for st in rel.get('阶段') or []:
        huis = list(st.get('回目') or [])
        ev = evidence_list(st.get('原文依据'))
        srcs = list(st.get('出处') or [])
        aligned_ev = len(ev) == len(huis)
        aligned_src = len(srcs) == len(huis)
        buckets = {}
        b_order = []
        if not huis:
            buckets[oid] = {'回目': [], '原文依据': ev, '出处': srcs}
            b_order.append(oid)
        for i, h in enumerate(huis):
            ch = idx['hui_num'].get(h)
            t_other = target_for(idx, oid, ch) if oid else oid
            t_owner_other = t_other
            if t_other not in buckets:
                buckets[t_other] = {'回目': [], '原文依据': [], '出处': []}
                b_order.append(t_other)
            b = buckets[t_other]
            b['回目'].append(h)
            if aligned_ev:
                b['原文依据'].append(ev[i])
            if aligned_src:
                b['出处'].append(srcs[i])
        if huis and not aligned_ev:
            for t in b_order:
                buckets[t]['原文依据'] = evidence_list(ev)
        if huis and not aligned_src:
            for t in b_order:
                buckets[t]['出处'] = [s for s in srcs if s.get('位置') in buckets[t]['回目']] or list(srcs)
        for t in b_order:
            key = t
            if key not in out:
                nr = {k: v for k, v in rel.items() if k != '阶段'}
                nr['对方编号'] = t
                nr['阶段'] = []
                out[key] = nr
                order.append(key)
            ns = dict(st)
            ns['回目'] = buckets[t]['回目']
            ns['原文依据'] = buckets[t]['原文依据']
            ns['出处'] = buckets[t]['出处']
            out[key]['阶段'].append(ns)
    return [out[k] for k in order]


def _filter_person_base(idx, base, member):
    """从原编号的人物基础资料中取出属于 member 的部分。"""
    src = member['原编号']
    me = member['编号']
    nb = copy.deepcopy(base)
    nb['id'] = me
    keep = set(member['章号'])
    # 出场回目
    st = dict(nb.get('stats') or {})
    huis = [h for h in st.get('出场回目', []) if idx['hui_num'].get(h) in keep]
    st['出场回目'] = huis
    st['出场章数'] = len(huis)
    nums = sorted(idx['hui_num'][h] for h in huis)
    for fld, pick in (('首次出场', 0), ('最后出场', -1)):
        ref = st.get(fld)
        if nums:
            n = nums[pick]
            hui = next(h for h in huis if idx['hui_num'][h] == n)
            if not ref or ref.get('章号') != n:
                old = ref or {}
                ref = {'书籍': old.get('书籍', '三国演义'), '章号': n, '内部章号': old.get('内部章号') if old.get('章号') == n else n + 1, '回目': hui}
        else:
            ref = None
        st[fld] = ref
    nb['stats'] = st
    nb['experiences'] = [e for e in nb.get('experiences', []) if _ch_of(idx, e) in keep]
    nb['items'] = [it for it in nb.get('items', []) if _ch_of(idx, it) in keep]
    apps = []
    for a in nb.get('appearances', []):
        if isinstance(a.get('回目'), list):
            hs = [h for h in a['回目'] if idx['hui_num'].get(h) in keep]
            if hs:
                a2 = dict(a)
                if len(hs) != len(a['回目']):
                    a2['回目'] = hs
                    if a.get('出处'):
                        a2['出处'] = [x for x in a['出处'] if x.get('位置') in hs]
                apps.append(a2)
        elif _ch_of(idx, a) in keep:
            apps.append(a)
    nb['appearances'] = apps
    als = []
    for a in nb.get('aliases', []):
        fa = a.get('首次出现') or {}
        ch = fa.get('章号')
        if ch is None or int(ch) in keep:
            als.append(a)
    nb['aliases'] = als
    rels = []
    for r in nb.get('relations', []):
        for nr in _split_relation(idx, r, me):
            stages = []
            for s in nr['阶段']:
                hs = [h for h in s.get('回目', []) if idx['hui_num'].get(h) in keep]
                if hs or not s.get('回目'):
                    s2 = dict(s)
                    if s.get('回目'):
                        if len(s.get('原文依据', [])) == len(s['回目']):
                            s2['原文依据'] = [q for h, q in zip(s['回目'], s['原文依据']) if h in hs]
                        s2['回目'] = hs
                    stages.append(s2)
            if stages:
                nr['阶段'] = stages
                rels.append(nr)
    nb['relations'] = rels
    nb.setdefault('_meta', {})
    nb['_meta'] = dict(nb['_meta'])
    nb['_meta']['拆分'] = f"由 {src} {member['原名']} 按 edits/splits.yaml 拆出" if me != src else f"同名拆分后保留 {src}"
    return nb


def build_overlay(root: Path):
    """生成 {绝对路径: 文本} 覆盖表与新人物文件表。"""
    idx = load_splits(root)
    if not idx:
        return None
    base = root / 'base' / 'yanyi'
    overlay = {}
    virtual = {}

    def dump(obj):
        return json.dumps(obj, ensure_ascii=False, indent=1)

    # 人物
    for g in idx['groups']:
        src = g['原编号']
        p = base / 'person' / f'{src}.json'
        if not p.exists():
            idx['warnings'].append(f'找不到基础资料 {p.name}')
            continue
        b = json.loads(_raw_read(p))
        for m in g['人物']:
            nb = _filter_person_base(idx, b, m)
            if m['编号'] == src:
                overlay[str(p)] = dump(nb)
            else:
                virtual[str(base / 'person' / f"{m['编号']}.json")] = dump(nb)
    # 其他人物的关系
    for p in sorted((base / 'person').glob('*.json')):
        if p.stem in idx['sources']:
            continue
        txt = _raw_read(p)
        if not any(s in txt for s in idx['sources']):
            continue
        b = json.loads(txt)
        rels = []
        for r in b.get('relations', []):
            if r.get('对方编号') in idx['sources']:
                rels.extend(_split_relation(idx, r, b['id']))
            else:
                rels.append(r)
        b['relations'] = rels
        overlay[str(p)] = dump(b)
    # 事件
    for p in sorted((base / 'event').glob('*.json')):
        txt = _raw_read(p)
        if not any(s in txt for s in idx['sources']):
            continue
        b = json.loads(txt)
        ch = _ch_of(idx, b)
        for pt in b.get('参与人物') or []:
            _rewrite_person_refs(idx, pt, ch)
        overlay[str(p)] = dump(b)
    # 地点
    for p in sorted((base / 'place').glob('*.json')):
        txt = _raw_read(p)
        if not any(s in txt for s in idx['sources']):
            continue
        b = json.loads(txt)
        vis = []
        groups = {}
        for v in b.get('到访人物', []):
            pid = v.get('人物编号')
            if pid not in idx['sources']:
                vis.append(v)
                continue
            parts = {}
            order = []
            for h in v.get('回目', []):
                t = target_for(idx, pid, hui=h)
                if t not in parts:
                    parts[t] = []
                    order.append(t)
                parts[t].append(h)
            if not v.get('回目'):
                vis.append(v)
                continue
            for t in order:
                nv = dict(v)
                nv['人物编号'] = t
                nv['回目'] = parts[t]
                nv['出场章数'] = len(parts[t])
                vis.append(nv)
        # 同一人物被拆成多段时合并
        merged = []
        pos = {}
        for v in vis:
            k = v.get('人物编号') or v.get('人物')
            if k in pos and v.get('人物编号') in idx['info']:
                mv = merged[pos[k]]
                for h in v.get('回目', []):
                    if h not in mv['回目']:
                        mv['回目'].append(h)
                mv['出场章数'] = len(mv['回目'])
            else:
                pos[k] = len(merged)
                merged.append(v)
        b['到访人物'] = merged
        overlay[str(p)] = dump(b)
    # 器物
    for p in sorted((base / 'item').glob('*.json')):
        txt = _raw_read(p)
        if not any(s in txt for s in idx['sources']):
            continue
        b = json.loads(txt)
        for fl in b.get('流转记录', []):
            _rewrite_person_refs(idx, fl, _ch_of(idx, fl))
        overlay[str(p)] = dump(b)
    # 势力
    for p in sorted((base / 'faction').glob('*.json')):
        txt = _raw_read(p)
        if not any(s in txt for s in idx['sources']):
            continue
        b = json.loads(txt)
        for mr in b.get('成员记录') or []:
            _rewrite_person_refs(idx, mr, _ch_of(idx, mr))
        overlay[str(p)] = dump(b)
    # 回目
    cp = base / 'chapters.json'
    chs = json.loads(_raw_read(cp))
    for ch in chs:
        n = ch['章号']
        ch['人物编号'] = [target_for(idx, x, n) for x in ch.get('人物编号', [])]
        # 拆分后同一回若两人都出场则都列出（目前没有这种情况）
        for x in list(ch['人物编号']):
            pass
        for sc in ch.get('场景', []):
            for pt in sc.get('出场人物', []):
                _rewrite_person_refs(idx, pt, n)
    overlay[str(cp)] = dump(chs)
    return {'idx': idx, 'overlay': overlay, 'virtual': virtual}


_INSTALL_CACHE = {}
_INSTALL_LOCK = threading.RLock()


def install(root: Path):
    with _INSTALL_LOCK:
        return _install(root)


def _install(root: Path):
    """让 pathlib 读取基础层时透明地使用拆分后的内容。返回拆分索引或 None。"""
    sp = root / 'edits' / 'splits.yaml'
    content = _raw_read(sp) if sp.exists() else None
    key = str(root)
    cached = _INSTALL_CACHE.get(key)
    if (cached is not None and cached[0] == content and content is not None
            and getattr(Path, '_sanguo_split_installed', False)):
        data = cached[1]
        Path._sanguo_overlay = data['overlay']
        Path._sanguo_virtual = data['virtual']
        load_splits(root)
        return data['idx']
    data = build_overlay(root)
    if data:
        _INSTALL_CACHE.clear()
        _INSTALL_CACHE[key] = (content, data)
    else:
        _INSTALL_CACHE.pop(key, None)
    if not data:
        return None
    overlay, virtual = data['overlay'], data['virtual']
    if getattr(Path, '_sanguo_split_installed', False):
        Path._sanguo_overlay = overlay
        Path._sanguo_virtual = virtual
        return data['idx']
    orig_read = getattr(Path, '_sanguo_orig_read_text', None) or Path.read_text
    Path._sanguo_orig_read_text = orig_read
    orig_exists = Path.exists

    def read_text(self, *a, **k):
        s = str(self)
        ov = getattr(Path, '_sanguo_overlay', {})
        vt = getattr(Path, '_sanguo_virtual', {})
        if s in ov:
            return ov[s]
        if s in vt:
            return vt[s]
        return orig_read(self, *a, **k)

    def exists(self, *a, **k):
        s = str(self)
        if s in getattr(Path, '_sanguo_virtual', {}):
            return True
        return orig_exists(self, *a, **k)

    Path.read_text = read_text
    Path.exists = exists
    Path._sanguo_overlay = overlay
    Path._sanguo_virtual = virtual
    Path._sanguo_split_installed = True
    return data['idx']
