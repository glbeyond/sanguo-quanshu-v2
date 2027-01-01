#!/usr/bin/env python3
"""三国全书 V2 · 编辑台「发布上线」：把本地生成的网站直接提交到 GitHub 仓库（仅用 Python 标准库，无需 git）。

流程：全量建站 -> 收集可发布文件（排除 drafts/ merged/ backups/ source/ config/ *.db 等）
-> 读取线上分支的文件树 -> 本地计算 git blob SHA1 与线上比对 -> 只上传有变化/新增的文件
-> 分批创建 tree（文本直接写入 content，base_tree 串联；二进制用 blob）-> 创建 commit -> 非强制更新分支（线上有新提交时重新比对并重试一次）。
不删除线上文件。令牌保存在 config/github_token.json，只在本机使用，绝不上传、绝不完整回传浏览器。
"""
import base64, datetime, hashlib, json, os, re, socket, ssl, threading, time
import urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = 'config'
TOKEN_FILE = 'github_token.json'
STATE_FILE = 'publish_state.json'
LOG_FILE = 'review/发布日志.md'
DEFAULTS = {'owner': 'glbeyond', 'repo': 'sanguo-quanshu-v2', 'branch': 'main'}
API_VERSION = '2022-11-28'

# 与仓库 .gitignore 及以往同步流程一致的排除规则
EXCLUDED_TOP = {'.git', 'drafts', 'merged', 'backups', 'source', 'config',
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
TREE_BATCH_BYTES = 6_000_000     # 每次 create tree 请求体上限（JSON 编码后的字节数）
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

def collect_files(root: Path = None) -> dict:
    """返回 {仓库相对路径: (绝对路径, blob sha, 大小)}。"""
    root = root or ROOT
    out = CollectedFiles()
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
    return out


# ---------------------------------------------------------------- GitHub API
def api_base() -> str:
    return os.environ.get('SANGUO_GITHUB_API', 'https://api.github.com').rstrip('/')

class GitHub:
    def __init__(self, token: str, owner: str, repo: str):
        self.token, self.owner, self.repo = token, owner, repo
        self._rate_lock = threading.Lock()
        self._cooldown_until = 0.0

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
        # 二级限流或带 Retry-After 时返回等待秒数；普通权限错误返回 None。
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
        if not secondary and not retry_after:
            if status == 429:
                if headers and headers.get('X-RateLimit-Remaining') == '0':
                    return None
            else:
                return None
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except (TypeError, ValueError):
                try:
                    dt = parsedate_to_datetime(retry_after)
                    return max(0.0, (dt - datetime.datetime.now(dt.tzinfo)).total_seconds())
                except Exception:
                    pass
        return 60.0 * (2 ** attempt)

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
            if delay is None or rate_attempt >= RATE_RETRIES or path.startswith('/pages/'):
                break
            # GitHub 要求等待过久（超过 10 分钟）时不再挂起编辑台，直接提示稍后再试。
            if delay > 600:
                break
            with self._rate_lock:
                self._cooldown_until = max(self._cooldown_until, time.monotonic() + delay)
            _log(f'GitHub 暂时限制了请求频率，等待 {delay:g} 秒后自动重试（第 {rate_attempt + 1}/{RATE_RETRIES} 次）…')
        try:
            payload = json.loads(raw.decode('utf-8')) if raw else {}
        except Exception:
            payload = {}
        if status in ok or status in allow:
            return status, payload, headers
        raise self._error(status, payload, headers, method, path)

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
JOB = {'running': False, 'phase': 'idle', 'message': '', 'done': 0, 'total': 0, 'log': [], 'result': None, 'started': None}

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

def start_publish(build_lock, builder, root: Path = None) -> dict:
    root = root or ROOT
    cfg = load_config(root)
    if not cfg.get('token'):
        raise PublishError('还没有保存 GitHub 令牌，请先填写并保存令牌。', 'notoken')
    with JOB_LOCK:
        if JOB['running']:
            raise PublishError('正在发布中，请稍候。', 'busy')
        JOB.update(running=True, phase='start', message='准备发布…', done=0, total=0, log=[], result=None,
                   started=datetime.datetime.now().isoformat(timespec='seconds'))
    t = threading.Thread(target=_run_job, args=(build_lock, builder, root), daemon=True)
    t.start()
    return {'ok': True, 'started': True}

def _run_job(build_lock, builder, root):
    try:
        res = publish(build_lock, builder, root)
    except PublishError as e:
        res = {'ok': False, 'error': e.message, 'kind': e.kind, 'detail': e.detail}
        _log('发布失败：' + e.message)
    except Exception as e:
        res = {'ok': False, 'error': f'发布失败：{e}', 'kind': 'error', 'detail': repr(e)}
        _log(res['error'])
    with JOB_LOCK:
        JOB['running'] = False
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

def _upload(gh, local, remote, todo, base_tree, uploaded) -> str:
    # 文本分批以内联 content 写入 tree；二进制以少量并发上传 blob。返回最终 tree SHA。
    batches, current = [], []
    overhead = len(_json_bytes({'base_tree': base_tree, 'tree': []}))
    current_size = overhead
    binaries = []
    inline_count = 0
    snapshots = {}

    def add(entry) -> bool:
        nonlocal current, current_size
        size = len(_json_bytes(entry)) + 1
        if overhead + size > TREE_BATCH_BYTES:
            return False
        if current and current_size + size > TREE_BATCH_BYTES:
            batches.append(current)
            current = []
            current_size = overhead
        current.append(entry)
        current_size += size
        return True

    references = []
    for rel in todo:
        fp, sha, size = local[rel]
        mode = _mode(remote, rel)
        # 文件在比对后被改动，以当前内容为准
        data = publish_bytes(rel, fp.read_bytes())
        sha = git_blob_sha(data)
        snapshots[rel] = sha
        if uploaded.get(rel) == sha:      # 冲突重试：复用之前已上传的对象
            references.append({'path': rel, 'mode': mode, 'type': 'blob', 'sha': sha})
            continue
        text = inline_text(rel, data) if mode != '120000' else None
        if text is not None:
            entry = {'path': rel, 'mode': mode, 'type': 'blob', 'content': text}
            if add(entry):
                inline_count += 1
                continue
            # 单个文本文件超过一次请求的大小上限时，退回使用 blob 上传
            _log(f'单个文本文件超过批量上传上限，改为单独上传：{rel}')
        binaries.append((rel, mode, sha, data))

    done = 0
    def progress(n):
        nonlocal done
        with JOB_LOCK:
            done += n
            JOB['done'] = done

    if binaries:
        unique = {}
        contents = {}
        for rel, mode, sha, data in binaries:
            unique.setdefault(sha, []).append(rel)
            contents[sha] = data
        _log(f'正在上传二进制文件 {len(binaries)} 个（最多 {BINARY_WORKERS} 个同时上传）…')
        stop = threading.Event()

        def upload_one(sha):
            if stop.is_set():
                return sha
            blob = gh.create_blob(contents[sha])
            if blob != sha:
                raise PublishError(f'上传文件校验不一致：{unique[sha][0]}', 'error')
            return sha

        pool = ThreadPoolExecutor(max_workers=min(BINARY_WORKERS, len(unique)))
        futures = [pool.submit(upload_one, sha) for sha in unique]
        try:
            count = 0
            for fut in as_completed(futures):
                sha = fut.result()
                for rel in unique[sha]:
                    uploaded[rel] = sha
                count += len(unique[sha])
                progress(len(unique[sha]))
                if count % 10 == 0 or count == len(binaries):
                    _log(f'已上传二进制文件 {count}/{len(binaries)}…')
        except BaseException:
            stop.set()
            pool.shutdown(wait=True, cancel_futures=True)
            raise
        else:
            pool.shutdown(wait=True)
        for rel, mode, sha, data in binaries:
            references.append({'path': rel, 'mode': mode, 'type': 'blob', 'sha': sha})

    binary_paths = {rel for rel, _, _, _ in binaries}
    for entry in references:
        if not add(entry):
            raise PublishError(f'文件路径过长，无法发布：{entry["path"]}', 'error')
    if current:
        batches.append(current)

    tree = base_tree
    if inline_count:
        _log(f'准备批量上传文本文件 {inline_count} 个，本次共 {len(batches)} 批…')
    for i, batch in enumerate(batches, 1):
        tree = gh.create_tree(tree, batch)
        n = 0
        for e in batch:
            rel = e['path']
            uploaded[rel] = snapshots[rel]
            if rel not in binary_paths:
                n += 1
        progress(n)
        _log(f'已上传第 {i}/{len(batches)} 批：本批 {len(batch)} 个文件，累计 {done}/{len(todo)}…')
    return tree

def publish(build_lock, builder, root: Path = None, now=None) -> dict:
    root = root or ROOT
    cfg = load_config(root)
    token = cfg.get('token')
    if not token:
        raise PublishError('还没有保存 GitHub 令牌，请先填写并保存令牌。', 'notoken')
    owner, repo, branch = cfg['owner'], cfg['repo'], cfg['branch']

    _set(phase='build')
    _log('正在全量生成网站…')
    t0 = time.time()
    with build_lock:
        builder.build()
    _log(f'网站生成完成（{time.time() - t0:.1f} 秒）。')

    local = collect_files(root)
    _log(f'本地待发布文件 {len(local)} 个（已排除 drafts/、merged/、backups/、config/、数据库等）。')
    counts = approved_counts(root)

    gh = GitHub(token, owner, repo)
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
        tree = _upload(gh, local, remote, todo, base_tree, uploaded)

        _set(phase='commit')
        _log('正在创建提交…')
        stamp = (now or datetime.datetime.now()).strftime('%Y-%m-%d %H:%M')
        summary = _summary_text(root, counts, changed, new)
        message = f'编辑器发布 {stamp}（{len(todo)} 个文件）' + ('\n\n' + summary if summary else '')
        commit = gh.create_commit(message, tree, head)
        ok, st, payload = gh.update_ref(branch, commit)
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
