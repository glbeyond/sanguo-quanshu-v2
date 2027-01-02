#!/usr/bin/env python3
"""三国全书 V2.1 全维度建站与增量建站脚本。
- 全量建站 build()：合并 6 类实体、120 回、离线地图、核心关系网 graph.json、时间线 timeline.json、战役路线 campaigns.json。
- 增量建站 build_incremental(etype, eid)：单条编辑/审核通过/传图时仅重写受影响的 4–5 个文件（耗时 <0.1s，Windows 预计 0.5–1.5s）。
- 网站仅展示已写入 edits/ 的人工审核值，绝不展示 drafts/ 中未审草稿。
"""
import collections, json, shutil, time, threading
from pathlib import Path
import yaml
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import split_apply
import membership
import build_sanguozhi
import fast_yaml
from atomic_io import atomic_text, atomic_copy

ROOT = Path(__file__).resolve().parent.parent
TYPES = ['person', 'place', 'event', 'item', 'faction', 'lore']

CAMPAIGN_SPECS = [
    ('huangjin', '黄巾起义', 1, 2, '张角揭竿而起，东汉朝廷与各地义军征讨黄巾。'),
    ('dongzhuo', '讨伐董卓', 5, 9, '十八路诸侯会盟讨董，迁都长安，王允连环计诛董卓。'),
    ('guandu', '官渡之战', 25, 31, '曹操与袁绍在黄河以南展开决定北方霸权的关键决战。'),
    ('chibi', '赤壁之战', 43, 50, '曹操南下荆州，孙刘联军于赤壁火攻大破曹军，奠定三分格局。'),
    ('hanzhong', '汉中之战', 70, 73, '刘备与曹操围绕汉中展开攻防，黄忠斩夏侯渊，刘备进位汉中王。'),
    ('fancheng', '樊城襄阳之战', 73, 77, '关羽水淹七军威震华夏，吕蒙白衣渡江袭取荆州。'),
    ('yiling', '夷陵之战', 81, 84, '刘备伐吴复仇，陆逊火烧连营七百里，刘备退守白帝城。'),
    ('nanzheng', '七擒孟获南征', 87, 91, '诸葛亮率军平定南中，七擒七纵孟获。'),
    ('beifa', '诸葛亮北伐', 91, 104, '诸葛亮六出祁山北伐曹魏，与司马懿相持直至五丈原。'),
    ('mieshu', '魏灭蜀之战', 116, 119, '钟会攻剑阁、邓艾偷渡阴平，蜀汉后主刘禅出降。'),
]

def load_yaml(path: Path):
    return fast_yaml.loads(path.read_text(encoding='utf-8'))

def field_basis(ed: dict) -> dict:
    """人工字段的出处依据（edits/<类型>/<编号>.yaml 顶层「字段依据」，可选）。只保留非空文字。"""
    b = (ed or {}).get('字段依据') or {}
    if not isinstance(b, dict):
        return {}
    return {str(k): str(v).strip() for k, v in b.items() if v is not None and str(v).strip()}

def media_subdir(etype: str) -> str:
    return 'avatars' if etype == 'person' else etype

def compute_person_tier(ch: int, rels: int) -> str:
    if ch >= 20 or (ch >= 15 and rels >= 25): return '核心'
    if ch >= 5 or (ch >= 4 and rels >= 10): return '重要'
    if ch >= 2 or rels >= 3: return '次要'
    return '龙套'

def resolve_place_geo(primary: dict, raws: list[dict], custom: dict):
    """三层合并地点地理字段：人工层 edits/place/<id>.yaml 永远优先于 AI 层 base/yanyi/place/<id>.json。"""
    base_modern = primary.get('今地名') or next((x.get('今地名') for x in raws if x.get('今地名')), '') or None
    man_modern = custom.get('今地名') or None
    modern = man_modern if man_modern else base_modern
    modern_src = '人工' if man_modern else ('AI' if base_modern else '待填')

    base_zhou = primary.get('所属州') or next((x.get('所属州') for x in raws if x.get('所属州')), '') or None
    man_zhou = custom.get('所属州') or None
    zhou = man_zhou if man_zhou else base_zhou
    zhou_src = '人工' if man_zhou else ('AI' if base_zhou else '待填')

    base_coord = primary.get('坐标') or next((x.get('坐标') for x in raws if x.get('坐标')), None)
    base_conf = primary.get('坐标可信度') or ('low' if base_coord else 'none')
    man_lat, man_lng = custom.get('纬度'), custom.get('经度')
    man_conf = custom.get('坐标可信度') or None

    if man_conf == 'none':
        coord, conf, coord_src = None, 'none', '人工'
    elif man_lat is not None and man_lng is not None:
        coord = {'lat': float(man_lat), 'lng': float(man_lng)}
        conf = man_conf or 'high'
        coord_src = '人工'
    else:
        coord = base_coord if (base_coord and base_conf != 'none') else None
        conf = man_conf or (base_conf if coord else 'none')
        coord_src = '人工' if man_conf else ('AI' if coord else '未定位')
    return coord, conf, coord_src, zhou, zhou_src, modern, modern_src

def map_faction_code(fname: str) -> str:
    if not fname: return ''
    if any(k in fname for k in ('魏', '曹操', '曹丕', '曹叡', '司马')): return 'wei'
    if any(k in fname for k in ('蜀', '刘备', '刘禅', '季汉')): return 'shu'
    if any(k in fname for k in ('吴', '孙权', '孙策', '孙坚', '江东')): return 'wu'
    return ''

def infer_place_faction(name: str, zhou: str, visitors: list[dict], person_primary_faction: dict) -> str:
    scores = {'wei': 0, 'shu': 0, 'wu': 0}
    for v in visitors[:40]:
        pid = v.get('人物编号')
        fc = map_faction_code(person_primary_faction.get(pid, '')) if pid else ''
        if fc:
            scores[fc] += int(v.get('出场章数') or 1)
    best = max(scores.items(), key=lambda kv: kv[1])
    if best[1] > 0:
        return best[0]
    if zhou in ('益州',): return 'shu'
    if zhou in ('扬州', '交州'): return 'wu'
    if zhou in ('司隶', '豫州', '兖州', '青州', '冀州', '幽州', '并州', '凉州', '徐州'): return 'wei'
    return ''

