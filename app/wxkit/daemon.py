"""后台常驻程序：盯着微信数据库，有变化就增量解密 + 入库。

  - 每 3 秒看一眼消息库文件的修改时间/大小（几乎不耗 CPU），变了就跑一轮；没变化也每 20 秒（配置 interval）跑一轮兜底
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
import time

from . import archive, config, extras, ingest, keys, mirror, ocr, platform, voice

POLL = 3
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
    """消息库及其 WAL 的 (修改时间, 大小)。变了说明有新消息。"""
    out = []
    for p in mirror.targets(acct):
        for f in (p, p + '-wal'):
            try:
                s = os.stat(f); out.append((f, s.st_mtime_ns, s.st_size))
            except OSError:
                pass
    return out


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
        self.stat = {'pid': os.getpid(), 'started': int(time.time()), 'cycles': 0, 'errors': 0}

    def _setup(self):
        acct = config.account()
        if not self.acct or acct.path != self.acct.path:
            self.acct = acct
            self.mirror = mirror.Mirror(acct)
            self.ingest = ingest.Ingest(acct)
            self.stat['account'] = acct.name
            self.log.info('账号 %s', acct.name)

    def cycle(self):
        t = time.time()
        changed = self.mirror.update_all()
        self._pending_changed.update(changed)
        res = self.ingest.run(self._pending_changed)
        self._pending_changed.clear()
        new = sum(v[0] for k, v in res.items() if k.startswith(('message_', 'biz_message_')))
        rec = sum(v[1] for k, v in res.items() if k.startswith(('message_', 'biz_message_')))
        took = round(time.time() - t, 2)
        self.stat.update(cycles=self.stat['cycles'] + 1, last_cycle=int(time.time()), took=took)
        if new or rec:
            self.stat['last_new'] = int(time.time())
            self.log.info('新消息 %d 条，撤回 %d 条，用时 %.2fs', new, rec, took)
        return new

    def _voice(self):
        if self.voice_proc and self.voice_proc.poll() is None:
            return
        self.voice_proc = None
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
        if ocr.pending(self.ingest.c):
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
        self.stat['heartbeat'] = int(time.time())
        tmp = status_path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self.stat, f, ensure_ascii=False)
        os.replace(tmp, status_path())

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
            try:
                self._setup()
                sig = _sig(self.acct)
                if sig != last_sig or time.time() - last_full > config.load()['interval']:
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
            time.sleep(POLL if fails == 0 else min(60, POLL * 2 ** fails))

    def _prefetch(self):
        """后台把新朋友圈图片下载进缓存，防链接过期/删帖。单独线程、异常全吞、限速。"""
        import threading
        if not config.load().get('sns_prefetch'):
            return
        if getattr(self, '_prefetch_thread', None) and self._prefetch_thread.is_alive():
            return
        self._prefetch_thread = threading.Thread(target=self._prefetch_loop, daemon=True)
        self._prefetch_thread.start()

    def _prefetch_loop(self):
        import sqlite3
        from . import snsmedia
        while True:
            try:
                if config.load().get('sns_prefetch') and self.acct:
                    self._prefetch_batch(snsmedia, sqlite3)
            except Exception as e:
                self.log.warning('朋友圈预取出错：%r', e)
            time.sleep(60)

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
        cfg = config.load()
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
                self.log.warning('朋友圈预取失败 tid=%s i=%s 第%d次：%s', tid, it['i'], count, note)
            time.sleep(0.5)
        try:
            with open(state_file + '.tmp', 'w', encoding='utf-8') as f:
                json.dump({'failures': failures}, f)
            os.replace(state_file + '.tmp', state_file)
        except OSError:
            pass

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
