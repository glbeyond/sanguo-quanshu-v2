#!/usr/bin/env python3
"""三国志建站辅助模块（由 tools/build.py 调用）：
- 读取 edits/sanguozhi_link_decisions.yaml（人工关联确认）
- 汇总三国志事件、势力成员
- 构建三国志 卷目录（chapters_sanguozhi.json + chapter/sgz_*.json）、时间线（timeline_sanguozhi.json）、
  地图数据（map.json 的 books.sanguozhi）与关系图（graph_sanguozhi.json）
"""
import collections, json
from pathlib import Path
import yaml
import fast_yaml
from atomic_io import atomic_text

def load_link_decisions(root: Path) -> dict:
    p = root / 'edits' / 'sanguozhi_link_decisions.yaml'
    if not p.exists():
        return {}
    return fast_yaml.loads(p.read_text(encoding='utf-8')) or {}

def collect_sgz_events_and_factions(root: Path, entries_by_type: dict, absorbed: dict, display: dict, resolve):
    sgz_person_events = collections.defaultdict(list)
    sgz_place_events = collections.defaultdict(list)
    sgz_person_factions = collections.defaultdict(list)
    sgz_event_cache = {}
    sgz_base = root / 'base' / 'sanguozhi'

    for e in entries_by_type['event']:
        eid = e['id']
        if eid in absorbed['event']:
            continue
        bp = sgz_base / 'event' / f'{eid}.json'
        if not bp.exists():
            continue
        b = json.loads(bp.read_text(encoding='utf-8'))
        lid, lname = resolve('place', b.get('地点编号'), b.get('地点'))
        parts, seen_p = [], set()
        for pt in b.get('参与人物') or []:
            pid, pname = resolve('person', pt.get('人物编号'), pt.get('人物'))
            k = pid or pname
            if k not in seen_p:
                seen_p.add(k)
                parts.append({'人物': pname, '人物编号': pid})
        sgz_event_cache[eid] = (b, lid, lname, parts)
        if lid:
            sgz_place_events[lid].append({
                '事件编号': eid, '回目': b['回目'], '章号': b['章号'], '书别': b.get('书别', ''),
                '事件': display['event'].get(eid, b['ai_name']), '类型': b['事件类型'],
                '出处': b.get('出处', []),
            })
        for pt in parts:
            if pt['人物编号']:
                sgz_person_events[pt['人物编号']].append({
                    '事件编号': eid, '回目': b['回目'], '章号': b['章号'], '书别': b.get('书别', ''),
                    '事件': display['event'].get(eid, b['ai_name']), '类型': b['事件类型'],
                    '地点': lname or '', '地点编号': lid,
                    '原文依据': b.get('原文依据', ''), '出处': b.get('出处', []),
                })

    for e in entries_by_type['faction']:
        fid = e['id']
        if fid in absorbed['faction']:
            continue
        bp = sgz_base / 'faction' / f'{fid}.json'
        if not bp.exists():
            continue
        b = json.loads(bp.read_text(encoding='utf-8'))
        fname = display['faction'].get(fid, b['ai_name'])
        for m in b.get('成员记录') or []:
            pid, _pname = resolve('person', m.get('成员编号'), m.get('成员'))
            if pid:
                sgz_person_factions[pid].append({
                    '势力编号': fid, '势力': fname, '职务': m.get('职务', ''),
                    '动作': m.get('动作', ''), '回目': m.get('回目', ''), '章号': m.get('章号', 0),
                    '出处': m.get('出处', []),
                })

    return sgz_event_cache, sgz_person_events, sgz_place_events, sgz_person_factions