def _hui_to_num(h: str) -> int:
    if not h: return 9999
    import re as _re
    m = _re.search(r'第(.+?)回', str(h))
    t = m.group(1) if m else str(h)
    if t.isdigit(): return int(t)
    dig = {'零':0,'〇':0,'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
    n, cur, ok = 0, 0, False
    for ch in t:
        if ch in dig: cur = dig[ch]; ok = True
        elif ch in ('十', '百'): n += (cur or 1) * (10 if ch == '十' else 100); cur = 0; ok = True
        else: return 9999
    return n + cur if ok else 9999

def merge_person_bases(bases: list[dict]) -> dict:
    if len(bases) == 1:
        return bases[0]
    primary = bases[0]
    alias_map = collections.OrderedDict()
    for b in bases:
        if b is not primary:
            alias_map.setdefault(b['ai_name'], {
                'name': b['ai_name'],
                '书籍': b['aliases'][0]['书籍'] if b.get('aliases') else '三国演义',
                '首次出现': b.get('stats', {}).get('首次出场'),
                '人工改过': False,
            })
        for a in b.get('aliases', []):
            alias_map.setdefault(a['name'], a)
    app_map = collections.OrderedDict()
    for b in bases:
        for ap in b.get('appearances', []):
            key = ap['原文描写']
            if key not in app_map:
                app_map[key] = {'回目': list(ap['回目']), '原文描写': key, '出处': list(ap.get('出处', []))}
            else:
                for h in ap['回目']:
                    if h not in app_map[key]['回目']: app_map[key]['回目'].append(h)
    rel_list = []
    for b in bases: rel_list.extend(b.get('relations', []))
    items, seen_i = [], set()
    for b in bases:
        for it in b.get('items', []):
            sig = (it.get('章号'), it.get('器物'), it.get('动作'))
            if sig not in seen_i: seen_i.add(sig); items.append(it)
    items.sort(key=lambda x: (x.get('章号', 0), x.get('器物', '')))
    exps, seen_e = [], set()
    for b in bases:
        for ex in b.get('experiences', []):
            sig = (ex.get('章号'), ex.get('事件'))
            if sig not in seen_e: seen_e.add(sig); exps.append(ex)
    exps.sort(key=lambda x: (x.get('章号', 0), x.get('事件', '')))
    all_chs = collections.OrderedDict()
    first_ref = last_ref = None
    for b in bases:
        st = b.get('stats', {})
        for h in st.get('出场回目', []): all_chs[h] = True
        fr, lr = st.get('首次出场'), st.get('最后出场')
        if fr and (first_ref is None or fr.get('章号', 9999) < first_ref.get('章号', 9999)): first_ref = fr
        if lr and (last_ref is None or lr.get('章号', -1) > last_ref.get('章号', -1)): last_ref = lr
    return {
        'id': primary['id'], 'type': 'person', 'book': primary['book'], 'ai_name': primary['ai_name'],
        '_meta': primary.get('_meta', {}),
        'aliases': list(alias_map.values()), 'appearances': list(app_map.values()),
        'relations': rel_list, 'items': items, 'experiences': exps,
        'stats': {'出场章数': len(all_chs), '首次出场': first_ref, '最后出场': last_ref, '关系人数': len(rel_list), '出场回目': list(all_chs.keys())},
    }

def merge_stats(bases: list[dict]) -> dict:
    all_chs = collections.OrderedDict()
    first_ref = last_ref = None
    for b in bases:
        st = b.get('stats', {})
        for h in st.get('出场回目', []): all_chs[h] = True
        fr, lr = st.get('首次出场'), st.get('最后出场')
        if fr and (first_ref is None or fr.get('章号', 9999) < first_ref.get('章号', 9999)): first_ref = fr
        if lr and (last_ref is None or lr.get('章号', -1) > last_ref.get('章号', -1)): last_ref = lr
    return {'出场章数': len(all_chs), '首次出场': first_ref, '最后出场': last_ref, '出场回目': list(all_chs.keys())}


def evidence_list(v):
    """原文依据统一为完整引句列表。字符串不能直接 list()，否则会被拆成单字。"""
    if v is None or v == '':
        return []
    if isinstance(v, str):
        return [v]
    return list(v)

def rewrite_relations(relations, self_id, absorbed_p, display_p):
    grouped = collections.OrderedDict()
    for r in relations:
        oid = absorbed_p.get(r.get('对方编号'), r.get('对方编号')) if r.get('对方编号') else None
        if oid == self_id: continue
        other_name = display_p.get(oid, r.get('对方')) if oid else r.get('对方')
        key = oid or other_name
        if key not in grouped:
            grouped[key] = {'对方': other_name, '对方编号': oid, '关系大类': r.get('关系大类') or '其他', '阶段': collections.OrderedDict()}
        for st in r.get('阶段', []):
            rt = st['关系']
            if rt not in grouped[key]['阶段']:
                grouped[key]['阶段'][rt] = {'关系': rt, '回目': list(st.get('回目', [])), '原文依据': evidence_list(st.get('原文依据', [])), '出处': list(st.get('出处', []))}
            else:
                dst = grouped[key]['阶段'][rt]
                for h in st.get('回目', []):
                    if h not in dst['回目']: dst['回目'].append(h)
                for ev in evidence_list(st.get('原文依据', [])):
                    if ev not in dst['原文依据'] and len(dst['原文依据']) < 5: dst['原文依据'].append(ev)
    return [{'对方': v['对方'], '对方编号': v['对方编号'], '关系大类': v['关系大类'], '阶段': list(v['阶段'].values())} for v in grouped.values()]

import functools, hashlib, os, re

_SITE_TEXT_SUFFIXES = {'.json', '.js', '.mjs', '.cjs', '.html', '.htm', '.css', '.md', '.yaml', '.yml',
                       '.txt', '.csv', '.tsv', '.svg', '.py', '.sh', '.rst', '.xml', '.toml', '.ini'}
_SITE_IGNORED = {'.DS_Store', 'Thumbs.db', 'desktop.ini'}

def _site_content(path: Path) -> bytes:
    # 与发布时一致：文本忽略 CRLF/LF 差异，二进制逐字节计算。
    data = path.read_bytes()
    if path.suffix.lower() in _SITE_TEXT_SUFFIXES and b'\r\n' in data:
        try:
            data.decode('utf-8')
        except UnicodeDecodeError:
            return data
        return data.replace(b'\r\n', b'\n')
    return data

def _write_site_if_changed(path: Path, text: str):
    data = text.encode('utf-8')
    if not path.exists() or path.read_bytes() != data:
        atomic_text(path, text)

def update_site_cache_version():
    """按各文件内容给页面中的 JS/CSS 和装饰图片加版本号，并生成全站内容版本。"""
    site = ROOT / 'site'
    hashes = {}

    def file_hash(rel):
        if rel not in hashes:
            hashes[rel] = hashlib.sha256(_site_content(site / rel)).hexdigest()[:12]
        return hashes[rel]

    def stamp(url, allowed_suffixes):
        m = re.fullmatch(r'(?:\./)?([^?#:\\]+?)(?:\?v=[0-9a-f]+)?', url)
        if not m:
            return url
        rel = m.group(1)
        parts = rel.split('/')
        if rel.startswith('/') or any(p in ('', '.', '..') for p in parts):
            return url
        p = site / rel
        if p.suffix.lower() not in allowed_suffixes or not p.is_file():
            return url
        return rel + '?v=' + file_hash(rel)

    image_suffixes = {'.webp', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.avif'}

    # CSS 中的背景图片先加版本号，再计算 CSS 自身的版本号。
    for css in sorted(site.glob('*.css')):
        raw = css.read_bytes()
        text = raw.decode('utf-8').replace('\r\n', '\n')
        def css_url(m):
            quote, url = m.group(1), m.group(2)
            return 'url(' + quote + stamp(url, image_suffixes) + quote + ')'
        updated = re.sub(r"""url\(\s*([\x22\x27])((?:assets|media)/[^"']+)\1\s*\)""", css_url, text)
        _write_site_if_changed(css, updated)
        hashes.pop(css.relative_to(site).as_posix(), None)

    tag_re = re.compile(r'<(script|link|img)\b[^>]*>', re.I)
    attr_re = re.compile(r"(\s)(src|href)(\s*=\s*)([\x22\x27])(.*?)\4", re.I)

    def stamp_tag(m):
        tag, whole = m.group(1).lower(), m.group(0)
        def stamp_attr(a):
            attr, quote, url = a.group(2).lower(), a.group(4), a.group(5)
            if tag == 'script' and attr == 'src':
                url = stamp(url, {'.js', '.mjs'})
            elif tag == 'link' and attr == 'href' and 'stylesheet' in whole.lower():
                url = stamp(url, {'.css'})
            elif tag == 'img' and attr == 'src' and url.startswith('assets/'):
                url = stamp(url, image_suffixes)
            return a.group(1) + a.group(2) + a.group(3) + quote + url + quote
        return attr_re.sub(stamp_attr, whole)

    for page in sorted(site.glob('*.html')):
        text = page.read_bytes().decode('utf-8').replace('\r\n', '\n')
        _write_site_if_changed(page, tag_re.sub(stamp_tag, text))

    h = hashlib.sha256()
    files = []
    for dirpath, dirnames, filenames in os.walk(site):
        dirnames[:] = [d for d in dirnames if d not in ('.git', '__pycache__')]
        for fn in filenames:
            if fn in _SITE_IGNORED:
                continue
            p = Path(dirpath) / fn
            rel = p.relative_to(site).as_posix()
            if rel != 'version.json' and p.is_file():
                files.append((rel, p))
    for rel, p in sorted(files, key=lambda x: x[0]):
        digest = hashlib.sha256(_site_content(p)).digest()
        h.update(rel.encode('utf-8') + b'\0' + digest)
    doc = json.dumps({'v': h.hexdigest()[:16]}, ensure_ascii=False) + '\n'
    _write_site_if_changed(site / 'version.json', doc)

_cache_build_state = threading.local()

def _with_cache_version(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        depth = getattr(_cache_build_state, 'depth', 0)
        _cache_build_state.depth = depth + 1
        try:
            result = fn(*args, **kwargs)
            if depth == 0:
                update_site_cache_version()
            return result
        finally:
            _cache_build_state.depth = depth
    return wrapped

@_with_cache_version
def build_incremental(etype: str, eid: str) -> dict:
    """增量重建单条词条（仅更新该条目的 merged JSON、site JSON、对应列表索引与全站搜索索引，以及单张媒体图片）。"""
    t0 = time.time()
    mp_path = ROOT / 'merged' / etype / f'{eid}.json'
    if not mp_path.exists():
        return build()

    if etype == 'person' and split_apply.load_splits(ROOT):
        # 同名拆分会影响其他人物、事件、地点等的关联，单条增量重建无法同步，改为全量重建。
        return build()
    merged = json.loads(mp_path.read_text(encoding='utf-8'))
    ed_path = ROOT / 'edits' / etype / f'{eid}.yaml'
    ed = load_yaml(ed_path) if ed_path.exists() else {}
    ed = ed or {}

    old_name = merged.get('显示名')
    new_name = (ed.get('显示名') or '').strip() or merged.get('原AI名') or old_name
    merged['显示名'] = new_name
    merged['审核状态'] = ed.get('审核状态') or '待核'
    merged.setdefault('字段来源', {})['显示名'] = '人工修改' if new_name != merged.get('原AI名') else 'AI'

    custom = ed.get('自定义字段') or {}
    if field_basis(ed):
        merged['字段依据'] = field_basis(ed)
    else:
        merged.pop('字段依据', None)
    sub = media_subdir(etype)
    src_m = ROOT / 'media' / sub
    dst_m = ROOT / 'site' / 'media' / sub
    dst_m.mkdir(parents=True, exist_ok=True)

    if etype == 'person':
        av = custom.get('头像')
        if av and (src_m / av).exists():
            atomic_copy(src_m / av, dst_m / av)
        else:
            av = None
        merged['自定义字段'] = {
            '头像': av, '字': custom.get('字') or None,
            '籍贯': custom.get('籍贯') or None, '人物小传': custom.get('人物小传') or None,
        }
        merged['字段来源'].update({
            '头像': '人工' if av else '待填', '字': '人工' if custom.get('字') else '待填',
            '籍贯': '人工' if custom.get('籍贯') else '待填', '人物小传': '人工' if custom.get('人物小传') else '待填',
        })
        yy = (merged.get('分书资料') or {}).get('yanyi') or {}
        st = yy.get('统计') or {}
        ai_tier = compute_person_tier(st.get('出场章数', 0), st.get('关系人数', 0))
        merged['等级'] = (ed.get('等级') or '').strip() or ai_tier
        merged['字段来源']['等级'] = '人工修改' if ed.get('等级') else 'AI'

        # Recompute aliases from base + edit
        be = (ed.get('分书修改') or {}).get('yanyi') or {}
        ah = be.get('别名处理') or {}
        del_set = {x['别名'] if isinstance(x, dict) else x for x in ah.get('删除', [])}
        add_list = [x['别名'] if isinstance(x, dict) else x for x in ah.get('补充', [])]
        base_paths = [ROOT / 'base' / 'yanyi' / 'person' / f'{eid}.json'] + [
            ROOT / 'base' / 'yanyi' / 'person' / f"{m['id']}.json" for m in merged.get('合并来源') or []
        ]
        raw_bases = [json.loads(p.read_text(encoding='utf-8')) for p in base_paths if p.exists()]
        if raw_bases:
            b = merge_person_bases(raw_bases)
            ai_als = [a['name'] for a in b.get('aliases', []) if a['name'] != new_name]
            if b.get('ai_name') and b['ai_name'] != new_name and b['ai_name'] not in ai_als:
                ai_als.insert(0, b['ai_name'])
            final_als = [a for a in ai_als if a not in del_set] + [a for a in add_list if a and a != new_name and a not in ai_als]
            yy['别名'] = final_als
            yy['已删除别名'] = ah.get('删除', [])
            yy.setdefault('字段来源', {})['别名'] = 'AI（人工删改）' if (del_set or add_list) else 'AI'
    else:
        img = custom.get('图片')
        if img and (src_m / img).exists():
            atomic_copy(src_m / img, dst_m / img)
        else:
            img = None
        if etype == 'place':
            bp = ROOT / 'base' / 'yanyi' / 'place' / f'{eid}.json'
            primary = json.loads(bp.read_text(encoding='utf-8')) if bp.exists() else {}
            coord, conf, coord_src, zhou, zhou_src, modern, modern_src = resolve_place_geo(primary, [primary], custom)
            merged['坐标'] = coord
            merged['坐标可信度'] = conf
            merged['所属州'] = zhou
            merged['今地名'] = modern
            merged['自定义字段'] = {
                '图片': img, '简介': custom.get('简介') or None, '今地名': modern,
                '所属州': zhou, '纬度': custom.get('纬度'), '经度': custom.get('经度'), '坐标可信度': custom.get('坐标可信度'),
            }
            merged['字段来源'].update({
                '图片': '人工' if img else '待填', '简介': '人工' if custom.get('简介') else '待填',
                '今地名': modern_src, '所属州': zhou_src, '坐标': coord_src,
            })
        else:
            merged['自定义字段'] = {'图片': img, '简介': custom.get('简介') or None}
            merged['字段来源'].update({'图片': '人工' if img else '待填', '简介': '人工' if custom.get('简介') else '待填'})

    txt = json.dumps(merged, ensure_ascii=False, indent=1)
    atomic_text(mp_path, txt)
    atomic_text(ROOT / 'site' / 'data' / etype / f'{eid}.json', txt)

    # Patch index_<etype>.json (and index.json if person)
    idx_path = ROOT / 'site' / 'data' / f'index_{etype}.json'
    if idx_path.exists():
        rows = json.loads(idx_path.read_text(encoding='utf-8'))
        for row in rows:
            if row['id'] == eid:
                row['name'] = new_name
                row['status'] = merged['审核状态']
                if etype == 'person':
                    row['tier'] = merged['等级']
                    row['avatar'] = merged['自定义字段']['头像']
                    row['zi'] = merged['自定义字段']['字']
                    row['jiguan'] = merged['自定义字段']['籍贯']
                    row['has_bio'] = bool(merged['自定义字段']['人物小传'])
                    row['aliases'] = sorted((merged.get('分书资料', {}).get('yanyi', {}).get('别名')) or [])
                else:
                    row['img'] = merged['自定义字段'].get('图片')
                    row['has_bio'] = bool(merged['自定义字段'].get('简介'))
                break
        idx_txt = json.dumps(rows, ensure_ascii=False)
        atomic_text(idx_path, idx_txt)
        if etype == 'person':
            atomic_text(ROOT / 'site' / 'data' / 'index.json', idx_txt)

    # Patch search_all.json if display name or aliases changed
    sa_path = ROOT / 'site' / 'data' / 'search_all.json'
    if sa_path.exists():
        sa = json.loads(sa_path.read_text(encoding='utf-8'))
        for r in sa:
            if r['t'] == etype and r['id'] == eid:
                r['n'] = new_name
                if etype == 'person':
                    r['a'] = sorted((merged.get('分书资料', {}).get('yanyi', {}).get('别名')) or [])[:10]
                break
        atomic_text(sa_path, json.dumps(sa, ensure_ascii=False))

    if etype == 'place':
        if (ROOT / 'site' / 'data' / 'chapters.json').exists():
            write_person_places()
        mp_json = ROOT / 'site' / 'data' / 'map.json'
        if mp_json.exists():
            meta_path = ROOT / 'site' / 'data' / 'map_incremental.json'
            if not meta_path.exists():
                return build()
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
            mdoc = json.loads(mp_json.read_text(encoding='utf-8'))
            yb = (mdoc.get('books') or {}).get('yanyi')
            if yb is not None:
                yy = (merged.get('分书资料') or {}).get('yanyi') or {}
                coord = merged.get('坐标')
                conf = merged.get('坐标可信度') or 'none'
                yb['nodes'] = [n for n in yb.get('nodes', []) if n['id'] != eid]
                yb['unplotted'] = [n for n in yb.get('unplotted', []) if n['id'] != eid]
                if coord and conf != 'none':
                    evs = yy.get('发生事件') or []
                    vis = yy.get('到访人物') or []
                    st = yy.get('统计') or {}
                    chs = sorted({_hui_to_num(h) for h in (st.get('出场回目') or []) if _hui_to_num(h) < 9999})
                    yb['nodes'].append({
                        'id': eid, 'name': new_name, 'aliases': yy.get('别名') or [],
                        'lat': coord['lat'], 'lng': coord['lng'], 'conf': conf,
                        'modern': merged.get('今地名') or '', 'zhou': merged.get('所属州') or '',
                        'type': yy.get('地点类型', '区域'), 'tier': yy.get('层级', 'site'),
                        'parent': yy.get('上级地点') or '', 'parent_id': yy.get('上级地点编号'),
                        'faction': infer_place_faction(new_name, merged.get('所属州') or '', vis, meta['person_primary_faction']), 'ch': st.get('出场章数', 0), 'ev': len(evs), 'vis': len(vis),
                        'first': (st.get('首次出场') or {}).get('回目', ''),
                        'first_ch': chs[0] if chs else 999, 'last_ch': chs[-1] if chs else 0, 'chs': chs,
                        'events': [{'id': e.get('事件编号'), 'ch': e.get('章号', 0), 'hui': e.get('回目', ''), 'n': e.get('事件', ''), 't': e.get('类型', '')} for e in evs],
                        'visitors': [{'id': v.get('人物编号'), 'n': v.get('人物', ''), 'c': v.get('出场章数', 1)} for v in vis[:30]],
                        'children': [{'id': c.get('编号'), 'n': c.get('名称', '')} for c in (yy.get('下级地点') or [])[:20]],
                        'lore': meta['lore'].get(eid, []), 'items': meta['items'].get(eid, []),
                    })
                    yb['nodes'].sort(key=lambda x: (-x['ev'], -x['ch']))
                else:
                    yb['unplotted'].append({
                        'id': eid, 'name': new_name, 'type': yy.get('地点类型', '区域'),
                        'ch': (yy.get('统计') or {}).get('出场章数', 0), 'ev': len(yy.get('发生事件') or []),
                        'parent': yy.get('上级地点') or '',
                    })
                    yb['unplotted'].sort(key=lambda x: (-x['ev'], -x['ch']))
                atomic_text(mp_json, json.dumps(mdoc, ensure_ascii=False))
    dt = time.time() - t0
    return {'mode': 'incremental', 'entity': f'{etype}/{eid}', 'seconds': round(dt, 3)}

def write_person_places():
    """按书分别由地点的到访人物反向生成 {书目: {人物编号: 到过的地点}}，不同书目不混用。"""
    out = collections.defaultdict(lambda: collections.defaultdict(list))
    order = {c['num']: c['hui'] for c in json.loads((ROOT / 'site' / 'data' / 'chapters.json').read_text(encoding='utf-8'))}
    nums = {h: n for n, h in order.items()}
    books = load_yaml(ROOT / 'books.yaml')['books']
    for bc in books:
        out[bc] = collections.defaultdict(list)
    for f in sorted((ROOT / 'site' / 'data' / 'place').glob('*.json')):
        d = json.loads(f.read_text(encoding='utf-8'))
        for bc, bd in (d.get('分书资料') or {}).items():
            if not bd or bd.get('状态') != '已对应': continue
            for v in bd.get('到访人物') or []:
                pid = v.get('人物编号')
                if not pid: continue
                _hs = list(dict.fromkeys(v.get('回目') or []))
                _cs = sorted({nums[h] for h in _hs if h in nums})
                out[bc][pid].append({'地点编号': d['id'], '地点': d.get('显示名'), '回目': _hs, '章号': _cs})
    for bc, people in out.items():
        for pid, lst in people.items():
            if bc == 'yanyi':
                lst.sort(key=lambda x: (min((nums.get(h, 9999) for h in x['回目']), default=9999), x['地点编号']))
            else:
                lst.sort(key=lambda x: x['地点编号'])
    atomic_text(ROOT / 'site' / 'data' / 'person_places.json', json.dumps(out, ensure_ascii=False))

@_with_cache_version
def build():
    t0 = time.time()
    books = load_yaml(ROOT / 'books.yaml')['books']
    fields = load_yaml(ROOT / 'fields.yaml')
    split_idx = split_apply.install(ROOT)
    registry = load_yaml(ROOT / 'registry' / 'entities.yaml')
    era_path = ROOT / 'base' / 'yanyi' / 'chapter_eras.json'
    chapter_eras = json.loads(era_path.read_text(encoding='utf-8')) if era_path.exists() else {}

    entries_by_type = collections.defaultdict(list)
    for e in registry['entities']:
        entries_by_type[e['type']].append(e)
    if split_idx:
        known = {e['id'] for e in entries_by_type['person']}
        for nid, m in split_idx['new_people'].items():
            if nid not in known:
                entries_by_type['person'].append({'id': nid, 'type': 'person', 'books': {'yanyi': {'状态': '已对应', 'ai_name': m['原名'], 'ai_aliases': []}}})

    edits_by_type = {t: {} for t in TYPES}
    absorbed = {t: {} for t in TYPES}
    sources_by_target = {t: collections.defaultdict(list) for t in TYPES}
    display = {t: {} for t in TYPES}
    ai_name_to_id = {t: {} for t in TYPES}

    for t in TYPES:
        ed_dir = ROOT / 'edits' / t
        ed_dir.mkdir(parents=True, exist_ok=True)
        for p in sorted(ed_dir.glob('*.yaml')):
            ed = load_yaml(p)
            if not ed or not ed.get('id'): continue
            eid = ed['id']
            edits_by_type[t][eid] = ed
            for m in ed.get('合并来源') or []:
                sid = m.get('id')
                if sid and sid != eid:
                    absorbed[t][sid] = eid
                    sources_by_target[t][eid].append(m)

    link_dec = build_sanguozhi.load_link_decisions(ROOT)
    for sid, info in (link_dec.get('confirmed') or {}).items():
        tid = info.get('target_id') if isinstance(info, dict) else info
        if tid and tid != sid:
            absorbed['person'][sid] = tid
            sources_by_target['person'][tid].append({'id': sid, '说明': '三国志关联确认'})

    for t in TYPES:
        for e in entries_by_type[t]:
            eid = e['id']
            bks = e.get('books') or {}
            ai_nm = (bks.get('yanyi') or {}).get('ai_name') or (bks.get('sanguozhi') or {}).get('ai_name') or eid
            target_id = absorbed[t].get(eid, eid)
            ai_name_to_id[t][ai_nm] = target_id
            if eid in absorbed[t]: continue
            ed = edits_by_type[t].get(eid) or {}
            if t == 'event':
                for bc in ('yanyi', 'sanguozhi'):
                    bp = ROOT / 'base' / bc / 'event' / f'{eid}.json'
                    if bp.exists():
                        ai_nm = json.loads(bp.read_text(encoding='utf-8')).get('ai_name', ai_nm)
                        break
            display[t][eid] = (ed.get('显示名') or '').strip() or ai_nm
            if split_idx and t == 'person' and eid in split_idx['info'] and not (ed.get('显示名') or '').strip():
                display[t][eid] = split_idx['info'][eid].get('显示名') or ai_nm

    def resolve(t, raw_id=None, raw_name=None):
        if raw_id:
            tid = absorbed[t].get(raw_id, raw_id)
            if tid in display[t]: return tid, display[t][tid]
        if raw_name and raw_name in ai_name_to_id[t]:
            tid = ai_name_to_id[t][raw_name]
            return tid, display[t].get(tid, raw_name)
        return None, raw_name

    for t in TYPES:
        sub = media_subdir(t)
        src_m, dst_m = ROOT / 'media' / sub, ROOT / 'site' / 'media' / sub
        src_m.mkdir(parents=True, exist_ok=True); dst_m.mkdir(parents=True, exist_ok=True)
        source_files = [f for f in src_m.glob('*') if f.is_file()]
        source_names = {f.name for f in source_files}
        for old_f in dst_m.glob('*'):
            if old_f.is_file() and old_f.name not in source_names: old_f.unlink()
        for f in source_files:
            atomic_copy(f, dst_m / f.name)

    person_factions = collections.defaultdict(list)
    place_events = collections.defaultdict(list)
    person_events_map = collections.defaultdict(list)
    event_cache = {}

    for e in entries_by_type['event']:
        eid = e['id']
        if eid in absorbed['event']: continue
        bp = ROOT / 'base' / 'yanyi' / 'event' / f'{eid}.json'
        if not bp.exists(): continue
        b = json.loads(bp.read_text(encoding='utf-8'))
        lid, lname = resolve('place', b.get('地点编号'), b.get('地点'))
        parts, seen_p = [], set()
        for pt in b.get('参与人物') or []:
            pid, pname = resolve('person', pt.get('人物编号'), pt.get('人物'))
            k = pid or pname
            if k not in seen_p:
                seen_p.add(k); parts.append({'人物': pname, '人物编号': pid})
        event_cache[eid] = (b, lid, lname, parts)
        if lid:
            place_events[lid].append({'事件编号': eid, '回目': b['回目'], '章号': b['章号'], '事件': display['event'][eid], '类型': b['事件类型']})
        for pt in parts:
            if pt['人物编号']:
                person_events_map[pt['人物编号']].append({
                    '事件编号': eid, '回目': b['回目'], '章号': b['章号'], '事件': display['event'][eid],
                    '类型': b['事件类型'], '地点': lname or '', '地点编号': lid, '原文依据': b.get('原文依据', ''),
                })

    faction_ai_rows = []
    hidden_map = {}
    manual_rows = []
    mem_active = False
    faction_ids = [e['id'] for e in entries_by_type['faction']]
    mem_ctx = {
        'faction_ids': faction_ids,
        'absorbed_faction': absorbed['faction'], 'absorbed_person': absorbed['person'],
        'display_faction': display['faction'], 'display_person': display['person'],
        'resolve_person': lambda rid, rname: resolve('person', rid, rname),
    }
    faction_ai_rows = membership.collect_ai_rows(mem_ctx)
    hidden_map = membership.match_hidden(faction_ai_rows, membership.load_hidden())
    manual_rows = membership.resolve_manual(membership.load_records(), mem_ctx)
    mem_active = bool(hidden_map or manual_rows)
    for r in faction_ai_rows:
        if r['AI行键'] in hidden_map or not r['成员编号']:
            continue
        person_factions[r['成员编号']].append({
            '势力编号': r['势力编号'], '势力': r['势力'],
            '职务': r['职务'], '动作': r['动作'], '回目': r['回目'],
            '章号': r['章号'],
        })
    for m in manual_rows:
        person_factions[m['人物编号']].append(membership.person_row(m))

    # Map person -> primary faction name for timeline filtering
    person_primary_faction = {}
    for pid, flist in person_factions.items():
        fc = collections.Counter(f['势力'] for f in flist)
        person_primary_faction[pid] = fc.most_common(1)[0][0]

    sgz_event_cache, sgz_person_events, sgz_place_events, sgz_person_factions = build_sanguozhi.collect_sgz_events_and_factions(
        ROOT, entries_by_type, absorbed, display, resolve
    )
    sgz_core_rels = {}

    for t in TYPES:
        for d in (ROOT / 'merged' / t, ROOT / 'site' / 'data' / t):
            d.mkdir(parents=True, exist_ok=True)
            active = set(display[t].keys())
            for old_f in d.glob('*.json'):
                if old_f.stem not in active: old_f.unlink()

    indexes = {t: [] for t in TYPES}
    search_all = []
    map_nodes = []
    map_unplotted = []
    map_node_by_id = {}
    place_lore_map = collections.defaultdict(list)
    place_item_map = collections.defaultdict(list)
    core_person_rels = {}

    def write_entity(t: str, eid: str, obj: dict):
        # 非人物词条：其他书目仅读取各自 base/<书目>/ 下的资料；分书人工修订写入对应书目。
        if t != 'person':
            ed = edits_by_type[t].get(eid) or {}
            book_edits = ed.get('分书修改') or {}
            bd_all = obj.setdefault('分书资料', {})
            for bc, binfo in books.items():
                if bc != 'yanyi' and binfo.get('状态') == '已导入':
                    bp = ROOT / 'base' / bc / t / f"{obj['id']}.json"
                    if bp.exists() and (bd_all.get(bc) or {}).get('状态') != '已对应':
                        raw = json.loads(bp.read_text(encoding='utf-8'))
                        data = {k: v for k, v in raw.items() if k not in ('id', 'type', 'book', '_meta', 'ai_name')}
                        if 'aliases' in data:
                            data['别名'] = [a['name'] if isinstance(a, dict) else a for a in data.pop('aliases')]
                        bd_all[bc] = {**data, '书名': binfo['书名'], '状态': '已对应'}
                be = book_edits.get(bc) or {}
                if bd_all.get(bc) and bd_all[bc].get('状态') == '已对应':
                    if be.get('自定义字段'):
                        bd_all[bc]['自定义字段'] = dict(be['自定义字段'])
                    ah = be.get('别名处理') or {}
                    if ah:
                        dels = {x['别名'] if isinstance(x, dict) else x for x in ah.get('删除', [])}
                        adds = [x['别名'] if isinstance(x, dict) else x for x in ah.get('补充', [])]
                        als = [a for a in bd_all[bc].get('别名', []) if a not in dels]
                        bd_all[bc]['别名'] = als + [a for a in adds if a and a not in als]
        _basis = field_basis(edits_by_type[t].get(eid) or {})
        if _basis:
            obj['字段依据'] = _basis
        else:
            obj.pop('字段依据', None)
        txt = json.dumps(obj, ensure_ascii=False, indent=1)
        atomic_text(ROOT / 'merged' / t / f'{eid}.json', txt)
        atomic_text(ROOT / 'site' / 'data' / t / f'{eid}.json', txt)

    # --- A. PERSON ---
    av_dir = ROOT / 'media' / 'avatars'
    tier_counts = collections.Counter()
    for e in entries_by_type['person']:
        eid = e['id']
        if eid in absorbed['person']: continue
        ed = edits_by_type['person'].get(eid) or {}
        dname = display['person'][eid]
        ai_nm = e['books']['yanyi']['ai_name']
        custom = ed.get('自定义字段') or {}
        av = custom.get('头像')
        if av and not (av_dir / av).exists(): av = None
        review_status = ed.get('审核状态') or '待核'

        merged = {
            'id': eid, 'type': 'person', '显示名': dname, '原AI名': ai_nm,
            '审核状态': review_status,
            '合并来源': sources_by_target['person'].get(eid, []),
            '自定义字段': {'头像': av, '字': custom.get('字') or None, '籍贯': custom.get('籍贯') or None, '人物小传': custom.get('人物小传') or None},
            '字段来源': {
                '显示名': '人工修改' if dname != ai_nm else 'AI',
                '头像': '人工' if av else '待填', '字': '人工' if custom.get('字') else '待填',
                '籍贯': '人工' if custom.get('籍贯') else '待填', '人物小传': '人工' if custom.get('人物小传') else '待填',
            },
            '分书资料': {},
        }
        all_als, book_codes = set(), []
        ch_cnt = rel_cnt = 0
        sgz_ch = sgz_rels = 0
        sgz_first = ''
        sgz_chs_list = []
        sgz_rels_list = []
        sgz_pending_flag = False
        sgz_pending_reason = None
        first_h = last_h = ''
        yy_rels = []

        for bcode, binfo in books.items():
            src_paths = [p for p in [ROOT / 'base' / bcode / 'person' / f'{eid}.json'] +
                         [ROOT / 'base' / bcode / 'person' / f"{m['id']}.json" for m in sources_by_target['person'].get(eid, [])] if p.exists()]
            if not src_paths:
                merged['分书资料'][bcode] = {'书名': binfo['书名'], '状态': '未导入'}
                continue
            book_codes.append(bcode)
            base = merge_person_bases([json.loads(p.read_text(encoding='utf-8')) for p in src_paths])
            be = (ed.get('分书修改') or {}).get(bcode) or {}
            ah = be.get('别名处理') or {}
            del_set = {x['别名'] if isinstance(x, dict) else x for x in ah.get('删除', [])}
            add_list = [x['别名'] if isinstance(x, dict) else x for x in ah.get('补充', [])]
            ai_als = [a['name'] for a in base.get('aliases', []) if a['name'] != dname]
            if base.get('ai_name') and base['ai_name'] != dname and base['ai_name'] not in ai_als:
                ai_als.insert(0, base['ai_name'])
            final_als = [a for a in ai_als if a not in del_set] + [a for a in add_list if a and a != dname and a not in ai_als]
            all_als.update(final_als)

            rels = rewrite_relations(base.get('relations', []), eid, absorbed['person'], display['person'])
            enriched_items = []
            for it in base.get('items', []):
                iid, iname = resolve('item', None, it.get('器物'))
                it2 = dict(it); it2['器物编号'] = iid
                if iid: it2['器物'] = iname
                enriched_items.append(it2)
            # 事件与势力汇总目前只来自演义；其他书目使用各自基础资料，不能套用演义的数据。
            if bcode == 'yanyi':
                exps = sorted(person_events_map.get(eid, []), key=lambda x: (x['章号'], x['事件编号'])) or base.get('experiences', [])
                faction_src = person_factions.get(eid, [])
            elif bcode == 'sanguozhi':
                exps = sorted(sgz_person_events.get(eid, []), key=lambda x: (x.get('章号', 0), x.get('事件编号', ''))) or sorted(base.get('experiences', []), key=lambda x: x.get('章号', 0))
                faction_src = sgz_person_factions.get(eid, [])
                if base.get('待核'):
                    sgz_pending_flag = True
                    sgz_pending_reason = base.get('待核说明')
            else:
                exps = sorted(base.get('experiences', []), key=lambda x: x.get('章号', 0))
                faction_src = base.get('所属势力', [])
            pf_seen, pf_list = set(), []
            for pf in sorted(faction_src, key=lambda x: (x.get('章号', 0), x.get('势力编号', ''))):
                sig = (pf['势力编号'], pf['职务'], pf['回目'])
                if pf.get('人工归属'):
                    sig = ('人工', pf.get('归属编号'))
                if sig not in pf_seen: pf_seen.add(sig); pf_list.append(pf)
            if bcode == 'yanyi' and mem_active:
                pf_list = membership.sort_rows(pf_list, '势力编号')

            st = dict(base.get('stats', {})); st['关系人数'] = len(rels)
            merged['分书资料'][bcode] = {
                '书名': binfo['书名'], '状态': '已对应', '别名': final_als, '已删除别名': ah.get('删除', []),
                '外貌描写': base.get('appearances', []), '人物关系': rels, '相关器物': enriched_items,
                '经历事件': exps, '所属势力': pf_list, '统计': st, '自定义字段': be.get('自定义字段') or {},
                '字段来源': {'别名': 'AI（人工删改）' if (del_set or add_list) else 'AI', '外貌描写': 'AI', '人物关系': 'AI', '相关器物': 'AI', '经历事件': 'AI', '所属势力': 'AI', '统计': 'AI'},
            }
            if bcode == 'yanyi':
                ch_cnt = st.get('出场章数', 0); rel_cnt = st.get('关系人数', 0)
                first_h = (st.get('首次出场') or {}).get('回目', ''); last_h = (st.get('最后出场') or {}).get('回目', '')
                yy_rels = rels
            elif bcode == 'sanguozhi':
                sgz_ch = st.get('出场章数', 0); sgz_rels = st.get('关系人数', 0)
                sgz_first = (st.get('首次出场') or {}).get('回目', '')
                sgz_chs_list = st.get('出场章号') or []
                sgz_rels_list = rels

        if not book_codes:
            continue
        yy_tier = compute_person_tier(ch_cnt, rel_cnt) if 'yanyi' in book_codes else None
        sgz_tier = compute_person_tier(sgz_ch, sgz_rels) if 'sanguozhi' in book_codes else None
        ai_tier = yy_tier or sgz_tier or '龙套'
        final_tier = (ed.get('等级') or '').strip() or ai_tier
        merged['分书等级'] = {k: v for k, v in (('yanyi', yy_tier), ('sanguozhi', sgz_tier)) if v}
        if sgz_pending_flag:
            merged['三国志待核'] = True
            merged['三国志待核说明'] = sgz_pending_reason
        merged['等级'] = final_tier
        merged['字段来源']['等级'] = '人工修改' if ed.get('等级') else 'AI'
        if split_idx and eid in split_idx['info']:
            si = split_idx['info'][eid]
            grp = next(g for g in split_idx['groups'] if g['原编号'] == si['原编号'])
            merged['消歧义'] = si.get('消歧义')
            merged['拆分'] = {
                '原编号': si['原编号'], '原名': si['原名'], '保留原编号': si['保留原编号'],
                '本人物回目': si['回目'], '身份': si.get('身份'), '依据': si.get('依据'), '判断': si.get('判断'),
                '同名人物': [{'编号': m['编号'], '显示名': display['person'].get(m['编号'], m['显示名']), '回目': m['回目']} for m in grp['人物'] if m['编号'] != eid],
                '来源': 'edits/splits.yaml（人工层）',
            }
            if not (ed.get('显示名') or '').strip():
                merged['字段来源']['显示名'] = '同名拆分（人工层）'
        tier_counts[final_tier] += 1
        if final_tier == '核心':
            core_person_rels[eid] = (dname, ch_cnt, rel_cnt, person_primary_faction.get(eid, ''), yy_rels)

        if field_basis(ed):
            merged['字段依据'] = field_basis(ed)
        # 三国志待审列表中的明确决定优先；重置或驳回后不能因之前保存的「已核」继续显示。
        if ed.get('三国志审核'):
            sgz_approved = ed.get('三国志审核') == '已通过'
        else:
            sgz_approved = review_status == '已核'
        if sgz_pending_flag and 'yanyi' not in book_codes and not sgz_approved:
            atomic_text(ROOT / 'merged' / 'person' / f'{eid}.json', json.dumps(merged, ensure_ascii=False, indent=1))
            site_p = ROOT / 'site' / 'data' / 'person' / f'{eid}.json'
            if site_p.exists():
                site_p.unlink()
            continue
        if 'sanguozhi' in book_codes and sgz_tier == '核心':
            bsec = (merged['分书资料']['sanguozhi'].get('统计') or {}).get('所属书别') or []
            fac_hint = {'魏书': '曹魏', '蜀书': '蜀汉', '吴书': '东吴'}.get(bsec[0] if len(bsec) == 1 else '', person_primary_faction.get(eid, ''))
            sgz_core_rels[eid] = (dname, sgz_ch, sgz_rels, fac_hint, sgz_rels_list)
        write_entity('person', eid, merged)
        indexes['person'].append({
            'id': eid, 'name': dname, 'ai_name': ai_nm, 'aliases': sorted(all_als), 'books': book_codes,
            'tier': final_tier, 'sgz_tier': sgz_tier, 'status': review_status,
            'ch': ch_cnt, 'rels': rel_cnt, 'first': first_h, 'last': last_h,
            'sgz_ch': sgz_ch, 'sgz_rels': sgz_rels, 'sgz_first': sgz_first, '_sgz_chs': sgz_chs_list,
            'avatar': av, 'zi': custom.get('字'), 'jiguan': custom.get('籍贯'), 'has_bio': bool(custom.get('人物小传')),
            'merged_count': len(sources_by_target['person'].get(eid, [])),
        })
        m_txt = f'{final_tier} · 出场 {ch_cnt} 回' if 'yanyi' in book_codes else f'{final_tier} · 三国志 {sgz_ch} 卷'
        search_all.append({'t': 'person', 'id': eid, 'n': dname, 'a': sorted(all_als)[:10], 'b': book_codes, 'm': m_txt})

    # --- B. PLACE ---
    pl_media = ROOT / 'media' / 'place'
    children_by_place = collections.defaultdict(list)
    place_bases_merged = {}
    sgz_place_raws = {}
    sgz_map_nodes, sgz_map_unplotted = [], []
    for e in entries_by_type['place']:
        eid = e['id']
        if eid in absorbed['place']: continue
        yy_paths = [p for p in [ROOT / 'base' / 'yanyi' / 'place' / f'{eid}.json'] +
                    [ROOT / 'base' / 'yanyi' / 'place' / f"{m['id']}.json" for m in sources_by_target['place'].get(eid, [])] if p.exists()]
        sgz_p = ROOT / 'base' / 'sanguozhi' / 'place' / f'{eid}.json'
        if sgz_p.exists():
            sgz_place_raws[eid] = json.loads(sgz_p.read_text(encoding='utf-8'))
        if not yy_paths: continue
        raws = [json.loads(p.read_text(encoding='utf-8')) for p in yy_paths]
        place_bases_merged[eid] = raws
        pid_parent, _ = resolve('place', raws[0].get('上级地点编号'), raws[0].get('上级地点'))
        if pid_parent and pid_parent != eid:
            children_by_place[pid_parent].append({'编号': eid, '名称': display['place'][eid]})

    for eid, raws in place_bases_merged.items():
        primary = raws[0]
        ed = edits_by_type['place'].get(eid) or {}
        dname = display['place'][eid]
        custom = ed.get('自定义字段') or {}
        img = custom.get('图片')
        if img and not (pl_media / img).exists(): img = None
        parent_id, parent_name = resolve('place', primary.get('上级地点编号'), primary.get('上级地点'))
        if parent_id == eid: parent_id = parent_name = None
        descs, vis_map, spatial, als = [], {}, [], []
        for b in raws:
            if b['ai_name'] != dname and b['ai_name'] not in als: als.append(b['ai_name'])
            descs.extend(b.get('原文描述', []))
            for v in b.get('到访人物', []):
                pid, pname = resolve('person', v.get('人物编号'), v.get('人物'))
                k = pid or pname
                if k not in vis_map: vis_map[k] = {'人物': pname, '人物编号': pid, '出场章数': v['出场章数'], '回目': list(v.get('回目', []))}
                else: vis_map[k]['出场章数'] += v['出场章数']
            for sp in b.get('空间关系', []):
                oid, oname = resolve('place', sp.get('对方编号'), sp.get('对方'))
                if oid != eid: spatial.append({**sp, '对方': oname, '对方编号': oid})
        visitors = sorted(vis_map.values(), key=lambda x: -x['出场章数'])
        evs = sorted(place_events.get(eid, []), key=lambda x: (x['章号'], x['事件编号']))
        st = merge_stats(raws)
        coord, conf, coord_src, zhou, zhou_src, modern, modern_src = resolve_place_geo(primary, raws, custom)
        layout = primary.get('布局坐标') or next((b.get('布局坐标') for b in raws if b.get('布局坐标')), None)
        review_status = ed.get('审核状态') or '待核'

        merged = {
            'id': eid, 'type': 'place', '显示名': dname, '原AI名': primary['ai_name'], '审核状态': review_status,
            '合并来源': sources_by_target['place'].get(eid, []),
            '自定义字段': {
                '图片': img, '简介': custom.get('简介') or None, '今地名': modern,
                '所属州': zhou, '纬度': custom.get('纬度'), '经度': custom.get('经度'), '坐标可信度': custom.get('坐标可信度'),
            },
            '字段来源': {
                '显示名': '人工修改' if dname != primary['ai_name'] else 'AI',
                '图片': '人工' if img else '待填', '简介': '人工' if custom.get('简介') else '待填',
                '今地名': modern_src, '所属州': zhou_src, '坐标': coord_src,
            },
            '坐标': coord, '坐标可信度': conf, '所属州': zhou, '今地名': modern, '布局坐标': layout,
            '分书资料': {
                'yanyi': {
                    '书名': '三国演义', '状态': '已对应', '别名': als,
                    '地点类型': primary.get('地点类型', '区域'), '层级': primary.get('层级', 'site'), '所属大区': primary.get('所属大区', ''),
                    '上级地点': parent_name, '上级地点编号': parent_id, '下级地点': sorted(children_by_place.get(eid, []), key=lambda x: x['名称']),
                    '原文描述': descs, '到访人物': visitors, '发生事件': evs, '空间关系': spatial[:60], '统计': st,
                },
                'sanguozhi': {'书名': '三国志', '状态': '未导入'},
            },
        }
        pl_books = ['yanyi']
        if eid in sgz_place_raws:
            sb = sgz_place_raws[eid]
            sevs = sorted(sgz_place_events.get(eid, []), key=lambda x: (x['章号'], x['事件编号']))
            svis = [{'人物': resolve('person', v.get('人物编号'), v.get('人物'))[1], '人物编号': resolve('person', v.get('人物编号'), v.get('人物'))[0], '出场章数': v['出场章数'], '回目': v.get('回目', [])} for v in sb.get('到访人物', [])]
            spar_id, spar_nm = resolve('place', sb.get('上级地点编号'), sb.get('上级地点'))
            merged['分书资料']['sanguozhi'] = {
                '书名': '三国志', '状态': '已对应', '别名': [],
                '地点类型': sb.get('地点类型', '地点'), '层级': sb.get('层级', 'location'), '所属大区': sb.get('所属大区', ''),
                '上级地点': spar_nm, '上级地点编号': spar_id, '下级地点': [],
                '原文描述': sb.get('原文描述', []), '到访人物': svis, '发生事件': sevs,
                '空间关系': sb.get('空间关系', [])[:60], '统计': sb.get('stats', {}),
            }
            pl_books.append('sanguozhi')
            if coord and 'lat' in coord and 'lng' in coord and conf != 'none':
                sgz_map_nodes.append({
                    'id': eid, 'name': dname, 'aliases': als, 'lat': coord['lat'], 'lng': coord['lng'], 'conf': conf,
                    'modern': modern or '', 'zhou': zhou or '', 'type': sb.get('地点类型', '地点'),
                    'faction': infer_place_faction(dname, zhou or '', svis, person_primary_faction),
                    'ch': (sb.get('stats') or {}).get('出场章数', 0), 'ev': len(sevs),
                    'chs': sorted({e['章号'] for e in sevs}),
                    'events': [{'id': e['事件编号'], 'ch': e['章号'], 'hui': e['回目'], 'n': e['事件'], 't': e['类型']} for e in sevs[:30]],
                    'visitors': [{'id': v['人物编号'], 'n': v['人物'], 'ch': v['出场章数']} for v in svis[:15] if v['人物编号']],
                })
            else:
                sgz_map_unplotted.append({'id': eid, 'name': dname, 'ch': (sb.get('stats') or {}).get('出场章数', 0), 'ev': len(sevs), 'type': sb.get('地点类型', '地点')})
        write_entity('place', eid, merged)
        indexes['place'].append({
            'id': eid, 'name': dname, 'aliases': als, 'books': pl_books, 'sub': primary.get('地点类型', '区域'), 'status': review_status,
            'tier': primary.get('层级', 'site'), 'region': primary.get('所属大区', ''), 'parent': parent_name or '',
            'ch': st['出场章数'], 'sgz_ch': (sgz_place_raws[eid].get('stats') or {}).get('出场章数', 0) if eid in sgz_place_raws else 0,
            'ev_cnt': len(evs), 'first': (st.get('首次出场') or {}).get('回目', ''),
            'img': img, 'has_bio': bool(custom.get('简介')), 'merged_count': len(sources_by_target['place'].get(eid, [])),
        })
        search_all.append({'t': 'place', 'id': eid, 'n': dname, 'a': als, 'b': pl_books, 'm': f"{primary.get('地点类型','地点')} · 出场 {st['出场章数']} 回"})
        chs_nums = sorted({_hui_to_num(h) for h in (st.get('出场回目') or []) if _hui_to_num(h) < 9999})
        if coord and 'lat' in coord and 'lng' in coord and conf != 'none':
            pfac = infer_place_faction(dname, zhou or '', visitors, person_primary_faction)
            node = {
                'id': eid, 'name': dname, 'aliases': als,
                'lat': coord['lat'], 'lng': coord['lng'], 'conf': conf,
                'modern': modern or '', 'zhou': zhou or '',
                'tier': primary.get('层级', 'site'), 'type': primary.get('地点类型', '区域'),
                'parent': parent_name or '', 'parent_id': parent_id, 'faction': pfac,
                'ch': st['出场章数'], 'ev': len(evs), 'vis': len(visitors),
                'first': (st.get('首次出场') or {}).get('回目', ''),
                'first_ch': chs_nums[0] if chs_nums else 999,
                'last_ch': chs_nums[-1] if chs_nums else 0,
                'chs': chs_nums,
                'events': [{'id': e.get('事件编号'), 'ch': e.get('章号', 0), 'hui': e.get('回目', ''), 'n': e.get('事件', ''), 't': e.get('类型', '')} for e in evs],
                'visitors': [{'id': v.get('人物编号'), 'n': v.get('人物', ''), 'c': v.get('出场章数', 1)} for v in visitors[:30]],
                'children': [{'id': c.get('编号'), 'n': c.get('名称', '')} for c in sorted(children_by_place.get(eid, []), key=lambda x: x['名称'])[:20]],
                'lore': [], 'items': [],
            }
            map_nodes.append(node)
            map_node_by_id[eid] = node
        else:
            map_unplotted.append({
                'id': eid, 'name': dname, 'type': primary.get('地点类型', '区域'),
                'ch': st['出场章数'], 'ev': len(evs), 'parent': parent_name or '',
            })

    for eid, sb in sgz_place_raws.items():
        if eid in place_bases_merged: continue
        ed = edits_by_type['place'].get(eid) or {}; dname = display['place'].get(eid, sb['ai_name'])
        custom = ed.get('自定义字段') or {}; img = custom.get('图片')
        if img and not (pl_media / img).exists(): img = None
        sevs = sorted(sgz_place_events.get(eid, []), key=lambda x: (x['章号'], x['事件编号']))
        svis = [{'人物': resolve('person', v.get('人物编号'), v.get('人物'))[1], '人物编号': resolve('person', v.get('人物编号'), v.get('人物'))[0], '出场章数': v['出场章数'], '回目': v.get('回目', [])} for v in sb.get('到访人物', [])]
        spar_id, spar_nm = resolve('place', sb.get('上级地点编号'), sb.get('上级地点'))
        coord, conf, coord_src, zhou, zhou_src, modern, modern_src = resolve_place_geo(sb, [sb], custom)
        st = sb.get('stats') or {}
        review_status = ed.get('审核状态') or '待核'
        merged = {
            'id': eid, 'type': 'place', '显示名': dname, '原AI名': sb['ai_name'], '审核状态': review_status,
            '合并来源': sources_by_target['place'].get(eid, []),
            '自定义字段': {'图片': img, '简介': custom.get('简介') or None, '今地名': modern, '所属州': zhou, '纬度': custom.get('纬度'), '经度': custom.get('经度'), '坐标可信度': custom.get('坐标可信度')},
            '字段来源': {'显示名': '人工修改' if dname != sb['ai_name'] else 'AI', '图片': '人工' if img else '待填', '简介': '人工' if custom.get('简介') else '待填', '今地名': modern_src, '所属州': zhou_src, '坐标': coord_src},
            '坐标': coord, '坐标可信度': conf, '所属州': zhou, '今地名': modern, '布局坐标': sb.get('布局坐标'),
            '分书资料': {
                'yanyi': {'书名': '三国演义', '状态': '未导入'},
                'sanguozhi': {
                    '书名': '三国志', '状态': '已对应', '别名': [],
                    '地点类型': sb.get('地点类型', '地点'), '层级': sb.get('层级', 'location'), '所属大区': sb.get('所属大区', ''),
                    '上级地点': spar_nm, '上级地点编号': spar_id, '下级地点': [],
                    '原文描述': sb.get('原文描述', []), '到访人物': svis, '发生事件': sevs,
                    '空间关系': sb.get('空间关系', [])[:60], '统计': st,
                },
            },
        }
        write_entity('place', eid, merged)
        indexes['place'].append({
            'id': eid, 'name': dname, 'aliases': [], 'books': ['sanguozhi'], 'sub': sb.get('地点类型', '地点'), 'status': review_status,
            'tier': sb.get('层级', 'location'), 'region': sb.get('所属大区', ''), 'parent': spar_nm or '',
            'ch': 0, 'sgz_ch': st.get('出场章数', 0), 'ev_cnt': len(sevs), 'first': (st.get('首次出场') or {}).get('回目', ''),
            'img': img, 'has_bio': bool(custom.get('简介')), 'merged_count': 0,
        })
        search_all.append({'t': 'place', 'id': eid, 'n': dname, 'a': [], 'b': ['sanguozhi'], 'm': f"{sb.get('地点类型','地点')} · 三国志 {st.get('出场章数',0)} 卷"})
        if coord and 'lat' in coord and 'lng' in coord and conf != 'none':
            sgz_map_nodes.append({
                'id': eid, 'name': dname, 'aliases': [], 'lat': coord['lat'], 'lng': coord['lng'], 'conf': conf,
                'modern': modern or '', 'zhou': zhou or '', 'type': sb.get('地点类型', '地点'), 'faction': '',
                'ch': st.get('出场章数', 0), 'ev': len(sevs), 'chs': sorted({e['章号'] for e in sevs}),
                'events': [{'id': e['事件编号'], 'ch': e['章号'], 'hui': e['回目'], 'n': e['事件'], 't': e['类型']} for e in sevs[:30]],
                'visitors': [{'id': v['人物编号'], 'n': v['人物'], 'ch': v['出场章数']} for v in svis[:15] if v['人物编号']],
            })
        else:
            sgz_map_unplotted.append({'id': eid, 'name': dname, 'ch': st.get('出场章数', 0), 'ev': len(sevs), 'type': sb.get('地点类型', '地点')})

    # --- C. ITEM ---
    it_media = ROOT / 'media' / 'item'
    for e in entries_by_type['item']:
        eid = e['id']
        if eid in absorbed['item']: continue
        src_paths = [p for p in [ROOT / 'base' / 'yanyi' / 'item' / f'{eid}.json'] +
                     [ROOT / 'base' / 'yanyi' / 'item' / f"{m['id']}.json" for m in sources_by_target['item'].get(eid, [])] if p.exists()]
        if not src_paths: continue
        raws = [json.loads(p.read_text(encoding='utf-8')) for p in src_paths]
        primary = raws[0]; ed = edits_by_type['item'].get(eid) or {}; dname = display['item'][eid]
        custom = ed.get('自定义字段') or {}; img = custom.get('图片')
        if img and not (it_media / img).exists(): img = None
        als, flows = [], []
        for b in raws:
            if b['ai_name'] != dname and b['ai_name'] not in als: als.append(b['ai_name'])
            for fl in b.get('流转记录', []):
                pid, pname = resolve('person', fl.get('相关人物编号'), fl.get('相关人物'))
                rid, rname = resolve('person', fl.get('接收人物编号'), fl.get('接收人物'))
                flows.append({**fl, '相关人物': pname, '相关人物编号': pid, '接收人物': rname, '接收人物编号': rid})
        flows.sort(key=lambda x: (x.get('章号', 0), x.get('动作', '')))
        st = merge_stats(raws); st['记录条数'] = len(flows)
        review_status = ed.get('审核状态') or '待核'
        merged = {
            'id': eid, 'type': 'item', '显示名': dname, '原AI名': primary['ai_name'], '审核状态': review_status,
            '合并来源': sources_by_target['item'].get(eid, []),
            '自定义字段': {'图片': img, '简介': custom.get('简介') or None},
            '字段来源': {'显示名': '人工修改' if dname != primary['ai_name'] else 'AI', '图片': '人工' if img else '待填', '简介': '人工' if custom.get('简介') else '待填'},
            '分书资料': {'yanyi': {'书名': '三国演义', '状态': '已对应', '别名': als, '器物类型': primary.get('器物类型', '物品'), '流转记录': flows, '统计': st}, 'sanguozhi': {'书名': '三国志', '状态': '未导入'}},
        }
        write_entity('item', eid, merged)
        indexes['item'].append({'id': eid, 'name': dname, 'aliases': als, 'sub': primary.get('器物类型', '物品'), 'status': review_status,
                                'ch': st['出场章数'], 'cnt': len(flows), 'first': (st.get('首次出场') or {}).get('回目', ''), 'img': img,
                                'has_bio': bool(custom.get('简介')), 'merged_count': len(sources_by_target['item'].get(eid, []))})
        search_all.append({'t': 'item', 'id': eid, 'n': dname, 'a': als, 'm': f"{primary.get('器物类型','器物')} · {len(flows)} 条记录"})

    # --- D. FACTION ---
    fa_media = ROOT / 'media' / 'faction'
    for e in entries_by_type['faction']:
        eid = e['id']
        if eid in absorbed['faction']: continue
        src_paths = [p for p in [ROOT / 'base' / 'yanyi' / 'faction' / f'{eid}.json'] +
                     [ROOT / 'base' / 'yanyi' / 'faction' / f"{m['id']}.json" for m in sources_by_target['faction'].get(eid, [])] if p.exists()]
        if not src_paths: continue
        raws = [json.loads(p.read_text(encoding='utf-8')) for p in src_paths]
        primary = raws[0]; ed = edits_by_type['faction'].get(eid) or {}; dname = display['faction'][eid]
        custom = ed.get('自定义字段') or {}; img = custom.get('图片')
        if img and not (fa_media / img).exists(): img = None
        als, mems, frels = [], [], []
        for b in raws:
            if b['ai_name'] != dname and b['ai_name'] not in als: als.append(b['ai_name'])
            for fr in b.get('势力关系', []):
                oid, oname = resolve('faction', fr.get('对方势力编号'), fr.get('对方势力'))
                if oid != eid: frels.append({**fr, '对方势力': oname, '对方势力编号': oid})
        for r in faction_ai_rows:
            if r['势力编号'] == eid and r['AI行键'] not in hidden_map:
                mems.append({**r['_raw'], '成员': r['成员'], '成员编号': r['成员编号']})
        for m in manual_rows:
            if m['势力编号'] == eid:
                mems.append(membership.faction_row(m))
        mems.sort(key=lambda x: (x.get('章号', 0), x.get('成员') or ''))
        if mem_active:
            mems = membership.sort_rows(mems, '成员')
        unique_members = len({m['成员编号'] or m['成员'] for m in mems if m.get('成员')})
        st = merge_stats(raws); st['记录条数'] = len(mems); st['成员人数'] = unique_members
        review_status = ed.get('审核状态') or '待核'
        merged = {
            'id': eid, 'type': 'faction', '显示名': dname, '原AI名': primary['ai_name'], '审核状态': review_status,
            '合并来源': sources_by_target['faction'].get(eid, []),
            '自定义字段': {'图片': img, '简介': custom.get('简介') or None},
            '字段来源': {'显示名': '人工修改' if dname != primary['ai_name'] else 'AI', '图片': '人工' if img else '待填', '简介': '人工' if custom.get('简介') else '待填'},
            '分书资料': {'yanyi': {'书名': '三国演义', '状态': '已对应', '别名': als, '势力类型': primary.get('势力类型', '势力'), '成员记录': mems, '势力关系': frels, '统计': st}, 'sanguozhi': {'书名': '三国志', '状态': '未导入'}},
        }
        write_entity('faction', eid, merged)
        indexes['faction'].append({'id': eid, 'name': dname, 'aliases': als, 'sub': primary.get('势力类型', '势力'), 'status': review_status,
                                   'ch': st['出场章数'], 'cnt': unique_members, 'first': (st.get('首次出场') or {}).get('回目', ''), 'img': img,
                                   'has_bio': bool(custom.get('简介')), 'merged_count': len(sources_by_target['faction'].get(eid, []))})
        search_all.append({'t': 'faction', 'id': eid, 'n': dname, 'a': als, 'm': f"势力 · {unique_members} 位成员"})

    # --- E. LORE ---
    lo_media = ROOT / 'media' / 'lore'
    for e in entries_by_type['lore']:
        eid = e['id']
        if eid in absorbed['lore']: continue
        bp = ROOT / 'base' / 'yanyi' / 'lore' / f'{eid}.json'
        if not bp.exists(): continue
        b = json.loads(bp.read_text(encoding='utf-8'))
        ed = edits_by_type['lore'].get(eid) or {}; dname = display['lore'][eid]
        custom = ed.get('自定义字段') or {}; img = custom.get('图片')
        if img and not (lo_media / img).exists(): img = None
        rel_items = []
        for ri in b.get('关联条目', []):
            pid, pname = resolve('person', ri.get('人物编号'), ri.get('名称'))
            lid, lname = resolve('place', ri.get('地点编号'), ri.get('名称'))
            iid, iname = resolve('item', ri.get('器物编号'), ri.get('名称'))
            rel_items.append({'名称': pname if pid else (lname if lid else (iname if iid else ri['名称'])), '人物编号': pid, '地点编号': lid, '器物编号': iid})
            if lid: place_lore_map[lid].append({'id': eid, 'n': dname})
        st = b.get('stats', {})
        review_status = ed.get('审核状态') or '待核'
        merged = {
            'id': eid, 'type': 'lore', '显示名': dname, '原AI名': b['ai_name'], '审核状态': review_status,
            '合并来源': sources_by_target['lore'].get(eid, []),
            '自定义字段': {'图片': img, '简介': custom.get('简介') or None},
            '字段来源': {'显示名': '人工修改' if dname != b['ai_name'] else 'AI', '图片': '人工' if img else '待填', '简介': '人工' if custom.get('简介') else '待填'},
            '分书资料': {'yanyi': {'书名': '三国演义', '状态': '已对应', '别名': [], '分类': b.get('分类', '其他'), '释义': b.get('释义', []), '关联条目': rel_items, '统计': st}, 'sanguozhi': {'书名': '三国志', '状态': '未导入'}},
        }
        write_entity('lore', eid, merged)
        indexes['lore'].append({'id': eid, 'name': dname, 'aliases': [], 'sub': b.get('分类', '其他'), 'status': review_status,
                                'ch': st.get('出场章数', 1), 'first': (st.get('首次出场') or {}).get('回目', ''), 'img': img,
                                'has_bio': bool(custom.get('简介')), 'merged_count': 0})
        search_all.append({'t': 'lore', 'id': eid, 'n': dname, 'a': [], 'm': f"典故 · {b.get('分类','其他')}"})

    for cat_key, media_sub, rec_key, sub_key, cat_cn in [
        ('item', 'item', '流转记录', '器物类型', '器物'),
        ('faction', 'faction', '成员记录', '势力类型', '势力'),
        ('lore', 'lore', '释义', '分类', '典故'),
    ]:
        idx_by_id = {row['id']: row for row in indexes[cat_key]}
        for row in indexes[cat_key]:
            row.setdefault('books', ['yanyi'])
        sgz_dir = ROOT / 'base' / 'sanguozhi' / cat_key
        if not sgz_dir.exists():
            continue
        for sp in sorted(sgz_dir.glob('*.json')):
            sb = json.loads(sp.read_text(encoding='utf-8'))
            eid = sb['id']
            if eid in absorbed[cat_key]:
                continue
            dname = display[cat_key].get(eid, sb['ai_name'])
            st = sb.get('stats') or {}
            sgz_sec = {'书名': '三国志', '状态': '已对应', '别名': [], sub_key: sb.get(sub_key, cat_cn), rec_key: sb.get(rec_key, []), '统计': st}
            if cat_key == 'faction':
                sgz_sec['势力关系'] = sb.get('势力关系', [])
                sgz_sec['统计'] = {**st, '成员人数': len({m.get('成员编号') or m.get('成员') for m in sb.get('成员记录', []) if m.get('成员')})}
            elif cat_key == 'lore':
                sgz_sec['关联条目'] = sb.get('关联条目', [])
            if eid in idx_by_id:
                mp = ROOT / 'merged' / cat_key / f'{eid}.json'
                merged = json.loads(mp.read_text(encoding='utf-8'))
                merged['分书资料']['sanguozhi'] = sgz_sec
                write_entity(cat_key, eid, merged)
                idx_by_id[eid]['books'] = ['yanyi', 'sanguozhi']
            else:
                ed = edits_by_type[cat_key].get(eid) or {}
                custom = ed.get('自定义字段') or {}
                img = custom.get('图片')
                if img and not (ROOT / 'media' / media_sub / img).exists(): img = None
                review_status = ed.get('审核状态') or '待核'
                merged = {
                    'id': eid, 'type': cat_key, '显示名': dname, '原AI名': sb['ai_name'], '审核状态': review_status,
                    '合并来源': sources_by_target[cat_key].get(eid, []),
                    '自定义字段': {'图片': img, '简介': custom.get('简介') or None},
                    '字段来源': {'显示名': '人工修改' if dname != sb['ai_name'] else 'AI', '图片': '人工' if img else '待填', '简介': '人工' if custom.get('简介') else '待填'},
                    '分书资料': {'yanyi': {'书名': '三国演义', '状态': '未导入'}, 'sanguozhi': sgz_sec},
                }
                write_entity(cat_key, eid, merged)
                row = {'id': eid, 'name': dname, 'aliases': [], 'books': ['sanguozhi'], 'sub': sb.get(sub_key, cat_cn),
                       'status': review_status, 'ch': st.get('出场章数', 1), 'first': (st.get('首次出场') or {}).get('回目', ''),
                       'img': img, 'has_bio': bool(custom.get('简介')), 'merged_count': 0}
                if cat_key in ('item', 'faction'):
                    row['cnt'] = sgz_sec['统计'].get('成员人数', st.get('记录条数', len(sb.get(rec_key, []))))
                indexes[cat_key].append(row)
                search_all.append({'t': cat_key, 'id': eid, 'n': dname, 'a': [], 'b': ['sanguozhi'], 'm': f'{cat_cn} · 三国志 {st.get("出场章数", 1)} 卷'})

    # --- F. EVENT + TIMELINE + CAMPAIGNS ---
    ev_media = ROOT / 'media' / 'event'
    timeline_rows = []
    camp_events = {cid: [] for cid, *_ in CAMPAIGN_SPECS}
    ev_to_campaign = {}

    for eid, (b, lid, lname, parts) in event_cache.items():
        ed = edits_by_type['event'].get(eid) or {}; dname = display['event'][eid]
        custom = ed.get('自定义字段') or {}; img = custom.get('图片')
        if img and not (ev_media / img).exists(): img = None
        review_status = ed.get('审核状态') or '待核'
        eras = chapter_eras.get(str(b['章号']), [])
        era_str = ' / '.join(eras[:2]) if eras else ''

        matched_camps = []
        for cid, cname, c1, c2, _ in CAMPAIGN_SPECS:
            if c1 <= b['章号'] <= c2:
                matched_camps.append({'id': cid, 'name': cname})
                camp_events[cid].append((b['章号'], eid, b['回目'], dname, b['事件类型'], b['重要程度'], lid, lname, parts))
                ev_to_campaign[eid] = cid

        merged = {
            'id': eid, 'type': 'event', '显示名': dname, '原AI名': b['ai_name'], '审核状态': review_status,
            '合并来源': sources_by_target['event'].get(eid, []),
            '自定义字段': {'图片': img, '简介': custom.get('简介') or None},
            '字段来源': {'显示名': '人工修改' if dname != b['ai_name'] else 'AI', '图片': '人工' if img else '待填', '简介': '人工' if custom.get('简介') else '待填'},
            '分书资料': {
                'yanyi': {
                    '书名': '三国演义', '状态': '已对应',
                    '回目': b['回目'], '章号': b['章号'], '年号': era_str,
                    '事件类型': b['事件类型'], '重要程度': b['重要程度'],
                    '地点': lname or '', '地点编号': lid, '参与人物': parts,
                    '关联战役': matched_camps,
                    '原文依据': b.get('原文依据', ''), '出处': b.get('出处', []),
                },
                'sanguozhi': {'书名': '三国志', '状态': '未导入'},
            },
        }
        write_entity('event', eid, merged)
        indexes['event'].append({
            'id': eid, 'name': dname, 'books': ['yanyi'], 'sub': b['事件类型'], 'imp': b['重要程度'], 'status': review_status,
            'ch': b['章号'], 'hui': b['回目'], 'era': era_str, 'place': lname or '', 'place_id': lid,
            'p_cnt': len(parts), 'img': img, 'has_bio': bool(custom.get('简介')),
        })
        search_all.append({'t': 'event', 'id': eid, 'n': dname, 'a': [], 'm': f"{b['回目']} · {b['事件类型']}"})

        ev_facs = sorted({person_primary_faction[pt['人物编号']] for pt in parts if pt.get('人物编号') in person_primary_faction})
        timeline_rows.append({
            'id': eid, 'ch': b['章号'], 'hui': b['回目'], 'era': era_str,
            'name': dname, 'sub': b['事件类型'], 'imp': b['重要程度'],
            'place': lname or '', 'place_id': lid,
            'people': [{'id': pt['人物编号'], 'n': pt['人物']} for pt in parts[:8]],
            'factions': ev_facs[:4],
            'camp': matched_camps[0]['id'] if matched_camps else None,
        })

    timeline_rows.sort(key=lambda x: (x['ch'], x['id']))
    atomic_text(ROOT / 'site' / 'data' / 'timeline.json', json.dumps(timeline_rows, ensure_ascii=False))

    # Build campaigns.json (ordered geocoded route + events per major campaign)
    campaigns_out = []
    for cid, cname, c1, c2, desc in CAMPAIGN_SPECS:
        cevs = sorted(camp_events[cid], key=lambda x: (x[0], x[1]))
        stops, seen_stops = [], set()
        ev_list = []
        for chn, eid, hui, dname, etype, imp, lid, lname, parts in cevs:
            if lid and lid in map_node_by_id and lid not in seen_stops:
                nd = map_node_by_id[lid]
                seen_stops.add(lid)
                stops.append({'id': lid, 'name': nd['name'], 'lat': nd['lat'], 'lng': nd['lng'], 'first_hui': hui, 'ch': chn})
            ev_list.append({
                'id': eid, 'ch': chn, 'hui': hui, 'name': dname, 'type': etype, 'imp': imp,
                'place': lname or '', 'place_id': lid,
                'people': [{'id': pt['人物编号'], 'n': pt['人物']} for pt in parts[:5]],
            })
        campaigns_out.append({
            'id': cid, 'name': cname, 'ch_start': c1, 'ch_end': c2, 'desc': desc,
            'stops': stops[:24], 'events': ev_list,
        })
    atomic_text(ROOT / 'site' / 'data' / 'campaigns.json', json.dumps(campaigns_out, ensure_ascii=False))

    # Build core relationship graph.json
    core_ids = set(core_person_rels.keys())
    g_nodes = [{'id': pid, 'name': v[0], 'ch': v[1], 'rels': v[2], 'faction': v[3]} for pid, v in core_person_rels.items()]
    g_edges, seen_ge = [], set()
    for pid, (_, _, _, _, rels) in core_person_rels.items():
        for r in rels:
            oid = r.get('对方编号')
            if oid in core_ids and oid != pid:
                k = (pid, oid) if pid < oid else (oid, pid)
                if k not in seen_ge:
                    seen_ge.add(k)
                    lbl = (r.get('阶段') or [{}])[0].get('关系', '')
                    g_edges.append({'a': k[0], 'b': k[1], 'cat': r.get('关系大类') or '其他', 'label': lbl})
    atomic_text(ROOT / 'site' / 'data' / 'graph.json', json.dumps({'nodes': g_nodes, 'edges': g_edges}, ensure_ascii=False))

    # --- G. CHAPTERS ---
    ch_src = ROOT / 'base' / 'yanyi' / 'chapters.json'
    chapters_index = []
    if ch_src.exists():
        ch_dir = ROOT / 'site' / 'data' / 'chapter'
        ch_dir.mkdir(parents=True, exist_ok=True)
        for ch in json.loads(ch_src.read_text(encoding='utf-8')):
            def resolve_list(t, ids):
                out, seen = [], set()
                for rid in ids:
                    tid = absorbed[t].get(rid, rid)
                    if tid in display[t] and tid not in seen:
                        seen.add(tid); out.append({'编号': tid, '名称': display[t][tid]})
                return out
            ch_people = resolve_list('person', ch.get('人物编号', []))
            ch_places = resolve_list('place', ch.get('地点编号', []))
            ch_items = resolve_list('item', ch.get('器物编号', []))
            ch_factions = resolve_list('faction', ch.get('势力编号', []))
            if manual_rows:
                # 人工归属若填写了起回目，把该人物与势力补入对应回目的列表
                for m in manual_rows:
                    if m['章号'] != ch['章号']:
                        continue
                    if not any(x['编号'] == m['势力编号'] for x in ch_factions):
                        ch_factions.append({'编号': m['势力编号'], '名称': m['势力']})
                    if not any(x['编号'] == m['人物编号'] for x in ch_people):
                        ch_people.append({'编号': m['人物编号'], '名称': m['人物']})
            ch_lore = resolve_list('lore', ch.get('典故编号', []))
            ch_events = []
            for evid in ch.get('事件编号', []):
                if evid in event_cache:
                    eb, elid, elnm, _ = event_cache[evid]
                    ch_events.append({'编号': evid, '事件': display['event'][evid], '类型': eb['事件类型'], '重要程度': eb['重要程度'], '地点': elnm or '', '地点编号': elid})
            scenes = []
            for sc in ch.get('场景', []):
                slid, slnm = resolve('place', sc.get('地点编号'), sc.get('地点'))
                sp, seen_sp = [], set()
                for pt in sc.get('出场人物', []):
                    pid, pnm = resolve('person', pt.get('人物编号'), pt.get('人物'))
                    k = pid or pnm
                    if k not in seen_sp: seen_sp.add(k); sp.append({'人物': pnm, '人物编号': pid})
                scenes.append({**sc, '地点': slnm or '', '地点编号': slid, '出场人物': sp})
            ch_obj = {
                '章号': ch['章号'], '回目': ch['回目'], '完整标题': ch['完整标题'], '字数': ch['字数'],
                '年号': chapter_eras.get(str(ch['章号']), []),
                '场景': scenes, '事件': ch_events,
                '人物': ch_people, '地点': ch_places, '器物': ch_items, '势力': ch_factions, '典故': ch_lore,
            }
            atomic_text(ch_dir / f"{ch['章号']:03d}.json", json.dumps(ch_obj, ensure_ascii=False, indent=1))
            chapters_index.append({
                'num': ch['章号'], 'hui': ch['回目'], 'title': ch['完整标题'], 'words': ch['字数'],
                'eras': chapter_eras.get(str(ch['章号']), []),
                'scenes': len(scenes), 'events': len(ch_events), 'people': len(ch_people), 'places': len(ch_places),
            })
        atomic_text(ROOT / 'site' / 'data' / 'chapters.json', json.dumps(chapters_index, ensure_ascii=False))

    atomic_text(ROOT / 'site' / 'data' / 'map_incremental.json', json.dumps({
        'person_primary_faction': person_primary_faction,
        'lore': {k: v[:12] for k, v in place_lore_map.items()},
        'items': {k: v[:12] for k, v in place_item_map.items()},
    }, ensure_ascii=False))

    # --- H. MAP JSON ---
    map_src = ROOT / 'base' / 'yanyi' / 'map_base.json'
    map_edges = []
    if map_src.exists():
        raw_edges = json.loads(map_src.read_text(encoding='utf-8')).get('edges', [])
        node_ids = {n['id'] for n in map_nodes}
        ec = collections.defaultdict(lambda: {'count': 0, 'type': 'adjacent'})
        for edg in raw_edges:
            a = absorbed['place'].get(edg['a'], edg['a'])
            b = absorbed['place'].get(edg['b'], edg['b'])
            if a in node_ids and b in node_ids and a != b:
                k = (a, b) if a < b else (b, a)
                ec[k]['count'] += edg['count']; ec[k]['type'] = edg['type']
        map_edges = [{'a': k[0], 'b': k[1], 'count': v['count'], 'type': v['type']} for k, v in sorted(ec.items(), key=lambda kv: -kv[1]['count'])[:600]]
    for nd in map_nodes:
        nd['lore'] = place_lore_map.get(nd['id'], [])[:12]
        nd['items'] = place_item_map.get(nd['id'], [])[:12]
    map_nodes.sort(key=lambda x: (-x['ev'], -x['ch']))
    map_unplotted.sort(key=lambda x: (-x['ev'], -x['ch']))
    sgz_map_sec = build_sanguozhi.build_sgz_chapters_and_extras(
        ROOT, sgz_event_cache, sgz_core_rels, sgz_map_nodes, sgz_map_unplotted,
        display, absorbed, resolve, indexes, search_all, edits_by_type, sources_by_target, write_entity
    )
    for r_p in indexes['person']:
        r_p.pop('_sgz_chs', None)
    for sa in search_all:
        sa.setdefault('b', ['yanyi'])
    map_doc = {
        'default_book': 'yanyi',
        'books': {
            'yanyi': {
                'book_name': '三国演义',
                'nodes': map_nodes,
                'unplotted': map_unplotted,
            },
            'sanguozhi': sgz_map_sec,
        },
    }
    atomic_text(ROOT / 'site' / 'data' / 'map.json', json.dumps(map_doc, ensure_ascii=False))

    # --- I. INDEXES & META ---
    indexes['person'].sort(key=lambda r: (-r['ch'], -r['rels'], r['id']))
    indexes['place'].sort(key=lambda r: (-r['ch'], -r['ev_cnt'], r['id']))
    indexes['item'].sort(key=lambda r: (-r['cnt'], -r['ch'], r['id']))
    indexes['faction'].sort(key=lambda r: (-r['cnt'], -r['ch'], r['id']))
    indexes['lore'].sort(key=lambda r: (-r['ch'], r['id']))
    indexes['event'].sort(key=lambda r: (r['ch'], r['id']))

    atomic_text(ROOT / 'site' / 'data' / 'index.json', json.dumps(indexes['person'], ensure_ascii=False))
    for t in TYPES:
        atomic_text(ROOT / 'site' / 'data' / f'index_{t}.json', json.dumps(indexes[t], ensure_ascii=False))
    atomic_text(ROOT / 'site' / 'data' / 'search_all.json', json.dumps(search_all, ensure_ascii=False))
    atomic_text(ROOT / 'site' / 'data' / 'books.json', json.dumps(books, ensure_ascii=False, indent=1))
    atomic_text(ROOT / 'site' / 'data' / 'fields.json', json.dumps(fields, ensure_ascii=False, indent=1))
    write_person_places()
    all_redirects = {}
    for t in TYPES: all_redirects.update(absorbed[t])
    atomic_text(ROOT / 'site' / 'data' / 'redirects.json', json.dumps(all_redirects, ensure_ascii=False, indent=1))

    counts = {t: len(indexes[t]) for t in TYPES}
    dt = time.time() - t0
    print(f"Full build in {dt:.2f}s:", counts, "tiers=", dict(tier_counts), f"graph={len(g_nodes)}n/{len(g_edges)}e timeline={len(timeline_rows)} campaigns={len(campaigns_out)}")
    return {'mode': 'full', 'people': counts['person'], 'counts': counts, 'tiers': dict(tier_counts), 'seconds': round(dt, 2)}

if __name__ == '__main__':
    build()
