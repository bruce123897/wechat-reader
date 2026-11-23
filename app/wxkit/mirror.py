"""微信加密库的只读镜像。主库以 WAL 的已提交帧为主，异常时分段校对。"""
import json
import logging
import os
import re
import struct
import time
from dataclasses import dataclass, field
from itertools import groupby

from . import crypto, keys as keyring

PAGE = crypto.PAGE
CHUNK = 256  # 主库每次读 1 MiB
WAL_HEADER = 32
FRAME = 24 + PAGE
PATCH_HEAD = struct.Struct('>I8s8s')
PATCH_RECORD = PATCH_HEAD.size + PAGE
SCAN_PAGES = (32 << 20) // PAGE
SCAN_INTERVAL = 600
REPAIR_SECONDS = 0.075  # 每库每轮的校对时间预算，WAL 同步优先
PERIODIC_SCAN = 6 * 3600
HOT_PAGES = 4096
HOT_GENERATIONS = 4
STATE_VERSION = 1
LOG = logging.getLogger('wxkit')
WANT = [('message', re.compile(r'^(message|media|biz_message)_\d+\.db$')),
        ('contact', re.compile(r'^contact\.db$')),
        ('session', re.compile(r'^session\.db$')),
        ('sns', re.compile(r'^sns\.db$')),
        ('favorite', re.compile(r'^favorite\.db$'))]


_target_cache = {}


def _find_targets(db):
    out = []
    for sub, pattern in WANT:
        directory = os.path.join(db, sub)
        try:
            names = os.listdir(directory)
        except FileNotFoundError:
            continue
        for name in sorted(names):
            if pattern.match(name):
                path = os.path.join(directory, name)
                sig = file_sig(path)
                if sig and sig[1] >= PAGE:
                    out.append(path)
    return tuple(out)


def targets(acct):
    now = time.monotonic()
    expires, paths = _target_cache.get(acct.db, (0, ()))
    if now >= expires:
        paths = _find_targets(acct.db)
        _target_cache[acct.db] = (now + 60, paths)
    return paths


def file_sig(path):
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return None
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


def source_sig(path):
    return file_sig(path), file_sig(path + '-wal')


def signatures(acct):
    result = {}
    for src in targets(acct):
        try:
            result[src] = source_sig(src)
        except OSError:
            continue
    return result


class _SourceChanged(OSError):
    pass


def _checksum(data, byte_order, seed):
    a, b = seed
    words = iter(struct.unpack(f'{byte_order}{len(data) // 4}I', data))
    for x, y in zip(words, words):
        a = (a + x + b) & 0xffffffff
        b = (b + y + a) & 0xffffffff
    return a, b


@dataclass
class _WalHead:
    salt: str
    seq: int
    byte_order: str
    checksum: tuple


def _wal_head(head):
    if len(head) != WAL_HEADER:
        raise _SourceChanged()
    magic, version, pagesize, seq = struct.unpack('>4I', head[:16])
    if magic not in (0x377f0682, 0x377f0683) or version != 3007000 or pagesize != PAGE:
        raise _SourceChanged()
    order = '<' if magic == 0x377f0682 else '>'
    checksum = struct.unpack('>2I', head[24:])
    if _checksum(head[:24], order, (0, 0)) != checksum:
        raise _SourceChanged()
    return _WalHead(head[16:24].hex(), seq, order, checksum)


@dataclass
class _Commit:
    end: int
    checksum: tuple
    size: int
    frames: list


@dataclass
class _WalDelta:
    head: _WalHead = None
    old: list = field(default_factory=list)
    current: list = field(default_factory=list)
    restart: bool = False
    gap: bool = False
    retry: bool = False


