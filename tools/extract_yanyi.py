#!/usr/bin/env python3
"""从 AI Reader V2 的 SQLite 数据库副本提取《三国演义》全量人物的 AI 底层数据。
只读打开数据库，不修改原文件；重新运行时整体覆盖 base/yanyi/person/，不动 edits/。
自动跳过错误的 '主公 -> 孙权' 覆盖，保留 '玄德 -> 刘备' 和 '关公 -> 关羽'。
"""
import argparse, collections, hashlib, json, sqlite3
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = Path('/workspace/sanguo2/work/data.db')
BOOK = 'yanyi'
NID = '614adc7a-5281-438e-b18e-dc32794dd9e3'

# 这些是跨多人的通用尊称/官职/泛称，绝不用作全局别名映射的桥梁
SKIP_OVERRIDE_KEYS = {'主公'}

# 按 proposal 固定前 5 个常用人物的永久编号，其余按出场回数降序分配
PINNED_ORDER = ['刘备', '关羽', '张飞', '曹操', '诸葛亮']

def load_books():
    return yaml.safe_load((ROOT / 'books.yaml').read_text(encoding='utf-8'))['books']

def build_alias_map_from_db(con, facts, alias_map_seed_path=None):
    """基于 AI Reader 的 alias_map 逻辑构建别名映射，但移除错误的 '主公 -> 孙权' 覆盖。"""
    # 若提供 AI Reader 预生成的 alias_map（排除主公），直接以其为基准可 100% 对齐 1,209 人；
    # 否则纯本地从 entity_dictionary + chapter_facts + entity_overrides 构建。
    am = {}
    if alias_map_seed_path and Path(alias_map_seed_path).exists():
        am = json.loads(Path(alias_map_seed_path).read_text(encoding='utf-8'))
        # 移除错误的 主公 -> 孙权 覆盖
        am.pop('主公', None)
        return am

    # 纯离线兜底构建：仅合并无歧义别名 + 安全的用户覆盖
    alias_owners = collections.defaultdict(set)
    for _, f in facts:
        for ch in f.get('characters', []):
            for a in ch.get('new_aliases', []):
                if a and a != ch['name']:
                    alias_owners[a].add(ch['name'])
    for a, owners in alias_owners.items():
        if len(owners) == 1:
            am[a] = next(iter(owners))
    # 应用 entity_overrides（跳过 SKIP_OVERRIDE_KEYS）
    for otype, okey, ojson in con.execute(
        'select override_type, override_key, override_json from entity_overrides where novel_id=?', (NID,)
    ):
        if okey in SKIP_OVERRIDE_KEYS:
            continue
        j = json.loads(ojson)
        if otype == 'entity_rename' and j.get('to'):
            new = j['to']
            for k, v in list(am.items()):
                if v == okey:
                    am[k] = new
            am[okey] = new
            am.pop(new, None)
    return am

