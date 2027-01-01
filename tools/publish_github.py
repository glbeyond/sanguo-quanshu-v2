#!/usr/bin/env python3
"""三国全书 V2 · 编辑台「发布上线」：把本地生成的网站直接提交到 GitHub 仓库（仅用 Python 标准库，无需 git）。

流程：全量建站 -> 收集可发布文件（排除 drafts/ merged/ backups/ source/ config/ *.db 等）
-> 读取线上分支的文件树 -> 本地计算 git blob SHA1 与线上比对 -> 只上传有变化/新增的文件
-> 分批创建 tree（文本直接写入 content，base_tree 串联；二进制用 blob）-> 创建 commit -> 非强制更新分支（线上有新提交时重新比对并重试一次）。
不删除线上文件。令牌保存在 config/github_token.json，只在本机使用，绝不上传、绝不完整回传浏览器。
"""
import base64, collections, contextlib, datetime, hashlib, json, os, re, socket, ssl, threading, time
import urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = 'config'
TOKEN_FILE = 'github_token.json'
STATE_FILE = 'publish_state.json'
CACHE_FILE = 'publish_cache.json'
LOG_FILE = 'review/发布日志.md'
DEFAULTS = {'owner': 'glbeyond', 'repo': 'sanguo-quanshu-v2', 'branch': 'main'}
API_VERSION = '2022-11-28'

# 与仓库 .gitignore 及以往同步流程一致的排除规则
EXCLUDED_TOP = {'.git', '.build_tmp', 'drafts', 'merged', 'backups', 'source', 'config',
                'edits_new', 'drafts_new', 'drafts_update', '__pycache__'}
EXCLUDED_DIRS = {'__pycache__', '.git'}
EXCLUDED_NAMES = {'.DS_Store', 'Thumbs.db', 'desktop.ini', TOKEN_FILE}
EXCLUDED_SUFFIX = ('.pyc', '.pyo', '.db', '.db-shm', '.db-wal', '.sqlite', '.sqlite3')
LOCAL_ONLY = {LOG_FILE}          # 发布日志只留在本机
EXEC_DEFAULT = {'start_editor.sh'}  # 新文件的可执行位（已存在的文件沿用线上权限）

TOKEN_LINK = ('https://github.com/settings/personal-access-tokens/new?name=%E4%B8%89%E5%9B%BD%E5%85%A8%E4%B9%A6V2%E5%8F%91%E5%B8%83'
              '&description=%E4%B8%89%E5%9B%BD%E5%85%A8%E4%B9%A6V2+%E7%BC%96%E8%BE%91%E5%8F%B0%E5%8F%91%E5%B8%83%E4%B8%8A%E7%BA%BF'
              '&contents=write&pages=read&expires_in=90')


class PublishError(Exception):
    def __init__(self, message, kind='error', detail=''):
        super().__init__(message)
        self.message, self.kind, self.detail = message, kind, detail
        self.status = None
        self.info = ''


# ---------------------------------------------------------------- 配置与令牌
def _cfg_path(root: Path) -> Path:
    return root / CONFIG_DIR / TOKEN_FILE

def load_config(root: Path = None) -> dict:
    root = root or ROOT
    cfg = dict(DEFAULTS)
    p = _cfg_path(root)
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if v})
        except Exception:
            pass
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, v)
    return cfg

def _write_config(root: Path, cfg: dict):
    d = root / CONFIG_DIR
    d.mkdir(parents=True, exist_ok=True)
    p = _cfg_path(root)
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8', newline='\n')
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, p)

_NAME_RE = re.compile(r'^[A-Za-z0-9._-]+$')
_BRANCH_RE = re.compile(r'^[A-Za-z0-9._/-]+$')

def public_config(root: Path = None) -> dict:
    cfg = load_config(root)
    tok = cfg.get('token') or ''
    return {
        'has_token': bool(tok),
        'token_tail': tok[-4:] if tok else '',
        'owner': cfg['owner'], 'repo': cfg['repo'], 'branch': cfg['branch'],
        'site_url': pages_url(cfg), 'token_link': TOKEN_LINK,
        'last': load_state(root or ROOT).get('last'),
    }

def save_config(body: dict, root: Path = None) -> dict:
    root = root or ROOT
    cfg = load_config(root)
    for k in ('owner', 'repo'):
        if k in body and body[k] is not None:
            v = str(body[k]).strip()
            if not v or not _NAME_RE.match(v):
                raise PublishError(('仓库所有者' if k == 'owner' else '仓库名') + '只能包含字母、数字、点、下划线和连字符。', 'input')
            cfg[k] = v
    if 'branch' in body and body['branch'] is not None:
        v = str(body['branch']).strip()
        if not v or not _BRANCH_RE.match(v) or '..' in v or v.startswith('/') or v.endswith('/'):
            raise PublishError('分支名不合法。', 'input')
        cfg['branch'] = v
    if body.get('token') is not None and str(body.get('token')).strip():
        tok = str(body['token']).strip()
        if len(tok) < 20 or re.search(r'\s', tok):
            raise PublishError('令牌格式不对：请完整粘贴 GitHub 生成的令牌（通常以 github_pat_ 开头）。', 'input')
        cfg['token'] = tok
    _write_config(root, cfg)
    return public_config(root)

def delete_token(root: Path = None) -> dict:
    root = root or ROOT
    cfg = load_config(root)
    cfg.pop('token', None)
    _write_config(root, cfg)
    return public_config(root)

def load_state(root: Path) -> dict:
    p = root / CONFIG_DIR / STATE_FILE
    if p.exists():
        try:
            return json.loads(p.read_text(encoding='utf-8')) or {}
        except Exception:
            return {}
    return {}

def save_state(root: Path, st: dict):
    d = root / CONFIG_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / STATE_FILE).write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding='utf-8', newline='\n')

def pages_url(cfg: dict) -> str:
    return f"https://{cfg['owner'].lower()}.github.io/{cfg['repo']}/site/"


# ---------------------------------------------------------------- 文件集合与 blob SHA
# Windows 的 .bat / .cmd 保留原有换行符。
TEXT_SUFFIXES = {'.json', '.js', '.mjs', '.cjs', '.html', '.htm', '.css', '.md', '.yaml', '.yml',
                 '.txt', '.csv', '.tsv', '.svg', '.py', '.sh', '.rst', '.xml', '.toml', '.ini'}
