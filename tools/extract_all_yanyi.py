#!/usr/bin/env python3
"""从 AI Reader V2 的 SQLite 数据库副本提取《三国演义》全部非人物数据：
地点(L)、事件(E)、器物(I)、势力(F)、典故(A)、回目与场景(chapters.json)、地图底数(map_base.json)。
只读打开数据库，不动已有人物编号(P0001-P1209)与 edits/。
"""
import argparse, collections, hashlib, json, sqlite3
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = Path('/workspace/sanguo2/work/data.db')
BOOK = 'yanyi'
NID = '614adc7a-5281-438e-b18e-dc32794dd9e3'

PREFIX = {'person': 'P', 'place': 'L', 'event': 'E', 'item': 'I', 'faction': 'F', 'lore': 'A'}

def fp_of(obj: dict) -> str:
    return hashlib.sha1(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:12]

def extract(db_path: Path, alias_seed: Path | None = None):
    books = yaml.safe_load((ROOT / 'books.yaml').read_text(encoding='utf-8'))['books']
    book_name = books[BOOK]['书名']
    con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)

    ch_rows = con.execute('select chapter_num, title, word_count from chapters where novel_id=? order by chapter_num', (NID,)).fetchall()
    ch_titles = {n: t for n, t, _ in ch_rows}
    ch_words = {n: wc for n, _, wc in ch_rows}

    def hui(n: int) -> str:
        t = ch_titles.get(n, '')
        return t.split(' ')[0] if t else f'第{n}章'

    def hui_num(n: int) -> int:
        return n - 1 if n >= 2 else 0

    def ref(n: int) -> dict:
        return {'书籍': book_name, '章号': hui_num(n), '内部章号': n, '回目': hui(n)}

    def cite(ns) -> list:
        if isinstance(ns, str):
            return [{'书籍': book_name, '位置': ns}]
        return [{'书籍': book_name, '位置': x} for x in ns]

    am = {}
    if alias_seed and alias_seed.exists():
        am = json.loads(alias_seed.read_text(encoding='utf-8'))
        am.pop('主公', None)
    canon = lambda x: am.get(x, x)

    rows = con.execute(
        'select ch.chapter_num, f.fact_json, f.scenes_json from chapter_facts f '
        'join chapters ch on ch.id=f.chapter_id where f.novel_id=? order by ch.chapter_num',
        (NID,)
    ).fetchall()
    facts = [(n, json.loads(j), json.loads(sc) if sc else []) for n, j, sc in rows]

    # World structure + map artifacts
    ws_row = con.execute('select structure_json from world_structures where novel_id=? limit 1', (NID,)).fetchone()
    ws = json.loads(ws_row[0]) if ws_row else {}
    loc_parents = ws.get('location_parents') or {}
    loc_tiers = ws.get('location_tiers') or {}
    loc_regions = ws.get('location_region_map') or {}

    ll_row = con.execute('select layout_json from layer_layouts where novel_id=? limit 1', (NID,)).fetchone()
    layout_list = json.loads(ll_row[0]) if ll_row else []
    layout_by_name = {it['name']: {'x': it['x'], 'y': it['y'], 'radius': it.get('radius', 30)} for it in layout_list if isinstance(it, dict) and 'name' in it}

    geo_row = con.execute('select geo_coords_json from map_geo_artifacts where novel_id=? limit 1', (NID,)).fetchone()
    geo_coords = json.loads(geo_row[0]) if (geo_row and geo_row[0]) else {}

    # Load existing registry (preserve all existing IDs, especially P0001..P1209)
    reg_path = ROOT / 'registry' / 'entities.yaml'
    registry = yaml.safe_load(reg_path.read_text(encoding='utf-8'))
    by_type_name = collections.defaultdict(dict)
    seq_by_type = collections.defaultdict(int)
    for e in registry['entities']:
        t = e['type']
        seq_by_type[t] = max(seq_by_type[t], int(e['id'][1:]))
        bn = (e.get('books') or {}).get(BOOK, {}).get('ai_name')
        if bn:
            by_type_name[t][bn] = e

    def ensure_id(etype: str, ai_name: str, aliases=None) -> str:
        if ai_name in by_type_name[etype]:
            return by_type_name[etype][ai_name]['id']
        seq_by_type[etype] += 1
        eid = f"{PREFIX[etype]}{seq_by_type[etype]:04d}"
        entry = {
            'id': eid,
            'type': etype,
            'books': {
                BOOK: {'状态': '已对应', 'ai_name': ai_name, 'ai_aliases': sorted(aliases or [])},
                'sanguozhi': {'状态': '未导入', 'ai_name': None, 'ai_aliases': []},
            },
        }
        registry['entities'].append(entry)
        by_type_name[etype][ai_name] = entry
        return eid

    person_id_of = lambda nm: by_type_name['person'].get(canon(nm), {}).get('id')

    # --- 1. Aggregate Places ---
    loc_chs = collections.defaultdict(set)
    loc_type_cnt = collections.defaultdict(collections.Counter)
    loc_descs = collections.defaultdict(list)
    loc_visitors = collections.defaultdict(lambda: collections.defaultdict(set))  # loc -> person -> set(ch)
    loc_spatial = collections.defaultdict(list)
    all_spatial_edges = []

    for n, f, _ in facts:
        for l in f.get('locations', []):
            nm = l.get('name')
            if not nm:
                continue
            loc_chs[nm].add(n)
            if l.get('type'):
                loc_type_cnt[nm][l['type']] += 1
            desc = (l.get('description') or '').strip()
            if desc:
                loc_descs[nm].append({'回目': hui(n), '章号': hui_num(n), '描述': desc, '出处': cite(hui(n))})
        for ch in f.get('characters', []):
            p = canon(ch['name'])
            for lnm in ch.get('locations_in_chapter') or []:
                if lnm in loc_chs or lnm in loc_parents or lnm in geo_coords:
                    loc_chs[lnm].add(n)
                    loc_visitors[lnm][p].add(n)
        for sr in f.get('spatial_relationships', []):
            src, tgt = sr.get('source'), sr.get('target')
            if not src or not tgt or src == tgt:
                continue
            rec = {
                '来源': src, '目标': tgt,
                '关系': sr.get('relation_type') or 'adjacent',
                '说明': sr.get('value') or '',
                '原文依据': sr.get('narrative_evidence') or '',
                '回目': hui(n), '章号': hui_num(n),
                '出处': cite(hui(n)),
            }
            loc_spatial[src].append({'方向': '出', '对方': tgt, **{k: rec[k] for k in ('关系', '说明', '原文依据', '回目', '出处')}})
            loc_spatial[tgt].append({'方向': '入', '对方': src, **{k: rec[k] for k in ('关系', '说明', '原文依据', '回目', '出处')}})
            all_spatial_edges.append(rec)

    ordered_locs = sorted(loc_chs.keys(), key=lambda x: (-len(loc_chs[x]), min(loc_chs[x]), x))
    for nm in ordered_locs:
        ensure_id('place', nm)

    # --- 2. Aggregate Items ---
    item_chs = collections.defaultdict(set)
    item_types = collections.defaultdict(collections.Counter)
    item_flows = collections.defaultdict(list)
    for n, f, _ in facts:
        for ie in f.get('item_events', []):
            nm = ie.get('item_name')
            if not nm:
                continue
            item_chs[nm].add(n)
            if ie.get('item_type'):
                item_types[nm][ie['item_type']] += 1
            actor = canon(ie['actor']) if ie.get('actor') else None
            recip = canon(ie['recipient']) if ie.get('recipient') else None
            item_flows[nm].append({
                '回目': hui(n), '章号': hui_num(n),
                '动作': ie.get('action') or '出现',
                '相关人物': actor, '相关人物编号': person_id_of(actor) if actor else None,
                '接收人物': recip if recip != actor else None,
                '接收人物编号': person_id_of(recip) if (recip and recip != actor) else None,
                '说明': (ie.get('description') or '').strip(),
                '出处': cite(hui(n)),
            })
    ordered_items = sorted(item_chs.keys(), key=lambda x: (-len(item_flows[x]), min(item_chs[x]), x))
    for nm in ordered_items:
        ensure_id('item', nm)

    # --- 3. Aggregate Factions / Orgs ---
    org_chs = collections.defaultdict(set)
    org_types = collections.defaultdict(collections.Counter)
    org_members = collections.defaultdict(list)
    org_rels = collections.defaultdict(list)
    for n, f, _ in facts:
        for oe in f.get('org_events', []):
            nm = oe.get('org_name')
            if not nm:
                continue
            org_chs[nm].add(n)
            if oe.get('org_type'):
                org_types[nm][oe['org_type']] += 1
            mem = canon(oe['member']) if oe.get('member') else None
            org_members[nm].append({
                '回目': hui(n), '章号': hui_num(n),
                '成员': mem, '成员编号': person_id_of(mem) if mem else None,
                '职务': oe.get('role') or '',
                '动作': oe.get('action') or '加入',
                '说明': (oe.get('description') or '').strip(),
                '原文依据': (oe.get('evidence') or '').strip(),
                '出处': cite(hui(n)),
            })
            if isinstance(oe.get('org_relation'), dict) and oe['org_relation'].get('other_org'):
                org_rels[nm].append({
                    '对方势力': oe['org_relation']['other_org'],
                    '关系': oe['org_relation'].get('type') or '',
                    '回目': hui(n), '出处': cite(hui(n)),
                })
    ordered_orgs = sorted(org_chs.keys(), key=lambda x: (-len(org_members[x]), min(org_chs[x]), x))
    for nm in ordered_orgs:
        ensure_id('faction', nm)

    # --- 4. Aggregate Lore / Concepts ---
    lore_chs = collections.defaultdict(set)
    lore_cats = collections.defaultdict(collections.Counter)
    lore_defs = collections.defaultdict(list)
    lore_related = collections.defaultdict(set)
    for n, f, _ in facts:
        for nc in f.get('new_concepts', []):
            nm = nc.get('name')
            if not nm:
                continue
            lore_chs[nm].add(n)
            if nc.get('category'):
                lore_cats[nm][nc['category']] += 1
            defn = (nc.get('definition') or '').strip()
            if defn:
                lore_defs[nm].append({'回目': hui(n), '章号': hui_num(n), '释义': defn, '出处': cite(hui(n))})
            for rel_nm in nc.get('related') or []:
                lore_related[nm].add(canon(rel_nm))
    ordered_lore = sorted(lore_chs.keys(), key=lambda x: (-len(lore_chs[x]), min(lore_chs[x]), x))
    for nm in ordered_lore:
        ensure_id('lore', nm)

    # --- 5. Aggregate Events (per chapter occurrence, stable key = "第X回#<idx>:<summary[:20]>") ---
    event_records = []
    for n, f, _ in facts:
        for idx, ev in enumerate(f.get('events', []), 1):
            summary = (ev.get('summary') or '').strip()
            if not summary:
                continue
            key = f"{hui(n)}#{idx:02d}:{summary[:24]}"
            eid = ensure_id('event', key)
            loc_nm = (ev.get('location') or '').strip()
            loc_id = by_type_name['place'].get(loc_nm, {}).get('id') if loc_nm else None
            parts = []
            seen_p = set()
            for raw_p in ev.get('participants') or []:
                cp = canon(raw_p)
                if cp not in seen_p:
                    seen_p.add(cp)
                    parts.append({'人物': cp, '人物编号': person_id_of(cp)})
            event_records.append({
                'id': eid, 'type': 'event', 'book': BOOK, 'ai_name': summary, 'registry_key': key,
                '回目': hui(n), '章号': hui_num(n),
                '事件类型': ev.get('type') or '其他',
                '重要程度': ev.get('importance') or 'medium',
                '地点': loc_nm, '地点编号': loc_id,
                '参与人物': parts,
                '原文依据': (ev.get('evidence') or '').strip(),
                '出处': cite(hui(n)),
            })

    # Save updated registry
    reg_path.write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False, width=200), encoding='utf-8', newline='\n')

    # Helper to write base folder cleanly
    def write_base_type(etype: str, objs: list[dict]):
        d = ROOT / 'base' / BOOK / etype
        d.mkdir(parents=True, exist_ok=True)
        for old_f in d.glob('*.json'):
            old_f.unlink()
        for o in objs:
            o['_meta'] = {
                '来源': 'AI Reader V2 v0.87.0 分析库',
                '数据库': 'data.db（三国演义 120 回，deepseek-chat）',
                '说明': '本文件由程序自动生成，请勿手改；重新分析时整体覆盖。',
            }
            o['_meta']['内容指纹'] = fp_of(o)
            (d / f"{o['id']}.json").write_text(json.dumps(o, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')

    # Build place base objects
    loc_children = collections.defaultdict(list)
    for child, parent in loc_parents.items():
        if child in by_type_name['place'] and parent in by_type_name['place'] and child != parent:
            loc_children[parent].append(child)

    place_objs = []
    for nm in ordered_locs:
        eid = by_type_name['place'][nm]['id']
        chs = sorted(loc_chs[nm])
        parent_nm = loc_parents.get(nm)
        if parent_nm == nm or parent_nm not in by_type_name['place']:
            parent_nm = None
        visitors = [
            {'人物': p, '人物编号': person_id_of(p), '出场章数': len(pchs), '回目': [hui(c) for c in sorted(pchs)][:8]}
            for p, pchs in sorted(loc_visitors[nm].items(), key=lambda kv: (-len(kv[1]), kv[0]))
        ]
        sp_out = []
        for s in loc_spatial[nm][:80]:
            s2 = dict(s)
            s2['对方编号'] = by_type_name['place'].get(s['对方'], {}).get('id')
            sp_out.append(s2)
        place_objs.append({
            'id': eid, 'type': 'place', 'book': BOOK, 'ai_name': nm,
            '地点类型': loc_type_cnt[nm].most_common(1)[0][0] if loc_type_cnt[nm] else '区域',
            '层级': loc_tiers.get(nm) or 'site',
            '所属大区': loc_regions.get(nm) or '',
            '上级地点': parent_nm,
            '上级地点编号': by_type_name['place'][parent_nm]['id'] if parent_nm else None,
            '下级地点': [{'名称': c, '编号': by_type_name['place'][c]['id']} for c in sorted(loc_children.get(nm, []))],
            '坐标': geo_coords.get(nm),
            '布局坐标': layout_by_name.get(nm),
            '原文描述': loc_descs[nm],
            '到访人物': visitors,
            '空间关系': sp_out,
            'stats': {
                '出场章数': len(chs),
                '首次出场': ref(chs[0]),
                '最后出场': ref(chs[-1]),
                '出场回目': [hui(c) for c in chs],
            },
        })
    write_base_type('place', place_objs)

    # Build item base objects
    item_objs = []
    for nm in ordered_items:
        eid = by_type_name['item'][nm]['id']
        chs = sorted(item_chs[nm])
        item_objs.append({
            'id': eid, 'type': 'item', 'book': BOOK, 'ai_name': nm,
            '器物类型': item_types[nm].most_common(1)[0][0] if item_types[nm] else '物品',
            '流转记录': item_flows[nm],
            'stats': {
                '出场章数': len(chs),
                '记录条数': len(item_flows[nm]),
                '首次出场': ref(chs[0]),
                '最后出场': ref(chs[-1]),
                '出场回目': [hui(c) for c in chs],
            },
        })
    write_base_type('item', item_objs)

    # Build faction base objects
    faction_objs = []
    for nm in ordered_orgs:
        eid = by_type_name['faction'][nm]['id']
        chs = sorted(org_chs[nm])
        rels_o = []
        for r in org_rels[nm]:
            r2 = dict(r)
            r2['对方势力编号'] = by_type_name['faction'].get(r['对方势力'], {}).get('id')
            rels_o.append(r2)
        faction_objs.append({
            'id': eid, 'type': 'faction', 'book': BOOK, 'ai_name': nm,
            '势力类型': org_types[nm].most_common(1)[0][0] if org_types[nm] else '势力',
            '成员记录': org_members[nm],
            '势力关系': rels_o,
            'stats': {
                '出场章数': len(chs),
                '记录条数': len(org_members[nm]),
                '首次出场': ref(chs[0]),
                '最后出场': ref(chs[-1]),
                '出场回目': [hui(c) for c in chs],
            },
        })
    write_base_type('faction', faction_objs)

    # Build lore base objects
    lore_objs = []
    for nm in ordered_lore:
        eid = by_type_name['lore'][nm]['id']
        chs = sorted(lore_chs[nm])
        rel_list = []
        for rnm in sorted(lore_related[nm]):
            rel_list.append({
                '名称': rnm,
                '人物编号': person_id_of(rnm),
                '地点编号': by_type_name['place'].get(rnm, {}).get('id'),
                '器物编号': by_type_name['item'].get(rnm, {}).get('id'),
            })
        lore_objs.append({
            'id': eid, 'type': 'lore', 'book': BOOK, 'ai_name': nm,
            '分类': lore_cats[nm].most_common(1)[0][0] if lore_cats[nm] else '其他',
            '释义': lore_defs[nm],
            '关联条目': rel_list,
            'stats': {
                '出场章数': len(chs),
                '首次出场': ref(chs[0]),
                '最后出场': ref(chs[-1]),
                '出场回目': [hui(c) for c in chs],
            },
        })
    write_base_type('lore', lore_objs)

    # Write events
    write_base_type('event', event_records)

    # --- 6. Chapters & Scenes (base/yanyi/chapters.json) ---
    chapters_out = []
    ev_by_ch = collections.defaultdict(list)
    for ev in event_records:
        ev_by_ch[ev['章号']].append(ev['id'])
    for n, f, sc_list in facts:
        hnum = hui_num(n)
        full_title = ch_titles.get(n, hui(n))
        scenes_clean = []
        for sc in sc_list:
            scenes_clean.append({
                '标题': sc.get('title') or '',
                '地点': sc.get('location') or '',
                '地点编号': by_type_name['place'].get(sc.get('location') or '', {}).get('id'),
                '摘要': sc.get('summary') or sc.get('description') or '',
                '情绪': sc.get('emotional_tone') or '',
                '类型': sc.get('event_type') or '',
                '出场人物': [{'人物': canon(p), '人物编号': person_id_of(p)} for p in (sc.get('characters') or [])],
            })
        ch_people = sorted({person_id_of(ch['name']) for ch in f.get('characters', []) if person_id_of(ch['name'])})
        ch_places = sorted({by_type_name['place'][l['name']]['id'] for l in f.get('locations', []) if l.get('name') in by_type_name['place']})
        ch_items = sorted({by_type_name['item'][i['item_name']]['id'] for i in f.get('item_events', []) if i.get('item_name') in by_type_name['item']})
        ch_factions = sorted({by_type_name['faction'][o['org_name']]['id'] for o in f.get('org_events', []) if o.get('org_name') in by_type_name['faction']})
        ch_lore = sorted({by_type_name['lore'][x['name']]['id'] for x in f.get('new_concepts', []) if x.get('name') in by_type_name['lore']})
        chapters_out.append({
            '章号': hnum,
            '回目': hui(n),
            '完整标题': full_title,
            '字数': ch_words.get(n, 0),
            '场景': scenes_clean,
            '事件编号': ev_by_ch.get(hnum, []),
            '人物编号': ch_people,
            '地点编号': ch_places,
            '器物编号': ch_items,
            '势力编号': ch_factions,
            '典故编号': ch_lore,
        })
    (ROOT / 'base' / BOOK / 'chapters.json').write_text(json.dumps(chapters_out, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')

    # --- 7. Map base (base/yanyi/map_base.json) ---
    # Deduplicate spatial edges for map rendering
    edge_cnt = collections.defaultdict(lambda: {'count': 0, 'types': collections.Counter(), 'sample_hui': ''})
    for sr in all_spatial_edges:
        sid = by_type_name['place'].get(sr['来源'], {}).get('id')
        tid = by_type_name['place'].get(sr['目标'], {}).get('id')
        if sid and tid and sid != tid:
            k = (sid, tid) if sid < tid else (tid, sid)
            edge_cnt[k]['count'] += 1
            edge_cnt[k]['types'][sr['关系']] += 1
            if not edge_cnt[k]['sample_hui']:
                edge_cnt[k]['sample_hui'] = sr['回目']
    edges_out = [
        {'a': k[0], 'b': k[1], 'count': v['count'], 'type': v['types'].most_common(1)[0][0], 'hui': v['sample_hui']}
        for k, v in sorted(edge_cnt.items(), key=lambda kv: -kv[1]['count'])
    ]
    (ROOT / 'base' / BOOK / 'map_base.json').write_text(json.dumps({'edges': edges_out}, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')

    con.close()
    print(f"Extracted non-person data:")
    print(f"  places: {len(place_objs)}, events: {len(event_records)}, items: {len(item_objs)}, factions: {len(faction_objs)}, lore: {len(lore_objs)}")
    print(f"  chapters: {len(chapters_out)}, map spatial edges: {len(edges_out)}")

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', type=Path, default=DEFAULT_DB)
    ap.add_argument('--alias-seed', type=Path, default=Path('/workspace/sanguo2/work/alias_map.json'))
    args = ap.parse_args()
    extract(args.db, args.alias_seed if args.alias_seed.exists() else None)
