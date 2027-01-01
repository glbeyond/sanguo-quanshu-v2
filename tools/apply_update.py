#!/usr/bin/env python3
"""安全应用三国全书 V2 更新包（绝不覆盖 edits/ 与 media/）：
1. edits_new/ -> edits/：仅复制本地尚不存在的文件。
2. drafts_new/ -> drafts/：仅复制本地尚不存在的草稿文件。
3. drafts_update/ -> drafts/：按字段审核状态安全替换「人物小传」草稿：
   - 若 edits/<type>/<ID>.yaml 中该词条的「草稿审核.人物小传」不存在或仍为「待审」，仅替换 drafts/ 中的「人物小传」草稿（不动 字 / 籍贯 草稿）；
   - 若已「已通过 / 已修改 / 已驳回」，跳过不覆盖，并列出跳过名单，100% 保护你的审核决定。
4. 同名拆分决定 edits_new/splits.yaml -> edits/splits.yaml：本地没有时直接复制；本地已有时只补入本地尚未记录的拆分组（按原编号判断），已有的组保持本地内容不变。
5. drafts_update/ 中的 字 / 籍贯 草稿：仅当该字段审核状态仍为「待审」（或尚无审核记录）时替换；已审核的字段跳过并列出。
6. 自动运行 tools/build.py 重建网站。
7. 删除清单 delete_manifest.txt（增量更新包）：逐行列出需要删除的相对路径。只允许删除程序文件、base/、registry/、review/ 下的文件；
   edits/、media/、drafts/ 以及 merged/、site/ 下的文件一律不删（merged/、site/ 由构建自动清理），不合规则的路径跳过并列出。
8. 增量更新包：merged/ 与 site/ 不随包发送，由第 6 步构建重新生成。
9. update_manifest.json：列出当前更新包中的 drafts_new/、drafts_update/、edits_new/ 文件。应用前先清理这些目录中不在清单里的旧文件；下一个更新包应用时再清理本次留下的暂存文件。
"""
import hashlib, json, shutil, sys
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import build as builder

def copy_if_absent(src_root: Path, dst_root: Path):
    copied = skipped = 0
    if src_root.exists():
        for src in sorted(src_root.rglob('*.yaml')):
            rel = src.relative_to(src_root)
            dst = dst_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                skipped += 1
            else:
                shutil.copy2(src, dst)
                copied += 1
    return copied, skipped

REVIEWED = ('已通过', '已修改', '已驳回')

def apply_drafts_update(upd_root: Path):
    """返回 (更新的草稿文件数, 跳过说明列表, 逐字段更新计数)。"""
    updated, skipped_reviewed = 0, []
    field_updates = {'人物小传': 0, '字': 0, '籍贯': 0}
    if not upd_root.exists():
        return updated, skipped_reviewed, field_updates
    for src in sorted(upd_root.rglob('*.yaml')):
        rel = src.relative_to(upd_root)
        etype = rel.parts[0] if len(rel.parts) >= 2 else 'person'
        eid = src.stem
        dst = ROOT / 'drafts' / rel
        ed_path = ROOT / 'edits' / etype / f'{eid}.yaml'

        new_d = yaml.safe_load(src.read_text(encoding='utf-8')) or {}
        name = new_d.get('显示名', eid)
        new_fields = new_d.get('字段草稿') or {}

        review = {}
        if ed_path.exists():
            ed = yaml.safe_load(ed_path.read_text(encoding='utf-8')) or {}
            review = ed.get('草稿审核') or {}

        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists():
            shutil.copy2(src, dst)
            updated += 1
            for f in field_updates:
                if f in new_fields: field_updates[f] += 1
            continue

        cur_d = yaml.safe_load(dst.read_text(encoding='utf-8')) or {}
        cur_d.setdefault('字段草稿', {})
        changed = False
        bio_status = review.get('人物小传') or '待审'
        if new_fields.get('人物小传') is not None:
            if bio_status in REVIEWED:
                skipped_reviewed.append(f"{eid} {name} 人物小传（{bio_status}）")
            else:
                cur_d['字段草稿']['人物小传'] = new_fields['人物小传']
                field_updates['人物小传'] += 1
                changed = True
        for f in ('字', '籍贯'):
            if f not in new_fields:
                continue
            st = review.get(f) or '待审'
            if st in REVIEWED:
                skipped_reviewed.append(f"{eid} {name} {f}（{st}）")
                continue
            if cur_d['字段草稿'].get(f) != new_fields[f]:
                cur_d['字段草稿'][f] = new_fields[f]
                field_updates[f] += 1
                changed = True
        if changed:
            if new_d.get('显示名'):
                cur_d['显示名'] = new_d['显示名']
            if new_d.get('等级'):
                cur_d['等级'] = new_d['等级']
            dst.write_text(yaml.safe_dump(cur_d, allow_unicode=True, sort_keys=False, width=400), encoding='utf-8', newline='\n')
            updated += 1
    return updated, skipped_reviewed, field_updates