def extract(db_path: Path, alias_seed: Path | None = None):
    books = load_books()
    book_name = books[BOOK]['书名']
    con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    ch_titles = {n: t for n, t in con.execute('select chapter_num, title from chapters where novel_id=?', (NID,))}

    def hui(n: int) -> str:
        t = ch_titles.get(n, '')
        return t.split(' ')[0] if t else f'第{n}章'

    def hui_num(n: int) -> int:
        # AI Reader 内部第 1 章为序章，第 2 章为第一回 -> 真实回目号 = n - 1
        return n - 1 if n >= 2 else 0

    def ref(n: int) -> dict:
        return {'书籍': book_name, '章号': hui_num(n), '内部章号': n, '回目': hui(n)}

    def cite(ns) -> list:
        if isinstance(ns, str):
            return [{'书籍': book_name, '位置': ns}]
        return [{'书籍': book_name, '位置': x} for x in ns]

    rows = con.execute(
        'select ch.chapter_num, f.fact_json from chapter_facts f '
        'join chapters ch on ch.id=f.chapter_id where f.novel_id=? order by ch.chapter_num',
        (NID,)
    ).fetchall()
    facts = [(n, json.loads(j)) for n, j in rows]

    am = build_alias_map_from_db(con, facts, alias_seed)
    canon = lambda x: am.get(x, x)

    # 实体类型投票（与 AI Reader entity_aggregator.get_all_entities 一致，剔除误标为人物的地点/概念如 许昌、十常侍）
    type_votes = collections.defaultdict(lambda: collections.defaultdict(set))
    for n, f in facts:
        for ch in f.get('characters', []):
            type_votes[canon(ch['name'])]['person'].add(n)
        for loc in f.get('locations', []):
            type_votes[canon(loc['name'])]['location'].add(n)
        for ie in f.get('item_events', []):
            type_votes[canon(ie['item_name'])]['item'].add(n)
        for oe in f.get('org_events', []):
            type_votes[canon(oe['org_name'])]['org'].add(n)
        for nc in f.get('new_concepts', []):
            type_votes[nc['name']]['concept'].add(n)

    person_chapters = {}
    for name, votes in type_votes.items():
        if 'person' not in votes:
            continue
        best_type = max(votes.items(), key=lambda kv: (len(kv[1]), kv[0] == 'person'))[0]
        if best_type == 'person':
            person_chapters[name] = sorted(votes['person'])

    # 按人物汇总全书数据
    aliases_first = collections.defaultdict(dict)  # canon_name -> {alias: first_ch}
    appearances = collections.defaultdict(lambda: collections.OrderedDict())  # canon_name -> {desc: [chs]}
    rel_raw = collections.defaultdict(lambda: collections.defaultdict(list))  # p -> other -> [(ch, rel_type, cat, ev)]
    items_by_p = collections.defaultdict(list)
    events_by_p = collections.defaultdict(list)

    # 从 alias_map 反查每个 canonical 已知的别名
    edited_aliases = {'玄德', '关公'}
    for a, c in am.items():
        if c in person_chapters and a != c:
            aliases_first[c].setdefault(a, 0)

    for n, f in facts:
        for ch in f.get('characters', []):
            raw_nm = ch['name']
            p = canon(raw_nm)
            if p not in person_chapters:
                continue
            if raw_nm != p:
                prev = aliases_first[p].get(raw_nm, 0)
                if prev == 0 or n < prev:
                    aliases_first[p][raw_nm] = n
            for a in ch.get('new_aliases', []):
                if not a or a == p:
                    continue
                prev = aliases_first[p].get(a, 0)
                if prev == 0 or n < prev:
                    aliases_first[p][a] = n
            app = (ch.get('appearance') or '').strip()
            if app:
                appearances[p].setdefault(app, [])
                if n not in appearances[p][app]:
                    appearances[p][app].append(n)

        for r in f.get('relationships', []):
            pa, pb = canon(r['person_a']), canon(r['person_b'])
            if pa == pb:
                continue
            rtype = r.get('relation_type') or '其他'
            cat = r.get('rel_subtype') or '其他'
            ev = (r.get('evidence') or '').strip()
            if pa in person_chapters:
                rel_raw[pa][pb].append((n, rtype, cat, ev))
            if pb in person_chapters:
                rel_raw[pb][pa].append((n, rtype, cat, ev))

        for ie in f.get('item_events', []):
            seen = set()
            for role_k in ('actor', 'recipient'):
                who = ie.get(role_k)
                if who:
                    p = canon(who)
                    if p in person_chapters and p not in seen:
                        seen.add(p)
                        items_by_p[p].append({
                            '回目': hui(n), '章号': hui_num(n),
                            '器物': ie['item_name'], '类型': ie.get('item_type'),
                            '动作': ie.get('action'), '说明': ie.get('description') or '',
                            '出处': cite(hui(n)),
                        })

        for ev in f.get('events', []):
            seen = set()
            for raw_who in ev.get('participants', []):
                p = canon(raw_who)
                if p in person_chapters and p not in seen:
                    seen.add(p)
                    events_by_p[p].append({
                        '回目': hui(n), '章号': hui_num(n),
                        '事件': ev.get('summary') or '', '类型': ev.get('type') or '其他',
                        '重要程度': ev.get('importance') or 'medium',
                        '地点': ev.get('location') or '',
                        '原文依据': ev.get('evidence') or '',
                        '出处': cite(hui(n)),
                    })

    # 稳定编号登记表：已有编号永不改变、永不复用
    reg_path = ROOT / 'registry' / 'entities.yaml'
    reg_path.parent.mkdir(parents=True, exist_ok=True)
    if reg_path.exists():
        registry = yaml.safe_load(reg_path.read_text(encoding='utf-8'))
    else:
        registry = {
            '说明': '跨书共用的稳定编号登记表：编号一旦分配永不改变、永不复用。books 下按书记录该书中的名称和别名。',
            'entities': [],
        }

    by_name = {}
    for e in registry['entities']:
        if e.get('type') == 'person':
            bn = (e.get('books') or {}).get(BOOK, {}).get('ai_name')
            if bn:
                by_name[bn] = e
    seq = max([int(e['id'][1:]) for e in registry['entities'] if e.get('type') == 'person'] or [0])

    ordered_names = [p for p in PINNED_ORDER if p in person_chapters]
    rest = [p for p in person_chapters if p not in set(ordered_names)]
    rest.sort(key=lambda p: (-len(person_chapters[p]), person_chapters[p][0], p))
    ordered_names.extend(rest)

    for p in ordered_names:
        als = sorted(aliases_first[p].keys())
        if p in by_name:
            by_name[p]['books'][BOOK]['ai_aliases'] = als
        else:
            seq += 1
            entry = {
                'id': f'P{seq:04d}',
                'type': 'person',
                'books': {
                    BOOK: {'状态': '已对应', 'ai_name': p, 'ai_aliases': als},
                    'sanguozhi': {'状态': '未导入', 'ai_name': None, 'ai_aliases': []},
                },
            }
            registry['entities'].append(entry)
            by_name[p] = entry

    reg_path.write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False, width=200), encoding='utf-8', newline='\n')

    # 写出 base/yanyi/person/Pxxxx.json
    out_dir = ROOT / 'base' / BOOK / 'person'
    out_dir.mkdir(parents=True, exist_ok=True)
    for old_f in out_dir.glob('*.json'):
        old_f.unlink()

    for p in ordered_names:
        eid = by_name[p]['id']
        chs = person_chapters[p]
        # 关系按对方聚合（同关系类型合并阶段）
        rels_out = []
        for other, recs in sorted(rel_raw[p].items(), key=lambda kv: (-len(kv[1]), kv[1][0][0], kv[0])):
            by_rt = collections.OrderedDict()
            for ch_n, rtype, cat, ev in recs:
                st = by_rt.setdefault(rtype, {'关系': rtype, '大类': cat, '章号列表': [], '回目': [], '原文依据': []})
                if ch_n not in st['章号列表']:
                    st['章号列表'].append(ch_n)
                    st['回目'].append(hui(ch_n))
                if ev and ev not in st['原文依据'] and len(st['原文依据']) < 5:
                    st['原文依据'].append(ev)
            stages = []
            for st in by_rt.values():
                stages.append({
                    '关系': st['关系'],
                    '回目': st['回目'],
                    '原文依据': st['原文依据'],
                    '出处': cite(st['回目']),
                })
            rels_out.append({
                '对方': other,
                '对方编号': by_name[other]['id'] if other in by_name else None,
                '关系大类': recs[0][2],
                '阶段': stages,
            })

        base = {
            'id': eid,
            'type': 'person',
            'book': BOOK,
            'ai_name': p,
            '_meta': {
                '来源': 'AI Reader V2 v0.87.0 分析库（已跳过错误的 主公->孙权 覆盖）',
                '数据库': 'data.db（三国演义 120 回，deepseek-chat，2026-12-28~29）',
                '说明': '本文件由程序自动生成，请勿手改；重新分析时整体覆盖。',
            },
            'aliases': [
                {
                    'name': a,
                    '书籍': book_name,
                    '首次出现': ref(fc) if fc else None,
                    '人工改过': a in edited_aliases,
                }
                for a, fc in sorted(aliases_first[p].items(), key=lambda kv: (kv[1], kv[0]))
            ],
            'appearances': [
                {
                    '回目': [hui(c) for c in c_list],
                    '原文描写': desc,
                    '出处': cite([hui(c) for c in c_list]),
                }
                for desc, c_list in appearances[p].items()
            ],
            'relations': rels_out,
            'items': items_by_p[p],
            'experiences': events_by_p[p],
            'stats': {
                '出场章数': len(chs),
                '首次出场': ref(chs[0]),
                '最后出场': ref(chs[-1]),
                '关系人数': len(rels_out),
                '出场回目': [hui(c) for c in chs],
            },
        }
        fp = hashlib.sha1(json.dumps(base, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:12]
        base['_meta']['内容指纹'] = fp
        (out_dir / f'{eid}.json').write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')

    con.close()
    print(f'Extracted {len(ordered_names)} people into {out_dir}')
    for nm in PINNED_ORDER:
        eid = by_name[nm]['id']
        d = json.loads((out_dir / f'{eid}.json').read_text(encoding='utf-8'))
        print(f"  {eid} {nm}: ch={d['stats']['出场章数']} first={d['stats']['首次出场']['回目']} last={d['stats']['最后出场']['回目']} aliases={len(d['aliases'])} rels={d['stats']['关系人数']} exp={len(d['experiences'])}")

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', type=Path, default=DEFAULT_DB)
    ap.add_argument('--alias-seed', type=Path, default=Path('/workspace/sanguo2/work/alias_map.json'))
    args = ap.parse_args()
    extract(args.db, args.alias_seed if args.alias_seed.exists() else None)