TEXT_NAMES = {'.gitignore', '.gitattributes', '.nojekyll', '.editorconfig', 'LICENSE', 'CNAME'}
PRESERVE_SUFFIXES = {'.bat', '.cmd'}
TREE_BATCH_BYTES = 1_500_000     # 每次 create tree 请求体上限（JSON 编码后的字节数）
TREE_BATCH_FILES = 150           # 每次 create tree 最多包含的文件数
CACHE_TTL = 7 * 24 * 3600
WRITE_RATE = 70                  # 每分钟写入请求数，低于 GitHub 约 80 次的二级限制
WRITE_BURST = 5
BINARY_WORKERS = 4
RATE_RETRIES = 4

def git_blob_sha(data: bytes) -> str:
    h = hashlib.sha1()
    h.update(b'blob %d\0' % len(data))
    h.update(data)
    return h.hexdigest()

def _decode_text(data: bytes):
    if b'\0' in data:
        return None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None

def inline_text(rel: str, data: bytes):
    # 可直接放进 create tree 的文本返回字符串；二进制文件返回 None。
    name = rel.rsplit('/', 1)[-1]
    dot = name.rfind('.')
    suffix = name[dot:].lower() if dot > 0 else ''
    if suffix in TEXT_SUFFIXES or suffix in PRESERVE_SUFFIXES or name in TEXT_NAMES:
        return _decode_text(data)
    return None

def publish_bytes(rel: str, data: bytes) -> bytes:
    # 发布用内容：文本统一把 CRLF 转为 LF；.bat、.cmd 和二进制保持原样。
    if b'\r\n' not in data:
        return data
    name = rel.rsplit('/', 1)[-1]
    dot = name.rfind('.')
    suffix = name[dot:].lower() if dot > 0 else ''
    if suffix in PRESERVE_SUFFIXES:
        return data
    if (suffix in TEXT_SUFFIXES or name in TEXT_NAMES) and _decode_text(data) is not None:
        return data.replace(b'\r\n', b'\n')
    return data

class CollectedFiles(dict):
    # 收集结果；额外记录本地 CRLF 文件未转换前的 SHA，用于统计忽略的换行差异。
    def __init__(self):
        super().__init__()
        self.raw_sha = {}
        self.snapshot = None

def _json_bytes(body) -> bytes:
    return json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')

def is_excluded(rel: str) -> bool:
    parts = rel.split('/')
    if parts[0] in EXCLUDED_TOP:
        return True
    if any(x in EXCLUDED_DIRS for x in parts[:-1]):
        return True
    name = parts[-1]
    if name in EXCLUDED_NAMES or name.lower().endswith(EXCLUDED_SUFFIX):
        return True
    if name.startswith('.env') or name == 'github_token.json':
        return True
    if rel in LOCAL_ONLY:
        return True
    return False

def collect_files(root: Path = None, snapshot: bool = False) -> dict:
    """返回 {仓库相对路径: (绝对路径, blob sha, 大小)}。"""
    root = root or ROOT
    out = CollectedFiles()
    if snapshot:
        out.snapshot = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        rel_dir = '' if rel_dir == '.' else rel_dir
        keep = []
        for d in dirnames:
            rel = f'{rel_dir}/{d}' if rel_dir else d
            if (Path(dirpath) / d).is_symlink():
                continue
            if not rel_dir and d in EXCLUDED_TOP:
                continue
            if d in EXCLUDED_DIRS:
                continue
            keep.append(d)
        dirnames[:] = keep
        for fn in filenames:
            rel = f'{rel_dir}/{fn}' if rel_dir else fn
            fp = Path(dirpath) / fn
            if fp.is_symlink() or not fp.is_file() or is_excluded(rel):
                continue
            raw = fp.read_bytes()
            data = publish_bytes(rel, raw)
            out[rel] = (fp, git_blob_sha(data), len(data))
            if data != raw:
                out.raw_sha[rel] = git_blob_sha(raw)
            if snapshot:
                out.snapshot[rel] = data
    return out


# ---------------------------------------------------------------- GitHub API
def api_base() -> str:
    return os.environ.get('SANGUO_GITHUB_API', 'https://api.github.com').rstrip('/')

# ---------------------------------------------------------------- 续传缓存
class PublishCache:
    # config/publish_cache.json 已由发布排除规则保护，不会上传。
    def __init__(self, root: Path, owner: str, repo: str):
        self.path = root / CONFIG_DIR / CACHE_FILE
        self.key = f'{owner}/{repo}'.lower()
        self.lock = threading.RLock()
        self.data = {'version': 1, 'repos': {}}
        first = not self.path.exists()
        if not first:
            try:
                d = json.loads(self.path.read_text(encoding='utf-8'))
                if isinstance(d, dict) and isinstance(d.get('repos'), dict):
                    self.data = d
            except Exception:
                pass
        r = self.data['repos'].get(self.key)
        if not isinstance(r, dict):
            r = {'blobs': {}, 'trees': []}
            # 旧版本没有续传缓存：首次升级后尝试直接引用上次可能已上传的图片。
            if first and self.key == 'glbeyond/sanguo-quanshu-v2':
                r['legacy_probe'] = time.time()
            self.data['repos'][self.key] = r
        if not isinstance(r.get('blobs'), dict):
            r['blobs'] = {}
        if not isinstance(r.get('trees'), list):
            r['trees'] = []
        self.r = r
        now = time.time()
        r['blobs'] = {s: t for s, t in r['blobs'].items()
                      if isinstance(t, (int, float)) and 0 <= now - t <= CACHE_TTL}
        r['trees'] = [t for t in r['trees'] if isinstance(t, dict)
                      and isinstance(t.get('time'), (int, float)) and 0 <= now - t['time'] <= CACHE_TTL][-30:]
        self.dirty = 0
        self.last_save = 0.0

    def has(self, sha: str) -> bool:
        with self.lock:
            t = self.r['blobs'].get(sha)
            return t is not None and 0 <= time.time() - t <= CACHE_TTL

    def legacy(self) -> bool:
        with self.lock:
            t = self.r.get('legacy_probe')
            return isinstance(t, (int, float)) and 0 <= time.time() - t <= CACHE_TTL

    def finish_legacy(self):
        with self.lock:
            self.r.pop('legacy_probe', None)
            self.save()

    def add(self, shas, save=True):
        with self.lock:
            now = time.time()
            for s in shas:
                self.r['blobs'][s] = now
            self.dirty += 1
            if save:
                self.save()

    def add_existing(self, shas):
        # 不延长已有缓存的有效期；只记录之前没有的对象。
        with self.lock:
            now = time.time()
            for s in shas:
                if s not in self.r['blobs']:
                    self.r['blobs'][s] = now
            self.save()

    def remove(self, shas):
        with self.lock:
            for s in shas:
                self.r['blobs'].pop(s, None)
            self.save()

    def tree(self, sha, base):
        with self.lock:
            self.r['trees'].append({'sha': sha, 'base': base, 'time': time.time()})
            self.r['trees'] = self.r['trees'][-30:]
            self.save()

    def save(self):
        with self.lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix('.tmp')
                tmp.write_text(json.dumps(self.data, ensure_ascii=False, separators=(',', ':')) + '\n',
                               encoding='utf-8', newline='\n')
                for i in range(5):
                    try:
                        os.replace(tmp, self.path)
                        break
                    except PermissionError:
                        if i == 4:
                            raise
                        time.sleep(0.05 * (i + 1))
                self.dirty = 0
                self.last_save = time.monotonic()
            except OSError as e:
                if not getattr(self, '_warned', False):
                    self._warned = True
                    _log(f'无法保存续传记录（不影响本次发布）：{e}')


