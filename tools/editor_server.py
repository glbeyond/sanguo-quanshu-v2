#!/usr/bin/env python3
"""三国全书 V2.1 本地编辑与草稿审核服务。
- 所有保存 / 传图 / 审核 / 合并操作：立即写入磁盘并返回，后台工作线程合并请求后全量建站。
- 生成的每个文件都以临时文件原子替换，本地预览不会读到写了一半的单个文件。
- 草稿存于 drafts/，审核状态与通过值全部写入 edits/，更新绝不覆盖人工决定。
"""
import argparse, base64, io, json, mimetypes, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import build as builder
import review_batch
import publish_github
import membership
import split_apply
import avatar_batch
import fast_yaml
from atomic_io import atomic_bytes, atomic_edit_text
from rebuild_worker import RebuildWorker

TYPES = ('person', 'place', 'event', 'item', 'faction', 'lore')
# BUILD_LOCK 只保证编辑操作之间互斥；后台建站不占用此锁。
BUILD_LOCK = threading.RLock()

def media_subdir(etype: str) -> str:
    return 'avatars' if etype == 'person' else etype

def img_field(etype: str) -> str:
    return '头像' if etype == 'person' else '图片'

def edit_path(etype: str, eid: str) -> Path:
    d = ROOT / 'edits' / etype
    d.mkdir(parents=True, exist_ok=True)
    return d / f'{eid}.yaml'

def load_edit(etype: str, eid: str) -> dict:
    p = edit_path(etype, eid)
    if p.exists():
        ed = fast_yaml.loads(p.read_text(encoding='utf-8')) or {'id': eid, 'type': etype}
        ed.setdefault('审核状态', '待核')
        ed.setdefault('草稿审核', {})
        return ed
    base_custom = {'头像': None, '字': None, '籍贯': None, '人物小传': None} if etype == 'person' else (
        {'图片': None, '简介': None, '今地名': None, '所属州': None, '纬度': None, '经度': None, '坐标可信度': None} if etype == 'place' else {'图片': None, '简介': None}
    )
    return {
        'id': eid, 'type': etype, '显示名': None, '审核状态': '待核', '合并来源': [],
        '草稿审核': {},
        '分书修改': {'yanyi': {'修改AI字段': {}, '别名处理': {'补充': [], '删除': []}, '自定义字段': {}}},
        '自定义字段': base_custom,
    }

def save_edit(etype: str, eid: str, data: dict):
    atomic_edit_text(edit_path(etype, eid), yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=200))

def save_image(etype: str, eid: str, b64_data: str) -> str:
    raw = base64.b64decode(b64_data.split(',', 1)[-1])
    out_dir = ROOT / 'media' / media_subdir(etype)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert('RGB')
        im.thumbnail((640, 640))
        fname = f'{eid}.webp'
        buf = io.BytesIO()
        im.save(buf, format='WEBP', quality=88)
        atomic_bytes(out_dir / fname, buf.getvalue())
        return fname
    except Exception:
        ext = '.png' if raw[:8].startswith(b'\x89PNG') else '.jpg'
        fname = f'{eid}{ext}'
        atomic_bytes(out_dir / fname, raw)
        return fname

def save_entity_image(etype: str, eid: str, b64_data: str) -> str:
    # 单张上传和批量上传共用：保存图片并写入人工层，不触发建站。
    fname = save_image(etype, eid, b64_data)
    ed = load_edit(etype, eid)
    ed.setdefault('自定义字段', {})[img_field(etype)] = fname
    save_edit(etype, eid, ed)
    return fname


REBUILDER = RebuildWorker(lambda: builder.build(), delay=3.0, marker=ROOT / 'config' / 'rebuild_pending')

def do_rebuild_full():
    return REBUILDER.request()

def do_rebuild_inc(etype: str, eid: str):
    # 统一排队为全量建站，确保跨书、同名拆分、审核可见性与发布前的结果一致。
    return REBUILDER.request()


