#!/usr/bin/env python3
"""三国全书 V2 · 批量上传人物头像：按文件名匹配人物，备份后整批写入，只在最后重建一次网站。"""
import base64, hashlib, io, json, re, shutil, time, unicodedata, uuid
from datetime import datetime
from pathlib import Path

import review_batch
from atomic_io import atomic_copy

ROOT = Path(__file__).resolve().parent.parent
LOG_REL = 'review/头像批量上传日志.md'
BASE_EXTS = {'.jpg', '.jpeg', '.png', '.webp', '.gif'}
EXTRA_EXTS = {'.bmp', '.tif', '.tiff', '.ico', '.avif', '.svg', '.heic', '.heif', '.jfif', '.apng'}
OUTPUT_EXTS = ('.webp', '.png', '.jpg')
ID_RE = re.compile(r'P[0-9]{4,}', re.I)
COPY_RE = re.compile(r'(?:\s*\(\s*[0-9]+\s*\)|_[0-9]+)\s*$')
DIS_RE = re.compile(r'^(.+?)\s*\(([^()]+)\)$')
STALE_SECONDS = 15 * 60
ACTIVE = {}
ID_SAFE = re.compile(r'[A-Za-z0-9_-]+')


def now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def normalize(s) -> str:
    s = unicodedata.normalize('NFKC', str(s or '')).strip()
    s = s.translate(str.maketrans({'【': '(', '】': ')', '[': '(', ']': ')', '—': '-', '－': '-', '–': '-'}))
    s = re.sub(r'\s*\(\s*', '(', s)
    s = re.sub(r'\s*\)', ')', s)
    return s.strip()


def basename(filename: str) -> str:
    return str(filename or '').replace('\\', '/').split('/')[-1].strip()


def extension(filename: str) -> str:
    b = basename(filename)
    i = b.rfind('.')
    return b[i:].lower() if i > 0 else ''


def stem(filename: str) -> str:
    b = basename(filename)
    i = b.rfind('.')
    return (b[:i] if i > 0 else b).strip()


def supported(filename: str, mime: str = '') -> bool:
    ext = extension(filename)
    return ext in BASE_EXTS or ext in EXTRA_EXTS or str(mime or '').lower().startswith('image/')


class Matcher:
    def __init__(self, people: list[dict], merged_ids: dict | None = None):
        self.people = {p['id']: p for p in people}
        self.ids = {p['id'].upper(): p['id'] for p in people}
        for old, new in (merged_ids or {}).items():
            if new in self.people:
                self.ids.setdefault(old.upper(), new)
        self.tiers = [dict(), dict(), dict()]
        for p in people:
            display = normalize(p.get('name'))
            keys = {display}
            m = DIS_RE.match(display)
            if m:
                base, tag = m.group(1).strip(), m.group(2).strip()
                keys.update({f'{base}({tag})', f'{base}-{tag}', f'{base}_{tag}'})
            groups = [keys, [p.get('ai_name'), *(p.get('merged_names') or [])],
                      [*(p.get('aliases') or []), p.get('zi')]]
            for tier, vals in zip(self.tiers, groups):
                for v in vals:
                    k = normalize(v)
                    if k:
                        tier.setdefault(k, set()).add(p['id'])

    def _lookup(self, key: str):
        if not key:
            return None
        if ID_RE.fullmatch(key):
            pid = self.ids.get(key.upper())
            if pid:
                return '编号', [pid]
        for label, tier in zip(('姓名', '原名', '别名'), self.tiers):
            if key in tier:
                return label, sorted(tier[key])
        # 文件名本身写成“马忠-吴”等形式，同时显示名可能使用其他括号写法
        return None

    def match(self, filename: str) -> dict:
        key = normalize(stem(filename))
        current = key
        found = self._lookup(current)
        while not found:
            stripped = COPY_RE.sub('', current).strip()
            if not stripped or stripped == current:
                break
            current = stripped
            found = self._lookup(current)
        if not found:
            return {'status': 'unmatched', 'match_type': '', 'candidates': [], 'person': None,
                    'alias': False, 'normalized': key}
        label, ids = found
        # 显示名和原名都归为“姓名”；保留具体层级供排查
        return {
            'status': 'auto' if len(ids) == 1 else 'confirm',
            'match_type': '姓名' if label == '原名' else label,
            'level': label,
            'candidates': ids,
            'person': ids[0] if len(ids) == 1 else None,
            'alias': label == '别名',
            'normalized': current,
        }