def apply_splits(src: Path, dst: Path):
    """拆分决定文件：不存在则复制；已存在则只补入本地没有的拆分组。返回说明文字。"""
    if not src.exists():
        return None
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists():
        shutil.copy2(src, dst)
        return '同名拆分决定：已新增 edits/splits.yaml。'
    new_doc = yaml.safe_load(src.read_text(encoding='utf-8')) or {}
    cur_doc = yaml.safe_load(dst.read_text(encoding='utf-8')) or {}
    cur_groups = cur_doc.get('人物拆分') or []
    have = {g.get('原编号') for g in cur_groups}
    added, kept = [], []
    for g in new_doc.get('人物拆分') or []:
        if g.get('原编号') in have:
            kept.append(f"{g.get('原编号')} {g.get('原名')}")
        else:
            cur_groups.append(g)
            added.append(f"{g.get('原编号')} {g.get('原名')}")
    if added:
        cur_doc['人物拆分'] = cur_groups
        dst.write_text(yaml.safe_dump(cur_doc, allow_unicode=True, sort_keys=False, width=400), encoding='utf-8', newline='\n')
    msg = f"同名拆分决定：edits/splits.yaml 已存在，补入 {len(added)} 组" + (f"（{'、'.join(added)}）" if added else '') + '。'
    if kept:
        msg += f" 本地已有 {len(kept)} 组，保持不变：" + '、'.join(kept) + '。'
    return msg

PROTECTED_TOP = ('edits', 'media', 'drafts', 'merged', 'site', '.git')

def apply_deletions(manifest: Path):
    """按 delete_manifest.txt 删除文件。返回 (已删除, 本地已不存在, 跳过)。"""
    deleted, absent, skipped = [], [], []
    if not manifest.exists():
        return deleted, absent, skipped
    root = ROOT.resolve()
    for line in manifest.read_text(encoding='utf-8-sig').splitlines():
        rel = line.strip().replace('\\', '/')
        if not rel or rel.startswith('#'):
            continue
        parts = [x for x in rel.split('/') if x not in ('', '.')]
        if not parts or '..' in parts or rel.startswith('/') or ':' in parts[0] or parts[0] in PROTECTED_TOP:
            skipped.append(rel)
            continue
        target = (root / Path(*parts)).resolve()
        if root not in target.parents:
            skipped.append(rel)
            continue
        if target.is_file():
            target.unlink()
            deleted.append(rel)
        else:
            absent.append(rel)
    return deleted, absent, skipped

STAGING = ('edits_new', 'drafts_new', 'drafts_update')
PACKAGE_MANIFEST = 'update_manifest.json'

def prepare_current_package():
    """只保留当前更新包清单中的增量文件，清掉以前更新包遗留的草稿和人工层增量文件。
    先校验清单，任何文件缺失或内容不符时停止，不改动文件。"""
    mp = ROOT / PACKAGE_MANIFEST
    if not mp.exists():
        return None
    doc = json.loads(mp.read_text(encoding='utf-8-sig'))
    files = doc.get('增量文件')
    if not isinstance(files, dict):
        raise SystemExit('更新包清单格式错误：缺少“增量文件”。')
    root = ROOT.resolve()
    for name in STAGING:
        d = ROOT / name
        if d.is_symlink():
            raise SystemExit(f'{name} 是符号链接，已停止更新。')
    listed = set()
    for rel, digest in files.items():
        parts = rel.split('/')
        if len(parts) < 2 or parts[0] not in STAGING or any(x in ('', '.', '..') for x in parts) or '\\' in rel or ':' in rel:
            raise SystemExit(f'更新包清单含不合法路径：{rel}')
        f = ROOT / Path(*parts)
        if f.is_symlink() or root not in f.resolve().parents or not f.is_file():
            raise SystemExit(f'当前更新包缺少文件：{rel}')
        if hashlib.sha256(f.read_bytes()).hexdigest() != digest:
            raise SystemExit(f'当前更新包文件内容与清单不符：{rel}')
        listed.add(rel)
    removed = 0
    for name in STAGING:
        d = ROOT / name
        if not d.exists():
            continue
        for f in sorted(d.rglob('*'), key=lambda x: len(x.parts), reverse=True):
            rel = f.relative_to(ROOT).as_posix()
            if f.is_dir() and not f.is_symlink():
                if not any(f.iterdir()):
                    f.rmdir()
            elif rel not in listed:
                f.unlink()
                removed += 1
        if not any(d.iterdir()):
            d.rmdir()
    print(f"当前更新包 {doc.get('更新包', '')}：增量文件 {len(listed)} 个；已清理以前更新包遗留的文件 {removed} 个。")
    return doc


