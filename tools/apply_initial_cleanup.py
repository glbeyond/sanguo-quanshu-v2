#!/usr/bin/env python3
"""将常识性清理决策写入人工层（edits/person/Pxxxx.yaml），并导出复核清单（MD / CSV / XLSX）。
所有清理都在人工层记录，可审阅、可在编辑器中一键撤销或修改，不隐藏在代码里。
"""
import csv, json, sqlite3
from pathlib import Path
import yaml
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment

ROOT = Path(__file__).resolve().parent.parent
BOOK = 'yanyi'
DB_PATH = Path('/workspace/sanguo2/work/data.db')

# 1. 人物合并计划：(主条目AI名, 被合并AI名列表, 合并后显示名, 原因)
MERGE_SPECS = [
    ('陈留王协', ['皇子协', '汉献帝'], '汉献帝', '同一人物不同时期称呼：第二回封皇子协为陈留王，第四回立陈留王协为帝，第七十九回称汉献帝'),
    ('单福', ['元直'], '徐庶', '同一人物：第三十五回化名单福、字元直，第三十六回自揭本名徐庶'),
    ('诸葛亮', ['诸葛丞相'], '诸葛亮', '同一人物：第八十三回“诸葛丞相”另起一条，其别名即为孔明'),
    ('诸葛瑾', ['诸葛子瑜'], '诸葛瑾', '同一人物：诸葛瑾字子瑜，第六十七回“诸葛子瑜”单独成条'),
    ('费祎', ['费文伟'], '费祎', '同一人物：费祎字文伟，第104–107回“费文伟”单独成条，别名含费祎'),
    ('刘禅', ['阿斗太子'], '刘禅', '同一人物：刘禅小字阿斗，第八十三回“阿斗太子”单独成条'),
    ('糜夫人', ['麋夫人'], '糜夫人', '异体字拆成两人：第十五回作“麋夫人”，第二十二至四十一回作“糜夫人”'),
]

# 2. 单独显示名修正：(AI名, 新显示名, 原因)
RENAME_SPECS = [
    ('万安隐者', '孟节', '第八十九回自陈乃孟获之兄孟节，AI 以隐号为主名'),
    ('八纳洞主', '木鹿大王', '第九十回原文主名为木鹿大王，AI 误选了“八纳洞主”作主名'),
    ('朵思', '朵思大王', '第八十九、九十回原文作“朵思大王”，AI 截短为“朵思”'),
]

