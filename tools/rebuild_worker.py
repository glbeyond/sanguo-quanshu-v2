"""编辑台后台建站。所有建站（含发布前建站）都由同一个线程串行执行。"""
import collections, contextlib
import datetime
import threading
import time
import traceback
from pathlib import Path


class _PublishJob:
    def __init__(self):
        self.ready = threading.Event()
        self.release = threading.Event()
        self.error = None
        self.result = None


class RebuildWorker:
    def __init__(self, build_fn, delay=3.0, marker=None):
        self.build_fn = build_fn
        self.delay = float(delay)
        self.marker = Path(marker) if marker else None
        self.cv = threading.Condition()
        self.thread = None
        self.pending = False
        self.building = False
        self.deadline = 0.0
        self.jobs = collections.deque()
        self.requests = 0
        self.started_count = 0
        self.finished_count = 0
        self.last_finished = None
        self.last_duration = None
        self.error = None
        self.error_detail = None

    def _ensure(self):
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._loop, name='site-rebuild', daemon=True)
            self.thread.start()

    def _mark(self, dirty):
        if not self.marker:
            return
        try:
            if dirty:
                if not self.marker.exists():
                    self.marker.parent.mkdir(parents=True, exist_ok=True)
                    self.marker.write_text('pending\n', encoding='utf-8', newline='\n')
            else:
                self.marker.unlink(missing_ok=True)
        except OSError:
            pass

    def request(self, immediate=False):
        with self.cv:
            now = time.monotonic()
            self.deadline = now if immediate else now + self.delay
            self.pending = True
            self.requests += 1
            self._mark(True)
            self._ensure()
            self.cv.notify_all()
            return {'mode': 'queued', 'queued': True, 'seconds': 0, 'request': self.requests}

    def resume(self):
        if self.marker and self.marker.exists():
            self.request(immediate=True)

    def status(self):
        with self.cv:
            return {
                'state': 'building' if self.building else ('pending' if self.pending else 'idle'),
                'pending': self.pending,
                'building': self.building,
                'last_finished': self.last_finished,
                'duration': self.last_duration,
                'error': self.error,
                'error_detail': self.error_detail,
                'requests': self.requests,
                'builds_started': self.started_count,
                'builds_finished': self.finished_count,
                'delay': self.delay,
            }

    def stale(self):
        """编辑器视图是否可能尚未包含已保存的修改。"""
        with self.cv:
            return bool(self.pending or self.building or self.error)

    def _loop(self):
        while True:
            with self.cv:
                while True:
                    if self.jobs:
                        job = self.jobs.popleft()
                        break
                    if self.pending:
                        rem = self.deadline - time.monotonic()
                        if rem <= 0:
                            job = None
                            break
                        self.cv.wait(rem)
                    else:
                        self.cv.wait()
                self.pending = False
                self.building = True
                self.started_count += 1

            t0 = time.time()
            result = err = detail = None
            try:
                result = self.build_fn()
            except BaseException as ex:
                err = str(ex) or ex.__class__.__name__
                detail = traceback.format_exc()
                try:
                    print(detail, flush=True)
                except Exception:
                    pass

            with self.cv:
                self.last_finished = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
                self.last_duration = round(time.time() - t0, 2)
                self.finished_count += 1
                self.error = err
                self.error_detail = detail
                if not err and not self.pending:
                    self._mark(False)

            if job is not None:
                job.result = result
                job.error = err
                job.ready.set()
                if err is None:
                    # 发布线程收集快照期间，不允许开始下一次建站。
                    job.release.wait()

            with self.cv:
                self.building = False
                self.cv.notify_all()

    @contextlib.contextmanager
    def publishing(self, on_wait=None):
        """等待正在进行的建站，合并待执行请求，并在同一工作线程中执行一次全新的全量建站。"""
        job = _PublishJob()
        with self.cv:
            waiting = self.building
            self.jobs.append(job)
            self._ensure()
            self.cv.notify_all()
        try:
            if waiting and on_wait:
                on_wait()
            job.ready.wait()
            if job.error is not None:
                raise RuntimeError(job.error)
            yield job.result
        finally:
            job.release.set()