def build_sgz_chapters_and_extras(
    root: Path,
    sgz_event_cache: dict,
    sgz_core_rels: dict,
    sgz_map_nodes: list,
    sgz_map_unplotted: list,
    display: dict,
    absorbed: dict,
    resolve,
    indexes: dict,
    search_all: list,
    edits_by_type: dict,
    sources_by_target: dict,
    write_entity,
):
    sgz_base = root / 'base' / 'sanguozhi'
    era_path = sgz_base / 'chapter_eras.json'
    ch_eras = json.loads(era_path.read_text(encoding='utf-8')) if era_path.exists() else {}

    # 1. Write SGZ events & timeline_sanguozhi.json
    ev_media = root / 'media' / 'event'
    sgz_timeline = []
    ev_by_ch = collections.defaultdict(list)
    for eid, (b, lid, lname, parts) in sgz_event_cache.items():
        ed = edits_by_type['event'].get(eid) or {}
        dname = display['event'].get(eid, b['ai_name'])
        custom = ed.get('自定义字段') or {}
        img = custom.get('图片')
        if img and not (ev_media / img).exists():
            img = None
        review_status = ed.get('审核状态') or '待核'
        eras = ch_eras.get(str(b['章号']), [])
        era_str = ' / '.join(eras[:2]) if eras else ''
        is_pz = any(c.get('裴注') for c in (b.get('出处') or []))
        merged = {
            'id': eid, 'type': 'event', '显示名': dname, '原AI名': b['ai_name'], '审核状态': review_status,
            '合并来源': sources_by_target['event'].get(eid, []),
            '自定义字段': {'图片': img, '简介': custom.get('简介') or None},
            '字段来源': {'显示名': '人工修改' if dname != b['ai_name'] else 'AI', '图片': '人工' if img else '待填', '简介': '人工' if custom.get('简介') else '待填'},
            '分书资料': {
                'yanyi': {'书名': '三国演义', '状态': '未导入'},
                'sanguozhi': {
                    '书名': '三国志', '状态': '已对应',
                    '回目': b['回目'], '章号': b['章号'], '书别': b.get('书别', ''), '年号': era_str,
                    '事件类型': b['事件类型'], '重要程度': b['重要程度'],
                    '地点': lname or '', '地点编号': lid, '参与人物': parts,
                    '原文依据': b.get('原文依据', ''), '出处': b.get('出处', []), '裴注': is_pz,
                },
            },
        }
        write_entity('event', eid, merged)
        ev_row = {
            'id': eid, 'name': dname, 'books': ['sanguozhi'], 'sec': b.get('书别', ''),
            'hui': b['回目'], 'ch': b['章号'], 'era': era_str, 'sub': b['事件类型'], 'imp': b['重要程度'],
            'loc': lname or '', 'loc_id': lid, 'status': review_status, 'pz': is_pz,
            'p_cnt': len(parts), 'people': [p['人物'] for p in parts[:6]],
            'people_ids': [p['人物编号'] for p in parts if p['人物编号']],
            'img': img, 'has_bio': bool(custom.get('简介')),
        }
        indexes['event'].append(ev_row)
        search_all.append({'t': 'event', 'id': eid, 'n': dname, 'a': [], 'b': ['sanguozhi'], 'm': f"{b['回目']} · {b['事件类型']}"})
        sgz_timeline.append(ev_row)
        ev_by_ch[b['章号']].append({
            'id': eid, 'name': dname, 'type': b['事件类型'], 'imp': b['重要程度'],
            'loc': lname or '', 'loc_id': lid, 'people': parts, 'pz': is_pz,
        })

    sgz_timeline.sort(key=lambda r: (r['ch'], r['id']))
    atomic_text(root / 'site' / 'data' / 'timeline_sanguozhi.json', json.dumps(sgz_timeline, ensure_ascii=False))

    # 2. Chapters (65 卷)
    ch_src = sgz_base / 'chapters.json'
    if ch_src.exists():
        raw_chs = json.loads(ch_src.read_text(encoding='utf-8'))
        ch_dir = root / 'site' / 'data' / 'chapter'
        ch_dir.mkdir(parents=True, exist_ok=True)
        # Pre-index entities by chapter
        ch_people_map = collections.defaultdict(list)
        for p in indexes['person']:
            if 'sanguozhi' in (p.get('books') or []):
                for cn in p.get('_sgz_chs') or []:
                    ch_people_map[cn].append({'id': p['id'], 'name': p['name'], 'tier': p.get('sgz_tier') or p['tier']})
        chapters_index = []
        for ch in raw_chs:
            n = ch['章号']
            scenes = []
            for sc in ch.get('场景') or []:
                slid, slnm = resolve('place', sc.get('地点编号'), sc.get('地点'))
                sparts = []
                for pt in sc.get('出场人物') or []:
                    pid, pnm = resolve('person', pt.get('人物编号'), pt.get('人物'))
                    sparts.append({'人物': pnm, '人物编号': pid})
                scenes.append({**sc, '地点': slnm or sc.get('地点', ''), '地点编号': slid, '出场人物': sparts})
            ch_evs = ev_by_ch.get(n, [])
            ch_ppl = ch_people_map.get(n, [])
            ch_obj = {
                'book': 'sanguozhi', '书别': ch.get('书别', ''), '卷名': ch.get('卷名', ''), '篇名': ch.get('篇名', ''),
                '章号': n, '回目': ch['回目'], '完整标题': ch['完整标题'], '字数': ch['字数'],
                '含裴注': ch.get('含裴注', False), '年号': ch_eras.get(str(n), []),
                '场景': scenes, '事件': ch_evs, '人物': ch_ppl,
            }
            atomic_text(ch_dir / f'sgz_{n:03d}.json', json.dumps(ch_obj, ensure_ascii=False, indent=1))
            chapters_index.append({
                'book': 'sanguozhi', 'num': n, 'sec': ch.get('书别', ''), 'juan': ch.get('卷名', ''),
                'hui': ch['回目'], 'title': ch['完整标题'], 'words': ch['字数'],
                'has_pz': ch.get('含裴注', False), 'eras': ch_eras.get(str(n), []),
                'scenes': len(scenes), 'events': len(ch_evs), 'people': len(ch_ppl),
            })
        atomic_text(root / 'site' / 'data' / 'chapters_sanguozhi.json', json.dumps(chapters_index, ensure_ascii=False))

    # 3. Graph (graph_sanguozhi.json) - top 55 三国志核心人物
    sorted_core = sorted(sgz_core_rels.items(), key=lambda kv: (-kv[1][1], -kv[1][2]))[:55]
    core_ids = {pid for pid, _ in sorted_core}
    g_nodes = []
    g_edges = []
    seen_e = set()
    for pid, (name, ch_c, rel_c, fac, rels) in sorted_core:
        g_nodes.append({'id': pid, 'name': name, 'ch': ch_c, 'rels': rel_c, 'faction': fac})
        for r in rels:
            oid = r.get('对方编号')
            if oid in core_ids and oid != pid:
                k = (pid, oid) if pid < oid else (oid, pid)
                if k not in seen_e:
                    seen_e.add(k)
                    g_edges.append({'a': k[0], 'b': k[1], 'cat': r.get('关系大类', '其他'), 'lbl': (r.get('阶段') or [{}])[0].get('关系', '')})
    atomic_text(root / 'site' / 'data' / 'graph_sanguozhi.json', json.dumps({'book': 'sanguozhi', 'nodes': g_nodes, 'edges': g_edges}, ensure_ascii=False))

    # 4. Return SGZ map section for map.json
    sgz_map_nodes.sort(key=lambda x: (-x['ev'], -x['ch']))
    sgz_map_unplotted.sort(key=lambda x: (-x['ev'], -x['ch']))
    return {
        'book_name': '三国志',
        'status': '已导入',
        'nodes': sgz_map_nodes,
        'unplotted': sgz_map_unplotted,
    }