def find_conflicts(assignments: list[dict]) -> dict:
    groups = {}
    for i, a in enumerate(assignments):
        pid = a.get('person')
        if pid and not a.get('skip'):
            groups.setdefault(pid, []).append(i)
    return {pid: rows for pid, rows in groups.items() if len(rows) > 1}


def _read_edit(eid: str) -> dict:
    p = ROOT / 'edits' / 'person' / f'{eid}.yaml'
    if not p.exists():
        return {}
    return review_batch._load_yaml(p) or {}


def _avatar_state(eid: str, ed: dict | None = None) -> dict:
    if ed is None:
        ed = _read_edit(eid)
    custom = ed.get('自定义字段') or {}
    av = custom.get('头像')
    present = False
    sig = [av or '']
    for ext in OUTPUT_EXTS:
        p = ROOT / 'media' / 'avatars' / f'{eid}{ext}'
        if p.is_file():
            st = p.stat()
            sig.append(f'{p.name}:{st.st_size}:{st.st_mtime_ns}')
    if av and isinstance(av, str) and Path(av).name == av:
        p = ROOT / 'media' / 'avatars' / av
        present = p.is_file()
    return {'avatar': av if present else None, 'avatar_value': av,
            'signature': hashlib.sha1('|'.join(sig).encode('utf-8')).hexdigest()[:16]}


def load_catalog() -> tuple[list[dict], dict]:
    people, merged_ids = [], {}
    for mp in sorted((ROOT / 'merged' / 'person').glob('*.json')):
        d = json.loads(mp.read_text(encoding='utf-8'))
        eid = d['id']
        aliases, factions, first, last = [], [], '', ''
        for b in (d.get('分书资料') or {}).values():
            for a in b.get('别名') or []:
                if a and a not in aliases:
                    aliases.append(a)
            for f in b.get('所属势力') or []:
                fn = f.get('势力')
                if fn and fn not in factions:
                    factions.append(fn)
            st = b.get('统计') or {}
            if not first:
                first = (st.get('首次出场') or {}).get('回目', '') or ''
                last = (st.get('最后出场') or {}).get('回目', '') or ''
        merged_names = []
        for m in d.get('合并来源') or []:
            if m.get('id'):
                merged_ids[m['id']] = eid
            if m.get('原AI名'):
                merged_names.append(m['原AI名'])
        ed = _read_edit(eid)
        state = _avatar_state(eid, ed)
        split = d.get('拆分') or {}
        people.append({
            'id': eid, 'name': d.get('显示名') or eid, 'ai_name': d.get('原AI名') or '',
            'aliases': aliases, 'merged_names': merged_names,
            'zi': ((ed.get('自定义字段') or {}).get('字') or ''),
            'tier': d.get('等级') or '', 'first': first, 'last': last,
            'factions': factions, 'disambiguation': d.get('消歧义') or '',
            'identity': split.get('身份') or '', **state,
        })
    return people, merged_ids


def preview(files: list) -> dict:
    people, merged_ids = load_catalog()
    matcher = Matcher(people, merged_ids)
    rows = []
    for f in files:
        if isinstance(f, str):
            f = {'filename': f}
        fn = str(f.get('filename') or '')
        if not supported(fn, f.get('mime') or ''):
            rows.append({'filename': fn, 'status': 'unsupported', 'match_type': '', 'candidates': [],
                         'person': None, 'alias': False})
        else:
            rows.append(dict(matcher.match(fn), filename=fn))
    return {'ok': True, 'people': people, 'rows': rows}