def _read_frames(wal, limit, offset, salt, byte_order, checksum):
    """沿 WAL 的滚动校验和读连续帧，返回完整事务和这一代实际帧数。"""
    frames, commits = [], []
    wal.seek(offset)
    while offset + 24 <= limit:
        header = wal.read(24)
        if len(header) != 24:
            return commits, offset, True
        if header[8:16] != salt:
            break
        pgno, size, a, b = struct.unpack('>2I8x2I', header)
        pg = wal.read(PAGE)
        if (not pgno or len(pg) != PAGE
                or _checksum(pg, byte_order, _checksum(header[:8], byte_order, checksum)) != (a, b)):
            return commits, offset, True
        checksum = (a, b)
        offset += FRAME
        frames.append((pgno, pg))
        if size:
            commits.append(_Commit(offset, checksum, size, frames))
            frames = []
    return commits, offset, False


def _write(path, data):
    with open(path, 'wb') as f:
        f.write(data)


@dataclass
class _RepairProgress:
    main_bytes: int = 0
    mirror_bytes: int = 0
    written: int = 0
    discarded: int = 0
    next_page: int = 0


class Mirror:
    def __init__(self, acct, raw_key=None):
        self.acct = acct
        self.raw = raw_key
        self._keys = {}
        self._checked = {}
        self._pending = set()
        self._due = {}
        self.scans = {}
        self.repair_writes = set()
        self.scan_results = {}
        self.changed_pages = {}
        self.before_replace = None
        self.events = {'rotations': 0, 'possible_gaps': 0, 'scans_started': 0,
                       'scans_completed': 0, 'builds': 0, 'source_retries': 0}
        os.makedirs(acct.mirror, exist_ok=True)

    def path(self, src):
        return os.path.join(self.acct.mirror, os.path.basename(src))

    def _state_file(self, src):
        return self.path(src) + '.state'

    def _load_state(self, src):
        try:
            with open(self._state_file(src)) as f:
                state = json.load(f)
                return state if isinstance(state, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_state(self, src, st):
        tmp = self._state_file(src) + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(st, f, separators=(',', ':'))
        os.replace(tmp, self._state_file(src))

    def _needs_update(self, src, sig, now):
        return (self._checked.get(src) != sig or src in self._pending
                or now >= self._due.get(src, float('inf')))

    def has_work(self, observed):
        now = time.time()
        return any(self._needs_update(src, sig, now) for src, sig in observed.items() if sig[0])

    def update_all(self, observed=None, timings=None, defer_repairs=()):
        """每次轮询只 stat 未变化的库，重试或分段校对中的库继续推进。"""
        if observed is None:
            observed = signatures(self.acct)
        self.repair_writes.clear()
        self.changed_pages.clear()
        changed = set()
        now = time.time()
        for src, sig in observed.items():
            if not sig[0] or not self._needs_update(src, sig, now):
                continue
            start = time.perf_counter()
            name = os.path.basename(src)
            try:
                if self.update(src, source_sig(src), repair=name not in defer_repairs):
                    changed.add(name)
            except OSError:
                self._pending.add(src)
                # 若目标已写了部分页，下轮让入库重新定位，别沿用增量缓存。
                if name in self.changed_pages:
                    self.changed_pages[name] = None
                    changed.add(name)
            finally:
                if timings is not None:
                    timings[name] = time.perf_counter() - start
        return changed

    def _database_keys(self, src, salt):
        cached = self._keys.get(src)
        if cached and cached[0] == salt:
            return cached[1]
        raw = self.raw if self.raw is not None else keyring.db_key(self.acct, src)
        keys = crypto.derive(raw, salt)
        self._keys[src] = salt, keys
        return keys

    @staticmethod
    def _reset_wal(st, head=None):
        st.update(wal_salt=head.salt if head else None, wal_seq=head.seq if head else None,
                  wal_off=WAL_HEADER, wal_checksum=head.checksum if head else None,
                  wal_pages=[], wal_size=None)

    def update(self, src, observed=None, repair=True):
        """更新单库；读取失败或遇上写入中的页时保留断点。"""
        observed = observed if observed is not None else source_sig(src)
        sig, wsig = observed
        now = time.time()
        if not sig or not self._needs_update(src, observed, now):
            return False
        name = os.path.basename(src)
        self.repair_writes.discard(name)
        original = self._load_state(src)
        st = original.copy()
        dst = self.path(src)
        main_changed = original.get('main') != list(sig)
        salt = bytes.fromhex(st.get('salt', ''))
        if main_changed or not salt:
            with open(src, 'rb', buffering=0) as f:
                salt = f.read(16)
            if len(salt) != 16:
                return False
        keys = self._database_keys(src, salt)
        rebuild = (not os.path.exists(dst) or not os.path.exists(dst + '.tags')
                   or st.get('salt') != salt.hex())
        legacy = (st.get('version') != STATE_VERSION
                  or not {'wal_salt', 'wal_off', 'wal_seq', 'wal_checksum', 'wal_pages', 'wal_size', 'wal_sig',
                          'repair', 'scan_at', 'scan_page', 'checked_at', 'dirty', 'hot', 'torn'} <= st.keys())
        if rebuild or legacy:
            st = {'version': STATE_VERSION, 'salt': salt.hex(), 'hot': [], 'torn': [],
                  'repair': legacy and not rebuild, 'scan_at': now - SCAN_INTERVAL, 'scan_page': 0,
                  'checked_at': now, 'dirty': False, 'wal_sig': None}
            self._reset_wal(st)

        if not rebuild and main_changed:
            st['dirty'] = True
            if (src not in self._checked or not wsig
                    or original.get('main', [None])[-1] != sig[-1]):
                st['repair'] = True
        if st['scan_page']:
            self.scans[src] = st['scan_page']
        delta = _WalDelta()
        wal_sig = list(wsig) if wsig else None
        try:
            if wsig and (rebuild or legacy or st['wal_sig'] != wal_sig or st.get('wal_retry')):
                with open(src + '-wal', 'rb', buffering=0) as wal:
                    delta = self._wal(wal, wsig, st)
            elif not wsig and st['wal_salt']:
                delta = _WalDelta(restart=True, gap=True)
            self._verify(src, observed)

            wrote = rebuild
            touched = set()
            self.changed_pages[name] = None if rebuild else touched
            if rebuild:
                st['torn'] = self._full(src, dst, keys, observed)
                self.events['builds'] += 1
            if delta.old:
                updated, torn = self._apply(dst, keys, st, delta.old, touched)
                wrote |= updated
                delta.gap |= torn
                if torn:
                    self._keys.pop(src, None)
            if delta.restart:
                self._remember(st)
                self._reset_wal(st, delta.head)
            if delta.current:
                updated, torn = self._apply(dst, keys, st, delta.current, touched)
                wrote |= updated
                delta.retry |= torn
                if torn:
                    self._keys.pop(src, None)
            if delta.gap:
                st.update(repair=True, hot_pending=True, hot_page=0)

            # 主库比较使用已读的 WAL 保护集合；新追加的 WAL 帧交给下轮。
            if st['dirty'] and now >= st['checked_at'] + PERIODIC_SCAN:
                st['repair'] = True
                st['dirty'] = False
            if repair and not delta.retry:
                deadline = time.monotonic() + REPAIR_SECONDS
                adjusted = False
                if st.get('hot_pending'):
                    recent = sorted({pg for group in st['hot'] for pg in group
                                     if pg >= st.get('hot_page', 0)})
                    hot = self._repair_pages(src, dst, keys, st, observed, recent, deadline=deadline)
                    st.update(hot_page=hot.next_page, hot_pending=bool(hot.next_page))
                    adjusted = hot.written > 0
                    if adjusted:
                        self.changed_pages[name] = None
                changed, patched = self._scan(src, dst, keys, st, observed, now, deadline)
                wrote |= adjusted or changed
                if patched:
                    self.changed_pages[name] = None
                if st['scan_page'] and (adjusted or patched):
                    self.repair_writes.add(name)

            if st['torn']:
                self._keys.pop(src, None)
            st.update(main=list(sig), wal_sig=wal_sig, wal_retry=delta.retry)
            if st != original:
                self._save_state(src, st)
            if not st['scan_page'] and original.get('checked_at') != st['checked_at']:
                try:
                    os.remove(dst + '.repair')
                except OSError:
                    pass
            if delta.restart and original.get('wal_salt'):
                self.events['rotations'] += 1
            if delta.gap:
                self.events['possible_gaps'] += 1
                LOG.info('镜像 %s 可能漏帧，已安排校对', os.path.basename(src))
            self._checked[src] = observed
            self._due[src] = (st['checked_at'] + PERIODIC_SCAN if st['dirty']
                                   else float('inf'))
            if st['repair'] and not st['scan_page']:
                self._due[src] = min(self._due[src], st['scan_at'] + SCAN_INTERVAL)
            page = st['scan_page']
            if page:
                self.scans[src] = page
            else:
                self.scans.pop(src, None)
            if delta.retry or st['torn'] or page or st.get('hot_pending'):
                self._pending.add(src)
            else:
                self._pending.discard(src)
            return bool(wrote)
        except _SourceChanged:
            self.events['source_retries'] += 1
            self._pending.add(src)
            return False

    @staticmethod
    def _verify(src, observed):
        if source_sig(src) != observed:
            raise _SourceChanged()

    def _wal(self, wal, wsig, st):
        if wsig[1] < WAL_HEADER:
            if wsig[1] and st['wal_salt'] is None:
                raise _SourceChanged()
            had_wal = bool(st['wal_salt'])
            return _WalDelta(restart=had_wal, gap=had_wal)
        head = _wal_head(wal.read(WAL_HEADER))
        same_file = not st['wal_sig'] or st['wal_sig'][2] == wsig[2]
        if (same_file and st['wal_off'] <= wsig[1]
                and (head.salt, head.seq) == (st['wal_salt'], st['wal_seq'])):
            commits, _, retry = _read_frames(wal, wsig[1], st['wal_off'],
                                              bytes.fromhex(head.salt), head.byte_order, st['wal_checksum'])
            return _WalDelta(head, current=commits, retry=retry)

        commits, end, retry = _read_frames(wal, wsig[1], WAL_HEADER,
                                            bytes.fromhex(head.salt), head.byte_order, head.checksum)
        delta = _WalDelta(head, current=commits, restart=True, retry=retry)
        if st['wal_salt'] is None:
            return delta
        if (not same_file or ((head.seq - st['wal_seq']) & 0xffffffff) != 1
                or st['wal_off'] < end or st['wal_off'] > wsig[1]
                or (retry and st['wal_off'] == end)):
            delta.gap = True
        else:
            delta.old, _, delta.gap = _read_frames(wal, wsig[1], st['wal_off'], bytes.fromhex(st['wal_salt']),
                                                   head.byte_order, st['wal_checksum'])
        return delta

    @staticmethod
    def _remember(st):
        if not st['wal_pages']:
            return
        groups = (st['hot'] + [st['wal_pages'][-HOT_PAGES:]])[-HOT_GENERATIONS:]
        left = HOT_PAGES
        kept = []
        for group in reversed(groups):
            if not left:
                break
            kept.append(group[-left:])
            left -= len(kept[-1])
        st['hot'] = list(reversed(kept))

    def _full(self, src, dst, keys, observed):
        tmp = dst + '.building'
        tags = bytearray()
        torn = []
        try:
            with open(src, 'rb') as fi, open(tmp, 'wb') as fo:
                pgno = 0
                for buf in iter(lambda: fi.read(PAGE * CHUNK), b''):
                    if len(buf) % PAGE:
                        raise _SourceChanged()
                    for off in range(0, len(buf), PAGE):
                        pgno += 1
                        pg = buf[off:off + PAGE]
                        plain = crypto.decrypt_page(pg, pgno, keys)
                        fo.write(plain if plain else bytes(PAGE))
                        tags += crypto.tag(pg) if plain else bytes(8)
                        if plain is None:
                            torn.append(pgno)
            self._verify(src, observed)
            if self.before_replace:
                self.before_replace(os.path.basename(src))
            os.replace(tmp, dst)
            _write(dst + '.tags', tags)
            return torn
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    @staticmethod
    def _apply(dst, keys, st, commits, touched=None):
        """先验证一笔事务的所有页，再写页与指纹，提交时同步调整库大小。"""
        pages = dict.fromkeys(st['wal_pages'])
        wrote, torn = False, False
        with open(dst, 'r+b') as fo, open(dst + '.tags', 'r+b') as tags:
            for commit in commits:
                updates = {}
                for pgno, encrypted in commit.frames:
                    plain = crypto.decrypt_page(encrypted, pgno, keys)
                    if plain is None:
                        torn = True
                        break
                    if pgno <= commit.size:
                        updates[pgno] = plain, crypto.tag(encrypted)
                if torn:
                    break
                if touched is not None:
                    touched.update(updates)
                for pgno, (plain, tag) in updates.items():
                    fo.seek((pgno - 1) * PAGE)
                    fo.write(plain)
                    tags.seek((pgno - 1) * 8)
                    tags.write(tag)
                fo.truncate(commit.size * PAGE)
                tags.truncate(commit.size * 8)
                if st['wal_size'] and commit.size < st['wal_size']:
                    pages = {pgno: None for pgno in pages if pgno <= commit.size}
                for pgno in updates:
                    pages.pop(pgno, None)
                    pages[pgno] = None
                st.update(wal_off=commit.end, wal_checksum=commit.checksum, wal_size=commit.size)
                wrote = True
        st['wal_pages'] = list(pages)
        return wrote, torn

    def _repair_pages(self, src, dst, keys, st, observed, candidates, *, deadline=float('inf'), journal=None):
        """按至多 1 MiB 的批次验证主库。整库校对把差异页写入暂存文件。"""
        main = observed[0]
        size = main[1] // PAGE
        if st['wal_size'] is not None:
            size = min(size, st['wal_size'])
        protected = set(st['wal_pages'])
        torn = {pgno for pgno in st['torn'] if pgno <= size and pgno not in protected}
        pages = sorted({pgno for pgno in candidates if pgno <= size and pgno not in protected})
        result = _RepairProgress()
        if pages:
            with (open(src, 'rb', buffering=0) as fi, open(dst + '.tags', 'r+b') as tags,
                  open(dst, 'r+b') as fo):
                for _, consecutive in groupby(enumerate(pages), lambda item: item[1] - item[0]):
                    run = [pgno for _, pgno in consecutive]
                    for start in range(0, len(run), CHUNK):
                        batch = run[start:start + CHUNK]
                        if time.monotonic() >= deadline or file_sig(src) != main:
                            result.next_page = batch[0]
                            break
                        fi.seek((batch[0] - 1) * PAGE)
                        data = fi.read(len(batch) * PAGE)
                        result.main_bytes += len(data)
                        if file_sig(src) != main:
                            result.discarded += 1
                            result.next_page = batch[0]
                            break
                        tags.seek((batch[0] - 1) * 8)
                        saved = tags.read(len(batch) * 8)
                        for i, pgno in enumerate(batch):
                            pg = data[i * PAGE:(i + 1) * PAGE]
                            tag = crypto.tag(pg)
                            if len(pg) == PAGE and saved[i * 8:(i + 1) * 8] == tag and pgno not in torn:
                                continue
                            plain = crypto.decrypt_page(pg, pgno, keys)
                            if plain is None:
                                torn.add(pgno)
                                continue
                            torn.discard(pgno)
                            off = (pgno - 1) * PAGE
                            fo.seek(off)
                            existing = fo.read(PAGE)
                            result.mirror_bytes += len(existing)
                            if existing != plain:
                                if journal is not None:
                                    journal.write(PATCH_HEAD.pack(pgno, saved[i * 8:(i + 1) * 8], tag))
                                    journal.write(plain)
                                    continue
                                fo.seek(off)
                                fo.write(plain)
                                result.written += 1
                            tags.seek((pgno - 1) * 8)
                            tags.write(tag)
                    if result.next_page:
                        break
        st['torn'] = sorted(torn)
        return result

    @staticmethod
    def _publish_repairs(dst, st, journal, limit):
        """整库校对结束后一次发布。WAL 已更新的页仍以最新镜像为准。"""
        end = st['patch_end']
        protected = set(st['wal_pages'])
        written = 0
        with open(dst, 'r+b') as fo, open(dst + '.tags', 'r+b') as tags:
            journal.seek(0)
            for _ in range(end // PATCH_RECORD):
                pgno, previous, tag = PATCH_HEAD.unpack(journal.read(PATCH_HEAD.size))
                plain = journal.read(PAGE)
                if pgno > limit or pgno in protected:
                    continue
                offset = (pgno - 1) * 8
                tags.seek(offset)
                if tags.read(8).ljust(8, bytes(1)) != previous:
                    continue
                fo.seek((pgno - 1) * PAGE)
                fo.write(plain)
                tags.seek(offset)
                tags.write(tag)
                written += 1
            if os.fstat(fo.fileno()).st_size > limit * PAGE:
                fo.truncate(limit * PAGE)
                tags.truncate(limit * 8)
        return written

    def _scan(self, src, dst, keys, st, observed, now, deadline):
        page = st['scan_page']
        if not page and st['repair'] and now >= st['scan_at'] + SCAN_INTERVAL:
            st.update(scan_page=1, scan_at=now, repair=False, dirty=False, patch_end=0)
            st.pop('scan_stats', None)
            self.events['scans_started'] += 1
            page = 1
        if not page:
            result = self._repair_pages(src, dst, keys, st, observed, st['torn'][:SCAN_PAGES],
                                        deadline=deadline)
            return result.written > 0, result.written > 0

        size = observed[0][1] // PAGE
        end = min(page + SCAN_PAGES, size + 1)
        offset = st.get('patch_end', 0)
        journal_path = dst + '.repair'
        if offset and (not os.path.exists(journal_path) or os.path.getsize(journal_path) < offset):
            page, end, offset = 1, min(1 + SCAN_PAGES, size + 1), 0
        # 游标与暂存文件偏移一并落盘，崩溃留下的未确认尾部在续扫时覆盖。
        mode = 'r+b' if offset else 'w+b'
        with open(journal_path, mode) as journal:
            journal.seek(offset)
            result = self._repair_pages(src, dst, keys, st, observed, range(page, end),
                                        deadline=deadline, journal=journal)
            st['patch_end'] = journal.tell()
            stats = dict(st.get('scan_stats', {'rounds': 0, 'main_bytes': 0, 'mirror_bytes': 0,
                                               'written': 0, 'discarded': 0}))
            st['scan_stats'] = stats
            stats['rounds'] += 1
            for field_name in ('main_bytes', 'mirror_bytes', 'discarded'):
                stats[field_name] += getattr(result, field_name)
            if result.next_page or end < size + 1 or file_sig(src) != observed[0]:
                st['scan_page'] = result.next_page or end
                return False, False

            limit = st['wal_size'] if st['wal_size'] is not None else size
            publish_start = time.monotonic()
            stats['written'] = self._publish_repairs(dst, st, journal, limit)
            publish_seconds = time.monotonic() - publish_start

        completed_at = time.time()
        metrics = dict(stats, started=st['scan_at'], finished=completed_at,
                       seconds=max(0, completed_at - st['scan_at']), publish_seconds=publish_seconds)
        self.scan_results[src] = metrics
        LOG.info('镜像 %s 校对完成：%d 轮，%.3fs，主库读取 %d 字节，镜像读取 %d 字节，'
                 '改写 %d 页，作废 %d 批，发布 %.3fs',
                 os.path.basename(src), stats['rounds'], metrics['seconds'], stats['main_bytes'],
                 stats['mirror_bytes'], stats['written'], stats['discarded'], publish_seconds)
        st.update(scan_page=0, checked_at=completed_at)
        st.pop('scan_stats', None)
        st.pop('patch_end', None)
        self.events['scans_completed'] += 1
        return True, stats['written'] > 0