def editor_merged(etype: str, eid: str, ed: dict = None) -> dict:
    """返回编辑台显示用的数据；后台建站尚未完成时叠加刚刚保存的人工修改。"""
    mp = ROOT / 'merged' / etype / f'{eid}.json'
    merged = json.loads(mp.read_text(encoding='utf-8'))
    ep = ROOT / 'edits' / etype / f'{eid}.yaml'
    if not REBUILDER.stale() or not ep.exists():
        return merged
    ed = ed if ed is not None else load_edit(etype, eid)
    custom = ed.get('自定义字段') or {}
    merged.setdefault('自定义字段', {})
    merged['审核状态'] = ed.get('审核状态') or '待核'
    if (ed.get('显示名') or '').strip():
        merged['显示名'] = ed['显示名'].strip()
    field = img_field(etype)
    for k, v in custom.items():
        if k == field:
            merged['自定义字段'][k] = v if v and (ROOT / 'media' / media_subdir(etype) / str(v)).is_file() else None
        else:
            merged['自定义字段'][k] = v or None
    if etype == 'place':
        # 地点留空时会回退到 AI 值，需要读取基础资料。
        base_paths = [ROOT / 'base' / 'yanyi' / 'place' / f'{eid}.json'] + [
            ROOT / 'base' / 'yanyi' / 'place' / f"{m['id']}.json" for m in ed.get('合并来源') or [] if m.get('id')]
        raws = [json.loads(bp.read_text(encoding='utf-8')) for bp in base_paths if bp.exists()]
        if raws:
            coord, conf, _, zhou, _, modern, _ = builder.resolve_place_geo(raws[0], raws, custom)
            merged.update({'坐标': coord, '坐标可信度': conf, '所属州': zhou, '今地名': modern})
            merged['自定义字段'].update({'今地名': modern, '所属州': zhou, '坐标可信度': custom.get('坐标可信度')})
    if etype == 'person' and ed.get('等级'):
        merged['等级'] = ed['等级']
    if isinstance(ed.get('合并来源'), list):
        manual = list(ed.get('合并来源') or [])
        ids = {m.get('id') for m in manual}
        linked = [m for m in merged.get('合并来源') or [] if m.get('说明') == '三国志关联确认' and m.get('id') not in ids]
        merged['合并来源'] = manual + linked
    if builder.field_basis(ed):
        merged['字段依据'] = builder.field_basis(ed)
    else:
        merged.pop('字段依据', None)
    return merged


def sgz_review_state() -> dict:
    p_file = ROOT / 'review' / 'sanguozhi_pending.json'
    l_file = ROOT / 'review' / 'sanguozhi_links.json'
    pending = json.loads(p_file.read_text(encoding='utf-8')) if p_file.exists() else []
    links = json.loads(l_file.read_text(encoding='utf-8')) if l_file.exists() else []
    dec_p = ROOT / 'edits' / 'sanguozhi_link_decisions.yaml'
    dec = fast_yaml.loads(dec_p.read_text(encoding='utf-8')) if dec_p.exists() else {}
    confirmed = dec.get('confirmed') or {}
    rejected = dec.get('rejected') or {}
    out_p = []
    for it in pending:
        ed = load_edit('person', it['id'])
        st = ed.get('三国志审核') or ('已通过' if ed.get('审核状态') == '已核' else '待核')
        out_p.append({**it, 'status': st})
    out_l = []
    for it in links:
        sid = it['id']
        st = '已关联' if sid in confirmed else ('不是同一人' if sid in rejected else '待核')
        out_l.append({**it, 'status': st})
    return {'pending': out_p, 'links': out_l, 'revision': REBUILDER.status()['requests']}

def save_sgz_link_decision(sid: str, target_id: str, action: str) -> dict:
    dec_p = ROOT / 'edits' / 'sanguozhi_link_decisions.yaml'
    dec_p.parent.mkdir(parents=True, exist_ok=True)
    dec = fast_yaml.loads(dec_p.read_text(encoding='utf-8')) if dec_p.exists() else {}
    dec.setdefault('confirmed', {})
    dec.setdefault('rejected', {})
    dec['confirmed'].pop(sid, None)
    dec['rejected'].pop(sid, None)
    if action == 'confirm':
        dec['confirmed'][sid] = {'target_id': target_id}
    elif action == 'reject':
        dec['rejected'][sid] = {'target_id': target_id}
    atomic_edit_text(dec_p, yaml.safe_dump(dec, allow_unicode=True, sort_keys=False).replace('\r\n', '\n'))
    return dec

def list_drafts():
    items = []
    stats = {'total_entities': 0, 'done_entities': 0, 'total_fields': 0, 'pending': 0, 'approved': 0, 'modified': 0, 'rejected': 0}
    for t in TYPES:
        d_dir = ROOT / 'drafts' / t
        if not d_dir.exists(): continue
        for p in sorted(d_dir.glob('*.yaml')):
            d = fast_yaml.loads(p.read_text(encoding='utf-8')) or {}
            eid = d.get('id')
            if not eid: continue
            ed = load_edit(t, eid)
            rev = ed.get('草稿审核') or {}
            custom = ed.get('自定义字段') or {}
            fields_out = {}
            all_done = True
            has_pending = False
            for fname, fobj in (d.get('字段草稿') or {}).items():
                st = rev.get(fname) or '待审'
                stats['total_fields'] += 1
                if st == '待审':
                    stats['pending'] += 1; all_done = False; has_pending = True
                elif st == '已通过': stats['approved'] += 1
                elif st == '已修改': stats['modified'] += 1
                elif st == '已驳回': stats['rejected'] += 1
                fields_out[fname] = {
                    '草稿': fobj.get('草稿'),
                    '备注': fobj.get('备注'),
                    '出处': fobj.get('出处') or [],
                    '状态': st,
                    '当前人工值': custom.get(fname),
                }
            stats['total_entities'] += 1
            if all_done: stats['done_entities'] += 1
            items.append({
                'id': eid, 'type': t, 'name': d.get('显示名', eid), 'tier': d.get('等级', '重要'),
                '审核状态': ed.get('审核状态') or '待核', 'has_pending': has_pending,
                'fields': fields_out,
            })
    # Sort: 核心 first, then id
    tier_ord = {'核心': 0, '重要': 1, '次要': 2, '龙套': 3}
    items.sort(key=lambda x: (tier_ord.get(x['tier'], 9), x['id']))
    return {'stats': stats, 'items': items}

