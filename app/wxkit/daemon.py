"""后台常驻程序：盯着微信数据库，有变化就增量解密 + 入库。

  - 每秒查看主库和 WAL 的文件签名；签名变化或有待完成的校对时才更新该库；默认每 20 秒做一次兜底检查
  - 一轮 = 镜像增量更新（mirror）→ 入库（ingest）；正常一轮 0.1～1 秒
  - 有待转写的语音就起一个最低优先级的子进程去转（转完自动退出）
  - 同一时间只允许一个实例（锁文件），状态写在 status.json，日志在 logs/daemon.log
  - 自己以“低于正常”优先级运行，不影响微信和其他程序
开机自启由计划任务负责（wx daemon install），任务每 5 分钟检查一次，挂了会被重新拉起。
"""
import json
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import time

from . import archive, config, extras, ingest, keys, mirror, ocr, platform, voice

POLL = 1
STATUS_INTERVAL = 10
REPAIR_PAUSE_WARN = 10
STUCK = 900   # 连续这么久没成功同步就自杀重启
VOICE_BUDGET = 600


def _log():
    lg = logging.getLogger('wxkit')
    if not lg.handlers:
        h = logging.handlers.RotatingFileHandler(os.path.join(config.log_dir(), 'daemon.log'),
                                                 maxBytes=1 << 20, backupCount=3, encoding='utf-8')
        fm = logging.Formatter('%(asctime)s %(levelname)s %(message)s', '%m-%d %H:%M:%S')
        fm.converter = lambda t: time.gmtime(t + 8 * 3600)   # 日志也用北京时间
        h.setFormatter(fm)
        lg.addHandler(h); lg.setLevel(logging.INFO)
    return lg


class Lock:
    """单实例锁：进程退出（包括崩溃）时系统自动释放。"""

    def __init__(self, path):
        self.path = path; self.f = None

    def acquire(self):
        self.f = open(self.path, 'a+')
        try:
            platform.lock_file(self.f)
            return True
        except OSError:
            self.f.close(); self.f = None
            return False


def lock_path():
    return os.path.join(config.DATA, 'daemon.lock')


def status_path():
    return os.path.join(config.DATA, 'status.json')


def read_status():
    return config.read_status()


def is_running():
    lk = Lock(lock_path())
    if lk.acquire():
        lk.f.close()
        return False
    return True


def _below_normal():
    platform.set_below_normal()


def _sig(acct):
    return mirror.signatures(acct)


def _prefetch_jobs(c, acct, snsmedia, now, failures):
    """最近 14 天缺缓存的媒体；已缓存的帖子不占每轮 50 帖/10 媒体额度。"""
    rows = c.execute('select tid, ts, media_json from sns where ts>=? and media>0 and gone=0 '
                     'order by ts desc, tid desc', (now - 14 * 86400,))
    jobs, posts = [], 0
    for tid, ts, mj in rows:
        try:
            items = json.loads(mj) if mj else snsmedia.media_from_mirror(acct.mirror, tid)
        except (ValueError, TypeError):
            items = []
        d = snsmedia.cache_dir(acct, tid)
        cached = {f.rsplit('.', 1)[0] for f in os.listdir(d)
                  if not f.endswith('.tmp') and os.path.isfile(os.path.join(d, f))
                  and os.path.getsize(os.path.join(d, f)) > 0} if os.path.isdir(d) else set()
        pending = []
        for it in items:
            kind = 'video' if it.get('type') == 6 else 'image'
            kinds = [kind] + (['video'] if kind == 'image' and it.get('live_url') else [])
            for kind in kinds:
                idx = str(it['i']) if kind == 'image' else f"{it['i']}_video" if it.get('type') == 6 else f"{it['i']}_live"
                markers = {idx, f"{it['i']}_thumb"} if it.get('type') == 6 else {idx}
                key = f'{tid}:{idx}'
                if markers & cached or failures.get(key, {}).get('count', 0) >= 3:
                    continue
                pending.append((tid, ts, it, kind, key))
        if pending:
            posts += 1
            jobs.extend(pending[:10 - len(jobs)])
        if len(jobs) >= 10 or posts >= 50:
            break
    return jobs