def _is_timeout(e) -> bool:
    status = getattr(e, 'status', None)
    if status is None:
        return False
    if status >= 500:
        return True
    if status in (422, 413):
        info = (getattr(e, 'info', '') or e.detail).lower()
        return status == 413 or any(x in info for x in ('timed out', 'timeout', 'too large', 'incrementally'))
    return False


def _is_missing(e) -> bool:
    status = getattr(e, 'status', None)
    if status not in (404, 409, 422) or _is_timeout(e):
        return False
    info = (getattr(e, 'info', '') or e.detail).lower()
    patterns = ('does not exist', "doesn't exist", 'not found', 'missing', 'no such',
                'could not find', 'couldn\'t find', 'unknown blob', 'unknown tree',
                'unknown object', 'is not a blob', 'is not a tree', 'invalid blob',
                'invalid tree', 'blob not', 'tree not')
    return any(p in info for p in patterns) and (
        any(p in info for p in ('blob', 'tree', 'object', 'sha', 'invalid')) or bool(re.search(r'[0-9a-f]{40}', info))
    )


def _format_eta(seconds: float) -> str:
    seconds = max(0, int(seconds + 0.999))
    if seconds < 60:
        return f'{seconds} 秒'
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f'{minutes} 分 {sec} 秒' if sec and minutes < 10 else f'{minutes + (1 if sec >= 30 else 0)} 分钟'
    hours, minutes = divmod(minutes, 60)
    return f'{hours} 小时 {minutes} 分钟'