IMPORT_CACHE: dict = {}

def membership_ctx() -> dict:
    """编号解析上下文：合并（edits/<类型>/<编号>.yaml 的合并来源）、同名拆分、显示名。"""
    split_idx = split_apply.install(ROOT)
    registry = fast_yaml.loads((ROOT / 'registry' / 'entities.yaml').read_text(encoding='utf-8'))
    absorbed = {'person': {}, 'faction': {}}
    edits = {'person': {}, 'faction': {}}
    for t in ('person', 'faction'):
        for p in sorted((ROOT / 'edits' / t).glob('*.yaml')) if (ROOT / 'edits' / t).exists() else []:
            ed = fast_yaml.loads(p.read_text(encoding='utf-8')) or {}
            if not ed.get('id'):
                continue
            edits[t][ed['id']] = ed
            for m in ed.get('合并来源') or []:
                if m.get('id') and m['id'] != ed['id']:
                    absorbed[t][m['id']] = ed['id']
    display = {'person': {}, 'faction': {}}
    faction_ids = []
    name_to_id = {'person': {}, 'faction': {}}
    for e in registry['entities']:
        t = e['type']
        if t not in display:
            continue
        eid = e['id']
        if t == 'faction':
            faction_ids.append(eid)
        ai_nm = (e.get('books') or {}).get('yanyi', {}).get('ai_name') or eid
        target = absorbed[t].get(eid, eid)
        name_to_id[t][ai_nm] = target
        if eid in absorbed[t]:
            continue
        display[t][eid] = ((edits[t].get(eid) or {}).get('显示名') or '').strip() or ai_nm
        if split_idx and t == 'person' and eid in split_idx['info'] and not ((edits[t].get(eid) or {}).get('显示名') or '').strip():
            display[t][eid] = split_idx['info'][eid].get('显示名') or ai_nm
    # 同名拆分产生的新人物：merged/person 中已有
    for mp in (ROOT / 'merged' / 'person').glob('P*.json'):
        if mp.stem not in display['person'] and mp.stem not in absorbed['person']:
            try:
                display['person'][mp.stem] = json.loads(mp.read_text(encoding='utf-8')).get('显示名') or mp.stem
            except Exception:
                pass
    for pid in list(display['person']):
        sp = ROOT / 'edits' / 'person' / f'{pid}.yaml'
        if sp.exists() and pid not in edits['person']:
            ed = fast_yaml.loads(sp.read_text(encoding='utf-8')) or {}
            if (ed.get('显示名') or '').strip():
                display['person'][pid] = ed['显示名'].strip()

    def resolve_person(rid, rname):
        if rid:
            tid = absorbed['person'].get(rid, rid)
            if tid in display['person']:
                return tid, display['person'][tid]
        if rname and rname in name_to_id['person']:
            tid = name_to_id['person'][rname]
            return tid, display['person'].get(tid, rname)
        return None, rname

    return {
        'faction_ids': faction_ids,
        'absorbed_faction': absorbed['faction'], 'absorbed_person': absorbed['person'],
        'display_faction': display['faction'], 'display_person': display['person'],
        'resolve_person': resolve_person,
    }

