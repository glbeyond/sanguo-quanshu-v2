#!/usr/bin/env python3
"""三国全书 V2 · 待审批量核对：导出待审表、导入多方核对结果、一键通过、批量操作备份与撤销。

待审项有两类：
1. 人物 AI 草稿字段（drafts/person/<编号>.yaml 中的 字 / 籍贯 / 人物小传），审核状态存于
   edits/person/<编号>.yaml 的「草稿审核」，采用值存于「自定义字段」。
2. 地点坐标（坐标可信度为 low / medium 的地点），字段名「地理坐标」。通过 = 把当前坐标、今地名、所属州
   写入 edits/place/<编号>.yaml 的「自定义字段」并把坐标可信度设为 high；驳回 = 坐标可信度设为 none（地图不绘点）。
   审核状态同样记在「草稿审核.地理坐标」。
所有批量写入前，先把受影响的 edits 文件原样备份到 backups/<时间戳>/，可一键撤销。
"""
import csv, hashlib, io, json, re, shutil, sys
from datetime import datetime
from pathlib import Path

import yaml
import fast_yaml
from atomic_io import atomic_copy

ROOT = Path(__file__).resolve().parent.parent
VENDOR = Path(__file__).resolve().parent / 'vendor'
if str(VENDOR) not in sys.path:
    sys.path.insert(0, str(VENDOR))

REVIEWED = ('已通过', '已修改', '已驳回')
PERSON_FIELDS = ('字', '籍贯', '人物小传')
PLACE_FIELD = '地理坐标'
SGZ_PENDING_FIELD = '三国志入站审核'
TYPE_LABEL = {'person': '人物', 'place': '地点'}
LABEL_TYPE = {v: k for k, v in TYPE_LABEL.items()}
CONF_LABEL = {'high': '高可信', 'medium': '中可信', 'low': '低可信', 'none': '未定位'}
TIER_ORDER = {'核心': 0, '重要': 1, '次要': 2, '龙套': 3, '低可信': 4, '中可信': 5, '三国志待核': 6}
ZHOU = ('司隶', '豫州', '兖州', '徐州', '青州', '冀州', '幽州', '并州', '凉州', '益州', '荆州', '扬州', '交州')

COLUMNS = ['编号', '名称', '类型', '等级', '字段', 'AI草稿内容', '依据/出处', '当前状态',
           '审核结果', '修改后内容', '审核人', '备注', '稳定键', '草稿指纹']
WIDTHS = [10, 14, 7, 9, 10, 60, 50, 10, 11, 40, 10, 20, 22, 14]
RESULT_MAP = {
    '通过': 'approve', '通过原文草稿': 'approve', '通过原坐标': 'approve', '同意': 'approve',
    '修改': 'modify', '修改后通过': 'modify',
    '驳回': 'reject', '驳回（不展示）': 'reject', '驳回(不展示)': 'reject',
}


def _load_yaml(p: Path):
    if not p.exists():
        return None
    return fast_yaml.loads(p.read_text(encoding='utf-8'))


def _edit_path(etype: str, eid: str) -> Path:
    return ROOT / 'edits' / etype / f'{eid}.yaml'


def _load_edit(etype: str, eid: str):
    p = _edit_path(etype, eid)
    if p.exists():
        ed = _load_yaml(p) or {'id': eid, 'type': etype}
        ed.setdefault('审核状态', '待核')
        ed.setdefault('草稿审核', {})
        return ed, True
    base_custom = {'头像': None, '字': None, '籍贯': None, '人物小传': None} if etype == 'person' else (
        {'图片': None, '简介': None, '今地名': None, '所属州': None, '纬度': None, '经度': None, '坐标可信度': None})
    return {
        'id': eid, 'type': etype, '显示名': None, '审核状态': '待核', '合并来源': [],
        '草稿审核': {},
        '分书修改': {'yanyi': {'修改AI字段': {}, '别名处理': {'补充': [], '删除': []}, '自定义字段': {}}},
        '自定义字段': base_custom,
    }, False


def _dump_edit(ed: dict) -> str:
    return yaml.safe_dump(ed, allow_unicode=True, sort_keys=False, width=200)