class GitHub:
    def __init__(self, token: str, owner: str, repo: str):
        self.token, self.owner, self.repo = token, owner, repo
        self._rate_lock = threading.Lock()
        self._cooldown_until = 0.0
        self._pace_lock = threading.Lock()
        self._writes = collections.deque()
        self._next_write = 0.0
        self._binary_cond = threading.Condition()
        self._binary_active = 0
        self.binary_limit = BINARY_WORKERS
        self.write_rate = WRITE_RATE
        self.cache = None

    @contextlib.contextmanager
    def binary_slot(self):
        with self._binary_cond:
            while self._binary_active >= self.binary_limit:
                self._binary_cond.wait(timeout=0.5)
            self._binary_active += 1
        try:
            yield
        finally:
            with self._binary_cond:
                self._binary_active -= 1
                self._binary_cond.notify_all()

    def _pace(self):
        # 所有写入请求（blob、tree、commit、分支）统一限速；允许少量突发，小发布不会变慢。
        with self._pace_lock:
            while True:
                self._wait_cooldown()
                now = time.monotonic()
                while self._writes and now - self._writes[0] >= 60.0:
                    self._writes.popleft()
                with self._rate_lock:
                    rate = self.write_rate
                interval = 60.0 / rate
                wait = 0.0
                if len(self._writes) >= rate:
                    wait = max(wait, 60.0 - (now - self._writes[0]))
                tat = max(self._next_write, now)
                wait = max(wait, tat - now - (WRITE_BURST - 1) * interval)
                if wait <= 0:
                    self._writes.append(now)
                    self._next_write = tat + interval
                    return
                time.sleep(min(max(wait, 0.001), 5.0))

    def _url(self, path: str) -> str:
        return f"{api_base()}/repos/{urllib.parse.quote(self.owner)}/{urllib.parse.quote(self.repo)}{path}"

    def _wait_cooldown(self):
        while True:
            with self._rate_lock:
                remaining = self._cooldown_until - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 5))

    def _rate_delay(self, status, raw, headers, attempt):
        # 二级限流、主限流或带 Retry-After 时返回等待秒数；普通权限错误返回 None。
        if status not in (403, 429):
            return None
        try:
            payload = json.loads(raw.decode('utf-8')) if raw else {}
        except Exception:
            payload = {}
        msg = str(payload.get('message') or '') if isinstance(payload, dict) else ''
        low = msg.lower()
        retry_after = headers.get('Retry-After') if headers else None
        secondary = 'secondary rate limit' in low or 'abuse detection' in low
        primary = bool(headers and headers.get('X-RateLimit-Remaining') == '0')
        reset_delay = None
        if primary and headers.get('X-RateLimit-Reset'):
            try:
                reset_delay = max(0.0, float(headers.get('X-RateLimit-Reset')) - time.time()) + 1.0
            except (TypeError, ValueError):
                reset_delay = None
        if not secondary and not retry_after and reset_delay is None:
            if status == 429:
                if primary:
                    return None
            else:
                return None
        delay = None
        if retry_after:
            try:
                delay = max(0.0, float(retry_after))
            except (TypeError, ValueError):
                try:
                    dt = parsedate_to_datetime(retry_after)
                    delay = max(0.0, (dt - datetime.datetime.now(dt.tzinfo)).total_seconds())
                except Exception:
                    delay = None
        if delay is None and reset_delay is None:
            delay = 60.0 * (2 ** attempt)
        return max(d for d in (delay, reset_delay) if d is not None)

    def request(self, method: str, path: str, body=None, ok=(200, 201), allow=()):
        data = _json_bytes(body) if body is not None else None
        req = urllib.request.Request(self._url(path), data=data, method=method)
        req.add_header('Accept', 'application/vnd.github+json')
        req.add_header('X-GitHub-Api-Version', API_VERSION)
        req.add_header('User-Agent', 'sanguo-quanshu-v2-editor')
        if self.token:
            req.add_header('Authorization', 'Bearer ' + self.token)
        if data is not None:
            req.add_header('Content-Type', 'application/json')
        timeout = 180 if data is not None and len(data) > 1_000_000 else 60
        for rate_attempt in range(RATE_RETRIES + 1):
            last_net = None
            for attempt in range(3):
                if method in ('POST', 'PATCH', 'PUT', 'DELETE'):
                    self._pace()
                else:
                    self._wait_cooldown()
                try:
                    with urllib.request.urlopen(req, timeout=timeout) as resp:
                        raw = resp.read()
                        status = resp.status
                        headers = resp.headers
                    break
                except urllib.error.HTTPError as e:
                    raw = e.read() if hasattr(e, 'read') else b''
                    status = e.code
                    headers = e.headers
                    break
                except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, ssl.SSLError, OSError) as e:
                    last_net = e
                    time.sleep(1.5 * (attempt + 1))
            else:
                reason = getattr(last_net, 'reason', last_net)
                raise PublishError('网络连接失败：无法访问 GitHub（api.github.com）。请检查网络或代理后重试。', 'network', str(reason))

            delay = self._rate_delay(status, raw, headers, rate_attempt)
            if status in (403, 429) and delay is not None and not path.startswith('/pages/'):
                is_primary_only = bool(headers and headers.get('X-RateLimit-Remaining') == '0') and b'secondary' not in raw.lower()
                if not is_primary_only:
                    reduced = False
                    with self._binary_cond:
                        if self.binary_limit > 2:
                            self.binary_limit = 2
                            reduced = True
                        self._binary_cond.notify_all()
                    if reduced:
                        with self._rate_lock:
                            self.write_rate = min(self.write_rate, 60)
                        _log('检测到 GitHub 二级限流，二进制文件的同时上传数已降至 2 个，上传速度已放慢。')

            if status in ok and headers and headers.get('X-RateLimit-Remaining') == '0' and headers.get('X-RateLimit-Reset'):
                try:
                    reset_wait = max(0.0, float(headers.get('X-RateLimit-Reset')) - time.time()) + 1.0
                    if reset_wait <= 600:
                        with self._rate_lock:
                            self._cooldown_until = max(self._cooldown_until, time.monotonic() + reset_wait)
                except (TypeError, ValueError):
                    pass

            if delay is None or rate_attempt >= RATE_RETRIES or path.startswith('/pages/'):
                break
            # GitHub 要求等待过久（超过 10 分钟）时不再挂起编辑台，直接提示稍后再试。
            if delay > 600:
                break
            with self._rate_lock:
                self._cooldown_until = max(self._cooldown_until, time.monotonic() + delay)
            _log(f'GitHub 暂时限制了请求频率，等待 {round(delay, 1):g} 秒后自动重试（第 {rate_attempt + 1}/{RATE_RETRIES} 次）…')
        try:
            payload = json.loads(raw.decode('utf-8')) if raw else {}
        except Exception:
            payload = {}
        if status in ok or status in allow:
            return status, payload, headers
        if not isinstance(payload, dict):
            payload = {}
        err = self._error(status, payload, headers, method, path)
        err.status = status
        err.info = str(payload.get('message') or '')
        if payload.get('errors'):
            err.info += '\n' + json.dumps(payload.get('errors'), ensure_ascii=False)
            err.detail += '：' + json.dumps(payload.get('errors'), ensure_ascii=False)
        raise err

    def _error(self, status, payload, headers, method, path):
        msg = str((payload or {}).get('message') or '')
        detail = f'HTTP {status} {method} {path}' + (f'：{msg}' if msg else '')
        remaining = headers.get('X-RateLimit-Remaining') if headers else None
        if status == 401:
            return PublishError('GitHub 令牌无效或已过期。请点击「更换令牌」重新生成并保存后再发布。', 'auth', detail)
        if status in (403, 429) and (remaining == '0' or 'rate limit' in msg.lower() or (headers and headers.get('Retry-After'))):
            return PublishError('GitHub 接口调用次数暂时达到上限（限流）。请等几分钟后再发布。', 'ratelimit', detail)
        if status == 403:
            return PublishError('没有写入权限：令牌无权修改该仓库。请确认令牌的 Repository access 包含本仓库，且 Contents 权限为 Read and write。', 'perm', detail)
        if status == 404:
            return PublishError(f'找不到仓库或分支 {self.owner}/{self.repo}，或令牌没有访问该仓库的权限。请检查仓库设置和令牌的仓库访问范围。', 'notfound', detail)
        low = msg.lower()
        if status in (422, 413) and (status == 413 or any(x in low for x in ('timed out', 'timeout', 'too large', 'incrementally'))):
            return PublishError('GitHub 处理这次上传超时，可能是文件较多或内容较大。已上传的文件已记录，请稍后再次点击「发布上线」继续发布。', 'timeout', detail)
        if status == 409:
            return PublishError('GitHub 仓库当前为空或状态冲突，无法发布。', 'conflict', detail)
        if status >= 500:
            return PublishError(f'GitHub 服务器暂时出错（HTTP {status}），请稍后重试。', 'server', detail)
        return PublishError(f'GitHub 返回错误（HTTP {status}）{"：" + msg if msg else ""}', 'error', detail)

    def get_ref(self, branch):
        st, p, _ = self.request('GET', '/git/ref/heads/' + urllib.parse.quote(branch))
        return p['object']['sha']

    def get_commit(self, sha):
        st, p, _ = self.request('GET', '/git/commits/' + sha)
        return p

    def get_tree(self, tree_sha):
        """返回 ({path: (mode, sha)}, truncated)"""
        st, p, _ = self.request('GET', f'/git/trees/{tree_sha}?recursive=1')
        out = {}
        if not p.get('truncated'):
            for e in p.get('tree', []):
                if e.get('type') == 'blob':
                    out[e['path']] = (e.get('mode', '100644'), e['sha'])
            return out, False
        # 文件太多被截断：逐层读取
        def walk(sha, prefix):
            _, q, _ = self.request('GET', f'/git/trees/{sha}')
            for e in q.get('tree', []):
                path = prefix + e['path']
                if e.get('type') == 'blob':
                    out[path] = (e.get('mode', '100644'), e['sha'])
                elif e.get('type') == 'tree':
                    walk(e['sha'], path + '/')
        walk(tree_sha, '')
        return out, True

    def create_blob(self, data: bytes) -> str:
        st, p, _ = self.request('POST', '/git/blobs', {'content': base64.b64encode(data).decode('ascii'), 'encoding': 'base64'})
        return p['sha']

    def create_tree(self, base_tree, entries):
        st, p, _ = self.request('POST', '/git/trees', {'base_tree': base_tree, 'tree': entries})
        return p['sha']

    def create_commit(self, message, tree, parent):
        st, p, _ = self.request('POST', '/git/commits', {'message': message, 'tree': tree, 'parents': [parent]})
        return p['sha']

    def update_ref(self, branch, sha):
        st, p, _ = self.request('PATCH', '/git/refs/heads/' + urllib.parse.quote(branch), {'sha': sha, 'force': False}, allow=(409, 422))
        return st in (200, 201), st, p

    def pages_latest(self):
        st, p, _ = self.request('GET', '/pages/builds/latest', allow=(401, 403, 404))
        if st != 200:
            return None
        return p