# 3. 应从固定别名中删除的泛称 / 官职 / 多人共用称号 / 地名 / 势力名 / 歧义单字
GENERIC_TITLE_ALIASES = {
    '主公': '泛称（多人共用：刘备、曹操、孙权等），绝不作固定别名；同时撤销 AI Reader 中“主公→孙权”的全局覆盖',
    '明公': '泛称（多人共用：曹操、刘备、袁绍等），不作固定别名',
    '君侯': '泛称（多人共用：关羽、孙权、曹彰等），不作固定别名',
    '使君': '泛称（州牧/刺史尊称），不作固定别名',
    '大都督': '官职泛称（多人共用：周瑜、司马懿、曹真、杜预等），不作固定别名',
    '都督': '官职泛称（多人共用：周瑜、司马懿、曹真、夏侯楙等），不作固定别名',
    '副都督': '官职泛称（多人共用：程普、郭淮），不作固定别名',
    '太傅': '官职泛称（多人共用：袁隗、司马懿、诸葛恪），不作固定别名',
    '司徒': '官职泛称（多人共用：王允、钟会），不作固定别名',
    '相国': '官职泛称（多人共用：董卓、华歆），不作固定别名',
    '国舅': '外戚泛称（多人共用：董承、带来洞主），不作固定别名',
    '谏议大夫': '官职泛称（多人共用：王连、贾逵），不作固定别名',
    '中郎将': '官职泛称，不作固定别名',
    '御史大夫': '官职泛称，不作固定别名',
    '帝': '泛称（多人共用：少帝、汉献帝、刘禅），不作固定别名',
    '汉帝': '泛称（多个汉帝共用），不作固定别名',
    '魏主': '泛称（多人共用：曹丕、曹睿、曹芳、曹髦），不作固定别名',
    '吴主': '泛称（多人共用：孙权、孙亮、孙休），不作固定别名',
    '蜀主': '泛称（多人共用：刘备、刘禅），不作固定别名',
    '魏王': '爵位泛称（多人共用：曹操、曹丕），不作固定别名',
    '晋王': '爵位泛称（多人共用：司马昭、司马炎），不作固定别名',
    '燕王': '爵位泛称（多人共用：公孙渊、曹宇），不作固定别名',
    '陈留王': '爵位泛称（多人共用：刘协、曹璜/曹奂），不作固定别名',
    '蛮王': '泛称（多人共用：孟获、沙摩柯），不作固定别名',
    '文皇帝': '谥号泛称（多人共用：曹丕、孙和），不作固定别名',
    '皇太后': '泛称，不作固定别名',
    '郡主': '泛称，不作固定别名',
    '后': '单字泛称，不作固定别名',
    '老贼': '贬称泛称，不作固定别名',
    '小主人': '泛称，不作固定别名',
}
NON_PERSON_ALIASES = {
    ('刘备', '豫州'): '地名误作人名别名（“豫州”为州名，非个人专属别名）',
    ('袁术', '仲氏'): '势力/国号名误作个人别名',
}
AMBIGUOUS_SINGLE_CHAR = {
    '渊': '多人共用单字名（夏侯渊、公孙渊、胡渊），容易误匹配',
    '昭': '多人共用单字名（司马昭、张昭），容易误匹配',
    '皓': '多人共用单字名（孙皓、黄皓），容易误匹配',
    '睿': '单字名歧义（曹睿本名，且被 AI 误标到曹丕名下）',
}
SHARED_ZI_NOTE = {
    '公明': '徐晃、管辂同字公明；各自保留在人物别名内，但不作全局唯一跳转',
    '奉孝': '郭嘉、刘理（第七十七回）同字奉孝；各自保留，不作全局唯一跳转',
    '子远': '许攸、孙峻同字子远；各自保留，不作全局唯一跳转',
    '正礼': '刘繇、丁仪同字正礼；各自保留，不作全局唯一跳转',
    '彦材': '傅干、张茂同字彦材；各自保留，不作全局唯一跳转',
}

def load_edit(eid: str, default_name: str) -> dict:
    p = ROOT / 'edits' / 'person' / f'{eid}.yaml'
    if p.exists():
        return yaml.safe_load(p.read_text(encoding='utf-8'))
    return {
        'id': eid,
        '显示名': default_name,
        '合并来源': [],
        '分书修改': {
            BOOK: {
                '修改AI字段': {},
                '别名处理': {'补充': [], '删除': []},
                '自定义字段': {},
            }
        },
        '自定义字段': {'头像': None, '字': None, '籍贯': None, '人物小传': None},
    }

def save_edit(eid: str, data: dict):
    p = ROOT / 'edits' / 'person' / f'{eid}.yaml'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=200), encoding='utf-8', newline='\n')