def _hash(*parts) -> str:
    s = json.dumps(parts, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(s.encode('utf-8')).hexdigest()[:12]


def _fmt_num(v):
    if v is None or v == '':
        return ''
    try:
        return f'{float(v):.4f}'.rstrip('0').rstrip('.')
    except (TypeError, ValueError):
        return str(v)


def place_text(lat, lng, modern, zhou) -> str:
    return (f"纬度：{_fmt_num(lat) or '—'}\n经度：{_fmt_num(lng) or '—'}\n"
            f"今地名：{modern or '—'}\n所属州：{zhou or '—'}")


def parse_place_text(text: str):
    t = (text or '').replace('\r', '').strip()
    if not t:
        return None, '修改后内容为空'
    out = {}
    label_map = {'纬度': 'lat', '北纬': 'lat', 'lat': 'lat', '经度': 'lng', '东经': 'lng', 'lng': 'lng', 'lon': 'lng',
                 '今地名': 'modern', '所属州': 'zhou'}
    for line in re.split(r'[\n;；]+', t):
        m = re.match(r'\s*(纬度|北纬|lat|经度|东经|lng|lon|今地名|所属州)\s*[:：=]\s*(.*?)\s*$', line, re.I)
        if m:
            out[label_map[m.group(1).lower()]] = m.group(2)
    if 'lat' not in out or 'lng' not in out:
        nums = re.findall(r'-?\d+(?:\.\d+)?', t)
        if len(nums) >= 2 and not out:
            out['lat'], out['lng'] = nums[0], nums[1]
    try:
        lat = float(out.get('lat'))
        lng = float(out.get('lng'))
    except (TypeError, ValueError):
        return None, '未能识别经纬度，请按「纬度：…」「经度：…」分行填写'
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None, '经纬度超出范围'
    modern = (out.get('modern') or '').strip()
    zhou = (out.get('zhou') or '').strip()
    if modern in ('—', '-', '无'):
        modern = ''
    if zhou in ('—', '-', '无'):
        zhou = ''
    if zhou and zhou not in ZHOU:
        return None, f'所属州「{zhou}」不在东汉十三州之内'
    return {'lat': round(lat, 4), 'lng': round(lng, 4), 'modern': modern, 'zhou': zhou}, None


# ---------------------------------------------------------------- 待审项收集

def collect_items() -> list[dict]:
    items = []
    d_dir = ROOT / 'drafts' / 'person'
    if d_dir.exists():
        for p in sorted(d_dir.glob('*.yaml')):
            d = _load_yaml(p) or {}
            eid = d.get('id')
            if not eid:
                continue
            ed, _ = _load_edit('person', eid)
            rev = ed.get('草稿审核') or {}
            custom = ed.get('自定义字段') or {}
            mp = ROOT / 'merged' / 'person' / f'{eid}.json'
            tier = d.get('等级') or '重要'
            name = d.get('显示名') or eid
            if mp.exists():
                try:
                    m = json.loads(mp.read_text(encoding='utf-8'))
                    tier = m.get('等级') or tier
                    name = m.get('显示名') or name
                except Exception:
                    pass
            if ed.get('等级'):
                tier = ed['等级']
            for fname in PERSON_FIELDS:
                fobj = (d.get('字段草稿') or {}).get(fname)
                if fobj is None:
                    continue
                draft_val = fobj.get('草稿')
                draft_val = '' if draft_val is None else str(draft_val)
                st = rev.get(fname) or '待审'
                cur = custom.get(fname)
                cites = []
                for c in fobj.get('出处') or []:
                    cites.append(f"{c.get('回目', '')}：{c.get('原文引句', '')}".strip('：'))
                evidence = '\n'.join(cites) if cites else (fobj.get('备注') or '演义原文未载')
                manual_conflict = st == '待审' and cur not in (None, '')
                items.append({
                    'key': f'person/{eid}/{fname}', 'type': 'person', 'id': eid, 'name': name, 'tier': tier,
                    'field': fname, 'draft': draft_val, 'evidence': evidence, 'status': st,
                    'adopted': cur, 'manual_conflict': manual_conflict,
                    'hash': _hash(fname, draft_val), 'empty_draft': not draft_val.strip(),
                })
    for mp in sorted((ROOT / 'merged' / 'place').glob('*.json')):
        try:
            m = json.loads(mp.read_text(encoding='utf-8'))
        except Exception:
            continue
        eid = m.get('id')
        if not eid:
            continue
        ed, _ = _load_edit('place', eid)
        rev = ed.get('草稿审核') or {}
        custom = ed.get('自定义字段') or {}
        st = rev.get(PLACE_FIELD) or '待审'
        conf = m.get('坐标可信度') or 'none'
        manual_geo = any(custom.get(k) not in (None, '') for k in ('纬度', '经度', '今地名', '所属州', '坐标可信度'))
        orig_conf = rev.get(PLACE_FIELD + '原可信度')
        if st == '待审':
            if conf not in ('low', 'medium'):
                continue
        elif orig_conf not in ('low', 'medium') and not orig_conf:
            continue
        coord = m.get('坐标') or {}
        lat, lng = coord.get('lat'), coord.get('lng')
        if st == '待审' and (lat is None or lng is None):
            continue
        if st != '待审' and (lat is None or lng is None):
            # 驳回后不绘点，草稿内容改用人工层记录的坐标（若有）
            lat, lng = custom.get('纬度'), custom.get('经度')
        yy = (m.get('分书资料') or {}).get('yanyi') or {}
        stat = yy.get('统计') or {}
        base_conf = orig_conf or conf
        ev_lines = [f"坐标可信度：{CONF_LABEL.get(base_conf, base_conf)}",
                    f"地点类型：{yy.get('地点类型') or '—'}",
                    f"上级地点：{yy.get('上级地点') or '—'}",
                    f"出场章数：{stat.get('出场章数', 0)}"]
        if stat.get('首次出场'):
            ev_lines.append(f"首次出场：{(stat.get('首次出场') or {}).get('回目', '')}")
        # 草稿内容 = AI 层给出的坐标。已审核的地点 merged 中是人工值，需回到 base 取 AI 值以便指纹稳定。
        ai_lat, ai_lng, ai_modern, ai_zhou = lat, lng, m.get('今地名'), m.get('所属州')
        if st != '待审' or manual_geo:
            bp = ROOT / 'base' / 'yanyi' / 'place' / f'{eid}.json'
            if bp.exists():
                b = json.loads(bp.read_text(encoding='utf-8'))
                bc = b.get('坐标') or {}
                if bc:
                    ai_lat, ai_lng = bc.get('lat'), bc.get('lng')
                ai_modern = b.get('今地名') or ai_modern
                ai_zhou = b.get('所属州') or ai_zhou
        draft_text = place_text(ai_lat, ai_lng, ai_modern, ai_zhou)
        tier = '低可信' if base_conf == 'low' else ('中可信' if base_conf == 'medium' else CONF_LABEL.get(base_conf, base_conf))
        items.append({
            'key': f'place/{eid}/{PLACE_FIELD}', 'type': 'place', 'id': eid, 'name': m.get('显示名') or eid,
            'tier': tier, 'field': PLACE_FIELD, 'draft': draft_text, 'evidence': '\n'.join(ev_lines),
            'status': st, 'adopted': None,
            'manual_conflict': st == '待审' and manual_geo,
            'hash': _hash(PLACE_FIELD, _fmt_num(ai_lat), _fmt_num(ai_lng), ai_modern or '', ai_zhou or '', base_conf),
            'empty_draft': False, 'conf': base_conf,
            'geo': {'lat': ai_lat, 'lng': ai_lng, 'modern': ai_modern, 'zhou': ai_zhou},
        })
    sgz_pf = ROOT / 'review' / 'sanguozhi_pending.json'
    if sgz_pf.exists():
        for it in json.loads(sgz_pf.read_text(encoding='utf-8')):
            eid = it['id']
            ed, _ = _load_edit('person', eid)
            rev = ed.get('草稿审核') or {}
            st = rev.get(SGZ_PENDING_FIELD) or (ed.get('三国志审核') if ed.get('三国志审核') in REVIEWED else '待审')
            draft_val = it.get('reason') or '待确认是否收录'
            ev = '出现卷：' + ('、'.join(it.get('chapters') or []) or '未知')
            items.append({
                'key': f'person/{eid}/{SGZ_PENDING_FIELD}', 'type': 'person', 'id': eid, 'name': it['name'],
                'tier': '三国志待核', 'field': SGZ_PENDING_FIELD, 'draft': draft_val, 'evidence': ev,
                'status': st, 'adopted': ed.get('三国志审核'), 'manual_conflict': False,
                'hash': _hash(SGZ_PENDING_FIELD, it['name'], draft_val), 'empty_draft': False,
            })
    items.sort(key=lambda x: (0 if x['type'] == 'person' else 1, TIER_ORDER.get(x['tier'], 9), x['id'],
                              PERSON_FIELDS.index(x['field']) if x['field'] in PERSON_FIELDS else 9))
    return items


def _as_list(v):
    if v is None or v == '' or v == []:
        return []
    if isinstance(v, str):
        return [x.strip() for x in re.split(r'[,，]', v) if x.strip()]
    return [str(x).strip() for x in v if str(x).strip()]


def filter_items(items: list[dict], flt: dict | None) -> list[dict]:
    flt = flt or {}
    types = {LABEL_TYPE.get(t, t) for t in _as_list(flt.get('type'))}
    fields = set(_as_list(flt.get('field')))
    tiers = set(_as_list(flt.get('tier')))
    status = flt.get('status') or '待审'
    out = []
    for it in items:
        if types and it['type'] not in types:
            continue
        if fields and it['field'] not in fields:
            continue
        if tiers and it['tier'] not in tiers:
            continue
        if status == '待审' and it['status'] != '待审':
            continue
        if status == '已审' and it['status'] == '待审':
            continue
        if status in REVIEWED and it['status'] != status:
            continue
        out.append(it)
    return out


def xlsx_available() -> bool:
    try:
        import openpyxl  # noqa
        return True
    except Exception:
        return False


def summary() -> dict:
    items = collect_items()
    cats = {}
    for it in items:
        c = cats.setdefault(it['type'], {'total': 0, 'pending': 0, 'reviewed': 0, 'manual_conflict': 0, 'empty_draft': 0})
        c['total'] += 1
        if it['status'] == '待审':
            c['pending'] += 1
            if it['manual_conflict']:
                c['manual_conflict'] += 1
            if it['empty_draft']:
                c['empty_draft'] += 1
        else:
            c['reviewed'] += 1
    fields, tiers = {}, {}
    for it in items:
        if it['status'] == '待审':
            fields[it['field']] = fields.get(it['field'], 0) + 1
            tiers[it['tier']] = tiers.get(it['tier'], 0) + 1
    return {'categories': cats, 'pending_by_field': fields, 'pending_by_tier': tiers,
            'pending': sum(1 for it in items if it['status'] == '待审'),
            'xlsx': xlsx_available(), 'last_batch': last_undoable()}


# ---------------------------------------------------------------- 导出

INSTRUCTIONS = [
    ('《三国全书 V2》待审内容核对表 · 填写说明', ''),
    ('', ''),
    ('一、这张表是什么', '每一行是一条待审核的内容。「人物」行是 AI 起草的 字 / 籍贯 / 人物小传；「地点」行是坐标可信度为低或中的地点坐标（字段为「地理坐标」）。'),
    ('二、只需要填这几列', '「审核结果」「修改后内容」「审核人」「备注」。其他列请不要改动，尤其是最后两列「稳定键」「草稿指纹」（默认隐藏，导入时用来准确对应每一条，并检查草稿在导出后有没有被改过）。'),
    ('三、审核结果怎么填', '从下拉框选择：通过 / 修改 / 驳回。留空表示这条暂不处理，导入时会跳过。'),
    ('　通过', '人物：采用「AI草稿内容」原文。地点：确认当前坐标、今地名、所属州无误，坐标可信度改为「高」。'),
    ('　修改', '在「修改后内容」里写出正确内容，导入后以你写的内容为准。地点请按下面格式分行写：\n纬度：34.1234\n经度：113.5678\n今地名：河南省…\n所属州：豫州\n（也可以只写「34.1234, 113.5678」，今地名、所属州不写则沿用当前值。）'),
    ('　驳回', '人物：这条内容不采用，网站上不展示。地点：这个坐标不可靠，坐标可信度改为「无」，地图上不绘点。'),
    ('四、AI草稿内容为空的行', '表示演义原文没有记载（常见于 字 / 籍贯）。可以留空跳过，或选「修改」补写，或选「驳回」确认不展示。'),
    ('五、多人分工', '可以把表复制几份分给不同的人，或按字段、等级拆开。填好的表逐个导入编辑台即可；同一条如果已被别人审过，后导入的不会覆盖，结果不同时会列为冲突请你决定。'),
    ('六、交回方式', '保存为 .xlsx（或 CSV UTF-8）后，在编辑台「待审草稿」页点「导入核对结果」，先看预览再确认写入。'),
]


def _display_status(it: dict) -> str:
    if it['manual_conflict']:
        return '待审（已有人工填写值）'
    if it['status'] == '待审' and it['empty_draft']:
        return '待审（草稿为空）'
    return it['status']


def _row_values(r: dict) -> list:
    return [r['id'], r['name'], TYPE_LABEL[r['type']], r['tier'], r['field'], r['draft'], r['evidence'],
            _display_status(r), '', '', '', '', r['key'], r['hash']]


def build_xlsx(rows: list[dict]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = '待审内容'
    head_fill = PatternFill('solid', fgColor='7A2E2E')
    fill_fill = PatternFill('solid', fgColor='FBF1DC')
    key_fill = PatternFill('solid', fgColor='EFEAE0')
    thin = Side(style='thin', color='D8CCB8')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ws.append(COLUMNS)
    for i, _ in enumerate(COLUMNS, 1):
        c = ws.cell(row=1, column=i)
        c.font = Font(bold=True, color='FFFFFF', name='Microsoft YaHei')
        c.fill = head_fill
        c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        c.border = border
        ws.column_dimensions[get_column_letter(i)].width = WIDTHS[i - 1]
    ws.row_dimensions[1].height = 24
    for r in rows:
        ws.append(_row_values(r))
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        for c in row:
            c.alignment = Alignment(vertical='top', wrap_text=True)
            c.border = border
            c.font = Font(name='Microsoft YaHei', size=10.5)
            if c.column in (9, 10, 11, 12):
                c.fill = fill_fill
            elif c.column in (13, 14):
                c.fill = key_fill
                c.font = Font(name='Consolas', size=9, color='8A7B68')
            if isinstance(c.value, str) and c.value[:1] in ('=', '+', '-', '@'):
                c.data_type = 's'
    ws.freeze_panes = 'C2'
    last_col = get_column_letter(len(COLUMNS))
    ws.auto_filter.ref = f'A1:{last_col}{max(ws.max_row, 1)}'
    n = max(ws.max_row, 2) + 200
    dv = DataValidation(type='list', formula1='"通过,修改,驳回"', allow_blank=True,
                        showErrorMessage=True, errorTitle='审核结果', error='请选择：通过 / 修改 / 驳回，或留空')
    dv.promptTitle = '审核结果'
    dv.prompt = '通过 / 修改 / 驳回，留空表示暂不处理'
    dv.showInputMessage = True
    ws.add_data_validation(dv)
    dv.add(f'I2:I{n}')
    ws.column_dimensions['M'].hidden = True
    ws.column_dimensions['N'].hidden = True

    info = wb.create_sheet('说明')
    info.column_dimensions['A'].width = 22
    info.column_dimensions['B'].width = 100
    for a, b in INSTRUCTIONS:
        info.append([a, b])
    info['A1'].font = Font(bold=True, size=14, color='7A2E2E', name='Microsoft YaHei')
    for row in info.iter_rows(min_row=3):
        row[0].font = Font(bold=True, name='Microsoft YaHei')
        for c in row:
            c.alignment = Alignment(vertical='top', wrap_text=True)
    info.append([])
    info.append(['导出时间', datetime.now().strftime('%Y-%m-%d %H:%M')])
    info.append(['本次导出条数', len(rows)])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(COLUMNS)
    for r in rows:
        w.writerow(_row_values(r))
    return ('\ufeff' + buf.getvalue()).encode('utf-8')


def export(flt: dict | None, fmt: str = 'xlsx'):
    rows = filter_items(collect_items(), flt)
    stamp = datetime.now().strftime('%Y%m%d_%H%M')
    if fmt == 'csv' or not xlsx_available():
        return build_csv(rows), f'待审核对表_{stamp}.csv', 'text/csv; charset=utf-8', len(rows)
    return (build_xlsx(rows), f'待审核对表_{stamp}.xlsx',
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', len(rows))


# ---------------------------------------------------------------- 读取导入文件

def _cell_str(v) -> str:
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def read_table(data: bytes, filename: str) -> list[dict]:
    name = (filename or '').lower()
    if name.endswith('.xls'):
        raise ValueError('不支持旧版 .xls，请在 Excel 中另存为 .xlsx 或 CSV UTF-8。')
    if name.endswith(('.xlsx', '.xlsm')) or (not name.endswith(('.csv', '.txt')) and data[:2] == b'PK'):
        if not xlsx_available():
            raise ValueError('无法读取 .xlsx（缺少 openpyxl）。请在 Excel 中另存为「CSV UTF-8」后再导入。')
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb['待审内容'] if '待审内容' in wb.sheetnames else wb.worksheets[0]
        table = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
    else:
        text = None
        for enc in ('utf-8-sig', 'gb18030', 'utf-16'):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError('无法识别 CSV 文件编码，请另存为 CSV UTF-8。')
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t')
        except csv.Error:
            dialect = csv.excel
        table = list(csv.reader(io.StringIO(text), dialect))
    header_idx = None
    for i, row in enumerate(table[:20]):
        vals = [_cell_str(x) for x in row]
        if '审核结果' in vals and ('稳定键' in vals or '编号' in vals):
            header_idx = i
            break
    if header_idx is None:
        raise ValueError('没有找到表头（需包含「审核结果」列）。请使用编辑台导出的核对表。')
    header = [_cell_str(x) for x in table[header_idx]]
    idx = {h: i for i, h in enumerate(header) if h}
    out = []
    for n, row in enumerate(table[header_idx + 1:], start=header_idx + 2):
        vals = [_cell_str(x) for x in row]
        if not any(vals):
            continue
        rec = {h: (vals[i] if i < len(vals) else '') for h, i in idx.items()}
        rec['_row'] = n
        out.append(rec)
    return out


# ---------------------------------------------------------------- 导入预览

def _key_of(rec: dict) -> str:
    k = (rec.get('稳定键') or '').strip()
    if k:
        return k
    eid = (rec.get('编号') or '').strip()
    field = (rec.get('字段') or '').strip()
    t = LABEL_TYPE.get((rec.get('类型') or '').strip())
    if not t:
        t = 'place' if field == PLACE_FIELD else 'person'
    return f'{t}/{eid}/{field}' if eid and field else ''


def _same_as_current(it: dict, entry: dict) -> bool:
    a = entry['action']
    st = it['status']
    if it['manual_conflict'] and st == '待审':
        return False
    if a == 'approve':
        return st == '已通过'
    if a == 'reject':
        return st == '已驳回'
    if a == 'modify' and st == '已修改':
        ed, _ = _load_edit(it['type'], it['id'])
        c = ed.get('自定义字段') or {}
        if it['type'] == 'person':
            return str(c.get(it['field']) or '').strip() == entry['value'].strip()
        p = entry.get('parsed') or {}
        try:
            same = round(float(c.get('纬度')), 4) == p['lat'] and round(float(c.get('经度')), 4) == p['lng']
        except (TypeError, ValueError, KeyError):
            return False
        if p.get('modern') and (c.get('今地名') or '') != p['modern']:
            same = False
        if p.get('zhou') and (c.get('所属州') or '') != p['zhou']:
            same = False
        return same
    return False


def plan_import(records: list[dict], override: bool = False) -> dict:
    items = {it['key']: it for it in collect_items()}
    seen = {}
    plan = []
    for rec in records:
        res_raw = (rec.get('审核结果') or '').strip()
        key = _key_of(rec)
        entry = {'row': rec.get('_row'), 'key': key, 'result': res_raw,
                 'value': rec.get('修改后内容') or '', 'reviewer': rec.get('审核人') or '', 'note': rec.get('备注') or ''}
        if not res_raw:
            entry['outcome'] = 'blank'
            plan.append(entry)
            continue
        action = RESULT_MAP.get(res_raw)
        it = items.get(key)
        if it:
            entry.update(id=it['id'], name=it['name'], type=it['type'], field=it['field'], tier=it['tier'],
                         draft=it['draft'], status=it['status'])
        else:
            entry.update(id=rec.get('编号') or '', name=rec.get('名称') or '', field=rec.get('字段') or '')
        if not action:
            entry.update(outcome='invalid', reason=f'审核结果「{res_raw}」无法识别（只能填 通过 / 修改 / 驳回）')
            plan.append(entry)
            continue
        entry['action'] = action
        if not it:
            entry.update(outcome='unknown', reason='找不到对应的待审项（稳定键无效或该条已不在待审范围）')
            plan.append(entry)
            continue
        if key in seen:
            prev = seen[key]
            same = prev.get('action') == action and (action != 'modify' or prev.get('value', '').strip() == entry['value'].strip())
            if same:
                entry.update(outcome='duplicate', reason=f'与第 {prev["row"]} 行重复，结果相同，只处理一次')
            else:
                entry.update(outcome='disagree', reason=f'与第 {prev["row"]} 行对同一条给出了不同结果，相关行都跳过')
                if prev.get('outcome') in ('apply', 'override', 'duplicate', 'same', 'reviewed'):
                    prev.update(outcome='disagree', reason=f'与第 {entry["row"]} 行对同一条给出了不同结果，相关行都跳过')
            plan.append(entry)
            continue
        seen[key] = entry
        h = (rec.get('草稿指纹') or '').strip()
        if h and it['status'] == '待审' and h != it['hash']:
            entry.update(outcome='changed', reason='导出之后这条草稿（或坐标）已被更新，请重新导出核对')
            plan.append(entry)
            continue
        if action == 'approve' and it['empty_draft']:
            entry.update(outcome='invalid', reason='AI 草稿为空，不能「通过」；如需补写请选「修改」，确认不展示请选「驳回」')
            plan.append(entry)
            continue
        if action == 'modify':
            if not entry['value'].strip():
                entry.update(outcome='empty_modify', reason='选了「修改」但「修改后内容」为空')
                plan.append(entry)
                continue
            if it['type'] == 'place':
                parsed, err = parse_place_text(entry['value'])
                if err:
                    entry.update(outcome='invalid', reason=err)
                    plan.append(entry)
                    continue
                entry['parsed'] = parsed
        if it['status'] in REVIEWED or it['manual_conflict']:
            cur_desc = it['status'] if it['status'] in REVIEWED else '待审但已有人工填写值'
            if _same_as_current(it, entry):
                entry.update(outcome='same', reason=f'此前已处理（{cur_desc}），结果相同，无需重复写入')
            elif override:
                entry.update(outcome='override', reason=f'此前已处理（{cur_desc}），已勾选覆盖，将改为本次结果')
            else:
                entry.update(outcome='reviewed', reason=f'此前已处理（{cur_desc}），与本次结果不同，已跳过；如确认以本次为准请勾选「覆盖已审核」')
            plan.append(entry)
            continue
        entry['outcome'] = 'apply'
        plan.append(entry)
    bad = {e['key'] for e in plan if e['outcome'] == 'disagree'}
    for e in plan:
        if e['key'] in bad and e['outcome'] in ('apply', 'override', 'duplicate', 'same', 'reviewed'):
            e.update(outcome='disagree', reason='同一条在表中出现多次且结果不同，相关行都跳过')
    counts = {}
    for e in plan:
        counts[e['outcome']] = counts.get(e['outcome'], 0) + 1
    by_action = {}
    for e in plan:
        if e['outcome'] in ('apply', 'override'):
            by_action[e['action']] = by_action.get(e['action'], 0) + 1
    return {'rows': plan, 'counts': counts, 'apply_by_action': by_action,
            'will_apply': sum(1 for e in plan if e['outcome'] in ('apply', 'override')), 'override': override}


# ---------------------------------------------------------------- 写入、备份、撤销

def _apply_person(ed: dict, field: str, action: str, draft: str, value: str):
    ed.setdefault('草稿审核', {})
    ed.setdefault('自定义字段', {})
    if action == 'approve':
        ed['自定义字段'][field] = draft
        ed['草稿审核'][field] = '已通过'
    elif action == 'modify':
        ed['自定义字段'][field] = value.strip() or None
        ed['草稿审核'][field] = '已修改'
    elif action == 'reject':
        ed['自定义字段'][field] = None
        ed['草稿审核'][field] = '已驳回'


def _apply_place(ed: dict, it: dict, action: str, parsed: dict | None):
    ed.setdefault('草稿审核', {})
    c = ed.setdefault('自定义字段', {})
    g = it.get('geo') or {}
    if it.get('conf'):
        ed['草稿审核'][PLACE_FIELD + '原可信度'] = it['conf']
    if action == 'approve':
        c['纬度'] = round(float(g['lat']), 4)
        c['经度'] = round(float(g['lng']), 4)
        if g.get('modern'):
            c['今地名'] = g['modern']
        if g.get('zhou'):
            c['所属州'] = g['zhou']
        c['坐标可信度'] = 'high'
        ed['草稿审核'][PLACE_FIELD] = '已通过'
    elif action == 'modify':
        c['纬度'] = parsed['lat']
        c['经度'] = parsed['lng']
        c['今地名'] = parsed['modern'] or g.get('modern') or None
        c['所属州'] = parsed['zhou'] or g.get('zhou') or None
        c['坐标可信度'] = 'high'
        ed['草稿审核'][PLACE_FIELD] = '已修改'
    elif action == 'reject':
        c['坐标可信度'] = 'none'
        ed['草稿审核'][PLACE_FIELD] = '已驳回'


def _sha(p: Path) -> str | None:
    return hashlib.sha1(p.read_bytes()).hexdigest() if p.exists() else None


def _backup_dir_new() -> Path:
    base = ROOT / 'backups'
    base.mkdir(exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    d = base / stamp
    i = 2
    while d.exists():
        d = base / f'{stamp}-{i}'
        i += 1
    d.mkdir(parents=True)
    return d


def _write_batch(changes: list[tuple], op_name: str, detail: str) -> dict:
    """changes: [(etype, eid, mutate_fn)]。先完整备份并写清单，再逐个原子写入。"""
    if not changes:
        return {'changed_files': 0, 'backup': None}
    bdir = _backup_dir_new()
    manifest = {'操作': op_name, '说明': detail, '时间': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                '文件': [], '已撤销': False, '状态': '准备中'}
    prepared = []
    for etype, eid, fn in changes:
        p = _edit_path(etype, eid)
        existed = p.exists()
        before = p.read_bytes() if existed else None
        ed, _ = _load_edit(etype, eid)
        fn(ed)
        prepared.append((p, existed, before, _dump_edit(ed)))
    for p, existed, before, _ in prepared:
        rel = p.relative_to(ROOT).as_posix()
        if existed:
            dst = bdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(before)
        manifest['文件'].append({'路径': rel, '原先存在': existed,
                               '写入前指纹': hashlib.sha1(before).hexdigest() if existed else None})
    (bdir / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')
    try:
        for p, existed, before, text in prepared:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix('.yaml.tmp')
            tmp.write_text(text, encoding='utf-8', newline='\n')
            tmp.replace(p)
    except Exception:
        for f in manifest['文件']:
            p = ROOT / f['路径']
            if f['原先存在']:
                atomic_copy(bdir / f['路径'], p)
            elif p.exists():
                p.unlink()
        manifest['状态'] = '写入失败已还原'
        manifest['已撤销'] = True
        (bdir / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')
        raise
    for f in manifest['文件']:
        f['写入后指纹'] = _sha(ROOT / f['路径'])
    manifest['状态'] = '已完成'
    (bdir / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')
    return {'changed_files': len(prepared), 'backup': bdir.name}


def _log(line: str):
    p = ROOT / 'review' / '批量操作日志.md'
    p.parent.mkdir(exist_ok=True)
    if not p.exists():
        p.write_text('# 批量操作日志\n\n记录编辑台的导入核对结果、一键通过与撤销操作。每次批量写入前的备份位于 backups/时间戳/ 目录。\n\n', encoding='utf-8', newline='\n')
    with p.open('a', encoding='utf-8', newline='\n') as f:
        f.write(line.rstrip() + '\n')


def _group_changes(entries: list[dict], items: dict) -> list[tuple]:
    by_ent = {}
    for e in entries:
        it = items[e['key']]
        by_ent.setdefault((it['type'], it['id']), []).append((it, e))
    changes = []
    for (etype, eid), lst in by_ent.items():
        def make(lst=lst, etype=etype):
            def fn(ed):
                for it, e in lst:
                    if etype == 'person':
                        _apply_person(ed, it['field'], e['action'], it['draft'], e.get('value', ''))
                    else:
                        _apply_place(ed, it, e['action'], e.get('parsed'))
                    meta = ed.setdefault('批量审核记录', {})
                    rec = {k: v for k, v in {
                        '审核人': e.get('reviewer') or None, '备注': e.get('note') or None,
                        '来源': e.get('source') or None, '时间': datetime.now().strftime('%Y-%m-%d %H:%M')}.items() if v}
                    if rec:
                        meta[it['field']] = rec
                    if not meta:
                        ed.pop('批量审核记录', None)
            return fn
        changes.append((etype, eid, make()))
    return changes


def apply_import(records: list[dict], override: bool, filename: str) -> dict:
    plan = plan_import(records, override)
    items = {it['key']: it for it in collect_items()}
    todo = [e for e in plan['rows'] if e['outcome'] in ('apply', 'override')]
    for e in todo:
        e['source'] = f'导入 {filename}' if filename else '导入核对表'
    res = _write_batch(_group_changes(todo, items), '导入核对结果', f'{filename}；共写入 {len(todo)} 条')
    c = plan['counts']
    skipped = len(plan['rows']) - len(todo) - c.get('blank', 0)
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    _log(f"- {now} 导入核对结果「{filename}」：写入 {len(todo)} 条"
         f"（通过 {plan['apply_by_action'].get('approve', 0)}、修改 {plan['apply_by_action'].get('modify', 0)}、驳回 {plan['apply_by_action'].get('reject', 0)}"
         f"{'，含覆盖已审核 ' + str(c.get('override')) + ' 条' if c.get('override') else ''}），"
         f"留空跳过 {c.get('blank', 0)} 行，其他跳过 {skipped} 行；备份 backups/{res['backup'] or '—'}。")
    plan['backup'] = res['backup']
    plan['applied'] = len(todo)
    plan['affected'] = sorted({(items[e['key']]['type'], items[e['key']]['id']) for e in todo})
    return plan


def _count_by(rows, k):
    out = {}
    for r in rows:
        out[r[k]] = out.get(r[k], 0) + 1
    return out


def _one_click_rows(flt, include_manual):
    rows = filter_items(collect_items(), {**(flt or {}), 'status': '待审'})
    eligible = [r for r in rows if not r['empty_draft'] and (include_manual or not r['manual_conflict'])]
    return rows, eligible


def one_click_count(flt: dict | None, include_manual: bool = False) -> dict:
    rows, eligible = _one_click_rows(flt, include_manual)
    return {'matched': len(rows), 'eligible': len(eligible),
            'empty_draft': sum(1 for r in rows if r['empty_draft']),
            'manual_conflict': sum(1 for r in rows if r['manual_conflict'] and not r['empty_draft']),
            'by_field': _count_by(eligible, 'field'), 'by_tier': _count_by(eligible, 'tier')}


def one_click_apply(flt: dict | None, include_manual: bool = False) -> dict:
    items = {it['key']: it for it in collect_items()}
    _, eligible = _one_click_rows(flt, include_manual)
    todo = [{'key': r['key'], 'action': 'approve', 'source': '一键通过'} for r in eligible]
    scope = '、'.join(f'{k}={v}' for k, v in (flt or {}).items() if v and k != 'status') or '全部待审'
    res = _write_batch(_group_changes(todo, items), '一键通过', f'范围：{scope}；共通过 {len(todo)} 条')
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    _log(f"- {now} 一键通过（范围：{scope}）：通过 {len(todo)} 条；备份 backups/{res['backup'] or '—'}。")
    return {'applied': len(todo), 'backup': res['backup'],
            'affected': sorted({(items[e['key']]['type'], items[e['key']]['id']) for e in todo})}


def _batches() -> list[Path]:
    b = ROOT / 'backups'
    if not b.exists():
        return []
    return sorted([d for d in b.iterdir() if d.is_dir() and (d / 'manifest.json').exists()], key=lambda d: d.name)


def last_undoable() -> dict | None:
    for d in reversed(_batches()):
        try:
            m = json.loads((d / 'manifest.json').read_text(encoding='utf-8'))
        except Exception:
            continue
        if not m.get('已撤销'):
            return {'backup': d.name, '操作': m.get('操作'), '说明': m.get('说明'), '时间': m.get('时间'),
                    '文件数': len(m.get('文件') or [])}
    return None


def undo_last(force: bool = False) -> dict:
    target = None
    for d in reversed(_batches()):
        try:
            m = json.loads((d / 'manifest.json').read_text(encoding='utf-8'))
        except Exception:
            continue
        if not m.get('已撤销'):
            target = (d, m)
            break
    if not target:
        return {'ok': False, 'error': '没有可以撤销的批量操作。'}
    d, m = target
    changed_after = [f['路径'] for f in m.get('文件') or [] if _sha(ROOT / f['路径']) != f.get('写入后指纹')]
    if changed_after and not force:
        return {'ok': False, 'needs_force': True, 'changed_after': changed_after,
                'error': f'批量操作之后，有 {len(changed_after)} 个文件又被修改过。撤销会把这些后来的修改一并还原。'}
    for f in m.get('文件') or []:
        p = ROOT / f['路径']
        if f.get('原先存在'):
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix('.yaml.tmp')
            shutil.copy2(d / f['路径'], tmp)
            tmp.replace(p)
        elif p.exists():
            p.unlink()
    m['已撤销'] = True
    m['撤销时间'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    (d / 'manifest.json').write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    _log(f"- {now} 撤销批量操作「{m.get('操作')}」（{m.get('时间')}）：还原 {len(m.get('文件') or [])} 个文件"
         f"{'（含批量操作之后又修改过的文件）' if changed_after else ''}。")
    affected = []
    for f in m.get('文件') or []:
        parts = f['路径'].split('/')
        if parts[0] == 'media' and parts[1] == 'avatars':
            affected.append(('person', Path(parts[2]).stem))
        else:
            affected.append((parts[1], Path(parts[2]).stem))
    if m.get('操作') == '批量上传头像':
        import avatar_batch
        avatar_batch.write_log(f"- {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} 撤销 {m.get('时间')} 的批量上传头像"
                               f"（backups/{d.name}）：还原 {len(m.get('文件') or [])} 个文件。")
    return {'ok': True, 'backup': d.name, '操作': m.get('操作'), 'restored': len(m.get('文件') or []),
            'affected': sorted(set(affected))}