# ---------------------------------------------------------------- 审核统计
BIO_FIELDS = ('人物小传', '字', '籍贯')

def approved_counts(root: Path = None) -> dict:
    root = root or ROOT
    try:
        import yaml
    except Exception:
        return {}
    counts = {f: 0 for f in BIO_FIELDS}
    d = root / 'edits' / 'person'
    if not d.exists():
        return counts
    for p in d.glob('*.yaml'):
        try:
            ed = yaml.safe_load(p.read_text(encoding='utf-8')) or {}
        except Exception:
            continue
        rev = ed.get('草稿审核') or {}
        custom = ed.get('自定义字段') or {}
        for f in BIO_FIELDS:
            st = rev.get(f)
            if st in ('已通过', '已修改') and custom.get(f):
                counts[f] += 1
    return counts


# ---------------------------------------------------------------- 发布任务
JOB_LOCK = threading.Lock()
JOB = {'running': False, 'phase': 'idle', 'message': '', 'done': 0, 'total': 0, 'log': [], 'result': None, 'started': None, 'eta': '', 'eta_seconds': None}

def job_status() -> dict:
    with JOB_LOCK:
        return json.loads(json.dumps(JOB, ensure_ascii=False))

def _set(**kw):
    with JOB_LOCK:
        JOB.update(kw)

def _log(msg):
    with JOB_LOCK:
        JOB['log'].append(datetime.datetime.now().strftime('%H:%M:%S') + '  ' + msg)
        JOB['message'] = msg

def start_publish(build_lock, builder, root: Path = None, worker=None) -> dict:
    root = root or ROOT
    cfg = load_config(root)
    if not cfg.get('token'):
        raise PublishError('还没有保存 GitHub 令牌，请先填写并保存令牌。', 'notoken')
    with JOB_LOCK:
        if JOB['running']:
            raise PublishError('正在发布中，请稍候。', 'busy')
        JOB.update(running=True, phase='start', message='准备发布…', done=0, total=0, log=[], result=None, eta='', eta_seconds=None,
                   started=datetime.datetime.now().isoformat(timespec='seconds'))
    t = threading.Thread(target=_run_job, args=(build_lock, builder, root, worker), daemon=True)
    t.start()
    return {'ok': True, 'started': True}

def _run_job(build_lock, builder, root, worker=None):
    try:
        res = publish(build_lock, builder, root, worker=worker)
    except PublishError as e:
        res = {'ok': False, 'error': e.message, 'kind': e.kind, 'detail': e.detail}
        _log('发布失败：' + e.message)
    except Exception as e:
        res = {'ok': False, 'error': f'发布失败：{e}', 'kind': 'error', 'detail': repr(e)}
        _log(res['error'])
    with JOB_LOCK:
        JOB['running'] = False
        JOB['eta'] = ''
        JOB['eta_seconds'] = None
        JOB['phase'] = 'done' if res.get('ok') else 'error'
        JOB['result'] = res

def _diff(local: dict, remote: dict):
    changed, new = [], []
    for rel, (fp, sha, size) in sorted(local.items()):
        r = remote.get(rel)
        if r is None:
            new.append(rel)
        elif r[1] != sha:
            changed.append(rel)
    return changed, new

def _ignored_newlines(local: dict, remote: dict) -> int:
    raw = getattr(local, 'raw_sha', {})
    n = 0
    for rel, original in raw.items():
        r = remote.get(rel)
        if r is not None and original != r[1] and local[rel][1] == r[1]:
            n += 1
    return n

def _mode(remote, rel):
    return remote[rel][0] if rel in remote else ('100755' if rel in EXEC_DEFAULT else '100644')

