#!/usr/bin/env python3
"""势力归属人工层（update14）。

人工录入的势力归属与对 AI 成员记录的隐藏，全部存放在人工层 edits/membership/ 下，每条记录一个文件：
  edits/membership/records/M0001.yaml   人工新增的归属（人物 ↔ 势力，一条记录同时出现在人物页与势力页）
  edits/membership/hidden/H0001.yaml    被标记为错误而隐藏的 AI 成员记录（写明原因，可恢复）
每条记录独立成文件：安装更新包（apply_update）不会改动 edits/，多人分工核对时各自新增的文件也不会互相覆盖。
AI 层 base/yanyi/faction/*.json 始终只读；AI 重新生成后，隐藏记录按内容特征重新匹配，仍然生效。
人工新增的归属由编者直接录入，直接上线，不经过草稿审核。
"""
import datetime, hashlib, json, re
from pathlib import Path
import yaml
import fast_yaml

ROOT = Path(__file__).resolve().parent.parent
MEM_DIR = ROOT / 'edits' / 'membership'
REC_DIR = MEM_DIR / 'records'
HID_DIR = MEM_DIR / 'hidden'
ACTIONS = ('加入', '任职', '晋升', '离开', '自立', '归降', '其他')
SOURCE_TYPES = ('原文', '编者整理')

_DIG = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}

def hui_to_num(h) -> int:
    if h is None or h == '':
        return 9999
    if isinstance(h, int):
        return h if 1 <= h <= 120 else 9999
    s = str(h).strip()
    m = re.search(r'第(.+?)回', s)
    t = m.group(1) if m else s
    if t.isdigit():
        n = int(t)
        return n if 1 <= n <= 120 else 9999
    n, cur, ok = 0, 0, False
    for ch in t:
        if ch in _DIG: cur = _DIG[ch]; ok = True
        elif ch in ('十', '百'): n += (cur or 1) * (10 if ch == '十' else 100); cur = 0; ok = True
        else: return 9999
    n = n + cur if ok else 9999
    return n if 1 <= n <= 120 else 9999

