#!/usr/bin/env python3
"""将地点、器物、势力的常识性重复合并写入人工层（edits/<type>/<ID>.yaml），
不触碰 edits/person/；并把新增清理条目追加到 review/cleanup_review.{md,csv,xlsx}。
"""
import csv, json
from pathlib import Path
import yaml
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment

ROOT = Path(__file__).resolve().parent.parent
BOOK = 'yanyi'

PLACE_MERGES = [
    ('许都', ['许昌'], '许昌', '同一城市不同叫法：东汉迁都许县后称许都/许昌'),
    ('白帝城', ['白帝'], '白帝城', '同一地点简称与全称'),
    ('当阳县', ['当阳'], '当阳', '同一地点带县后缀与简称'),
    ('柴桑', ['柴桑郡'], '柴桑', '同一地点带郡后缀与简称'),
    ('巨鹿郡', ['巨鹿'], '巨鹿郡', '同一地点带郡后缀与简称'),
    ('沛国谯郡', ['沛国谯', '沛国谯县'], '沛国谯郡', '同一地点不同行政后缀'),
    ('南安', ['南安郡', '南安城'], '南安', '同一地点不同后缀'),
    ('天水', ['天水郡'], '天水', '同一地点带郡后缀与简称'),
    ('零陵', ['零陵城'], '零陵', '同一地点带城后缀与简称'),
    ('永安', ['永安城'], '永安', '同一地点带城后缀与简称'),
    ('北海', ['北海郡'], '北海', '同一地点带郡后缀与简称'),
    ('永昌', ['永昌郡'], '永昌', '同一地点带郡后缀与简称'),
    ('泰山', ['泰山郡'], '泰山', '同一地点带郡后缀与简称'),
    ('冀州', ['冀州城'], '冀州', '同一地点带城后缀与简称'),
]

FACTION_MERGES = [
    ('曹魏', ['曹操军', '曹军', '曹操集团', '曹操势力', '魏国', '大魏'], '曹魏', '同一曹操/曹魏阵营在不同回的多种称呼'),
    ('蜀汉', ['刘备军', '蜀军', '玄德军'], '蜀汉', '同一刘备/蜀汉阵营在不同回的多种称呼'),
    ('东汉朝廷', ['汉朝廷', '汉朝'], '东汉朝廷', '同一东汉朝廷的不同称呼'),
    ('袁绍军', ['袁氏'], '袁绍军', '同一袁绍/袁谭/袁尚阵营（第33–34回“袁氏”即袁尚、袁谭、辛评）'),
    ('袁术军', ['仲氏'], '袁术军', '同一袁术阵营（第18回袁术称帝建号仲氏）'),
]

ITEM_MERGES = [
    ('青龙偃月刀', ['青龙刀'], '青龙偃月刀', '同一兵器简称与全称（关羽佩刀）'),
    ('丈八蛇矛', ['丈八点钢矛'], '丈八蛇矛', '同一兵器不同写法（张飞佩矛）'),
    ('赤兔马', ['赤兔'], '赤兔马', '同一坐骑简称与全称'),
    ('传国玉玺', ['玉玺'], '传国玉玺', '同一宝物简称与全称'),
    ('画戟', ['方天戟'], '方天画戟', '同一兵器（吕布方天画戟）'),
    ('双铁戟', ['两枝铁戟'], '双铁戟', '同一兵器（典韦双铁戟）'),
]

TYPE_LABELS = {'place': '地点', 'faction': '势力', 'item': '器物'}