def membership_view(etype: str, eid: str) -> dict:
    ctx = membership_ctx()
    ai_rows = membership.collect_ai_rows(ctx)
    hidden = membership.match_hidden(ai_rows, membership.load_hidden())
    manual = membership.resolve_manual(membership.load_records(), ctx)
    rows = []
    for r in ai_rows:
        if etype == 'person' and r['成员编号'] != eid:
            continue
        if etype == 'faction' and r['势力编号'] != eid:
            continue
        h = hidden.get(r['AI行键'])
        rows.append({
            '类别': 'AI', 'AI行键': r['AI行键'], '人物编号': r['成员编号'], '人物': r['成员'],
            '势力编号': r['势力编号'], '势力': r['势力'], '来源势力编号': r['来源势力编号'],
            '职务': r['职务'], '动作': r['动作'], '回目': r['回目'], '章号': r['章号'] or 9999,
            '说明': r['说明'], '原文依据': r['原文依据'], '出处类型': '原文',
            '已隐藏': bool(h), '隐藏编号': h.get('编号') if h else None, '隐藏原因': h.get('原因') if h else None,
        })
    for m in manual:
        if etype == 'person' and m['人物编号'] != eid:
            continue
        if etype == 'faction' and m['势力编号'] != eid:
            continue
        rows.append({
            '类别': '人工', '归属编号': m['编号'], '人物编号': m['人物编号'], '人物': m['人物'],
            '势力编号': m['势力编号'], '势力': m['势力'], '职务': m.get('职务') or '', '动作': m.get('动作') or '',
            '回目': m.get('起回目') or '', '起回目': m.get('起回目') or '', '止回目': m.get('止回目') or '',
            '章号': m['章号'], '出处类型': m['出处类型'], '原文引句': m.get('原文引句') or '', '依据': m.get('依据') or '',
            '排序': m.get('排序'), '备注': m.get('备注') or '', '原选势力编号': m.get('原选势力编号'),
            '已隐藏': False,
        })
    def key(x):
        ch = x['章号'] or 9999
        if ch >= 9999 or not x['回目']:
            return (1, membership.sort_key_manual_order(x), 0, x['人物'], x['势力'])
        return (0, 0, ch, x['人物'], x['势力'])
    rows.sort(key=key)
    return {'rows': rows, 'actions': list(membership.ACTIONS)}

def membership_options() -> dict:
    ctx = membership_ctx()
    people = []
    for p in json.loads((ROOT / 'site' / 'data' / 'index_person.json').read_text(encoding='utf-8')):
        people.append({'id': p['id'], 'name': p['name'], 'aliases': (p.get('aliases') or [])[:8], 'tier': p.get('tier')})
    factions = []
    for f in json.loads((ROOT / 'site' / 'data' / 'index_faction.json').read_text(encoding='utf-8')):
        factions.append({'id': f['id'], 'name': f['name'], 'aliases': f.get('aliases') or []})
    merged_away = [{'id': k, 'name': '', 'survivor': v, 'survivor_name': ctx['display_faction'].get(v, v)}
                   for k, v in sorted(ctx['absorbed_faction'].items())]
    for m in merged_away:
        bp = ROOT / 'base' / 'yanyi' / 'faction' / f"{m['id']}.json"
        if bp.exists():
            m['name'] = json.loads(bp.read_text(encoding='utf-8')).get('ai_name', m['id'])
    chapters = [{'num': c['num'], 'hui': c['hui']} for c in json.loads((ROOT / 'site' / 'data' / 'chapters.json').read_text(encoding='utf-8'))]
    return {'people': people, 'factions': factions, 'merged_factions': merged_away, 'chapters': chapters,
            'actions': list(membership.ACTIONS)}
IMPORT_SEQ = [0]

def rebuild_after_bulk(affected) -> dict:
    """批量改动或撤销后，排队一次后台全量建站。"""
    affected = list(affected or [])
    if not affected:
        return {'mode': 'none', 'seconds': 0}
    return REBUILDER.request()