def decode_and_validate(item: dict, data_url) -> bytes:
    if not isinstance(data_url, str) or not data_url:
        raise ValueError('缺少图片数据')
    try:
        raw = base64.b64decode(data_url.split(',', 1)[-1], validate=True)
    except Exception:
        raise ValueError('图片数据无法读取')
    if not raw:
        raise ValueError('图片文件为空')
    ext = extension(item['filename'])
    try:
        from PIL import Image
    except ImportError:
        Image = None
    is_svg = ext == '.svg' or str(item.get('mime') or '') == 'image/svg+xml'
    if Image is not None and not is_svg:
        try:
            with Image.open(io.BytesIO(raw)) as im:
                im.load()
        except Exception:
            # 单个上传也接受浏览器能选择的其他图片格式；标准格式无法解码时报错。
            if ext in BASE_EXTS:
                raise ValueError('图片已损坏或无法识别')
    elif not is_svg and ext in BASE_EXTS:
        magic = (raw.startswith(b'\xff\xd8\xff') or raw.startswith(b'\x89PNG\r\n\x1a\n') or
                 raw.startswith((b'GIF87a', b'GIF89a')) or
                 (raw[:4] == b'RIFF' and raw[8:12] == b'WEBP'))
        if not magic:
            raise ValueError('图片已损坏或无法识别')
    return raw