class Daemon:
    def __init__(self):
        self.log = _log()
        self.acct = None
        self.voice_proc = None
        self.ocr_proc = None
        self._ocr_after = 0
        self.extras_proc = None
        self._extras_after = 0
        self._malformed_count = 0
        self._pending_changed = set()
        self._pending_pages = {}
        self._prefetch_wake = threading.Event()
        self._prefetch_revision = None
        self._repair_pauses = {}
        self._account_at = 0
        self._status_written = None
        self._status_at = 0
        self.stat = {'pid': os.getpid(), 'started': int(time.time()), 'cycles': 0, 'errors': 0}

    def _setup(self):
        now = time.monotonic()
        if self.acct and now < self._account_at:
            return
        acct = config.account()
        self._account_at = now + 60
        cfg = config.load()
        self._interval = cfg['interval']
        if cfg['sns_prefetch'] and not getattr(self, '_prefetch_enabled', False):
            self._prefetch_wake.set()
        self._prefetch_enabled = cfg['sns_prefetch']
        if not self.acct or acct.path != self.acct.path:
            if getattr(self, 'mirror', None) and acct.path != self.mirror.acct.path:
                self._pending_changed.clear()
                self._pending_pages.clear()
                self._repair_pauses.clear()
            if getattr(self, 'ingest', None):
                self.ingest.close()
            self.acct = acct
            self.mirror = mirror.Mirror(acct)
            self.ingest = ingest.Ingest(acct)
            self.mirror.before_replace = self.ingest.release_reader
            self._prefetch_revision = None
            self._prefetch_wake.set()
            self.stat['account'] = acct.name
            self.log.info('账号 %s', acct.name)

    def cycle(self):
        t = time.perf_counter()
        mirror_times = {}
        self.ingest.timings = {}
        try:
            # 上轮暂停过的库这轮先正常入库，WAL 照常更新，校对让一个轮次。
            resumed = self._repair_pauses
            changed = self.mirror.update_all(getattr(self, '_observed', None), mirror_times,
                                             defer_repairs=resumed)
            self._pending_changed.update(changed)
            for name in changed:
                pages = self.mirror.changed_pages.get(name)
                if pages is None or self._pending_pages.get(name, set()) is None:
                    self._pending_pages[name] = None
                else:
                    self._pending_pages.setdefault(name, set()).update(pages)
            skip = {name for name in self.mirror.repair_writes
                    if name not in resumed and not name.startswith('media_')}
            now = time.monotonic()
            for name, started in resumed.items():
                duration = now - started
                log = self.log.warning if duration > REPAIR_PAUSE_WARN else self.log.info
                log('镜像 %s 校对入库暂停 %.3fs，进入入库轮次', name, duration)
            self._repair_pauses = {name: now for name in skip}
            ready = self._pending_changed - skip
            self.ingest.pages = {name: self._pending_pages.get(name) for name in ready}
            res = self.ingest.run(ready, skip=skip)
            self._pending_changed.difference_update(ready)
            for name in ready:
                self._pending_pages.pop(name, None)
        finally:
            elapsed = time.perf_counter() - t
            if elapsed > 1:
                def format_times(times):
                    return ', '.join(f'{name}={value:.3f}s' for name, value in times.items()) or '无'
                self.log.info('同步耗时 %.3fs | 镜像 %s | 入库 %s',
                              elapsed, format_times(mirror_times), format_times(self.ingest.timings))
        new = sum(v[0] for k, v in res.items() if k.startswith(('message_', 'biz_message_')))
        rec = sum(v[1] for k, v in res.items() if k.startswith(('message_', 'biz_message_')))
        took = round(elapsed, 2)
        self.stat.update(cycles=self.stat['cycles'] + 1, last_cycle=int(time.time()), took=took)
        if new or rec:
            self.stat['last_new'] = int(time.time())
            self.log.info('新消息 %d 条，撤回 %d 条，用时 %.2fs', new, rec, took)
        return new

    def _voice(self):
        if self.voice_proc and self.voice_proc.poll() is None:
            return
        self.voice_proc = None
        if not voice.libs_ready():
            return
        if not getattr(self, '_voice_requeued', False):
            self._voice_requeued = True
            voice.requeue_missing_libs(self.ingest.c)
        if voice.pending(self.ingest.c) and voice.model_dir():
            exe = platform.voice_python(sys.executable)
            with open(os.path.join(config.log_dir(), 'voice.log'), 'a') as log:   # 子进程继承句柄，这边用完就关
                self.voice_proc = subprocess.Popen(
                    [exe, '-m', 'wxkit.voice', str(VOICE_BUDGET)], cwd=os.path.dirname(os.path.dirname(__file__)),
                    stdout=subprocess.DEVNULL, stderr=log, **platform.background_options())

    def _ocr(self):
        """按需启动空闲优先级识别子进程，不在同步循环加载 OCR 引擎。"""
        if not getattr(self, 'ingest', None):
            return
        if self.ocr_proc and self.ocr_proc.poll() is None:
            return
        self.ocr_proc = None
        if time.time() < self._ocr_after:
            return
        self._ocr_after = time.time() + 60
        if ocr.has_pending(self.ingest.c):
            with open(os.path.join(config.log_dir(), 'ocr.log'), 'a', encoding='utf-8') as log:
                self.ocr_proc = subprocess.Popen(
                    [sys.executable, '-B', '-m', 'wxkit.ocr', str(ocr.BUDGET)],
                    cwd=os.path.dirname(os.path.dirname(__file__)),
                    stdout=subprocess.DEVNULL, stderr=log, **platform.background_options())

    def _extras(self):
        """缺语音模型或图片转换组件时开子进程下载；不论成败，RETRY 秒内不再试。"""
        if self.extras_proc and self.extras_proc.poll() is None:
            return
        self.extras_proc = None
        if time.time() < self._extras_after:
            return
        self._extras_after = time.time() + extras.RETRY
        if extras.missing():
            with open(os.path.join(config.log_dir(), 'extras.log'), 'a', encoding='utf-8') as log:
                self.extras_proc = subprocess.Popen(
                    [sys.executable, '-B', '-m', 'wxkit.extras'],
                    cwd=os.path.dirname(os.path.dirname(__file__)),
                    stdout=log, stderr=log, **platform.background_options())

    def _write_status(self):
        now = time.monotonic()
        if self.stat == self._status_written and now - self._status_at < STATUS_INTERVAL:
            return
        tmp = status_path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(dict(self.stat, heartbeat=int(time.time())), f, ensure_ascii=False)
        os.replace(tmp, status_path())
        self._status_written = self.stat.copy()
        self._status_at = now

    def _cycle_error(self, error):
        """前两轮 malformed 只警告，第三轮才重建；返回是否为临时错误。"""
        if 'malformed' in str(error).lower():
            self._malformed_count += 1
            self.log.warning('一轮暂时 malformed（连续 %d/3）：%s', self._malformed_count, error)
            if self._malformed_count < 3:
                return True
            if self.acct:
                self._reset_mirror()
        self._malformed_count = 0
        self.stat['errors'] += 1
        self.stat['error'] = repr(error)[:300]
        self.log.exception('一轮失败')
        self.acct = None
        return False

    def run(self):
        lk = Lock(lock_path())
        if not lk.acquire():
            print('后台程序已经在运行'); return
        _below_normal()
        self.log.info('启动 pid=%d', os.getpid())
        last_sig, last_full, fails = None, 0, 0
        while True:
            started = time.monotonic()
            try:
                self._setup()
                sig = _sig(self.acct)
                if (sig != last_sig or self._pending_changed or self.mirror.has_work(sig)
                        or time.time() - last_full >= self._interval):
                    self._observed = sig
                    self.cycle(); last_sig = sig; last_full = time.time()
                    self._voice()
                    self._ocr()
                self._prefetch()
                if config.load().get("extras_autoinstall"):
                    self._extras()
                fails = 0
                self._malformed_count = 0
            except SystemExit as e:   # 没有密钥等：记下来，过一会再试
                self._malformed_count = 0
                self.stat['error'] = str(e); self.log.error('%s', e); fails += 1
            except Exception as e:
                fails = 0 if self._cycle_error(e) else fails + 1
            try:
                self._write_status()
            except OSError:
                pass
            if fails and time.time() - self.stat.get('last_cycle', self.stat['started']) > STUCK:
                self.log.error('超过 %d 秒没有成功同步，退出让计划任务重新拉起', STUCK)
                os._exit(1)
            time.sleep(max(0, POLL - (time.monotonic() - started)) if fails == 0 else min(60, POLL * 2 ** fails))

    def _prefetch(self):
        """归档的朋友圈媒体有变化时唤醒，下载积压和失败重试由工作线程自己续跑。"""
        if not self._prefetch_enabled:
            return
        revision = archive.kv_get(self.ingest.c, 'sns_prefetch_revision', '')
        if revision != self._prefetch_revision:
            self._prefetch_revision = revision
            self._prefetch_wake.set()
        if not getattr(self, '_prefetch_thread', None) or not self._prefetch_thread.is_alive():
            self._prefetch_wake.set()
            self._prefetch_thread = threading.Thread(target=self._prefetch_loop, daemon=True)
            self._prefetch_thread.start()

    def _prefetch_loop(self):
        import sqlite3
        from . import snsmedia
        delay = None
        allowed_at = 0
        while True:
            self._prefetch_wake.wait(delay)
            time.sleep(max(0, allowed_at - time.monotonic()))
            self._prefetch_wake.clear()
            delay = None
            try:
                if config.load().get('sns_prefetch') and self.acct:
                    allowed_at = time.monotonic() + 60
                    if self._prefetch_batch(snsmedia, sqlite3):
                        delay = max(0, allowed_at - time.monotonic())
            except Exception as e:
                self.log.warning('朋友圈预取出错：%r', e)
                delay = 60

    def _prefetch_batch(self, snsmedia, sqlite3):
        acct = self.acct
        state_file = os.path.join(acct.home, 'sns_prefetch.json')
        now = int(time.time())
        try:
            with open(state_file, encoding='utf-8') as f:
                state = json.load(f)
            failures = state.get('failures', {})
            failures = {k: v for k, v in failures.items() if isinstance(v, dict)
                        and v.get('ts', 0) >= now - 14 * 86400}
        except (OSError, ValueError, TypeError, AttributeError):
            failures = {}
        c = sqlite3.connect(f'file:{acct.archive}?mode=ro', uri=True, timeout=30)
        try:
            try:
                jobs = _prefetch_jobs(c, acct, snsmedia, now, failures)
            except sqlite3.Error:
                return
        finally:
            c.close()
        self.log.info('朋友圈预存扫描，待下载 %d 项', len(jobs))
        cfg = config.load()
        retry = False
        for tid, ts, it, kind, key in jobs:
            try:
                path, note = snsmedia.fetch_item(acct, tid, it, kind=kind,
                                                use_wx_ua=bool(cfg.get('sns_video_ua')),
                                                max_mb=cfg.get('sns_media_max_mb'), log=self.log.info)
            except Exception as e:
                path, note = None, type(e).__name__
            if path:
                failures.pop(key, None)
            else:
                count = failures.get(key, {}).get('count', 0) + 1
                failures[key] = {'count': count, 'ts': ts}
                retry |= count < 3
                self.log.warning('朋友圈预取失败 tid=%s i=%s 第%d次：%s', tid, it['i'], count, note)
            time.sleep(0.5)
        try:
            with open(state_file + '.tmp', 'w', encoding='utf-8') as f:
                json.dump({'failures': failures}, f)
            os.replace(state_file + '.tmp', state_file)
        except OSError:
            pass
        return retry or len(jobs) >= 10

    def _reset_mirror(self):
        for src in mirror.targets(self.acct):
            try:
                os.remove(os.path.join(self.acct.mirror, os.path.basename(src)) + '.state')
            except OSError:
                pass
        self.log.warning('镜像库损坏，已清掉进度，下一轮整库重建')


# ---------- 平台开机自启 ----------
def _entry():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'wx.py')


def install_task():
    platform.autostart_install(sys.executable, _entry(), os.path.dirname(_entry()))


def uninstall_task():
    platform.autostart_uninstall()


def stop():
    pid = read_status().get('pid')
    if pid and is_running():
        platform.kill_pid(pid)
        return pid
    return None


if __name__ == '__main__':
    Daemon().run()
