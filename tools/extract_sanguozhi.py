#!/usr/bin/env python3
r"""从 AI Reader V2 的 SQLite 数据库提取《三国志》全部数据并应用清理规则。

读取只读数据库连接（默认 /workspace/sanguo2/source/data_20270101_sgz.db，
Windows 下自动回退至 C:\Users\glbey\.ai-reader-v2\data.db，可用 --db 指定）。
生成：
  - base/sanguozhi/{person,place,event,item,faction,lore}/*.json
  - base/sanguozhi/{chapters.json,chapter_eras.json,map_base.json}
  - registry/sanguozhi_delta.yaml（增量注册表，由 apply_update.py 安全合并进 registry/entities.yaml）
  - review/sanguozhi_pending.json（14 条待核人物）
  - review/sanguozhi_links.json（需人工确认的演义关联建议）

绝不修改原数据库、edits/、drafts/、media/ 或已有的 base/yanyi/。全部文本文件使用 LF 换行。
"""
import argparse, collections, hashlib, json, os, re, sqlite3, sys
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import sanguozhi_rules as R

BOOK = 'sanguozhi'
BOOK_NAME = '三国志'
NID = 'e26844fe-6ab1-4fad-9e5a-6e32696424eb'
PREFIX = {'person': 'P', 'place': 'L', 'event': 'E', 'item': 'I', 'faction': 'F', 'lore': 'A'}

CN_NUM = ['', '一', '二', '三', '四', '五', '六', '七', '八', '九']
def num_to_cn(n: int) -> str:
    if n < 10: return CN_NUM[n]
    t, u = divmod(n, 10)
    return ('十' if t == 1 else CN_NUM[t] + '十') + (CN_NUM[u] if u else '')

def book_section(n: int) -> str:
    return '魏书' if n <= 30 else ('蜀书' if n <= 45 else '吴书')

def fp_of(obj: dict) -> str:
    return hashlib.sha1(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:12]

def write_lf(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace('\r\n', '\n'), encoding='utf-8', newline='\n')

# 裴注引书识别（第 1–8 卷）
PEIZHU_BOOK_RE = re.compile(
    r'(?:注\[[^\]]*\])?\s*([\u4e00-\u9fff]{2,10}?)(?:曰|云|按|案|载|称|记|注)：'
)
KNOWN_NOTE_BOOKS = [
    '魏略', '魏书', '傅子', '汉晋春秋', '英雄记', '世语', '曹瞒传', '典略', '江表传', '吴书',
    '献帝起居注', '献帝春秋', '续汉书', '三辅决录注', '山阳公载记', '异同杂语', '魏氏春秋',
    '晋纪', '汉纪', '魏末传', '九州春秋', '吴录', '吴历', '零陵先贤传', '襄阳记', '华阳国志',
    '四体书势序', '魏世谱', '臣松之案', '臣松之按',
]

def build_peizhu_index(chapters_rows):
    """返回 {chap_num: [(note_line, quoted_book_or_None), ...]}。"""
    idx = collections.defaultdict(list)
    for n, _title, content, _wc in chapters_rows:
        if not content:
            continue
        cur_book = None
        for ln in content.split('\n'):
            s = ln.strip()
            if not s:
                continue
            if s.startswith('注'):
                bk = None
                for kb in KNOWN_NOTE_BOOKS:
                    if kb in s[:40]:
                        bk = kb
                        break
                if not bk:
                    m = PEIZHU_BOOK_RE.search(s[:40])
                    if m:
                        bk = m.group(1)
                cur_book = bk
                idx[n].append((s, bk))
    return idx

def detect_peizhu(chap_num: int, evidence: str, pz_idx: dict):
    """检测某条原文依据是否出自裴注，返回 (is_peizhu, quoted_book_or_None)。"""
    if not evidence or chap_num not in pz_idx:
        return False, None
    ev = re.sub(r'[\s"“”‘’\x27《》\[\]()（）]', '', evidence)
    if len(ev) < 6:
        return False, None
    frag = ev[:12]
    for line, bk in pz_idx[chap_num]:
        clean = re.sub(r'[\s"“”‘’\x27《》\[\]()（）]', '', line)
        if frag in clean or (len(ev) >= 16 and ev[4:16] in clean):
            return True, bk
    return False, None

def default_db_path() -> Path:
    p = Path('/workspace/sanguo2/source/data_20270101_sgz.db')
    if p.exists():
        return p
    win = Path.home() / '.ai-reader-v2' / 'data.db'
    if win.exists():
        return win
    return p