class _Publisher:
    def __init__(self, gh, local, remote, todo, base_tree, uploaded, cache):
        self.gh, self.local, self.remote, self.todo = gh, local, remote, todo
        self.original_base = base_tree
        self.tree = base_tree
        self.uploaded = uploaded
        self.cache = cache
        self.data = {}
        self.sha = {}
        self.modes = {}
        self.inline = {}
        self.reused = set()       # 未在本次上传、直接引用的 blob
        self.done_paths = set()
        self.lock = threading.RLock()
        self.pending_blobs = set()
        self.tree_requests_left = 0
        self.batch_limit = TREE_BATCH_FILES
        self.binary_total = 0
        self.binary_done = 0

        for rel in todo:
            fp, sha, size = local[rel]
            snapshot = getattr(local, 'snapshot', None)
            if snapshot is not None:
                data = snapshot[rel]
            else:
                data = publish_bytes(rel, fp.read_bytes())
            sha = git_blob_sha(data)   # 文件在比对后被改动，以当前内容为准
            mode = _mode(remote, rel)
            self.data[rel] = data
            self.sha[rel] = sha
            self.modes[rel] = mode
            self.inline[rel] = inline_text(rel, data) if mode != '120000' else None

    def ref(self, rel):
        return {'path': rel, 'mode': self.modes[rel], 'type': 'blob', 'sha': self.sha[rel]}

    def size(self, entries):
        return len(_json_bytes({'base_tree': self.original_base, 'tree': entries}))

    def batches(self, entries):
        out, cur = [], []
        overhead = self.size([])
        size = overhead
        for e in entries:
            n = len(_json_bytes(e)) + 1
            if cur and (len(cur) >= self.batch_limit or size + n > TREE_BATCH_BYTES):
                out.append(cur)
                cur = []
                size = overhead
            cur.append(e)
            size += n
        if cur:
            out.append(cur)
        return out

    def mark(self, rels):
        with self.lock:
            self.done_paths.update(rels)
            with JOB_LOCK:
                JOB['done'] = len(self.done_paths)
            self.update_eta()

    def update_eta(self):
        with self.lock:
            blob_left = len(self.pending_blobs)
            requests = blob_left + max(0, self.tree_requests_left) + 2
            seconds = requests * 60.0 / max(1, self.gh.write_rate)
            with self.gh._rate_lock:
                seconds += max(0.0, self.gh._cooldown_until - time.monotonic())
            _set(eta_seconds=int(seconds + .999),
                 eta=f'预计剩余时间：约 {_format_eta(seconds)}（图片等二进制文件剩余 {blob_left} 个，文件树剩余约 {max(0, self.tree_requests_left)} 批）')

    def upload_blob(self, rel):
        sha = self.sha[rel]
        with self.gh.binary_slot():
            blob = self.gh.create_blob(self.data[rel])
        if blob != sha:
            raise PublishError(f'上传文件校验不一致：{rel}', 'error')
        self.cache.add([sha])
        with self.lock:
            self.reused.discard(sha)
            self.pending_blobs.discard(sha)
            for p, s in self.sha.items():
                if s == sha:
                    self.uploaded[p] = sha

    def upload_many(self, rels):
        unique = {}
        for rel in rels:
            unique.setdefault(self.sha[rel], rel)
        if not unique:
            return
        stop = threading.Event()
        with self.lock:
            self.pending_blobs.update(unique)
        self.update_eta()

        def work(rel):
            if stop.is_set():
                return None
            self.upload_blob(rel)
            return self.sha[rel]

        pool = ThreadPoolExecutor(max_workers=min(BINARY_WORKERS, len(unique)))
        futures = [pool.submit(work, rel) for rel in unique.values()]
        count = 0
        try:
            for fut in as_completed(futures):
                sha = fut.result()
                if sha is None:
                    continue
                count += 1
                self.binary_done += 1
                self.mark([p for p, s in self.sha.items() if s == sha and self.inline[p] is None])
                self.update_eta()
                if count % 10 == 0 or count == len(unique):
                    _log(f'已上传二进制文件 {count}/{len(unique)}…')
        except BaseException:
            stop.set()
            pool.shutdown(wait=True, cancel_futures=True)
            raise
        else:
            pool.shutdown(wait=True)

    def recover_missing(self, batch, e) -> bool:
        reusable = {}
        for entry in batch:
            if 'sha' in entry and entry['sha'] in self.reused:
                reusable.setdefault(entry['sha'], entry['path'])
        if not reusable:
            return False
        info = (getattr(e, 'info', '') or e.detail).lower()
        identified = [s for s in reusable if s in info]
        # 如果错误指向的是基础文件树，交给外层从原始文件树重建。
        if not identified and ('tree' in info and 'blob' not in info) and (
                self.tree.lower() in info or 'base' in info or info.strip().startswith('tree')):
            return False
        targets = identified or list(reusable)
        self.cache.remove(targets)
        _log(f'GitHub 上找不到部分之前上传的文件，正在重新上传 {len(targets)} 个文件…')
        self.upload_many([reusable[s] for s in targets])
        return True

    def send(self, batch) -> None:
        missing_tries = 0
        single_retries = 0
        current = list(batch)
        while True:
            try:
                new_tree = self.gh.create_tree(self.tree, current)
            except PublishError as e:
                if _is_timeout(e):
                    if len(current) > 1:
                        mid = len(current) // 2
                        self.batch_limit = min(self.batch_limit, max(10, mid))
                        self.tree_requests_left += 1
                        _log(f'GitHub 处理本批 {len(current)} 个文件超时，已自动拆成 {mid} 个和 {len(current) - mid} 个文件重试…')
                        self.send(current[:mid])
                        self.send(current[mid:])
                        return
                    entry = current[0]
                    rel = entry['path']
                    if 'content' in entry:
                        _log(f'单个文本文件仍处理超时，改为单独上传后重试：{rel}')
                        self.upload_blob(rel)
                        current = [self.ref(rel)]
                        continue
                    if single_retries < 1:
                        single_retries += 1
                        _log(f'GitHub 暂时未能处理文件 {rel}，正在重试…')
                        time.sleep(1.0)
                        continue
                    raise
                legacy_unknown = (
                    getattr(e, 'status', None) == 422 and not _is_timeout(e)
                    and any(x.get('sha') in self.legacy_shas for x in current)
                )
                if (_is_missing(e) or legacy_unknown) and missing_tries < 4:
                    missing_tries += 1
                    if missing_tries == 4:
                        # 连续多次仍缺少对象：重传本批所有复用的文件，避免反复请求。
                        rest = {}
                        for entry in current:
                            if 'sha' in entry and entry['sha'] in self.reused:
                                rest.setdefault(entry['sha'], entry['path'])
                        if rest:
                            self.cache.remove(rest)
                            _log(f'正在重新上传本批其余 {len(rest)} 个无法确认的文件…')
                            self.upload_many(list(rest.values()))
                            continue
                    if self.recover_missing(current, e):
                        continue
                raise
            old = self.tree
            self.tree = new_tree
            # 记录本次以内联文本成功创建的对象，下一次中断后续传也可复用。
            inline_shas = [self.sha[x['path']] for x in current if 'content' in x]
            legacy_ok = [self.sha[x['path']] for x in current if self.sha[x['path']] in self.legacy_shas]
            if inline_shas:
                self.cache.add(inline_shas, save=False)
            if legacy_ok:
                self.cache.add_existing(legacy_ok)
            self.cache.tree(new_tree, old)
            for x in current:
                self.uploaded[x['path']] = self.sha[x['path']]
                self.legacy_shas.discard(self.sha[x['path']])
            self.mark([x['path'] for x in current])
            return

    def reset_eta_batches(self, n):
        with self.lock:
            self.tree_requests_left = max(0, self.tree_requests_left - 1)
            self.update_eta()

    def run(self, rebuild=False) -> str:
        self.tree = self.original_base
        remote_shas = {v[1] for v in self.remote.values()}
        text_entries, binary_rels = [], []
        to_upload = []
        cached_count = 0
        legacy_count = 0
        if not rebuild:
            self.legacy_shas = set()
        legacy = self.cache.legacy()

        for rel in self.todo:
            sha = self.sha[rel]
            available = (
                self.uploaded.get(rel) == sha
                or self.cache.has(sha)
                or sha in remote_shas
            )
            text = self.inline[rel]
            if available:
                if self.uploaded.get(rel) != sha:
                    self.reused.add(sha)
                if text is None:
                    cached_count += 1
                text_entry = None
            elif text is not None:
                text_entry = {'path': rel, 'mode': self.modes[rel], 'type': 'blob', 'content': text}
                if self.size([text_entry]) > TREE_BATCH_BYTES:
                    _log(f'单个文本文件超过批量上传上限，改为单独上传：{rel}')
                    text_entry = None
                    self.inline[rel] = None
                    to_upload.append(rel)
            else:
                text_entry = None
                if legacy and not rebuild:
                    self.legacy_shas.add(sha)
                    self.reused.add(sha)
                    legacy_count += 1
                else:
                    to_upload.append(rel)

            if text_entry is not None:
                text_entries.append(text_entry)
            else:
                binary_rels.append(rel)

        if cached_count and not rebuild:
            _log(f'复用已上传的二进制文件 {cached_count} 个，无需重新上传。')
            self.mark([rel for rel in binary_rels if self.inline[rel] is None and rel not in set(to_upload)
                       and self.sha[rel] not in self.legacy_shas])
        if legacy_count:
            _log(f'正在尝试复用旧版发布时已上传的二进制文件 {legacy_count} 个；GitHub 上不存在的文件会自动补传。')

        planned = self.batches(text_entries) + self.batches([self.ref(r) for r in binary_rels])
        self.tree_requests_left = len(planned)
        self.update_eta()

        if to_upload:
            _log(f'正在上传二进制文件 {len(to_upload)} 个（最多 {self.gh.binary_limit} 个同时上传）…')
            self.upload_many(to_upload)

        # 二进制引用和文本分开发送；每次只发送有变化的条目。
        groups = [
            ('文本', text_entries),
            ('图片和已上传文件', [self.ref(r) for r in binary_rels]),
        ]
        initial = []
        for label, entries in groups:
            initial.extend(self.batches(entries))
        # 小型发布合并文本和图片引用，减少请求；仍遵守每批上限。
        if len(initial) == 2 and text_entries and binary_rels:
            merged = initial[0] + initial[1]
            if len(merged) <= self.batch_limit and self.size(merged) <= TREE_BATCH_BYTES:
                initial = [merged]
        self.tree_requests_left = len(initial)
        self.update_eta()
        _log(f'准备上传文件树：文本内联 {len(text_entries)} 个，引用已上传对象 {len(binary_rels)} 个，共 {len(initial)} 批（每批最多 {TREE_BATCH_FILES} 个文件、{TREE_BATCH_BYTES / 1_000_000:g} MB）…')

        queue = collections.deque(initial)
        i = 0
        while queue:
            batch = queue.popleft()
            if len(batch) > self.batch_limit and any('content' in x for x in batch):
                queue.appendleft(batch[self.batch_limit:])
                batch = batch[:self.batch_limit]
                self.tree_requests_left += 1
            i += 1
            self.send(batch)
            self.reset_eta_batches(1)
            _log(f'已上传第 {i}/{i + len(queue)} 批：本批 {len(batch)} 个文件，累计 {len(self.done_paths)}/{len(self.todo)}…')

        if legacy:
            self.cache.finish_legacy()
        return self.tree

    def rebuild_after_missing(self, e) -> str:
        info = (getattr(e, 'info', '') or e.detail).lower()
        all_reused = set(self.reused)
        identified = {s for s in all_reused if s in info}
        tree_only = ('tree' in info and 'blob' not in info) and not identified
        if identified:
            targets = identified
        elif tree_only:
            targets = set()
        else:
            targets = all_reused
        self.cache.remove(targets)
        for rel in self.todo:
            sha = self.sha[rel]
            if sha in targets:
                self.uploaded.pop(rel, None)
                # 变为直接上传；run() 会重新判断
        _log('GitHub 在提交时找不到部分文件或文件树，正在补传缺失内容并重新生成文件树…')
        if targets:
            unique = {}
            for rel in self.todo:
                if self.sha[rel] in targets:
                    unique.setdefault(self.sha[rel], rel)
            self.upload_many(list(unique.values()))
        return self.run(rebuild=True)