def main():
    reg = yaml.safe_load((ROOT / 'registry' / 'entities.yaml').read_text(encoding='utf-8'))
    by_name = {}
    by_id = {}
    for e in reg['entities']:
        if e['type'] == 'person':
            by_id[e['id']] = e
            nm = e['books'][BOOK]['ai_name']
            by_name[nm] = e

    def load_base(eid: str) -> dict:
        return json.loads((ROOT / 'base' / BOOK / 'person' / f'{eid}.json').read_text(encoding='utf-8'))

    def ch_summary(base: dict) -> str:
        st = base['stats']
        chs = st.get('出场回目', [])
        if len(chs) <= 4:
            return '、'.join(chs)
        return f"{st['首次出场']['回目']}–{st['最后出场']['回目']}（共 {st['出场章数']} 回）"

    edits_dir = ROOT / 'edits' / 'person'
    edits_dir.mkdir(parents=True, exist_ok=True)
    for old_f in edits_dir.glob('*.yaml'):
        old_f.unlink()

    merge_records = []
    rename_records = []
    alias_del_records = []
    absorbed_to_target = {}

    for main_nm, src_nms, new_display, reason in MERGE_SPECS:
        main_e = by_name[main_nm]
        main_id = main_e['id']
        main_base = load_base(main_id)
        ed = load_edit(main_id, new_display)
        ed['显示名'] = new_display
        for snm in src_nms:
            se = by_name[snm]
            sid = se['id']
            sbase = load_base(sid)
            ev = f"主条：{main_nm}（{ch_summary(main_base)}）；并入：{snm}（{ch_summary(sbase)}）"
            ed['合并来源'].append({
                'id': sid,
                '原AI名': snm,
                '原因': reason,
                '回目依据': ch_summary(sbase),
            })
            absorbed_to_target[sid] = main_id
            merge_records.append({
                '操作': '合并人物',
                '目标编号': main_id,
                '目标显示名': new_display,
                '涉及编号': sid,
                '涉及原名': snm,
                '原因': reason,
                '回目依据': ev,
            })
        if new_display != main_nm:
            rename_records.append({
                '操作': '合并并改显示名',
                '目标编号': main_id,
                '目标显示名': new_display,
                '涉及编号': main_id,
                '涉及原名': main_nm,
                '原因': f'以通行名“{new_display}”作为显示名（原 AI 主名为“{main_nm}”）',
                '回目依据': ch_summary(main_base),
            })
        save_edit(main_id, ed)

    for ai_nm, new_display, reason in RENAME_SPECS:
        e = by_name[ai_nm]
        eid = e['id']
        base = load_base(eid)
        ed = load_edit(eid, new_display)
        ed['显示名'] = new_display
        save_edit(eid, ed)
        rename_records.append({
            '操作': '修正显示名',
            '目标编号': eid,
            '目标显示名': new_display,
            '涉及编号': eid,
            '涉及原名': ai_nm,
            '原因': reason,
            '回目依据': ch_summary(base),
        })

    seen_del = set()
    for e in reg['entities']:
        if e['type'] != 'person':
            continue
        eid = e['id']
        base = load_base(eid)
        target_id = absorbed_to_target.get(eid, eid)
        target_name = by_id[target_id]['books'][BOOK]['ai_name']
        for aobj in base['aliases']:
            a = aobj['name']
            reason = None
            cat = None
            if a in GENERIC_TITLE_ALIASES:
                reason = GENERIC_TITLE_ALIASES[a]
                cat = '泛称/官职'
            elif (base['ai_name'], a) in NON_PERSON_ALIASES:
                reason = NON_PERSON_ALIASES[(base['ai_name'], a)]
                cat = '地名/势力名误标'
            elif a in AMBIGUOUS_SINGLE_CHAR:
                reason = AMBIGUOUS_SINGLE_CHAR[a]
                cat = '歧义单字'
            if not reason:
                continue
            if (target_id, a) in seen_del:
                continue
            seen_del.add((target_id, a))
            ed = load_edit(target_id, target_name)
            display_nm = ed.get('显示名') or target_name
            first_ref = (aobj.get('首次出现') or {}).get('回目') or '全书预扫描'
            ed['分书修改'][BOOK]['别名处理']['删除'].append({
                '别名': a,
                '类别': cat,
                '原因': reason,
                '回目依据': first_ref,
            })
            save_edit(target_id, ed)
            alias_del_records.append({
                '操作': '删除固定别名',
                '类别': cat,
                '人物编号': target_id,
                '人物显示名': display_nm,
                '删除别名': a,
                '原因': reason,
                '回目依据': first_ref,
            })

    con = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True)
    ch_map = {n: (t, txt) for n, t, txt in con.execute('select chapter_num, title, content from chapters')}
    zhugong_rows = []
    for n, fj in con.execute('select ch.chapter_num, f.fact_json from chapter_facts f join chapters ch on ch.id=f.chapter_id order by ch.chapter_num'):
        f = json.loads(fj)
        title, content = ch_map[n]
        hui_name = title.split(' ')[0]
        for ch in f.get('characters', []):
            if '主公' in ch.get('new_aliases', []):
                who = {'玄德': '刘备', '关公': '关羽'}.get(ch['name'], ch['name'])
                snippet = ''
                idx = content.find('主公')
                if idx >= 0:
                    s0 = max(0, idx - 22)
                    s1 = min(len(content), idx + 28)
                    snippet = content[s0:s1].replace('\n', ' ').strip()
                zhugong_rows.append({
                    '回目': hui_name,
                    '原AI人物': ch['name'],
                    '本回顾属人物': who,
                    '人物编号': by_name[who]['id'] if who in by_name else '',
                    '处理方式': '仅按本章语境归属该人物，不列为任何人的固定别名',
                    '原文片段': snippet,
                })
    con.close()

    rev_dir = ROOT / 'review'
    rev_dir.mkdir(parents=True, exist_ok=True)
    final_count = len([e for e in reg['entities'] if e['type'] == 'person']) - len(absorbed_to_target)

    md = [
        '# 三国全书 V2 数据清理复核清单（《三国演义》）',
        '',
        '本清单列出所有已写入人工层（edits/person/）的自动常识清理决策。每一条都可以在本地编辑器里查看、修改或撤销。',
        '',
        f'- 原始人物条目：1,209',
        f'- 合并吸收重复条目：{len(merge_records)} 条（涉及 {len(MERGE_SPECS)} 组）',
        f'- 修正显示名：{len(rename_records)} 条（含合并时改用通行名）',
        f'- 清理后最终人物数：**{final_count}**',
        f'- 删除固定别名：{len(alias_del_records)} 条（泛称/官职/地名/歧义单字）',
        '',
        '## 一、专节：“主公”处理与 AI Reader 旧覆盖复核',
        '',
        '### 1.1 AI Reader 里的 3 条旧覆盖复核',
        '| 旧覆盖 | 复核结论 | 处理方式 | 依据 |',
        '|---|---|---|---|',
        '| 主公 → 孙权 | **有误，已撤销** | 不再把“主公”全局归给孙权，也不作任何人的固定别名 | “主公”为通用尊称，在全书 67 回原文出现，且在 AI 提取的 8 处记录中分属曹操、刘备、孙权三人 |',
        '| 玄德 → 刘备 | 正确，保留 | 保留为刘备主名 | 第一回“姓刘名备，字玄德”；AI 原文 75 回均作“玄德” |',
        '| 关公 → 关羽 | 正确，保留 | 保留为关羽主名 | 关羽 57 回出场，“关公”为常用尊称，无歧义 |',
        '',
        '### 1.2 “主公”在结构化数据中的 8 处出场及本回语境归属',
        '| 回目 | 本回归属人物 | 编号 | 处理方式 | 原文片段 |',
        '|---|---|---|---|---|',
    ]
    for zr in zhugong_rows:
        md.append(f"| {zr['回目']} | {zr['本回顾属人物']} | {zr['人物编号']} | {zr['处理方式']} | {zr['原文片段']} |")

    md += [
        '',
        f'## 二、人物合并（共 {len(merge_records)} 条并入 {len(MERGE_SPECS)} 人）',
        '| 目标编号 | 显示名 | 被合并编号 | 被合并原名 | 原因 | 回目依据 |',
        '|---|---|---|---|---|---|',
    ]
    for m in merge_records:
        md.append(f"| {m['目标编号']} | {m['目标显示名']} | {m['涉及编号']} | {m['涉及原名']} | {m['原因']} | {m['回目依据']} |")

    md += [
        '',
        '## 三、显示名修正',
        '| 编号 | 原 AI 名 | 修正后显示名 | 原因 | 回目依据 |',
        '|---|---|---|---|---|',
    ]
    for rn in rename_records:
        md.append(f"| {rn['目标编号']} | {rn['涉及原名']} | {rn['目标显示名']} | {rn['原因']} | {rn['回目依据']} |")

    md += [
        '',
        f'## 四、固定别名删除（共 {len(alias_del_records)} 条）',
        '| 人物编号 | 人物 | 删除别名 | 类别 | 原因 | 首次出现回目 |',
        '|---|---|---|---|---|---|',
    ]
    for ad in sorted(alias_del_records, key=lambda x: (x['删除别名'] != '主公', x['类别'], x['删除别名'], x['人物编号'])):
        md.append(f"| {ad['人物编号']} | {ad['人物显示名']} | {ad['删除别名']} | {ad['类别']} | {ad['原因']} | {ad['回目依据']} |")

    md += [
        '',
        '## 五、历史真实重字（保留别名、不作全局唯一跳转）',
        '| 表字 | 说明 |',
        '|---|---|',
    ]
    for z, note in SHARED_ZI_NOTE.items():
        md.append(f'| {z} | {note} |')

    (rev_dir / 'cleanup_review.md').write_text('\n'.join(md) + '\n', encoding='utf-8', newline='\n')

    with (rev_dir / 'cleanup_review.csv').open('w', encoding='utf-8-sig', newline='\n') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['分节', '操作', '人物编号', '人物显示名', '涉及对象/别名', '类别', '原因', '回目/原文依据'])
        w.writerow(['主公与旧覆盖', '撤销旧覆盖', '—', '孙权', '主公→孙权', '泛称误合并', '主公为多人共用尊称，不应全局归给孙权', '全书 67 回出现，AI 提取 8 处分属曹操/刘备/孙权'])
        w.writerow(['主公与旧覆盖', '保留旧覆盖', 'P0001', '刘备', '玄德→刘备', '正确合并', '刘备字玄德，AI 原文 75 回均作玄德', '第一回“姓刘名备，字玄德”'])
        w.writerow(['主公与旧覆盖', '保留旧覆盖', 'P0002', '关羽', '关公→关羽', '正确合并', '关公为关羽常用尊称，无歧义', '关羽出场 57 回'])
        for zr in zhugong_rows:
            w.writerow(['主公语境归属', '按回归属（不作固定别名）', zr['人物编号'], zr['本回顾属人物'], '主公', '泛称语境', zr['处理方式'], f"{zr['回目']}：{zr['原文片段']}"])
        for m in merge_records:
            w.writerow(['人物合并', m['操作'], m['目标编号'], m['目标显示名'], f"{m['涉及编号']} {m['涉及原名']}", '重复人物', m['原因'], m['回目依据']])
        for rn in rename_records:
            w.writerow(['显示名修正', rn['操作'], rn['目标编号'], rn['目标显示名'], rn['涉及原名'], '显示名优化', rn['原因'], rn['回目依据']])
        for ad in sorted(alias_del_records, key=lambda x: (x['删除别名'] != '主公', x['类别'], x['删除别名'], x['人物编号'])):
            w.writerow(['别名删除', ad['操作'], ad['人物编号'], ad['人物显示名'], ad['删除别名'], ad['类别'], ad['原因'], ad['回目依据']])

    wb = openpyxl.Workbook()
    hdr_font = Font(bold=True, color='FFFFFF')
    hdr_fill = PatternFill('solid', fgColor='7A2E2E')

    def style_sheet(ws, widths):
        ws.freeze_panes = 'A2'
        for cell in ws[1]:
            cell.font = hdr_font
            cell.fill = hdr_fill
            cell.alignment = Alignment(vertical='center')
        for idx, w in enumerate(widths, 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = w

    ws0 = wb.active
    ws0.title = '总览'
    ws0.append(['项目', '数量 / 说明'])
    ws0.append(['原始 AI 人物数', 1209])
    ws0.append(['合并吸收重复人物数', len(merge_records)])
    ws0.append(['清理后最终人物数', final_count])
    ws0.append(['显示名修正数', len(rename_records)])
    ws0.append(['固定别名删除数', len(alias_del_records)])
    ws0.append(['主公按回语境归属条数', len(zhugong_rows)])
    ws0.append(['撤销 AI Reader 旧覆盖', '1 条（主公 → 孙权）'])
    ws0.append(['保留 AI Reader 旧覆盖', '2 条（玄德 → 刘备，关公 → 关羽）'])
    style_sheet(ws0, [26, 48])

    ws1 = wb.create_sheet('主公与旧覆盖复核')
    ws1.append(['类型', '回目', '人物编号', '归属人物', '涉及别名/覆盖', '处理方式', '原文/依据'])
    ws1.append(['旧覆盖复核', '全书', '—', '孙权', '主公 → 孙权', '已撤销', '主公为通用尊称，分属曹操、刘备、孙权等人'])
    ws1.append(['旧覆盖复核', '第一回等', 'P0001', '刘备', '玄德 → 刘备', '保留', '刘备字玄德，AI 75 回均作玄德'])
    ws1.append(['旧覆盖复核', '第一回等', 'P0002', '关羽', '关公 → 关羽', '保留', '关羽 57 回，关公无歧义'])
    for zr in zhugong_rows:
        ws1.append(['主公语境归属', zr['回目'], zr['人物编号'], zr['本回顾属人物'], '主公', zr['处理方式'], zr['原文片段']])
    style_sheet(ws1, [16, 14, 10, 12, 16, 36, 52])

    ws2 = wb.create_sheet('人物合并与改名')
    ws2.append(['操作', '目标编号', '显示名', '原编号', '原 AI 名', '原因', '回目依据'])
    for m in merge_records:
        ws2.append([m['操作'], m['目标编号'], m['目标显示名'], m['涉及编号'], m['涉及原名'], m['原因'], m['回目依据']])
    for rn in rename_records:
        ws2.append([rn['操作'], rn['目标编号'], rn['目标显示名'], rn['涉及编号'], rn['涉及原名'], rn['原因'], rn['回目依据']])
    style_sheet(ws2, [16, 10, 14, 10, 14, 46, 48])

    ws3 = wb.create_sheet('别名删除')
    ws3.append(['人物编号', '人物显示名', '删除别名', '类别', '原因', '首次出现回目'])
    for ad in sorted(alias_del_records, key=lambda x: (x['删除别名'] != '主公', x['类别'], x['删除别名'], x['人物编号'])):
        ws3.append([ad['人物编号'], ad['人物显示名'], ad['删除别名'], ad['类别'], ad['原因'], ad['回目依据']])
    style_sheet(ws3, [12, 14, 14, 16, 48, 16])

    ws4 = wb.create_sheet('重字提醒')
    ws4.append(['表字', '说明'])
    for z, note in SHARED_ZI_NOTE.items():
        ws4.append([z, note])
    style_sheet(ws4, [12, 64])

    wb.save(rev_dir / 'cleanup_review.xlsx')

    print(f'Cleanup written to edits/person/ ({len(list(edits_dir.glob("*.yaml")))} YAML files)')
    print(f'  Merges: {len(merge_records)} absorbed into {len(MERGE_SPECS)} people -> final count = {final_count}')
    print(f'  Renames: {len(rename_records)}')
    print(f'  Alias removals: {len(alias_del_records)}')
    print(f'  Zhugong occurrences documented: {len(zhugong_rows)}')
    print(f'  Review files: review/cleanup_review.md, .csv, .xlsx')

if __name__ == '__main__':
    main()