def main():
    reg = yaml.safe_load((ROOT / 'registry' / 'entities.yaml').read_text(encoding='utf-8'))
    by_type_name = {'place': {}, 'faction': {}, 'item': {}}
    for e in reg['entities']:
        t = e['type']
        if t in by_type_name:
            nm = e['books'][BOOK]['ai_name']
            by_type_name[t][nm] = e

    def load_base(etype, eid):
        return json.loads((ROOT / 'base' / BOOK / etype / f'{eid}.json').read_text(encoding='utf-8'))

    def ch_summary(base):
        st = base.get('stats', {})
        chs = st.get('出场回目', [])
        if len(chs) <= 4:
            return '、'.join(chs)
        return f"{st['首次出场']['回目']}–{st['最后出场']['回目']}（共 {st['出场章数']} 回）"

    all_records = {'place': [], 'faction': [], 'item': []}
    for etype, specs in [('place', PLACE_MERGES), ('faction', FACTION_MERGES), ('item', ITEM_MERGES)]:
        ed_dir = ROOT / 'edits' / etype
        ed_dir.mkdir(parents=True, exist_ok=True)
        for main_nm, src_nms, display_nm, reason in specs:
            if main_nm not in by_type_name[etype]:
                continue
            main_id = by_type_name[etype][main_nm]['id']
            main_base = load_base(etype, main_id)
            ed_path = ed_dir / f'{main_id}.yaml'
            ed = yaml.safe_load(ed_path.read_text(encoding='utf-8')) if ed_path.exists() else {
                'id': main_id,
                'type': etype,
                '显示名': display_nm,
                '合并来源': [],
                '分书修改': {BOOK: {'修改AI字段': {}, '别名处理': {'补充': [], '删除': []}, '自定义字段': {}}},
                '自定义字段': {'图片': None, '简介': None, **({'今地名': None} if etype == 'place' else {})},
            }
            ed['显示名'] = display_nm
            existing_src = {m['id'] for m in ed.get('合并来源') or []}
            for snm in src_nms:
                if snm not in by_type_name[etype]:
                    continue
                sid = by_type_name[etype][snm]['id']
                sbase = load_base(etype, sid)
                ev = f"主条：{main_nm}（{ch_summary(main_base)}）；并入：{snm}（{ch_summary(sbase)}）"
                if sid not in existing_src:
                    ed['合并来源'].append({
                        'id': sid, '原AI名': snm, '原因': reason, '回目依据': ch_summary(sbase),
                    })
                    existing_src.add(sid)
                all_records[etype].append({
                    '类型': TYPE_LABELS[etype],
                    '目标编号': main_id, '目标显示名': display_nm,
                    '被合并编号': sid, '被合并原名': snm,
                    '原因': reason, '回目依据': ev,
                })
            ed_path.write_text(yaml.safe_dump(ed, allow_unicode=True, sort_keys=False, width=200), encoding='utf-8', newline='\n')

    # Update review/cleanup_review.md (idempotently replace/append section 六)
    md_path = ROOT / 'review' / 'cleanup_review.md'
    md_txt = md_path.read_text(encoding='utf-8')
    marker = '## 六、非人物条目合并（地点 / 势力 / 器物）'
    if marker in md_txt:
        md_txt = md_txt[:md_txt.index(marker)].rstrip()
    extra_md = ['', marker, '']
    for etype, label in [('place', '地点合并'), ('faction', '势力合并'), ('item', '器物合并')]:
        recs = all_records[etype]
        extra_md += [
            f'### {label}（共 {len(recs)} 条）',
            '| 目标编号 | 显示名 | 被合并编号 | 被合并原名 | 原因 | 回目依据 |',
            '|---|---|---|---|---|---|',
        ]
        for r in recs:
            extra_md.append(f"| {r['目标编号']} | {r['目标显示名']} | {r['被合并编号']} | {r['被合并原名']} | {r['原因']} | {r['回目依据']} |")
        extra_md.append('')
    md_path.write_text(md_txt + '\n' + '\n'.join(extra_md), encoding='utf-8', newline='\n')

    # Append to review/cleanup_review.csv (avoid duplicating if re-run)
    csv_path = ROOT / 'review' / 'cleanup_review.csv'
    existing_rows = list(csv.reader(csv_path.open('r', encoding='utf-8-sig')))
    kept_rows = [r for r in existing_rows if not (r and r[0] in ('地点合并', '势力合并', '器物合并'))]
    for etype in ('place', 'faction', 'item'):
        for r in all_records[etype]:
            kept_rows.append([
                r['类型'] + '合并', '合并条目', r['目标编号'], r['目标显示名'],
                f"{r['被合并编号']} {r['被合并原名']}", '重复条目', r['原因'], r['回目依据'],
            ])
    with csv_path.open('w', encoding='utf-8-sig', newline='\n') as f:
        csv.writer(f, lineterminator='\n').writerows(kept_rows)

    # Update review/cleanup_review.xlsx (add sheets + update 总览)
    xlsx_path = ROOT / 'review' / 'cleanup_review.xlsx'
    wb = openpyxl.load_workbook(xlsx_path)
    hdr_font = Font(bold=True, color='FFFFFF')
    hdr_fill = PatternFill('solid', fgColor='7A2E2E')
    def style_ws(ws, widths):
        ws.freeze_panes = 'A2'
        for cell in ws[1]:
            cell.font = hdr_font; cell.fill = hdr_fill; cell.alignment = Alignment(vertical='center')
        for idx, w in enumerate(widths, 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = w

    ws0 = wb['总览']
    # remove previous non-person summary rows if re-run
    while ws0.max_row > 9:
        ws0.delete_rows(ws0.max_row)
    ws0.append(['地点合并吸收条数', len(all_records['place'])])
    ws0.append(['势力合并吸收条数', len(all_records['faction'])])
    ws0.append(['器物合并吸收条数', len(all_records['item'])])

    for etype, sheet_name in [('place', '地点合并'), ('faction', '势力合并'), ('item', '器物合并')]:
        if sheet_name in wb.sheetnames:
            del wb[sheet_name]
        ws = wb.create_sheet(sheet_name)
        ws.append(['目标编号', '显示名', '被合并编号', '被合并原名', '原因', '回目依据'])
        for r in all_records[etype]:
            ws.append([r['目标编号'], r['目标显示名'], r['被合并编号'], r['被合并原名'], r['原因'], r['回目依据']])
        style_ws(ws, [12, 16, 12, 16, 44, 52])
    wb.save(xlsx_path)

    for etype in ('place', 'faction', 'item'):
        print(f"  {TYPE_LABELS[etype]} merges: {len(all_records[etype])}")

if __name__ == '__main__':
    main()