_CN = '零一二三四五六七八九'
def num_to_hui(n: int) -> str:
    if n <= 0 or n > 120: return ''
    if n < 10: s = _CN[n]
    elif n < 20: s = '十' + (_CN[n % 10] if n % 10 else '')
    elif n < 100: s = _CN[n // 10] + '十' + (_CN[n % 10] if n % 10 else '')
    elif n == 100: s = '一百'
    else:
        r = n - 100
        s = '一百' + ('零' + _CN[r] if r < 10 else ('一十' + (_CN[r % 10] if r % 10 else '') if r < 20 else _CN[r // 10] + '十' + (_CN[r % 10] if r % 10 else '')))
    return '第' + s + '回'

def norm_hui(h) -> str:
    """把 '93'、'第九十三回'、'九十三' 统一成 '第九十三回'；空返回 ''；无法识别返回 None。"""
    if h is None or str(h).strip() == '':
        return ''
    n = hui_to_num(h)
    return num_to_hui(n) if n != 9999 else None

def _load(p: Path):
    try:
        return fast_yaml.loads(p.read_text(encoding='utf-8')) or {}
    except Exception:
        return {}

def _dump(p: Path, data: dict):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.yaml.tmp')
    tmp.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=400), encoding='utf-8', newline='\n')
    tmp.replace(p)

def load_records() -> list[dict]:
    out = []
    if REC_DIR.exists():
        for p in sorted(REC_DIR.glob('M*.yaml')):
            d = _load(p)
            if d.get('编号') and d.get('人物编号') and d.get('势力编号'):
                out.append(d)
    return out

def load_hidden() -> list[dict]:
    out = []
    if HID_DIR.exists():
        for p in sorted(HID_DIR.glob('H*.yaml')):
            d = _load(p)
            if d.get('编号') and d.get('AI行键'):
                out.append(d)
    return out

def _next_id(d: Path, prefix: str) -> str:
    mx = 0
    if d.exists():
        for p in d.glob(prefix + '*.yaml'):
            m = re.match(prefix + r'(\d+)$', p.stem)
            if m: mx = max(mx, int(m.group(1)))
    return f'{prefix}{mx + 1:04d}'

def now() -> str:
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

# ---------------- AI 成员记录 ----------------

def ai_key(src_fid: str, mr: dict) -> str:
    parts = [src_fid, mr.get('成员编号') or '', mr.get('成员') or '', str(mr.get('章号') or ''), mr.get('回目') or '',
             mr.get('职务') or '', mr.get('动作') or '', mr.get('原文依据') or '']
    return hashlib.sha1('\u241f'.join(str(x) for x in parts).encode('utf-8')).hexdigest()[:16]

def collect_ai_rows(ctx: dict) -> list[dict]:
    """读取 AI 层势力成员记录（经同名拆分覆盖），解析合并与拆分。ctx 由 build/editor 提供。"""
    rows = []
    occ = {}
    for fid in ctx['faction_ids']:
        bp = ROOT / 'base' / 'yanyi' / 'faction' / f'{fid}.json'
        if not bp.exists():
            continue
        b = json.loads(bp.read_text(encoding='utf-8'))
        target = ctx['absorbed_faction'].get(fid, fid)
        if target not in ctx['display_faction']:
            continue
        for i, mr in enumerate(b.get('成员记录') or []):
            pid, pname = ctx['resolve_person'](mr.get('成员编号'), mr.get('成员'))
            k = ai_key(fid, mr)
            occ[k] = occ.get(k, 0) + 1
            if occ[k] > 1:
                k = f'{k}-{occ[k]}'
            rows.append({
                'AI行键': k, '来源势力编号': fid, '势力编号': target,
                '势力': ctx['display_faction'].get(target, b.get('ai_name')),
                '成员编号': pid, '成员': pname or mr.get('成员') or '',
                '职务': mr.get('职务') or '', '动作': mr.get('动作') or '',
                '回目': mr.get('回目') or '', '章号': mr.get('章号') or hui_to_num(mr.get('回目')),
                '说明': mr.get('说明') or '', '原文依据': mr.get('原文依据') or '',
                '_raw': mr,
            })
    return rows

def match_hidden(ai_rows: list[dict], hidden: list[dict]) -> dict:
    """返回 {AI行键: 隐藏记录}。先按行键精确匹配；AI 重新生成导致行键变化时，按 来源势力+成员+回目+原文依据 再匹配。"""
    by_key = {r['AI行键']: r for r in ai_rows}
    out = {}
    for h in hidden:
        k = h.get('AI行键')
        if k in by_key and k not in out:
            out[k] = h
            continue
        for r in ai_rows:
            if r['AI行键'] in out:
                continue
            if (r['来源势力编号'] == h.get('来源势力编号') and (r['成员编号'] or '') == (h.get('成员编号') or '')
                    and (r['回目'] or '') == (h.get('回目') or '') and (r['原文依据'] or '') == (h.get('原文依据') or '')):
                out[r['AI行键']] = h
                break
    return out

def resolve_manual(records: list[dict], ctx: dict) -> list[dict]:
    out = []
    for rec in records:
        pid = ctx['absorbed_person'].get(rec['人物编号'], rec['人物编号'])
        fid = ctx['absorbed_faction'].get(rec['势力编号'], rec['势力编号'])
        if pid not in ctx['display_person'] or fid not in ctx['display_faction']:
            continue
        start = rec.get('起回目') or ''
        ch = hui_to_num(start) if start else 9999
        stype = rec.get('出处类型') if rec.get('出处类型') in SOURCE_TYPES else '编者整理'
        out.append({**rec, '人物编号': pid, '势力编号': fid,
                    '人物': ctx['display_person'][pid], '势力': ctx['display_faction'][fid],
                    '章号': ch, '出处类型': stype})
    return out

def sort_key_manual_order(r):
    o = r.get('排序')
    try:
        return float(o) if o not in (None, '') else 0.0
    except (TypeError, ValueError):
        return 0.0

def person_row(m: dict) -> dict:
    row = {'势力编号': m['势力编号'], '势力': m['势力'], '职务': m.get('职务') or '', '动作': m.get('动作') or '',
           '回目': m.get('起回目') or '', '章号': m['章号'], '人工归属': True, '归属编号': m['编号'],
           '出处类型': m['出处类型']}
    if m.get('止回目'): row['止回目'] = m['止回目']
    if m['出处类型'] == '原文':
        if m.get('原文引句'): row['原文依据'] = m['原文引句']
    elif m.get('依据'):
        row['依据'] = m['依据']
    if m.get('排序') not in (None, ''): row['排序'] = m['排序']
    return row

def faction_row(m: dict) -> dict:
    row = {'回目': m.get('起回目') or '', '章号': m['章号'], '成员': m['人物'], '成员编号': m['人物编号'],
           '职务': m.get('职务') or '', '动作': m.get('动作') or '', '说明': '',
           '人工归属': True, '归属编号': m['编号'], '出处类型': m['出处类型']}
    if m.get('止回目'): row['止回目'] = m['止回目']
    if m['出处类型'] == '原文':
        if m.get('原文引句'): row['原文依据'] = m['原文引句']
    elif m.get('依据'):
        row['依据'] = m['依据']
    if m.get('排序') not in (None, ''): row['排序'] = m['排序']
    return row

def sort_rows(rows: list[dict], name_key: str) -> list[dict]:
    def k(x):
        ch = x.get('章号') or 0
        if ch >= 9999 or not x.get('回目'):
            return (1, sort_key_manual_order(x), 0, x.get(name_key) or '')
        return (0, 0, ch, x.get(name_key) or '')
    return sorted(rows, key=k)

# ---------------- 编辑器写入 ----------------

class MembershipError(ValueError):
    pass

def clean_record(body: dict, ctx: dict) -> dict:
    pid = str(body.get('人物编号') or '').strip().upper()
    fid = str(body.get('势力编号') or '').strip().upper()
    pid = ctx['absorbed_person'].get(pid, pid)
    fid_in = fid
    fid = ctx['absorbed_faction'].get(fid, fid)
    if pid not in ctx['display_person']:
        raise MembershipError(f'找不到人物编号 {pid or "（空）"}，请从候选列表中选择。')
    if fid not in ctx['display_faction']:
        raise MembershipError(f'找不到势力编号 {fid or "（空）"}，请从候选列表中选择。')
    start = norm_hui(body.get('起回目'))
    end = norm_hui(body.get('止回目'))
    if start is None:
        raise MembershipError('起回目无法识别，请填写如「第九十三回」或「93」。')
    if end is None:
        raise MembershipError('止回目无法识别，请填写如「第一百零五回」或「105」。')
    if start and end and hui_to_num(end) < hui_to_num(start):
        raise MembershipError('止回目不能早于起回目。')
    stype = str(body.get('出处类型') or '编者整理').strip()
    if stype not in SOURCE_TYPES:
        raise MembershipError('出处类型只能是「原文」或「编者整理」。')
    quote = str(body.get('原文引句') or '').strip()
    basis = str(body.get('依据') or '').strip()
    if stype == '原文' and not start:
        raise MembershipError('出处类型为「原文」时，请填写起回目。')
    order = body.get('排序')
    if order in (None, ''):
        order = None
    else:
        try:
            order = float(order)
            if order.is_integer(): order = int(order)
        except (TypeError, ValueError):
            raise MembershipError('排序必须是数字。')
    rec = {
        '人物编号': pid, '人物': ctx['display_person'][pid],
        '势力编号': fid, '势力': ctx['display_faction'][fid],
        '职务': str(body.get('职务') or '').strip(),
        '动作': str(body.get('动作') or '').strip(),
        '起回目': start, '止回目': end,
        '出处类型': stype,
        '原文引句': quote if stype == '原文' else '',
        '依据': basis if stype == '编者整理' else '',
        '排序': order,
        '备注': str(body.get('备注') or '').strip(),
    }
    if fid_in != fid:
        rec['原选势力编号'] = fid_in
    return rec

def add_record(body: dict, ctx: dict) -> dict:
    rec = clean_record(body, ctx)
    rid = _next_id(REC_DIR, 'M')
    rec = {'编号': rid, **rec, '创建时间': now()}
    _dump(REC_DIR / f'{rid}.yaml', rec)
    return rec

def update_record(rid: str, body: dict, ctx: dict) -> dict:
    p = REC_DIR / f'{rid}.yaml'
    if not re.fullmatch(r'M\d+', rid or '') or not p.exists():
        raise MembershipError(f'找不到人工归属记录 {rid}。')
    old = _load(p)
    rec = clean_record(body, ctx)
    rec = {'编号': rid, **rec, '创建时间': old.get('创建时间') or now(), '修改时间': now()}
    _dump(p, rec)
    return rec

def delete_record(rid: str) -> dict:
    p = REC_DIR / f'{rid}.yaml'
    if not re.fullmatch(r'M\d+', rid or '') or not p.exists():
        raise MembershipError(f'找不到人工归属记录 {rid}。')
    old = _load(p)
    p.unlink()
    return old

def hide_ai_row(key: str, reason: str, ctx: dict) -> dict:
    reason = (reason or '').strip()
    if not reason:
        raise MembershipError('隐藏 AI 记录必须填写原因。')
    rows = collect_ai_rows(ctx)
    row = next((r for r in rows if r['AI行键'] == key), None)
    if not row:
        raise MembershipError('找不到这条 AI 成员记录，请刷新页面后重试。')
    already = match_hidden(rows, load_hidden())
    if key in already:
        return already[key]
    hid = _next_id(HID_DIR, 'H')
    h = {'编号': hid, 'AI行键': key, '来源势力编号': row['来源势力编号'], '势力编号': row['势力编号'],
         '成员编号': row['成员编号'] or '', '成员': row['成员'], '回目': row['回目'], '章号': row['章号'],
         '职务': row['职务'], '动作': row['动作'], '原文依据': row['原文依据'],
         '原因': reason, '隐藏时间': now()}
    _dump(HID_DIR / f'{hid}.yaml', h)
    return h

def restore_hidden(hid: str) -> dict:
    p = HID_DIR / f'{hid}.yaml'
    if not re.fullmatch(r'H\d+', hid or '') or not p.exists():
        raise MembershipError(f'找不到隐藏记录 {hid}。')
    old = _load(p)
    p.unlink()
    return old