def _slim_plan(plan: dict) -> dict:
    rows = []
    for e in plan['rows']:
        if e['outcome'] == 'blank':
            continue
        rows.append({k: e.get(k) for k in ('row', 'key', 'id', 'name', 'type', 'field', 'result', 'value', 'reviewer',
                                           'outcome', 'reason', 'status', 'draft') if e.get(k) is not None})
    return {'counts': plan['counts'], 'apply_by_action': plan['apply_by_action'], 'will_apply': plan['will_apply'],
            'override': plan['override'], 'rows': rows, 'total_rows': len(plan['rows'])}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8')

    def _read_json(self):
        n = int(self.headers.get('Content-Length', '0'))
        return json.loads(self.rfile.read(n).decode('utf-8')) if n else {}

    def _serve_file(self, path: Path):
        try:
            if not path.exists() or not path.is_file():
                self._send(404, b'Not Found', 'text/plain; charset=utf-8'); return
            data = None
            for attempt in range(10):
                try:
                    data = path.read_bytes()
                    break
                except PermissionError:
                    if attempt == 9:
                        raise
                    time.sleep(0.02)
        except FileNotFoundError:
            self._send(404, b'Not Found', 'text/plain; charset=utf-8'); return
        ctype = mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
        if ctype.startswith('text/') or ctype in ('application/javascript', 'application/json'):
            ctype += '; charset=utf-8'
        try:
            self._send(200, data, ctype)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _get_entity(self, etype: str, eid: str):
        mp = ROOT / 'merged' / etype / f'{eid}.json'
        if not mp.exists():
            self._json(404, {'error': f'未找到 {etype}/{eid}'}); return
        dp = ROOT / 'drafts' / etype / f'{eid}.yaml'
        draft = fast_yaml.loads(dp.read_text(encoding='utf-8')) if dp.exists() else None
        ed = load_edit(etype, eid)
        try:
            merged = editor_merged(etype, eid, ed)
        except FileNotFoundError:
            self._json(404, {'error': f'未找到 {etype}/{eid}'}); return
        self._json(200, {'merged': merged, 'edit': ed, 'draft': draft})

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        if p in ('/', '/editor', '/editor/'): self._serve_file(ROOT / 'editor' / 'index.html'); return
        if p.startswith('/editor/'):
            f = (ROOT / 'editor' / p[len('/editor/'):]).resolve()
            if (ROOT / 'editor').resolve() not in f.parents: self._send(404, b'Not Found', 'text/plain; charset=utf-8'); return
            self._serve_file(f); return
        if p == '/api/build_status':
            self._json(200, REBUILDER.status()); return
        if p.startswith('/api/editor-media/'):
            parts = [urllib.parse.unquote(x) for x in p.split('/')[3:]]
            allowed = {media_subdir(t) for t in TYPES}
            if (len(parts) != 2 or parts[0] not in allowed or not parts[1] or Path(parts[1]).name != parts[1]
                    or parts[1] in ('.', '..') or '/' in parts[1] or chr(92) in parts[1]):
                self._send(404, b'Not Found', 'text/plain; charset=utf-8'); return
            src = ROOT / 'media' / parts[0] / parts[1]
            self._serve_file(src if src.is_file() else ROOT / 'site' / 'media' / parts[0] / parts[1]); return
        if p == '/api/avatars/current':
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            name = (q.get('name') or [''])[0]
            if not name or Path(name).name != name or '/' in name or chr(92) in name:
                self._send(404, b'Not Found', 'text/plain; charset=utf-8'); return
            self._serve_file(ROOT / 'media' / 'avatars' / name); return
        if p == '/api/membership/options':
            self._json(200, membership_options()); return
        if p.startswith('/api/membership/person/') or p.startswith('/api/membership/faction/'):
            parts = [x for x in p.split('/') if x]
            if len(parts) == 4:
                self._json(200, membership_view(parts[2], parts[3])); return
        if p == '/api/publish/config': self._json(200, publish_github.public_config()); return
        if p == '/api/publish/status': self._json(200, publish_github.job_status()); return
        if p == '/api/publish/pages':
            try:
                self._json(200, publish_github.pages_status())
            except Exception:
                self._json(200, {'available': False})
            return
        if p in ('/site', '/site/'): self._serve_file(ROOT / 'site' / 'index.html'); return
        if p.startswith('/site/'): self._serve_file(ROOT / 'site' / p[len('/site/'):]); return
        if p == '/api/people': self._serve_file(ROOT / 'site' / 'data' / 'index_person.json'); return
        if p == '/api/drafts': self._json(200, list_drafts()); return
        if p == '/api/sgz/review': self._json(200, sgz_review_state()); return
        if p == '/api/review/summary':
            self._json(200, review_batch.summary()); return
        if p == '/api/review/export':
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            flt = {k: (q.get(k) or [''])[0] for k in ('type', 'field', 'tier', 'status')}
            fmt = (q.get('fmt') or ['xlsx'])[0]
            data, fname, ctype, n = review_batch.export(flt, fmt)
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Disposition', "attachment; filename=review_export." + fname.rsplit('.', 1)[-1] + "; filename*=UTF-8''" + urllib.parse.quote(fname))
            self.send_header('X-Row-Count', str(n))
            self.end_headers()
            self.wfile.write(data)
            return
        if p.startswith('/api/entities/'):
            et = p.split('/')[-1]
            if et in TYPES: self._serve_file(ROOT / 'site' / 'data' / f'index_{et}.json'); return
        if p.startswith('/api/person/'): self._get_entity('person', p.split('/')[-1]); return
        if p.startswith('/api/entity/'):
            parts = [x for x in p.split('/') if x]
            if len(parts) == 4 and parts[2] in TYPES: self._get_entity(parts[2], parts[3]); return
        self._send(404, b'Not Found', 'text/plain; charset=utf-8')

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        body = self._read_json()

        if p.startswith('/api/avatars/'):
            origin = self.headers.get('Origin')
            host = self.headers.get('Host') or ''
            if origin and urllib.parse.urlparse(origin).netloc != host:
                self._json(403, {'ok': False, 'error': '拒绝来自其他网页的请求'}); return
            try:
                server = sys.modules[__name__]
                with BUILD_LOCK:
                    if p == '/api/avatars/preview':
                        files = body.get('files')
                        if not isinstance(files, list):
                            raise ValueError('缺少文件列表')
                        out = avatar_batch.preview(files)
                    elif p == '/api/avatars/start':
                        out = avatar_batch.start(server, body)
                    elif p == '/api/avatars/upload':
                        out = avatar_batch.upload(server, body)
                    elif p == '/api/avatars/fail':
                        out = avatar_batch.fail(body)
                    elif p == '/api/avatars/finish':
                        out = avatar_batch.finish(server, str(body.get('token') or ''))
                    else:
                        self._json(404, {'ok': False, 'error': 'unknown avatar endpoint'}); return
                self._json(200, out)
            except ValueError as ex:
                self._json(400, {'ok': False, 'error': str(ex)})
            except Exception as ex:
                self._json(500, {'ok': False, 'error': f'操作失败：{ex}'})
            return

        # 其他保存操作与批量头像上传互斥，避免覆盖同一个人的修改。
        if p.startswith('/api/publish/'):
            return self._do_POST(p, body)
        with BUILD_LOCK:
            if avatar_batch.ACTIVE and p != '/api/rebuild':
                avatar_batch.expire_stale(sys.modules[__name__])
                if avatar_batch.ACTIVE:
                    self._json(409, {'ok': False, 'error': '正在批量上传头像，请等上传完成后再保存或撤销。'}); return
            return self._do_POST(p, body)

    def _do_POST(self, p: str, body: dict):

        if p.startswith('/api/publish/'):
            origin = self.headers.get('Origin')
            host = self.headers.get('Host') or ''
            if origin and urllib.parse.urlparse(origin).netloc != host:
                self._json(403, {'ok': False, 'error': '拒绝来自其他网页的请求'}); return
            try:
                if p == '/api/publish/start' and avatar_batch.ACTIVE:
                    self._json(409, {'ok': False, 'error': '正在批量上传头像，请等上传完成后再发布。'}); return
                if p == '/api/publish/config':
                    self._json(200, dict(publish_github.save_config(body), ok=True)); return
                if p == '/api/publish/token/delete':
                    self._json(200, dict(publish_github.delete_token(), ok=True)); return
                if p == '/api/publish/start':
                    self._json(200, publish_github.start_publish(BUILD_LOCK, builder, worker=REBUILDER)); return
                self._json(404, {'ok': False, 'error': 'unknown publish endpoint'}); return
            except publish_github.PublishError as ex:
                self._json(400, {'ok': False, 'error': ex.message, 'kind': ex.kind}); return
            except Exception as ex:
                self._json(500, {'ok': False, 'error': f'操作失败：{ex}'}); return

        if p.startswith('/api/review/'):
            try:
                self._review_post(p, body)
            except ValueError as ex:
                self._json(400, {'ok': False, 'error': str(ex)})
            except Exception as ex:
                self._json(500, {'ok': False, 'error': f'操作失败：{ex}'})
            return

        if p.startswith('/api/membership/'):
            try:
                with BUILD_LOCK:
                    ctx = membership_ctx()
                    if p == '/api/membership/add':
                        rec = membership.add_record(body, ctx)
                    elif p == '/api/membership/update':
                        rec = membership.update_record(str(body.get('编号') or ''), body, ctx)
                    elif p == '/api/membership/delete':
                        rec = membership.delete_record(str(body.get('编号') or ''))
                    elif p == '/api/membership/hide':
                        rec = membership.hide_ai_row(str(body.get('AI行键') or ''), str(body.get('原因') or ''), ctx)
                    elif p == '/api/membership/restore':
                        rec = membership.restore_hidden(str(body.get('隐藏编号') or ''))
                    else:
                        self._json(404, {'ok': False, 'error': 'unknown membership endpoint'}); return
                    res = do_rebuild_full()
                self._json(200, {'ok': True, 'record': rec, 'build': res})
            except membership.MembershipError as ex:
                self._json(400, {'ok': False, 'error': str(ex)})
            except Exception as ex:
                self._json(500, {'ok': False, 'error': f'操作失败：{ex}'})
            return

        if p == '/api/sgz/pending':
            eid = str(body.get('id') or '').strip()
            act = str(body.get('action') or '').strip()
            if not eid or act not in ('approve', 'reject', 'reset'):
                self._json(400, {'ok': False, 'error': '参数错误'}); return
            ed = load_edit('person', eid)
            if act == 'approve':
                ed['三国志审核'] = '已通过'
                ed['审核状态'] = '已核'
            elif act == 'reject':
                ed['三国志审核'] = '已驳回'
            else:
                ed['三国志审核'] = '待核'
            save_edit('person', eid, ed)
            res = do_rebuild_full()
            self._json(200, {'ok': True, 'review': sgz_review_state(), 'build': res}); return
        if p == '/api/sgz/link':
            sid = str(body.get('id') or '').strip()
            tid = str(body.get('target_id') or '').strip()
            act = str(body.get('action') or '').strip()
            if not sid or act not in ('confirm', 'reject', 'reset'):
                self._json(400, {'ok': False, 'error': '参数错误'}); return
            save_sgz_link_decision(sid, tid, act)
            res = do_rebuild_full()
            self._json(200, {'ok': True, 'review': sgz_review_state(), 'build': res}); return
        if p == '/api/rebuild':
            self._json(200, {'ok': True, 'build': REBUILDER.request(immediate=True)}); return

        parts = [x for x in p.split('/') if x]

        # Draft review endpoint: POST /api/draft/<type>/<id>/review
        if len(parts) == 5 and parts[0] == 'api' and parts[1] == 'draft' and parts[2] in TYPES and parts[4] == 'review':
            etype, eid = parts[2], parts[3]
            field = (body.get('field') or '').strip()
            action = (body.get('action') or '').strip()
            dp = ROOT / 'drafts' / etype / f'{eid}.yaml'
            draft = fast_yaml.loads(dp.read_text(encoding='utf-8')) if dp.exists() else {}
            draft_val = ((draft.get('字段草稿') or {}).get(field) or {}).get('草稿')
            ed = load_edit(etype, eid)
            ed.setdefault('草稿审核', {})
            ed.setdefault('自定义字段', {})
            if action == 'approve':
                if draft_val:
                    ed['自定义字段'][field] = draft_val
                ed['草稿审核'][field] = '已通过'
            elif action == 'modify':
                val = (body.get('value') or '').strip() or None
                ed['自定义字段'][field] = val
                ed['草稿审核'][field] = '已修改'
            elif action == 'reject':
                ed['自定义字段'][field] = None
                ed['草稿审核'][field] = '已驳回'
            elif action == 'reset':
                ed['草稿审核'][field] = '待审'
            else:
                self._json(400, {'error': '无效操作'}); return
            save_edit(etype, eid, ed)
            res = do_rebuild_inc(etype, eid)
            self._json(200, {'ok': True, 'build': res, 'edit': ed})
            return

        etype = eid = action = None
        if len(parts) >= 3 and parts[0] == 'api' and parts[1] == 'person':
            etype, eid = 'person', parts[2]
            action = parts[3] if len(parts) > 3 else None
        elif len(parts) >= 4 and parts[0] == 'api' and parts[1] == 'entity' and parts[2] in TYPES:
            etype, eid = parts[2], parts[3]
            action = parts[4] if len(parts) > 4 else None

        if not etype:
            self._json(404, {'error': 'unknown endpoint'}); return

        if action is None:
            ed = load_edit(etype, eid)
            ed['显示名'] = (body.get('显示名') or '').strip() or None
            if '审核状态' in body:
                previous_status = ed.get('审核状态')
                ed['审核状态'] = body['审核状态'] if body['审核状态'] in ('待核', '已核') else '待核'
                if etype == 'person' and ed.get('三国志审核') and ed['审核状态'] != previous_status:
                    ed['三国志审核'] = '已通过' if ed['审核状态'] == '已核' else '待核'
            if etype == 'person':
                if '等级' in body:
                    tval = (body.get('等级') or '').strip()
                    ed['等级'] = tval if tval in ('核心', '重要', '次要', '龙套') else None
                ed['自定义字段'] = {
                    '头像': ed.get('自定义字段', {}).get('头像'),
                    '字': (body.get('字') or '').strip() or None,
                    '籍贯': (body.get('籍贯') or '').strip() or None,
                    '人物小传': (body.get('人物小传') or '').strip() or None,
                }
                ed.setdefault('分书修改', {}).setdefault('yanyi', {})['别名处理'] = {
                    '补充': [a.strip() for a in body.get('别名补充', []) if a and a.strip()],
                    '删除': body.get('别名删除', []),
                }
            elif etype == 'place':
                def _flt(v):
                    s = str(v).strip() if v is not None else ''
                    if not s: return None
                    try: return round(float(s), 4)
                    except ValueError: return None
                conf_v = (body.get('坐标可信度') or '').strip()
                ed['自定义字段'] = {
                    '图片': ed.get('自定义字段', {}).get('图片'),
                    '今地名': (body.get('今地名') or '').strip() or None,
                    '所属州': (body.get('所属州') or '').strip() or None,
                    '纬度': _flt(body.get('纬度')),
                    '经度': _flt(body.get('经度')),
                    '坐标可信度': conf_v if conf_v in ('high', 'medium', 'low', 'none') else None,
                    '简介': (body.get('简介') or '').strip() or None,
                }
            else:
                ed['自定义字段'] = {
                    '图片': ed.get('自定义字段', {}).get('图片'),
                    '简介': (body.get('简介') or '').strip() or None,
                }
            if isinstance(body.get('字段依据'), dict):
                basis = dict(ed['字段依据']) if isinstance(ed.get('字段依据'), dict) else {}
                for k, v in body['字段依据'].items():
                    v = str(v).strip() if v is not None else ''
                    if v:
                        basis[str(k)] = v
                    else:
                        basis.pop(str(k), None)
                if basis:
                    ed['字段依据'] = basis
                else:
                    ed.pop('字段依据', None)
            save_edit(etype, eid, ed)
            res = do_rebuild_inc(etype, eid)
            try:
                merged = editor_merged(etype, eid, ed)
            except FileNotFoundError:
                merged = {'id': eid, 'type': etype, '显示名': ed.get('显示名') or eid, '自定义字段': ed.get('自定义字段') or {}}
            self._json(200, {'ok': True, 'build': res, 'merged': merged, 'edit': ed})
            return

        if action in ('avatar', 'image'):
            b64 = body.get('data_url') or ''
            if not b64: self._json(400, {'error': '缺少图片数据'}); return
            fname = save_entity_image(etype, eid, b64)
            res = do_rebuild_inc(etype, eid)
            self._json(200, {'ok': True, 'filename': fname, 'build': res})
            return

        if action == 'merge':
            src_id = (body.get('source_id') or '').strip()
            reason = (body.get('reason') or '人工合并重复条目').strip()
            if not src_id or src_id == eid: self._json(400, {'error': '无效的被合并编号'}); return
            src_base_p = ROOT / 'base' / 'yanyi' / etype / f'{src_id}.json'
            if not src_base_p.exists(): self._json(404, {'error': f'找不到编号 {src_id}'}); return
            src_base = json.loads(src_base_p.read_text(encoding='utf-8'))
            ed = load_edit(etype, eid)
            ed.setdefault('合并来源', [])
            if not any(m['id'] == src_id for m in ed['合并来源']):
                ed['合并来源'].append({'id': src_id, '原AI名': src_base['ai_name'], '原因': reason, '回目依据': '人工确认'})
            save_edit(etype, eid, ed)
            res = do_rebuild_full()
            self._json(200, {'ok': True, 'build': res})
            return

        if action == 'unmerge':
            src_id = (body.get('source_id') or '').strip()
            ed = load_edit(etype, eid)
            ed['合并来源'] = [m for m in ed.get('合并来源', []) if m.get('id') != src_id]
            save_edit(etype, eid, ed)
            res = do_rebuild_full()
            self._json(200, {'ok': True, 'build': res})
            return

        self._json(404, {'error': 'unknown action'})

    def _review_post(self, p: str, body: dict):
        if p == '/api/review/import/preview':
            raw = base64.b64decode((body.get('data_b64') or '').split(',')[-1])
            if not raw:
                raise ValueError('没有收到文件内容')
            fname = body.get('filename') or ''
            records = review_batch.read_table(raw, fname)
            override = bool(body.get('override'))
            plan = review_batch.plan_import(records, override)
            IMPORT_SEQ[0] += 1
            token = str(IMPORT_SEQ[0])
            IMPORT_CACHE.clear()
            IMPORT_CACHE[token] = {'records': records, 'filename': fname}
            out = _slim_plan(plan)
            out.update(ok=True, token=token, filename=fname)
            self._json(200, out); return
        if p == '/api/review/import/apply':
            cached = IMPORT_CACHE.get(str(body.get('token') or ''))
            if not cached:
                raise ValueError('预览已失效，请重新选择文件预览。')
            with BUILD_LOCK:
                res = review_batch.apply_import(cached['records'], bool(body.get('override')), cached['filename'])
            IMPORT_CACHE.clear()
            build = rebuild_after_bulk(res.pop('affected', []))
            out = _slim_plan(res)
            out.update(ok=True, applied=res['applied'], backup=res['backup'], build=build)
            self._json(200, out); return
        if p == '/api/review/oneclick/count':
            out = review_batch.one_click_count(body.get('filter') or {}, bool(body.get('include_manual')))
            out['ok'] = True
            self._json(200, out); return
        if p == '/api/review/oneclick/apply':
            with BUILD_LOCK:
                res = review_batch.one_click_apply(body.get('filter') or {}, bool(body.get('include_manual')))
            build = rebuild_after_bulk(res.pop('affected', []))
            res.update(ok=True, build=build)
            self._json(200, res); return
        if p == '/api/review/undo':
            with BUILD_LOCK:
                res = review_batch.undo_last(bool(body.get('force')))
            if res.get('ok'):
                affected = res.pop('affected', [])
                res['build'] = rebuild_after_bulk(affected) if affected else REBUILDER.request()
            self._json(200 if res.get('ok') else 409 if res.get('needs_force') else 400, res); return
        self._json(404, {'error': 'unknown review endpoint'})

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=8785)
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    REBUILDER.resume()
    print(f"三国全书 V2.1 编辑器运行中：http://{args.host}:{args.port}/ （后台建站已启用）", flush=True)
    srv.serve_forever()

if __name__ == '__main__':
    main()