def _upload(gh, local, remote, todo, base_tree, uploaded, cache=None) -> str:
    if cache is None:
        cache = gh.cache
    return _Publisher(gh, local, remote, todo, base_tree, uploaded, cache).run()


def publish(build_lock, builder, root: Path = None, now=None, worker=None) -> dict:
    root = root or ROOT
    cfg = load_config(root)
    token = cfg.get('token')
    if not token:
        raise PublishError('还没有保存 GitHub 令牌，请先填写并保存令牌。', 'notoken')
    owner, repo, branch = cfg['owner'], cfg['repo'], cfg['branch']

    _set(phase='build')
    _log('正在全量生成网站…')
    t0 = time.time()
    if worker is not None:
        try:
            with worker.publishing(on_wait=lambda: _log('正在等待后台建站完成…')):
                _log(f'网站生成完成（{time.time() - t0:.1f} 秒）。')
                local = collect_files(root, snapshot=True)
                counts = approved_counts(root)
        except Exception as ex:
            raise PublishError(f'生成或收集网站文件失败，未发布：{ex}', 'error') from ex
    else:
        with build_lock:
            builder.build()
        _log(f'网站生成完成（{time.time() - t0:.1f} 秒）。')

        local = collect_files(root)
    _log(f'本地待发布文件 {len(local)} 个（已排除 drafts/、merged/、backups/、config/、数据库等）。')
    if worker is None:
        counts = approved_counts(root)

    gh = GitHub(token, owner, repo)
    gh.cache = PublishCache(root, owner, repo)
    uploaded = {}
    attempt = 0
    while True:
        attempt += 1
        _set(phase='compare')
        _log(f'正在读取 GitHub 上 {owner}/{repo} 的 {branch} 分支…')
        head = gh.get_ref(branch)
        base_tree = gh.get_commit(head)['tree']['sha']
        remote, _ = gh.get_tree(base_tree)
        changed, new = _diff(local, remote)
        ignored = _ignored_newlines(local, remote)
        todo = changed + new
        _log(f'比对完成：修改 {len(changed)} 个（其中仅换行符不同已忽略 {ignored} 个），新增 {len(new)} 个。')
        if not todo:
            res = {'ok': True, 'changed': False, 'message': '线上已是最新', 'head': head,
                   'site_url': pages_url(cfg), 'counts': counts, 'ignored_newlines': ignored,
                   'note': '不删除线上文件；本地已删除的文件仍保留在线上。'}
            extra = f'（仅换行符不同已忽略 {ignored} 个）' if ignored else ''
            _append_log(root, f'线上已是最新（{branch} @ {head[:7]}），未创建提交。{extra}')
            _set(phase='done')
            return res

        _set(phase='upload', done=0, total=len(todo))
        uploader = _Publisher(gh, local, remote, todo, base_tree, uploaded, gh.cache)
        tree = None
        for recovery in range(2):
            try:
                if recovery == 0:
                    tree = uploader.run()
                else:
                    tree = uploader.rebuild_after_missing(missing_error)
                _set(phase='commit')
                _log('正在创建提交…')
                stamp = (now or datetime.datetime.now()).strftime('%Y-%m-%d %H:%M')
                summary = _summary_text(root, counts, changed, new)
                message = f'编辑器发布 {stamp}（{len(todo)} 个文件）' + ('\n\n' + summary if summary else '')
                commit = gh.create_commit(message, tree, head)
                ok, st, payload = gh.update_ref(branch, commit)
                if not ok:
                    info = json.dumps(payload, ensure_ascii=False) if payload else ''
                    ref_error = PublishError('GitHub 找不到提交所需的对象。', 'error', info)
                    ref_error.status = st
                    ref_error.info = info
                    if _is_missing(ref_error):
                        raise ref_error
                break
            except PublishError as e:
                if recovery == 0 and _is_missing(e):
                    missing_error = e
                    continue
                raise
        if ok:
            break
        if attempt >= 2:
            raise PublishError('线上分支在发布过程中又有新的提交，重试后仍未成功。请稍后再点一次「发布上线」。', 'conflict', f'HTTP {st}')
        _log('线上分支刚刚有新的提交，正在重新比对并重试…')

    commit_url = f'https://github.com/{owner}/{repo}/commit/{commit}'
    st_state = load_state(root)
    st_state['last'] = {'时间': stamp, 'commit': commit, '文件数': len(todo), 'counts': counts}
    save_state(root, st_state)
    _append_log(root, f'已发布到 {owner}/{repo}@{branch}：提交 {commit}，{len(todo)} 个文件（修改 {len(changed)}，新增 {len(new)}，仅换行符不同已忽略 {ignored} 个）。{summary}')
    _set(phase='pages')
    _log(f'发布成功：提交 {commit[:7]}，{len(todo)} 个文件。')
    return {'ok': True, 'changed': True, 'commit': commit, 'commit_url': commit_url, 'files': len(todo),
            'modified': len(changed), 'added': len(new), 'ignored_newlines': ignored, 'summary': summary, 'site_url': pages_url(cfg),
            'message': '发布成功', 'note': '不删除线上文件；本地已删除的文件仍保留在线上。',
            'changed_list': (changed + new)[:200]}