def _save_manifest(s: dict):
    if s.get('backup_dir'):
        p = s['backup_dir'] / 'manifest.json'
        tmp = p.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(s['manifest'], ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')
        tmp.replace(p)


def _restore(s: dict, entries: list[dict]):
    for f in entries:
        p = ROOT / f['路径']
        if f['原先存在']:
            p.parent.mkdir(parents=True, exist_ok=True)
            atomic_copy(s['backup_dir'] / f['路径'], p)
        elif p.exists():
            p.unlink()


def _cell(v) -> str:
    return str(v if v is not None else '').replace('\r', ' ').replace('\n', ' ').replace('|', '｜')


def write_log(text: str):
    p = ROOT / LOG_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_text('# 头像批量上传日志\n\n记录编辑台按文件名批量上传人物头像的结果。备份位于 backups/时间戳/ 目录。\n\n',
                     encoding='utf-8', newline='\n')
    with p.open('a', encoding='utf-8', newline='\n') as f:
        f.write(text.rstrip() + '\n\n')


def expire_stale(server):
    for token, s in list(ACTIVE.items()):
        if time.time() - s['touched'] > STALE_SECONDS:
            finish(server, token)


def assert_idle(server=None):
    if server is not None:
        expire_stale(server)
    if ACTIVE:
        raise ValueError('正在批量上传头像，请等上传完成后再操作。')


def start(server, body: dict) -> dict:
    assert_idle(server)
    if getattr(server.publish_github, 'JOB', {}).get('running'):
        raise ValueError('正在发布上线，请等发布完成后再批量上传头像。')
    items = body.get('items')
    if not isinstance(items, list) or not items:
        raise ValueError('没有要上传的图片')
    catalog = {}
    seen = set()
    clean = []
    for it in items:
        eid = str(it.get('person') or '')
        if not ID_SAFE.fullmatch(eid) or not (ROOT / 'merged' / 'person' / f'{eid}.json').is_file():
            raise ValueError(f'找不到人物：{eid}')
        if eid in seen:
            raise ValueError(f'有多张图片对应同一人物 {eid}，请先解决冲突。')
        seen.add(eid)
        fn = str(it.get('filename') or '')
        mime = str(it.get('mime') or '')
        if not supported(fn, mime):
            raise ValueError(f'不支持的文件格式：{fn}')
        ed = _read_edit(eid)
        state = _avatar_state(eid, ed)
        if it.get('signature') and it['signature'] != state['signature']:
            raise ValueError(f'{eid} 的头像在预览后已被修改，请重新选择图片进行预览。')
        d = json.loads((ROOT / 'merged' / 'person' / f'{eid}.json').read_text(encoding='utf-8'))
        clean.append({'id': eid, 'name': d.get('显示名') or eid, 'filename': fn, 'mime': mime,
                      'match_type': str(it.get('match_type') or ''), 'done': False})
    skipped = []
    for x in body.get('skipped') or []:
        if isinstance(x, dict):
            skipped.append({'filename': str(x.get('filename') or ''), 'reason': str(x.get('reason') or '跳过')})
    token = uuid.uuid4().hex
    ACTIVE[token] = {'token': token, 'items': clean, 'results': {}, 'skipped': skipped,
                     'backup_dir': None, 'manifest': None, 'touched': time.time(), 'started': now()}
    return {'ok': True, 'token': token, 'count': len(clean)}


def _session(token) -> dict:
    s = ACTIVE.get(str(token or ''))
    if not s:
        raise ValueError('批量上传已失效，请重新选择图片。')
    s['touched'] = time.time()
    return s


def upload(server, body: dict) -> dict:
    s = _session(body.get('token'))
    idx = body.get('index')
    if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < len(s['items']):
        raise ValueError('无效的图片序号')
    it = s['items'][idx]
    if it['done']:
        raise ValueError('这张图片已经上传过')
    it['done'] = True
    eid = it['id']
    result = {'index': idx, 'filename': it['filename'], 'id': eid, 'name': it['name'],
              'match_type': it['match_type'], 'ok': False}
    entries = []
    try:
        data_url = body.get('data_url')
        decode_and_validate(it, data_url)
        ed = _read_edit(eid)
        state = _avatar_state(eid, ed)
        previous = state['avatar_value']
        result.update(replaced=bool(state['avatar']), previous=previous or None)

        rels = [f'edits/person/{eid}.yaml'] + [f'media/avatars/{eid}{ext}' for ext in OUTPUT_EXTS]
        if previous and isinstance(previous, str) and Path(previous).name == previous:
            old = f'media/avatars/{previous}'
            if old not in rels and (ROOT / old).is_file():
                rels.append(old)

        if not s['backup_dir']:
            s['backup_dir'] = review_batch._backup_dir_new()
            s['manifest'] = {'操作': '批量上传头像', '说明': f"{len(s['items'])} 张图片", '时间': now(),
                             '文件': [], '原头像': [], '已撤销': False, '状态': '上传中'}
        bdir = s['backup_dir']
        for rel in rels:
            p = ROOT / rel
            existed = p.is_file()
            if existed:
                dst = bdir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)
            h = review_batch._sha(p)
            entries.append({'路径': rel, '原先存在': existed, '写入前指纹': h, '写入后指纹': h, '人物': eid})
        s['manifest']['文件'].extend(entries)
        s['manifest']['原头像'].append({'人物编号': eid, '人物': it['name'],
                                     '头像': previous, '原编辑文件存在': (ROOT / rels[0]).is_file()})
        _save_manifest(s)
        fname = server.save_entity_image('person', eid, data_url)
        result.update(ok=True, stored=fname)
    except Exception as ex:
        if entries:
            _restore(s, entries)
            paths = {f['路径'] for f in entries}
            s['manifest']['文件'] = [f for f in s['manifest']['文件'] if f['路径'] not in paths]
            s['manifest']['原头像'] = [x for x in s['manifest']['原头像'] if x['人物编号'] != eid]
            _save_manifest(s)
        result['error'] = str(ex) or ex.__class__.__name__
        s['results'][idx] = result
        return {'ok': True, 'result': result}

    # 只记录实际改动的文件；未改动的旧头像仍保留在备份目录中。
    for f in entries:
        f['写入后指纹'] = review_batch._sha(ROOT / f['路径'])
    unchanged = {f['路径'] for f in entries
                 if f['路径'].startswith('media/') and f['写入前指纹'] == f['写入后指纹']}
    s['manifest']['文件'] = [f for f in s['manifest']['文件'] if f['路径'] not in unchanged]
    _save_manifest(s)
    s['results'][idx] = result
    return {'ok': True, 'result': result}