def merge_registry_deltas():
    """将 registry/*_delta.yaml 按 id 安全合并进 registry/entities.yaml。
    绝不覆盖已有的 yanyi 等书籍记录；若同一 id 的 type 或已有同书 ai_name 发生真正冲突，则报错中止。"""
    reg_path = ROOT / 'registry' / 'entities.yaml'
    deltas = sorted((ROOT / 'registry').glob('*_delta.yaml'))
    if not deltas or not reg_path.exists():
        return None
    reg = yaml.safe_load(reg_path.read_text(encoding='utf-8')) or {}
    entities = reg.setdefault('entities', [])
    by_id = {e['id']: e for e in entities}
    added = updated = unchanged = 0
    for dp in deltas:
        doc = yaml.safe_load(dp.read_text(encoding='utf-8')) or {}
        bcode = doc.get('book') or 'sanguozhi'
        for item in doc.get('entities') or []:
            eid = item['id']
            etype = item['type']
            bdata = item.get(bcode) or {}
            if eid in by_id:
                cur = by_id[eid]
                if cur.get('type') != etype:
                    raise SystemExit(f'注册表合并冲突：{eid} 本地类型为 {cur.get("type")}，更新包为 {etype}，已中止。')
                cur.setdefault('books', {})
                old_b = cur['books'].get(bcode) or {}
                if old_b.get('状态') not in (None, '未导入') and old_b.get('ai_name') and old_b.get('ai_name') != bdata.get('ai_name'):
                    raise SystemExit(f'注册表合并冲突：{eid} 的 {bcode} 已有不同条目「{old_b.get("ai_name")}」vs「{bdata.get("ai_name")}」，已中止。')
                if old_b == bdata:
                    unchanged += 1
                else:
                    cur['books'][bcode] = bdata
                    updated += 1
            else:
                new_e = {
                    'id': eid,
                    'type': etype,
                    'books': {
                        'yanyi': {'状态': '未导入', 'ai_name': None, 'ai_aliases': []},
                        bcode: bdata,
                    },
                }
                entities.append(new_e)
                by_id[eid] = new_e
                added += 1
    if added or updated:
        reg_path.write_text(
            yaml.safe_dump(reg, allow_unicode=True, sort_keys=False, width=120).replace('\r\n', '\n'),
            encoding='utf-8', newline='\n'
        )
    return f'注册表增量合并：新增 {added} 条，补充关联 {updated} 条，无变化 {unchanged} 条。'

def main():
    package = prepare_current_package()
    reg_msg = merge_registry_deltas()
    if reg_msg:
        print(reg_msg)
    split_msg = apply_splits(ROOT / 'edits_new' / 'splits.yaml', ROOT / 'edits' / 'splits.yaml')
    ec, es = copy_if_absent(ROOT / 'edits_new', ROOT / 'edits')
    dc, ds = copy_if_absent(ROOT / 'drafts_new', ROOT / 'drafts')
    du, dskip, fu = apply_drafts_update(ROOT / 'drafts_update')
    xdel, xabs, xskip = apply_deletions(ROOT / 'delete_manifest.txt')
    if ec or es:
        print(f"人工层增量导入：新增 {ec}，跳过已存在 {es}。")
    if dc or ds:
        print(f"草稿层增量导入：新增 {dc}，跳过已存在 {ds}。")
    if split_msg:
        print(split_msg)
    if du or dskip:
        print(f"草稿更新：已更新 {du} 个草稿文件（人物小传 {fu['人物小传']}、字 {fu['字']}、籍贯 {fu['籍贯']}，均只替换仍为待审的字段），跳过已审核 {len(dskip)} 项。")
        if dskip:
            print("  已跳过（保留你的审核决定）：" + "、".join(dskip))
    if xdel or xabs or xskip:
        print(f"删除清单：已删除 {len(xdel)} 个文件，本地已不存在 {len(xabs)} 个，跳过 {len(xskip)} 个。")
        if xskip:
            print("  跳过（受保护或不合法的路径）：" + "、".join(xskip))
    res = builder.build()
    print("建站完成：", res)

if __name__ == '__main__':
    main()