def _summary_text(root, counts, changed, new) -> str:
    parts = []
    if counts:
        prev = (load_state(root).get('last') or {}).get('counts') or {}
        seg = []
        for f in BIO_FIELDS:
            n = counts.get(f, 0)
            if f in prev and prev[f] != n:
                d = n - prev[f]
                seg.append(f'{f} {n}（{"+" if d > 0 else ""}{d}）')
            else:
                seg.append(f'{f} {n}')
        parts.append('已审核采用：' + '，'.join(seg))
    parts.append(f'修改 {len(changed)} 个，新增 {len(new)} 个')
    return '；'.join(parts)

def _append_log(root: Path, text: str):
    p = root / LOG_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    new = not p.exists()
    with p.open('a', encoding='utf-8', newline='\n') as f:
        if new:
            f.write('# 发布日志\n\n编辑台「发布上线」的记录（只保存在本机，不上传）。\n\n')
        f.write(f"- {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  {text}\n")

def pages_status(root: Path = None) -> dict:
    root = root or ROOT
    cfg = load_config(root)
    if not cfg.get('token'):
        return {'available': False}
    gh = GitHub(cfg['token'], cfg['owner'], cfg['repo'])
    try:
        p = gh.pages_latest()
    except PublishError as e:
        return {'available': False, 'reason': e.kind}
    if not p:
        return {'available': False}
    return {'available': True, 'status': p.get('status'), 'commit': p.get('commit'), 'error': (p.get('error') or {}).get('message')}