def fail(body: dict) -> dict:
    s = _session(body.get('token'))
    idx = body.get('index')
    if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < len(s['items']):
        raise ValueError('无效的图片序号')
    it = s['items'][idx]
    if not it['done']:
        it['done'] = True
        s['results'][idx] = {'index': idx, 'filename': it['filename'], 'id': it['id'], 'name': it['name'],
                             'match_type': it['match_type'], 'ok': False,
                             'error': str(body.get('error') or '上传失败')}
    return {'ok': True, 'result': s['results'][idx]}


def finish(server, token) -> dict:
    if server is not None and str(token or '') not in ACTIVE and FINISHED.get('token') == token:
        return FINISHED['result']
    s = _session(token)
    try:
        for idx, it in enumerate(s['items']):
            if idx not in s['results']:
                s['results'][idx] = {'index': idx, 'filename': it['filename'], 'id': it['id'], 'name': it['name'],
                                     'match_type': it['match_type'], 'ok': False, 'error': '未上传'}
        results = [s['results'][i] for i in range(len(s['items']))]
        success = [r for r in results if r['ok']]
        failed = [r for r in results if not r['ok']]
        replaced = sum(1 for r in success if r.get('replaced'))
        backup = s['backup_dir'].name if s['backup_dir'] else None
        if s['manifest'] is not None:
            s['manifest']['状态'] = '已完成' if success else '写入失败已还原'
            s['manifest']['说明'] = f'成功 {len(success)} 张，其中替换 {replaced} 张'
            if not success:
                s['manifest']['已撤销'] = True
            _save_manifest(s)

        build, build_error = {'mode': 'none', 'seconds': 0}, None
        if success:
            try:
                build = server.rebuild_after_bulk([('person', r['id']) for r in success])
            except Exception as ex:
                build_error = str(ex) or ex.__class__.__name__

        t = now()
        lines = [f'## {t}', '',
                 f'成功 {len(success)} 张（新增 {len(success) - replaced} 张，替换 {replaced} 张）；'
                 f'失败 {len(failed)} 张；跳过 {len(s["skipped"])} 张；备份 backups/{backup or "—"}。', '',
                 '| 时间 | 文件 | 人物编号 | 人物姓名 | 匹配方式 | 结果 |',
                 '|---|---|---|---|---|---|']
        for r in results:
            if r['ok']:
                outcome = f"替换现有头像（原：{r.get('previous')}）" if r.get('replaced') else '新增头像'
            else:
                outcome = '失败：' + r.get('error', '')
            lines.append('| ' + ' | '.join(_cell(v) for v in
                         (t, r['filename'], r['id'], r['name'], r['match_type'], outcome)) + ' |')
        for x in s['skipped']:
            lines.append('| ' + ' | '.join(_cell(v) for v in
                         (t, x['filename'], '—', '—', '—', '跳过：' + x['reason'])) + ' |')
        if build_error:
            lines += ['', '网站重建失败：' + _cell(build_error)]
        log_error = None
        try:
            write_log('\n'.join(lines))
            review_batch._log(f'- {t} 批量上传头像：成功 {len(success)} 张，替换 {replaced} 张，失败 {len(failed)} 张；'
                              f'备份 backups/{backup or "—"}。')
        except Exception as ex:
            log_error = str(ex)
        out = {'ok': True, 'results': results, 'success': len(success), 'replaced': replaced,
               'added': len(success) - replaced, 'failed': len(failed), 'skipped': len(s['skipped']),
               'backup': backup if success else None, 'build': build, 'build_error': build_error,
               'log': LOG_REL, 'log_error': log_error}
        FINISHED.clear()
        FINISHED.update(token=s['token'], result=out)
        return out
    finally:
        ACTIVE.pop(s['token'], None)


FINISHED = {}
