"""生成文件逐个原子替换；内容未变化时不重写。"""
import os
import shutil
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = ROOT / '.build_tmp'
_lock = threading.Lock()
_seq = 0
_tmp_ready = False


def _temp_path():
    global _seq, _tmp_ready
    with _lock:
        if not _tmp_ready:
            TMP.mkdir(parents=True, exist_ok=True)
            _tmp_ready = True
        _seq += 1
        return TMP / f'{os.getpid()}-{_seq}.tmp'


def replace(src, dst):
    import time
    for attempt in range(21):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            # Windows 上目标文件正被其他进程读取时，短暂重试。
            if os.name != 'nt' or attempt == 20:
                raise
            time.sleep(min(0.02 * (attempt + 1), 0.1))


def atomic_bytes(path, data: bytes, skip_unchanged=True, preserve_from=None):
    global _tmp_ready
    path = Path(path)
    if skip_unchanged:
        try:
            if path.read_bytes() == data:
                return
        except FileNotFoundError:
            pass
    tmp = _temp_path()
    try:
        try:
            tmp.write_bytes(data)
        except FileNotFoundError:
            TMP.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(data)
        if preserve_from is not None:
            try:
                shutil.copystat(preserve_from, tmp)
            except FileNotFoundError:
                pass
        replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def atomic_text(path, text: str, **kwargs):
    # 保持调用方原有的文本内容，固定以 LF 写入（与原来的 newline='\n' 一致）。
    atomic_bytes(path, text.encode('utf-8'))


def atomic_copy(src, dst):
    src = Path(src)
    atomic_bytes(dst, src.read_bytes(), preserve_from=src)


def atomic_edit_text(path, text: str):
    atomic_bytes(path, text.encode('utf-8'), skip_unchanged=True)