def extract(db_path: Path, write_registry_delta: bool = True):
    con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    ch_rows = con.execute(
        'select chapter_num, title, content, word_count from chapters where novel_id=? order by chapter_num',
        (NID,)
    ).fetchall()
    ch_titles = {n: (t or '').strip() for n, t, _, _ in ch_rows}
    ch_words = {n: (wc or 0) for n, _, _, wc in ch_rows}
    pz_idx = build_peizhu_index(ch_rows)

    def juan_short(n: int) -> str:
        t = ch_titles.get(n, '')
        return f'卷{num_to_cn(n)}·{t}' if t else f'卷{num_to_cn(n)}'

    def juan_full(n: int) -> str:
        t = ch_titles.get(n, '')
        sec = book_section(n)
        return f'《三国志·{sec}·{t}》（卷{num_to_cn(n)}）' if t else f'《三国志·{sec}》卷{num_to_cn(n)}'

    def ref(n: int) -> dict:
        return {'书籍': BOOK_NAME, '章号': n, '内部章号': n, '回目': juan_short(n), '书别': book_section(n)}

    def cite_one(n: int, evidence: str = '') -> dict:
        is_pz, bk = detect_peizhu(n, evidence, pz_idx)
        pos = juan_short(n)
        if is_pz:
            tag = f'裴注引《{bk}》' if (bk and not bk.startswith('臣松之')) else ('裴注（臣松之按）' if bk else '裴注')
            return {'书籍': BOOK_NAME, '位置': f'{pos}（{tag}）', '裴注': True, '引书': bk}
        return {'书籍': BOOK_NAME, '位置': pos}

    # Load chapter_facts + scenes_json
    rows = con.execute(
        'select ch.chapter_num, f.fact_json, f.scenes_json from chapter_facts f '
        'join chapters ch on ch.id=f.chapter_id where f.novel_id=? order by ch.chapter_num',
        (NID,)
    ).fetchall()
    facts = [(n, json.loads(j), json.loads(sc) if sc else []) for n, j, sc in rows]

    overrides = [(t, k, json.loads(j)) for t, k, j in con.execute(
        'select override_type, override_key, override_json from entity_overrides where novel_id=?', (NID,))]

    # 1. AI Reader alias map + overrides (same as load_sgz.py)
    owners = collections.defaultdict(set)
    for n, f, _ in facts:
        for ch in f.get('characters') or []:
            for a in ch.get('new_aliases') or []:
                if a and a != ch['name']:
                    owners[a].add(ch['name'])
    am = {a: next(iter(o)) for a, o in owners.items() if len(o) == 1}
    hidden = set()
    for t, k, j in overrides:
        if t == 'entity_rename' and j.get('to'):
            new = j['to']
            for kk, v in list(am.items()):
                if v == k:
                    am[kk] = new
            am[k] = new
            am.pop(new, None)
        elif t == 'entity_hide':
            hidden.add(k)
    canon_raw = lambda x: am.get(x, x)

    # 2. Type votes (exact AI Reader aggregation)
    tv = collections.defaultdict(lambda: collections.defaultdict(set))
    for n, f, _ in facts:
        for ch in f.get('characters') or []:
            tv[canon_raw(ch['name'])]['person'].add(n)
        for l in f.get('locations') or []:
            tv[canon_raw(l['name'])]['location'].add(n)
        for it in f.get('item_events') or []:
            tv[canon_raw(it['item_name'])]['item'].add(n)
        for o in f.get('org_events') or []:
            tv[canon_raw(o['org_name'])]['org'].add(n)
        for x in f.get('new_concepts') or []:
            tv[x['name']]['concept'].add(n)

    raw_winners = collections.defaultdict(set)
    for name, votes in tv.items():
        if name in hidden:
            continue
        best = max(votes.items(), key=lambda kv: (len(kv[1]), kv[0] == 'person'))[0]
        raw_winners[best].add(name)

    # 3. Person cleanup: drop non-persons, ancient, commentators; apply merges & common display names
    EXCL_PERSON = set(R.NON_PERSON_EXCLUDE) | set(R.ANCIENT_EXCLUDE) | set(R.COMMENTATOR_EXCLUDE) | hidden
    RECLASS_PLACE_SET = set(R.RECLASS_TO_PLACE)
    RECLASS_ITEM_SET = set(R.RECLASS_TO_ITEM)

    def resolve_person_key(raw_name: str, chap_num: int):
        """把 AI 原始人物名映射到清洗后的规范键 (display_name, forced_yanyi_id_or_None)。返回 None 表示已排除。"""
        if not raw_name:
            return None, None
        c = canon_raw(raw_name)
        if c not in raw_winners['person'] or c in EXCL_PERSON:
            return None, None
        # Split-name cases resolved by chapter
        if c in R.SPLIT_BY_CHAPTER:
            for ch_set, yid, disp, _op in R.SPLIT_BY_CHAPTER[c]:
                if ch_set is None or chap_num in ch_set:
                    return disp, yid
            # Chapters outside the split sets (e.g. 张温 卷4/20 = 曹温): keep under original or skip if unclear
            if c == '张温':
                return '曹温', None
            return c, None
        # Same-person merges
        if c in R.MERGES:
            c = R.MERGES[c]
            if c in EXCL_PERSON:
                return None, None
        # Common display name
        disp = R.COMMON_DISPLAY.get(c, c)
        return disp, None

    # 4. Load existing registry (read-only) to link to existing 演义 permanent IDs
    reg_path = ROOT / 'registry' / 'entities.yaml'
    registry = yaml.safe_load(reg_path.read_text(encoding='utf-8'))
    seq_by_type = collections.defaultdict(int)
    existing_by_id = {}
    yanyi_by_name = collections.defaultdict(dict)  # etype -> {ai_name_or_display: [eid, ...]}

    # Also read edits/<type>/*.yaml Display names so e.g. 曹奂 (P0251) matches!
    edit_display = collections.defaultdict(dict)
    for etype in PREFIX:
        ed_dir = ROOT / 'edits' / etype
        if ed_dir.exists():
            for p in ed_dir.glob('*.yaml'):
                ed = yaml.safe_load(p.read_text(encoding='utf-8')) or {}
                if ed.get('id') and ed.get('显示名'):
                    edit_display[etype][ed['id']] = ed['显示名'].strip()

    for e in registry['entities']:
        t = e['type']
        eid = e['id']
        existing_by_id[eid] = e
        seq_by_type[t] = max(seq_by_type[t], int(eid[1:]))
        bn = (e.get('books') or {}).get('yanyi', {}).get('ai_name')
        dn = edit_display[t].get(eid)
        for nm in {bn, dn}:
            if nm:
                yanyi_by_name[t].setdefault(nm, []).append(eid)

    # Also include split IDs (P1210..P1222) from edits/splits.yaml if not yet in registry
    splits_path = ROOT / 'edits' / 'splits.yaml'
    if splits_path.exists():
        sp = yaml.safe_load(splits_path.read_text(encoding='utf-8')) or {}
        for grp in sp.get('人物拆分') or []:
            for sub in grp.get('拆分后') or []:
                sid = sub.get('id')
                snm = sub.get('显示名')
                if sid:
                    seq_by_type['person'] = max(seq_by_type['person'], int(sid[1:]))
                    if snm:
                        yanyi_by_name['person'].setdefault(snm, []).append(sid)

    # Link review list (do NOT auto-link these; record suggestions for Marco in editor)
    REVIEW_LINK_NAMES = {'刘氏', '文德郭后', '曲蠡·王后', '司徒靖'}
    LINK_REVIEW_SPECS = [
        ('刘氏', 'P0219', '刘氏（袁绍妻）', '三国志“刘氏”混杂4人（卷6袁绍妻、卷5曹俨世妇东乡君、卷18襄邑刘氏、卷56吕范妻），建议人工确认是否仅将卷6关联至袁绍妻或拆分。'),
        ('文德郭后', 'P0969', '郭贵妃', '三国志曹丕皇后文德郭后，演义中作“郭贵妃”（P0969），请确认是否关联为同一人。'),
        ('曲蠡·王后', 'P0260', '卞氏', 'AI 归并的“曲蠡·王后”混入卞太后与郭太后，需人工核对后决定归属。'),
        ('司徒靖', 'P0231', '许靖', '卷34“使司徒靖立永为鲁王”疑为蜀汉司徒许靖（P0231），请确认是否关联。'),
    ]
    # Single-char names that collide with yanyi aliases/names by coincidence: never auto-link
    SINGLE_CHAR_NO_LINK = {'延', '表', '宫', '礼', '胤', '商', '雍', '启', '寻', '恒', '壹', '奋', '植', '柔', '肃', '褒', '凯', '冏', '琬', '偃', '琮', '澳', '焜', '谌', '翕', '盈', '熙', '永', '璿', '娥', '騊', '音', '离', '武'}

    # Faction manual links to existing yanyi F-IDs
    FACTION_LINK_MAP = {
        '曹魏': 'F0006',
        '魏国': 'F0026',
        '朝廷': 'F0013',
    }

    # 4b. 永久编号稳定性：优先复用已发布的 registry/sanguozhi_delta.yaml 中按 (类型, ai_name) 记录的编号。
    # registry/entities.yaml 可能尚未合并增量（仓库提交状态），也可能已合并（安装 update19 之后的电脑），
    # 两种情况下同一三国志条目都必须得到 update19 发布时的同一个永久编号。
    prior_ids = {t: {} for t in PREFIX}
    prior_all_ids = {t: set() for t in PREFIX}
    delta_path = ROOT / 'registry' / 'sanguozhi_delta.yaml'
    if delta_path.exists():
        prior_doc = yaml.safe_load(delta_path.read_text(encoding='utf-8')) or {}
        for pe in prior_doc.get('entities') or []:
            pt = pe.get('type')
            pid_ = pe.get('id')
            pnm = ((pe.get('sanguozhi') or {}).get('ai_name'))
            if pt in prior_ids and pid_:
                prior_all_ids[pt].add(pid_)
                if pnm:
                    prior_ids[pt].setdefault(pnm, pid_)
                seq_by_type[pt] = max(seq_by_type[pt], int(pid_[1:]))
    # 已合并进 entities.yaml 的三国志独有编号也计入最大编号，避免新条目撞号
    for e in registry['entities']:
        if e['type'] in seq_by_type:
            seq_by_type[e['type']] = max(seq_by_type[e['type']], int(e['id'][1:]))
    yanyi_known_ids = set()
    for e in registry['entities']:
        yb = (e.get('books') or {}).get('yanyi') or {}
        if yb.get('状态') == '已对应' or yb.get('ai_name'):
            yanyi_known_ids.add(e['id'])
    if splits_path.exists():
        for grp in ((yaml.safe_load(splits_path.read_text(encoding='utf-8')) or {}).get('人物拆分') or []):
            for sub in grp.get('拆分后') or []:
                if sub.get('id'):
                    yanyi_known_ids.add(sub['id'])

    assigned = {t: {} for t in PREFIX}  # name -> eid
    linked_from_yanyi = {t: set() for t in PREFIX}
    new_ids = {t: set() for t in PREFIX}
    reused_prior = {t: 0 for t in PREFIX}

    def alloc_id(etype: str, name: str, forced_id: str | None = None) -> str:
        if name in assigned[etype]:
            return assigned[etype][name]
        prev = prior_ids[etype].get(name)
        if prev and prev not in assigned[etype].values():
            assigned[etype][name] = prev
            reused_prior[etype] += 1
            if prev in yanyi_known_ids:
                linked_from_yanyi[etype].add(prev)
            else:
                new_ids[etype].add(prev)
            return prev
        if forced_id:
            assigned[etype][name] = forced_id
            linked_from_yanyi[etype].add(forced_id)
            return forced_id
        if etype == 'faction' and name in FACTION_LINK_MAP:
            eid = FACTION_LINK_MAP[name]
            assigned[etype][name] = eid
            linked_from_yanyi[etype].add(eid)
            return eid
        if etype == 'person' and (name in REVIEW_LINK_NAMES or name in SINGLE_CHAR_NO_LINK or name in R.PENDING_PERSONS):
            pass
        else:
            cands = yanyi_by_name[etype].get(name) or []
            if len(cands) == 1:
                eid = cands[0]
                # Avoid two different sgz names stealing the same yanyi ID
                if eid not in assigned[etype].values():
                    assigned[etype][name] = eid
                    linked_from_yanyi[etype].add(eid)
                    return eid
        seq_by_type[etype] += 1
        eid = f"{PREFIX[etype]}{seq_by_type[etype]:04d}"
        assigned[etype][name] = eid
        new_ids[etype].add(eid)
        return eid

    # 5. Aggregate persons
    p_chapters = collections.defaultdict(set)
    p_aliases = collections.defaultdict(set)
    p_appearances = collections.defaultdict(list)
    p_rels = collections.defaultdict(list)  # pid -> list of raw rel records
    p_items = collections.defaultdict(list)
    p_exps = collections.defaultdict(list)
    p_display = {}
    p_orig_ai = {}

    for n, f, _ in facts:
        for ch in f.get('characters') or []:
            raw = ch['name']
            disp, fid = resolve_person_key(raw, n)
            if not disp:
                continue
            pid = alloc_id('person', disp, fid)
            p_display[pid] = disp
            p_orig_ai.setdefault(pid, canon_raw(raw))
            p_chapters[pid].add(n)
            # Keep original title / merged name / raw name as alias if different from disp
            for cand_al in [raw, canon_raw(raw)] + list(ch.get('new_aliases') or []):
                if cand_al and cand_al != disp and cand_al not in EXCL_PERSON:
                    p_aliases[pid].add(cand_al)
            app = ch.get('appearance')
            if app and isinstance(app, str) and app.strip():
                p_appearances[pid].append({
                    '回目': [juan_short(n)], '章号': n, '原文描写': app.strip(),
                    '出处': [cite_one(n, app.strip())],
                })

    # Relationships
    rel_seen = collections.defaultdict(set)
    for n, f, _ in facts:
        for rel in f.get('relationships') or []:
            da, fa = resolve_person_key(rel.get('person_a', ''), n)
            db, fb = resolve_person_key(rel.get('person_b', ''), n)
            if not da or not db or da == db:
                continue
            pa = alloc_id('person', da, fa)
            pb = alloc_id('person', db, fb)
            if pa == pb:
                continue
            rtype = rel.get('relation_type') or '其他'
            sub = rel.get('rel_subtype') or '其他'
            ev = (rel.get('evidence') or '').strip()
            for s_id, o_id, o_nm in [(pa, pb, db), (pb, pa, da)]:
                key = (o_id, rtype, n, ev[:30])
                if key in rel_seen[s_id]:
                    continue
                rel_seen[s_id].add(key)
                p_rels[s_id].append((o_id, o_nm, sub, rtype, n, ev))

    # 6. Aggregate places (clean + conservatively reclassified from excluded non-persons)
    PLACE_EXCL = set(R.PLACE_EXCLUDE)
    ws_row = con.execute('select structure_json from world_structures where novel_id=? limit 1', (NID,)).fetchone()
    ws = json.loads(ws_row[0]) if (ws_row and ws_row[0]) else {}
    loc_parents = ws.get('location_parents') or {}
    loc_tiers = ws.get('location_tiers') or {}
    loc_regions = ws.get('location_region_map') or {}
    ll_row = con.execute('select layout_json from layer_layouts where novel_id=? limit 1', (NID,)).fetchone()
    layout_list = json.loads(ll_row[0]) if (ll_row and ll_row[0]) else []
    layout_by_name = {it['name']: {'x': it['x'], 'y': it['y'], 'radius': it.get('radius', 30)}
                      for it in layout_list if isinstance(it, dict) and 'name' in it}

    def valid_place_name(nm: str) -> str | None:
        if not nm: return None
        c = canon_raw(nm)
        if c in PLACE_EXCL or c in hidden:
            return None
        if c in raw_winners['location'] or c in RECLASS_PLACE_SET:
            return c
        return None

    loc_chapters = collections.defaultdict(set)
    loc_types = collections.defaultdict(collections.Counter)
    loc_descs = collections.defaultdict(list)
    loc_visitors = collections.defaultdict(lambda: collections.defaultdict(set))
    loc_spatial = collections.defaultdict(list)
    map_edges = []

    for n, f, _ in facts:
        for l in f.get('locations') or []:
            nm = valid_place_name(l.get('name', ''))
            if not nm: continue
            lid = alloc_id('place', nm)
            loc_chapters[lid].add(n)
            if l.get('type'): loc_types[lid][l['type']] += 1
            desc = (l.get('description') or '').strip()
            if desc:
                loc_descs[lid].append({'回目': juan_short(n), '章号': n, '描述': desc, '出处': [cite_one(n, desc)]})
        # Reclassified places that appeared in characters
        for ch in f.get('characters') or []:
            c = canon_raw(ch.get('name', ''))
            if c in RECLASS_PLACE_SET:
                lid = alloc_id('place', c)
                loc_chapters[lid].add(n)
                loc_types[lid]['地名'] += 1
            # Visitors from locations_in_chapter
            disp, fid = resolve_person_key(ch.get('name', ''), n)
            if disp:
                pid = alloc_id('person', disp, fid)
                for lnm in ch.get('locations_in_chapter') or []:
                    vnm = valid_place_name(lnm)
                    if vnm:
                        lid = alloc_id('place', vnm)
                        loc_chapters[lid].add(n)
                        loc_visitors[lid][pid].add(n)
        for sp in f.get('spatial_relationships') or []:
            fa = valid_place_name(sp.get('from_location', ''))
            tb = valid_place_name(sp.get('to_location', ''))
            if not fa or not tb or fa == tb: continue
            la, lb = alloc_id('place', fa), alloc_id('place', tb)
            ev = (sp.get('evidence') or '').strip()
            rel = sp.get('relation_type') or 'adjacent'
            desc = (sp.get('description') or '').strip()
            loc_spatial[la].append({'方向': '出', '对方': tb, '对方编号': lb, '关系': rel, '说明': desc, '原文依据': ev, '回目': juan_short(n), '章号': n, '出处': [cite_one(n, ev)]})
            loc_spatial[lb].append({'方向': '入', '对方': fa, '对方编号': la, '关系': rel, '说明': desc, '原文依据': ev, '回目': juan_short(n), '章号': n, '出处': [cite_one(n, ev)]})
            map_edges.append({'from': la, 'to': lb, 'relation': rel, 'chapter': n})

    # Inherit geo coordinates from existing base/yanyi/place/<lid>.json for linked places
    yanyi_geo = {}
    for lp in (ROOT / 'base' / 'yanyi' / 'place').glob('*.json'):
        d = json.loads(lp.read_text(encoding='utf-8'))
        yanyi_geo[d['id']] = {
            '坐标': d.get('坐标'), '坐标可信度': d.get('坐标可信度'),
            '所属州': d.get('所属州'), '今地名': d.get('今地名'),
        }

    # 7. Aggregate items (clean + conservatively reclassified 4 items)
    ITEM_EXCL = set(R.ITEM_EXCLUDE)
    item_chapters = collections.defaultdict(set)
    item_types = collections.defaultdict(collections.Counter)
    item_records = collections.defaultdict(list)

    for n, f, _ in facts:
        for it in f.get('item_events') or []:
            nm = canon_raw(it.get('item_name', ''))
            if not nm or nm in ITEM_EXCL or nm in hidden or nm not in raw_winners['item']:
                continue
            iid = alloc_id('item', nm)
            item_chapters[iid].add(n)
            if it.get('item_type'): item_types[iid][it['item_type']] += 1
            da, fa = resolve_person_key(it.get('owner') or it.get('character') or '', n)
            db, fb = resolve_person_key(it.get('receiver') or '', n)
            pa = alloc_id('person', da, fa) if da else None
            pb = alloc_id('person', db, fb) if db else None
            desc = (it.get('description') or '').strip()
            ev = (it.get('evidence') or '').strip()
            rec = {
                '回目': juan_short(n), '章号': n, '动作': it.get('action') or '出现',
                '相关人物': da, '相关人物编号': pa, '接收人物': db, '接收人物编号': pb,
                '说明': desc, '出处': [cite_one(n, ev or desc)],
            }
            item_records[iid].append(rec)
            if pa:
                p_items[pa].append({
                    '回目': juan_short(n), '章号': n, '器物': nm, '器物编号': iid,
                    '类型': it.get('item_type') or '器物', '动作': rec['动作'],
                    '说明': desc, '出处': rec['出处'],
                })
        # Reclassified items from excluded persons
        for ch in f.get('characters') or []:
            c = canon_raw(ch.get('name', ''))
            if c in RECLASS_ITEM_SET:
                iid = alloc_id('item', c)
                item_chapters[iid].add(n)
                item_types[iid]['器物'] += 1

    # 8. Aggregate factions (cleaned)
    FACTION_EXCL = set(R.FACTION_EXCLUDE)
    fac_chapters = collections.defaultdict(set)
    fac_types = collections.defaultdict(collections.Counter)
    fac_members = collections.defaultdict(list)

    for n, f, _ in facts:
        for o in f.get('org_events') or []:
            nm = canon_raw(o.get('org_name', ''))
            if not nm or nm in FACTION_EXCL or nm in hidden or nm not in raw_winners['org']:
                continue
            fid = alloc_id('faction', nm)
            fac_chapters[fid].add(n)
            if o.get('org_type'): fac_types[fid][o['org_type']] += 1
            dm, fm = resolve_person_key(o.get('member') or o.get('character') or '', n)
            pm = alloc_id('person', dm, fm) if dm else None
            ev = (o.get('evidence') or '').strip()
            fac_members[fid].append({
                '回目': juan_short(n), '章号': n,
                '成员': dm or (o.get('member') or o.get('character') or ''),
                '成员编号': pm,
                '职务': o.get('role') or o.get('title') or '',
                '动作': o.get('action') or '加入',
                '说明': (o.get('description') or '').strip(),
                '原文依据': ev,
                '出处': [cite_one(n, ev)],
            })

    # 9. Aggregate lore (cleaned)
    LORE_EXCL = set(R.LORE_EXCLUDE)
    lore_chapters = collections.defaultdict(set)
    lore_cats = collections.defaultdict(collections.Counter)
    lore_defs = collections.defaultdict(list)

    for n, f, _ in facts:
        for x in f.get('new_concepts') or []:
            nm = x.get('name', '').strip()
            if not nm or nm in LORE_EXCL or nm in hidden or nm not in raw_winners['concept']:
                continue
            aid = alloc_id('lore', nm)
            lore_chapters[aid].add(n)
            if x.get('category'): lore_cats[aid][x['category']] += 1
            df = (x.get('definition') or x.get('description') or '').strip()
            if df:
                lore_defs[aid].append({'回目': juan_short(n), '章号': n, '释义': df, '出处': [cite_one(n, df)]})

    # 10. Aggregate events + populate person experiences
    events_out = []
    for n, f, _ in facts:
        for idx_i, ev in enumerate(f.get('events') or [], 1):
            summary = (ev.get('summary') or '').strip()
            if not summary:
                continue
            rkey = f'{juan_short(n)}#{idx_i:02d}:{summary[:60]}'
            eid = alloc_id('event', rkey)
            loc_raw = ev.get('location') or ''
            vloc = valid_place_name(loc_raw)
            lid = alloc_id('place', vloc) if vloc else None
            parts = []
            seen_p = set()
            for pt in ev.get('participants') or []:
                dp, fp = resolve_person_key(pt, n)
                if not dp: continue
                pid = alloc_id('person', dp, fp)
                if pid in seen_p: continue
                seen_p.add(pid)
                parts.append({'人物': dp, '人物编号': pid})
            ev_text = (ev.get('evidence') or '').strip()
            cites = [cite_one(n, ev_text)]
            doc = {
                'id': eid, 'type': 'event', 'book': BOOK, 'ai_name': summary,
                'registry_key': rkey, '回目': juan_short(n), '章号': n, '书别': book_section(n),
                '事件类型': ev.get('type') or '其他', '重要程度': ev.get('importance') or 'medium',
                '地点': vloc or (loc_raw or ''), '地点编号': lid,
                '参与人物': parts, '原文依据': ev_text, '出处': cites,
            }
            doc['_meta'] = {
                '来源': 'AI Reader V2 分析库（已应用三国志清理规则）',
                '数据库': f'{db_path.name}（三国志 65 卷）',
                '内容指纹': fp_of(doc),
            }
            events_out.append(doc)
            for pt in parts:
                p_exps[pt['人物编号']].append({
                    '回目': juan_short(n), '章号': n, '书别': book_section(n),
                    '事件': summary, '类型': doc['事件类型'], '重要程度': doc['重要程度'],
                    '地点': doc['地点'], '原文依据': ev_text, '出处': cites,
                })

    # 11. Write base/sanguozhi/*
    out_root = ROOT / 'base' / BOOK
    for sub in PREFIX:
        d = out_root / sub
        if d.exists():
            for old in d.glob('*.json'):
                old.unlink()
        d.mkdir(parents=True, exist_ok=True)

    # Write persons
    pending_list = []
    for disp, pid in sorted(assigned['person'].items(), key=lambda kv: kv[1]):
        chs = sorted(p_chapters[pid])
        if not chs:
            continue
        # Group relations by opponent
        by_opp = collections.defaultdict(list)
        for o_id, o_nm, sub, rtype, n, ev in p_rels[pid]:
            by_opp[(o_id, o_nm, sub)].append((rtype, n, ev))
        rel_list = []
        for (o_id, o_nm, sub), items_r in sorted(by_opp.items(), key=lambda kv: -len(kv[1])):
            by_rt = collections.defaultdict(lambda: {'chs': set(), 'evs': []})
            for rtype, n, ev in items_r:
                by_rt[rtype]['chs'].add(n)
                if ev and len(by_rt[rtype]['evs']) < 3:
                    by_rt[rtype]['evs'].append((n, ev))
            stages = []
            for rtype, info in by_rt.items():
                s_chs = sorted(info['chs'])
                # 原文依据必须是完整引句的列表（与 base/yanyi 人物关系一致），不能是字符串：
                # 下游 rewrite_relations 会对它做 list()，字符串会被拆成单字。
                evs, seen_ev = [], set()
                for n_, e in (info['evs'] or []):
                    if e and e not in seen_ev:
                        seen_ev.add(e)
                        evs.append((n_, e))
                if not evs:
                    evs = [(s_chs[0], '')]
                stages.append({
                    '关系': rtype,
                    '回目': [juan_short(x) for x in s_chs],
                    '章号': s_chs,
                    '原文依据': [e for _, e in evs if e],
                    '出处': [cite_one(n_, e) for n_, e in evs],
                })
            rel_list.append({'对方': o_nm, '对方编号': o_id, '关系大类': sub, '阶段': stages})

        als_list = [{'name': a, '书籍': BOOK_NAME, '首次出现': None, '人工改过': False}
                    for a in sorted(p_aliases[pid])]
        is_pending = disp in R.PENDING_PERSONS
        doc = {
            'id': pid, 'type': 'person', 'book': BOOK, 'ai_name': disp,
            '原AI名': p_orig_ai.get(pid, disp),
            '待核': is_pending,
            '待核说明': R.PENDING_PERSONS.get(disp) if is_pending else None,
            'aliases': als_list,
            'appearances': p_appearances[pid],
            'relations': rel_list,
            'items': p_items[pid],
            'experiences': sorted(p_exps[pid], key=lambda x: x['章号']),
            'stats': {
                '出场章数': len(chs),
                '首次出场': ref(chs[0]),
                '最后出场': ref(chs[-1]),
                '关系人数': len(rel_list),
                '出场回目': [juan_short(x) for x in chs],
                '出场章号': chs,
                '所属书别': sorted({book_section(x) for x in chs}),
            },
        }
        doc['_meta'] = {
            '来源': 'AI Reader V2 分析库（已应用三国志清理规则）',
            '数据库': f'{db_path.name}（三国志 65 卷）',
            '说明': '本文件由程序自动生成，请勿手改；重新分析时整体覆盖。',
            '内容指纹': fp_of(doc),
        }
        write_lf(out_root / 'person' / f'{pid}.json', json.dumps(doc, ensure_ascii=False, indent=1))
        if is_pending:
            pending_list.append({
                'id': pid, 'name': disp, 'book': BOOK,
                'reason': R.PENDING_PERSONS[disp],
                'chapters': [juan_short(x) for x in chs],
                'relations_count': len(rel_list),
            })

    # Write places
    for nm, lid in sorted(assigned['place'].items(), key=lambda kv: kv[1]):
        chs = sorted(loc_chapters[lid])
        if not chs:
            continue
        par = loc_parents.get(nm)
        par_v = valid_place_name(par) if par else None
        par_id = assigned['place'].get(par_v) if par_v else None
        vis = []
        for pid, pchs in sorted(loc_visitors[lid].items(), key=lambda kv: -len(kv[1]))[:200]:
            vis.append({'人物': p_display.get(pid, pid), '人物编号': pid, '出场章数': len(pchs),
                        '回目': [juan_short(x) for x in sorted(pchs)]})
        geo = yanyi_geo.get(lid) or {}
        doc = {
            'id': lid, 'type': 'place', 'book': BOOK, 'ai_name': nm,
            '地点类型': loc_types[lid].most_common(1)[0][0] if loc_types[lid] else '地点',
            '层级': loc_tiers.get(nm) or 'location',
            '所属大区': loc_regions.get(nm) or '天下',
            '上级地点': par_v, '上级地点编号': par_id, '下级地点': [],
            '坐标': geo.get('坐标'), '坐标可信度': geo.get('坐标可信度') or ('high' if geo.get('坐标') else 'none'),
            '所属州': geo.get('所属州'), '今地名': geo.get('今地名'),
            '布局坐标': layout_by_name.get(nm),
            '原文描述': loc_descs[lid][:40],
            '到访人物': vis,
            '空间关系': loc_spatial[lid][:80],
            'stats': {
                '出场章数': len(chs), '首次出场': ref(chs[0]), '最后出场': ref(chs[-1]),
                '出场回目': [juan_short(x) for x in chs],
            },
        }
        doc['_meta'] = {'来源': 'AI Reader V2 分析库（已应用三国志清理规则）', '数据库': f'{db_path.name}（三国志 65 卷）', '内容指纹': fp_of(doc)}
        write_lf(out_root / 'place' / f'{lid}.json', json.dumps(doc, ensure_ascii=False, indent=1))

    # Write events
    for doc in events_out:
        write_lf(out_root / 'event' / f"{doc['id']}.json", json.dumps(doc, ensure_ascii=False, indent=1))

    # Write items
    for nm, iid in sorted(assigned['item'].items(), key=lambda kv: kv[1]):
        chs = sorted(item_chapters[iid])
        if not chs: continue
        doc = {
            'id': iid, 'type': 'item', 'book': BOOK, 'ai_name': nm,
            '器物类型': item_types[iid].most_common(1)[0][0] if item_types[iid] else '器物',
            '流转记录': item_records[iid],
            'stats': {'出场章数': len(chs), '记录条数': len(item_records[iid]), '首次出场': ref(chs[0]), '最后出场': ref(chs[-1]), '出场回目': [juan_short(x) for x in chs]},
        }
        doc['_meta'] = {'来源': 'AI Reader V2 分析库（已应用三国志清理规则）', '数据库': f'{db_path.name}（三国志 65 卷）', '内容指纹': fp_of(doc)}
        write_lf(out_root / 'item' / f'{iid}.json', json.dumps(doc, ensure_ascii=False, indent=1))

    # Write factions
    for nm, fid in sorted(assigned['faction'].items(), key=lambda kv: kv[1]):
        chs = sorted(fac_chapters[fid])
        if not chs: continue
        doc = {
            'id': fid, 'type': 'faction', 'book': BOOK, 'ai_name': nm,
            '势力类型': fac_types[fid].most_common(1)[0][0] if fac_types[fid] else '势力',
            '成员记录': fac_members[fid], '势力关系': [],
            'stats': {'出场章数': len(chs), '记录条数': len(fac_members[fid]), '首次出场': ref(chs[0]), '最后出场': ref(chs[-1]), '出场回目': [juan_short(x) for x in chs]},
        }
        doc['_meta'] = {'来源': 'AI Reader V2 分析库（已应用三国志清理规则）', '数据库': f'{db_path.name}（三国志 65 卷）', '内容指纹': fp_of(doc)}
        write_lf(out_root / 'faction' / f'{fid}.json', json.dumps(doc, ensure_ascii=False, indent=1))

    # Write lore
    for nm, aid in sorted(assigned['lore'].items(), key=lambda kv: kv[1]):
        chs = sorted(lore_chapters[aid])
        if not chs: continue
        doc = {
            'id': aid, 'type': 'lore', 'book': BOOK, 'ai_name': nm,
            '分类': lore_cats[aid].most_common(1)[0][0] if lore_cats[aid] else '典故',
            '释义': lore_defs[aid], '关联条目': [],
            'stats': {'出场章数': len(chs), '首次出场': ref(chs[0]), '最后出场': ref(chs[-1]), '出场回目': [juan_short(x) for x in chs]},
        }
        doc['_meta'] = {'来源': 'AI Reader V2 分析库（已应用三国志清理规则）', '数据库': f'{db_path.name}（三国志 65 卷）', '内容指纹': fp_of(doc)}
        write_lf(out_root / 'lore' / f'{aid}.json', json.dumps(doc, ensure_ascii=False, indent=1))

    # Write chapters.json, chapter_eras.json, map_base.json
    ERA_RE = re.compile(r'(?:中平|初平|兴平|建安|延康|黄初|太和|青龙|景初|正始|嘉平|正元|甘露|景元|咸熙|章武|建兴|延熙|景耀|炎兴|黄武|黄龙|嘉禾|赤乌|太元|神凤|建兴|五凤|太平|永安|元兴|甘露|宝鼎|建衡|凤凰|天册|天玺|天纪|泰始|咸宁|太康)[元一二三四五六七八九十]+年')
    ch_eras = {}
    chapters_out = []
    facts_by_n = {n: (f, sc) for n, f, sc in facts}
    for n, title, content, wc in ch_rows:
        eras = []
        for m in ERA_RE.findall(content or ''):
            if m not in eras:
                eras.append(m)
        if eras:
            ch_eras[str(n)] = eras[:6]
        f, sc_list = facts_by_n.get(n, ({}, []))
        scenes_out = []
        for sc in sc_list or []:
            if not isinstance(sc, dict): continue
            sloc = valid_place_name(sc.get('location') or '')
            slid = assigned['place'].get(sloc) if sloc else None
            sparts = []
            for cname in sc.get('characters') or []:
                dp, fp = resolve_person_key(cname, n)
                if dp:
                    pid = assigned['person'].get(dp)
                    sparts.append({'人物': dp, '人物编号': pid})
            scenes_out.append({
                '标题': sc.get('title') or '',
                '地点': sloc or (sc.get('location') or ''),
                '地点编号': slid,
                '摘要': sc.get('summary') or sc.get('description') or '',
                '情绪': sc.get('emotional_tone') or '',
                '类型': sc.get('event_type') or '叙述',
                '出场人物': sparts,
            })
        chapters_out.append({
            '章号': n, '回目': juan_short(n), '书别': book_section(n),
            '卷名': f'卷{num_to_cn(n)}', '篇名': title,
            '完整标题': juan_full(n), '字数': wc or 0,
            '含裴注': n in pz_idx,
            '场景': scenes_out,
        })
    write_lf(out_root / 'chapters.json', json.dumps(chapters_out, ensure_ascii=False, indent=1))
    write_lf(out_root / 'chapter_eras.json', json.dumps(ch_eras, ensure_ascii=False, indent=1))
    write_lf(out_root / 'map_base.json', json.dumps({'edges': map_edges}, ensure_ascii=False, indent=1))

    # 12. Write review files (14 pending + link review list)
    (ROOT / 'review').mkdir(parents=True, exist_ok=True)
    write_lf(ROOT / 'review' / 'sanguozhi_pending.json', json.dumps(pending_list, ensure_ascii=False, indent=2))

    link_reviews = []
    for sgz_nm, sug_id, sug_nm, reason in LINK_REVIEW_SPECS:
        sid = assigned['person'].get(sgz_nm)
        if sid:
            link_reviews.append({
                'id': sid, 'sgz_name': sgz_nm, 'suggested_id': sug_id,
                'suggested_name': sug_nm, 'reason': reason,
                'chapters': [juan_short(x) for x in sorted(p_chapters[sid])],
            })
    write_lf(ROOT / 'review' / 'sanguozhi_links.json', json.dumps(link_reviews, ensure_ascii=False, indent=2))

    # 13. Build registry/sanguozhi_delta.yaml (safe merge delta for apply_update.py)
    if write_registry_delta:
        delta_entries = []
        for etype in ['person', 'place', 'item', 'faction', 'lore', 'event']:
            for nm, eid in sorted(assigned[etype].items(), key=lambda kv: kv[1]):
                als = sorted(p_aliases[eid]) if etype == 'person' else []
                delta_entries.append({
                    'id': eid,
                    'type': etype,
                    'sanguozhi': {
                        '状态': '待核' if (etype == 'person' and nm in R.PENDING_PERSONS) else '已对应',
                        'ai_name': nm,
                        'ai_aliases': als,
                    },
                })
        delta_doc = {
            '说明': '三国志增量注册表（由 tools/extract_sanguozhi.py 生成，由 tools/apply_update.py 按 id 安全合并进 registry/entities.yaml）',
            'book': BOOK,
            'entities': delta_entries,
        }
        write_lf(
            ROOT / 'registry' / 'sanguozhi_delta.yaml',
            yaml.safe_dump(delta_doc, allow_unicode=True, sort_keys=False, width=120),
        )

    # Print summary
    print('=== 三国志提取与清理结果 ===')
    for t in ['person', 'place', 'faction', 'item', 'lore', 'event']:
        tot = len(assigned[t])
        lnk = len(linked_from_yanyi[t])
        nw = len(new_ids[t])
        print(f'  {t:8s}: total={tot:4d} | linked_to_yanyi={lnk:4d} | new_ids={nw:4d}')
    print(f'  pending persons: {len(pending_list)} | link review items: {len(link_reviews)} | chapters: {len(chapters_out)}')

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', type=Path, default=default_db_path())
    args = ap.parse_args()
    extract(args.db)
