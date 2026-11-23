"""镜像 → 档案库。每轮只处理有变化的库。

每张消息表取两类行：
  - local_id 比上次处理到的大：新消息
  - 最近 2 小时内的消息：用来发现撤回、状态变化（微信撤回是原地把那一行改写成系统消息）
撤回时：保留原来的 kind/text，只填 recalled_at，并把撤回提示存进 extra.recall。
没见过原文就被撤回的，存成 kind=recall。
"""
import hashlib
import json
import os
import re
import sqlite3
import time
import zlib
from contextlib import closing

import zstandard

from . import archive, contacts, parse, sqlite_pages, voice

RESCAN = 7200
OFFICIAL_EVERY = 600   # 全量补官方转写的最短间隔（秒）；全量扫一遍约 1 秒
_Z = zstandard.ZstdDecompressor()
_HEX32 = re.compile(rb'[0-9a-f]{32}')


def _txt(b):
    if isinstance(b, bytes):
        if b[:4] == b'\x28\xb5\x2f\xfd':
            try:
                b = _Z.decompress(b, max_output_size=50 * 1024 * 1024)
            except zstandard.ZstdError:
                return ''
        return b.decode('utf-8', 'replace')
    return b or ''


MSG_DB = re.compile(r'^(biz_)?message_\d+\.db$')   # biz_message_N.db = 服务号/公众号消息
CHAT_DB = re.compile(r'^message_\d+\.db$')
MSG_TABLE = re.compile(r'Msg_[0-9a-f]{32}')
VOICE = 34


def _shard(fname):
    """message_N.db → N；biz_message_N.db → 100+N（和普通消息分开，避免 (shard, chat, local_id) 撞车）。"""
    n = int(re.search(r'_(\d+)\.db$', fname).group(1))
    return 100 + n if fname.startswith('biz_') else n


def _biz_allow():
    from . import config
    v = config.load().get('biz_chats') or ''
    return {s.strip() for s in str(v).split(',') if s.strip()}


class Ingest:
    def __init__(self, acct):
        self.acct = acct
        self.me = acct.wxid
        self.c = archive.connect(acct, write=True)
        self._names = None
        self.pages = None
        self._readers = {}
        self._session_ids = {}
        self._contact_ids = {}
        self._sns_ids = {}
        self._sender_ids = {}
        self._bootstrapped = False

    def release_reader(self, fname):
        reader = self._readers.pop(fname, None)
        if reader:
            reader.close()

    def close(self):
        for reader in self._readers.values():
            reader.close()
        self.c.close()

    def _source(self, fname, match):
        path = os.path.join(self.acct.mirror, fname)
        reader = self._readers.get(fname)
        if reader and reader.identity != os.stat(path).st_ino:
            reader.close()
            self._readers.pop(fname)
            reader = None
        if reader is None:
            reader = self._readers[fname] = sqlite_pages.Reader(path)
        return reader.c, reader.changes(self.pages.get(fname) if self.pages is not None else None, match)

    # ---------- 联系人、会话 ----------
    def refresh_contacts(self):
        fname = 'contact.db'
        spec = (('names', 'user', 'names', 6), ('members', 'room', 'chat_room', 3),
                ('labels', 'id', 'contact_label', 2))
        affected = {}
        if self.pages is None:
            contacts_rows = contacts.load(os.path.join(self.acct.mirror, fname))
            changes = None
        else:
            source, changes = self._source(fname, lambda name: name in contacts.TABLES)
            if changes is None:
                self._contact_ids = {name: contacts.read_rows(source, name) for name in contacts.TABLES}
            else:
                for table, ids in changes.items():
                    existing = self._contact_ids[table]
                    keys = {existing[i][0] for i in ids if i in existing}
                    for i in ids:
                        existing.pop(i, None)
                    new = contacts.read_rows(source, table, ids)
                    keys.update(key for key, _ in new.values())
                    existing.update(new)
                    target = 'names' if table in ('contact', 'stranger') else table
                    affected.setdefault(target, set()).update(keys)
            contacts_rows = [contacts.projected(self._contact_ids, source_table, affected.get(source_table))
                             if changes is None or source_table in affected else []
                             for _, _, source_table, _ in spec]
        with self.c:
            for (target, key, source_table, size), rows in zip(spec, contacts_rows):
                if changes is None:
                    self.c.execute(f'delete from {target}')
                elif source_table in affected:
                    self.c.executemany(f'delete from {target} where {key}=?',
                                       ((value,) for value in affected[source_table]))
                self.c.executemany(f'insert or replace into {target} values({",".join("?" * size)})', rows)
        if changes is None or 'names' in affected:
            self._names = None

    def refresh_sessions(self):
        fname = 'session.db'
        path = os.path.join(self.acct.mirror, fname)
        cols = ('rowid, username, unread_count, summary, last_timestamp, sort_timestamp,'
                ' is_hidden, draft, last_sender_display_name')
        if self.pages is None:
            with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True)) as source:
                rows = list(sqlite_pages.rows(source, 'SessionTable', cols))
            ids = None
        else:
            source, changes = self._source(fname, lambda name: name == 'SessionTable')
            ids = None if changes is None else changes.get('SessionTable', set())
            if ids == set():
                return
            rows = list(sqlite_pages.rows(source, 'SessionTable', cols, ids))
        loaded = {r[0]: (r[1], r[2], _txt(r[3]), r[4], r[5], r[6], _txt(r[7]), r[8]) for r in rows}
        if ids is None:
            old = {r[0]: r for r in self.c.execute('select * from sessions')}
        else:
            old = {}
            chats = {self._session_ids[i] for i in ids if i in self._session_ids}
            chats.update(row[0] for row in loaded.values())
            for chat in chats:
                r = self.c.execute('select * from sessions where chat=?', (chat,)).fetchone()
                if r:
                    old[chat] = r
        newest = {row[0]: row for row in loaded.values()}
        with self.c:
            self.c.executemany('delete from sessions where chat=?', ((chat,) for chat in old.keys() - newest.keys()))
            self.c.executemany(
                'insert into sessions values(?,?,?,?,?,?,?,?) on conflict(chat) do update set '
                'unread=excluded.unread, summary=excluded.summary, last_ts=excluded.last_ts, '
                'sort_ts=excluded.sort_ts, hidden=excluded.hidden, draft=excluded.draft, '
                'last_sender=excluded.last_sender',
                (row for chat, row in newest.items() if old.get(chat) != row))
        if ids is None:
            self._session_ids.clear()
        else:
            for rowid in ids:
                self._session_ids.pop(rowid, None)
        self._session_ids.update((rowid, row[0]) for rowid, row in loaded.items())

    def name_of(self, u):
        if self._names is None:
            self._names = {u: (rk or nk or u) for u, rk, nk in self.c.execute('select user, remark, nick from names')}
        return self._names.get(u, u)

    # ---------- 消息 ----------
    def messages(self, fname, full=False):
        """处理一个 message_N.db。返回 (新增, 撤回, 改动) 条数。
        full=True：整理规则改了以后重新整理全部旧消息（已捕获的撤回原文不会被覆盖）。"""
        shard = _shard(fname)
        path = os.path.join(self.acct.mirror, fname)
        if self.pages is None or full:
            with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True)) as source:
                return self._messages(source, fname, shard, None, full)
        source, changes = self._source(fname, lambda name: name == 'Name2Id' or MSG_TABLE.fullmatch(name))
        result = self._messages(source, fname, shard, changes, full)
        if changes is None and self._bootstrapped and CHAT_DB.match(fname):
            self.official_scan((fname,))
        return result

    def _messages(self, m, fname, shard, changes, full):
        n2i = self._sender_ids.setdefault(fname, {})
        if changes is None:
            n2i.clear()
            n2i.update(m.execute('select rowid,user_name from Name2Id'))
            tables = [name for name, in m.execute("select name from sqlite_schema where type='table'")
                      if MSG_TABLE.fullmatch(name)]
        elif changes:
            ids = changes.get('Name2Id', ())
            for rowid in ids:
                n2i.pop(rowid, None)
            n2i.update(sqlite_pages.rows(m, 'Name2Id', 'rowid,user_name', ids))
            tables = [name for name in changes if name != 'Name2Id']
        else:
            return [0, 0, 0]
        by_md5 = {hashlib.md5(u.encode()).hexdigest(): u for u in n2i.values()}
        since_seq = (int(time.time()) - RESCAN) * 1000
        stats = [0, 0, 0]
        allow = _biz_allow() if fname.startswith('biz_') else None
        official = []
        fields = ('local_id, server_id, local_type, real_sender_id, create_time, source,'
                  ' message_content, packed_info_data')
        for tbl in tables:
            chat = by_md5.get(tbl[4:])
            if not chat or (allow is not None and chat not in allow):
                continue
            cursor = self.c.execute('select max_local from cursors where shard=? and tbl=?',
                                    (shard, tbl)).fetchone()
            last = cursor[0] if cursor else 0
            if changes is None:
                rows = m.execute(f'select {fields} from {tbl} where local_id > ? or sort_seq > ?',
                                 (0 if full else last, since_seq)).fetchall()
            else:
                rows = list(sqlite_pages.rows(m, tbl, fields, changes[tbl]))
            if not rows:
                continue
            items = []
            with self.c:
                self._table(shard, chat, rows, last, n2i, stats, full, items)
                voice.record_official(self.c, items)
                newest = max(last, max(r[0] for r in rows))
                if newest != last:
                    self.c.execute('insert or replace into cursors values(?,?,?)', (shard, tbl, newest))
            official += [item[0] for item in items]
        if official:
            voice.apply_text(self.c, official)
        return stats

    def _table(self, shard, chat, rows, last, n2i, stats, full=False, official=None):
        is_group = chat.endswith('@chatroom')
        old = {}
        recent = [r[0] for r in rows if r[0] <= last]
        for i in range(0, len(recent), 500):
            part = recent[i:i + 500]
            q = f'select local_id, chash, kind, extra, recalled_at from msgs where shard=? and chat=? and local_id in ({",".join("?" * len(part))})'
            for lid, ch, kind, ex, rec in self.c.execute(q, (shard, chat, *part)):
                old[lid] = (ch, kind, ex, rec)
        ins = []
        for lid, svrid, lt, rsid, ts, src, content, packed in rows:
            if official is not None and (lt & 0xffffffff) == VOICE and svrid:
                t = voice.official_text(packed)   # 点「转文字」只改 packed，不改正文，所以放在“没变就跳过”之前
                if t:
                    official.append((svrid, chat, ts, t))
            raw = _txt(content)
            chash = zlib.crc32(raw.encode('utf-8', 'replace')) ^ lt
            prev = old.get(lid)
            if prev and (prev[0] == chash and not full or prev[3] and prev[1] != 'recall'):
                continue   # 没变；或者是已捕获原文的撤回，原文不能被覆盖
            base, sub = lt & 0xffffffff, lt >> 32
            sender = n2i.get(rsid, '')
            body = raw
            if is_group:
                pre, body = parse.split_group_prefix(raw)
                sender = pre or sender
            if not is_group and not sender:
                sender = chat
            src = _txt(src)
            try:
                kind, text, extra = parse.parse(base, sub, body, src, self.name_of)
            except Exception as e:   # 单条解析失败不影响整体
                kind, text, extra = 'other', f'[解析失败 类型{base}:{sub}] {parse.short(body, 80)}', {'err': str(e)[:80]}
            if kind in ('image', 'video') and packed:   # 本地文件名藏在 packed_info_data 里
                h = _HEX32.search(packed)
                if h:
                    extra = dict(extra or {}, file=h.group(0).decode())
            at = parse.at_info(src, self.me) if is_group else None
            if kind == 'recall' and text.startswith('你撤回'):
                sender = self.me
            if prev is None:
                rec = ts if kind == 'recall' else None
                ins.append((shard, chat, lid, svrid, ts, sender, int(sender == self.me), kind, text,
                            json.dumps(extra, ensure_ascii=False) if extra else None, at, rec, chash))
                if kind == 'voice' and svrid:
                    self.c.execute('insert or ignore into voices(svrid, chat, ts) values(?,?,?)', (svrid, chat, ts))
                stats[0] += 1
            elif kind == 'recall' and prev[1] != 'recall':
                ex = json.loads(prev[2]) if prev[2] else {}
                ex['recall'] = text
                self.c.execute('update msgs set recalled_at=?, extra=?, chash=? where shard=? and chat=? and local_id=?',
                               (int(time.time()), json.dumps(ex, ensure_ascii=False), chash, shard, chat, lid))
                stats[1] += 1
            else:
                self.c.execute('update msgs set kind=?, text=?, extra=?, at=?, chash=? where shard=? and chat=? and local_id=?',
                               (kind, text, json.dumps(extra, ensure_ascii=False) if extra else None, at, chash, shard, chat, lid))
                if kind == 'image' and prev[1] != 'image':
                    self.c.execute("insert or ignore into ocrs(msg_id,svrid,chat,ts) "
                                   "select id,svrid,chat,ts from msgs where shard=? and chat=? and local_id=?",
                                   (shard, chat, lid))
                stats[2] += 1
        if ins:
            self.c.executemany('insert or ignore into msgs(shard, chat, local_id, svrid, ts, sender, is_me, kind, text,'
                               ' extra, at, recalled_at, chash) values(?,?,?,?,?,?,?,?,?,?,?,?,?)', ins)

    def official_scan(self, names=None):
        """首次接入和失去页位置时补旧语音，日常从变更页解读任意时间的官方转写。"""
        known = dict(self.c.execute("select svrid, txt from voices where source='wx'"))
        items = []
        for f in sorted(names if names is not None else os.listdir(self.acct.mirror)):
            if not CHAT_DB.match(f):
                continue
            m = sqlite3.connect(f'file:{os.path.join(self.acct.mirror, f)}?mode=ro', uri=True)
            try:
                by_md5 = {hashlib.md5(u.encode()).hexdigest(): u for (u,) in m.execute('select user_name from Name2Id')}
                tables = [t for (t,) in m.execute("select name from sqlite_master where type='table'")
                          if re.fullmatch(r'Msg_[0-9a-f]{32}', t)]
                for tbl in tables:
                    chat = by_md5.get(tbl[4:])
                    if not chat:
                        continue
                    for svrid, ts, packed in m.execute(
                            f'select server_id, create_time, packed_info_data from [{tbl}] where local_type=?', (VOICE,)):
                        t = voice.official_text(packed)
                        if svrid and t and known.get(svrid) != t:
                            items.append((svrid, chat, ts, t))
            finally:
                m.close()
        if not items:
            return 0
        with self.c:
            n = voice.record_official(self.c, items)
        voice.apply_text(self.c, [i[0] for i in items])
        return n

    def reparse(self):
        out = {}
        for f in sorted(os.listdir(self.acct.mirror)):
            if MSG_DB.match(f):
                out[f] = self.messages(f, full=True)
        from . import voice
        voice.apply_text(self.c)   # 重新整理会把语音正文冲掉，补回转写
        return out

    # ---------- 一轮 ----------
    def prepare(self):
        """启动一次建立页归属并补停机期间的入库和历史官方转写。"""
        result = {}
        files = sorted(os.listdir(self.acct.mirror))
        if 'contact.db' in files:
            self.refresh_contacts()
            result['contacts'] = 1
        for fname in files:
            if MSG_DB.match(fname):
                source, _ = self._source(fname, lambda name: name == 'Name2Id' or MSG_TABLE.fullmatch(name))
                result[fname] = self._messages(source, fname, _shard(fname), None, False)
            elif fname == 'session.db':
                self.refresh_sessions()
                result['sessions'] = 1
            elif fname == 'sns.db':
                result['sns'] = self._refresh_sns()
                archive.kv_set(self.c, 'sns', 1)
        result['voice_official'] = self.official_scan()
        self._bootstrapped = True
        return result

    def _refresh_sns(self):
        from . import social
        fname = 'sns.db'
        if self.pages is None or not os.path.exists(os.path.join(self.acct.mirror, fname)):
            return social.refresh_sns(self.c, self.acct.mirror)
        source, changes = self._source(fname, lambda name: name in ('SnsTimeLine', 'SnsMessage_tmp3'))
        return social.refresh_sns(self.c, self.acct.mirror, reader=source, changes=changes,
                                  page_ids=self._sns_ids)

    def run(self, changed, skip=()):
        """入库已更新的镜像，跳过本轮暂缓入库的库。"""
        try:
            return self._run(changed, skip)
        except Exception:
            if not self._bootstrapped:
                for fname in tuple(self._readers):
                    self.release_reader(fname)
            else:
                for fname in changed:
                    self.release_reader(fname)
            raise

    def _run(self, changed, skip):
        """入库已更新的镜像，跳过本轮暂缓入库的库。"""
        out = {}
        self.timings = {}

        def measure(name, method, *args):
            start = time.perf_counter()
            try:
                return method(*args)
            finally:
                self.timings[name] = time.perf_counter() - start

        boot = self.pages is not None and not self._bootstrapped and not skip
        if boot:
            out.update(measure('sqlite_pages_startup', self.prepare))
        self.initialized_this_cycle = boot

        if ('contacts' not in out and 'contact.db' not in skip and
                ('contact.db' in changed or not self.c.execute('select 1 from names limit 1').fetchone())):
            measure('contacts', self.refresh_contacts); out['contacts'] = 1
        if ('sessions' not in out and 'session.db' not in skip and
                ('session.db' in changed or not self.c.execute('select 1 from sessions limit 1').fetchone())):
            measure('sessions', self.refresh_sessions); out['sessions'] = 1
        from . import social
        if ('sns' not in out and 'sns.db' not in skip and
                ('sns.db' in changed or not archive.kv_get(self.c, 'sns') or social.needs_refresh(self.c))):
            out['sns'] = measure('sns', self._refresh_sns)
            archive.kv_set(self.c, 'sns', 1)
        if 'favorite.db' not in skip and ('favorite.db' in changed or not archive.kv_get(self.c, 'favs')):
            out['favs'] = measure('favs', social.refresh_favs, self.c, self.acct.mirror)
            archive.kv_set(self.c, 'favs', 1)
        for f in sorted(changed):
            if MSG_DB.match(f) and f not in skip and f not in out:
                out[f] = measure(f, self.messages, f)
        if not archive.kv_get(self.c, 'built'):
            for f in sorted(os.listdir(self.acct.mirror)):
                if MSG_DB.match(f) and f not in changed and f not in skip and f not in out:
                    out[f] = measure(f, self.messages, f)
            if not any(MSG_DB.match(f) for f in skip):
                with self.c:
                    archive.kv_set(self.c, 'built', int(time.time()))
        if self.pages is None:
            last = float(archive.kv_get(self.c, 'voice_official_at') or 0)
            if time.time() - last > OFFICIAL_EVERY and (not last or any(CHAT_DB.match(f) for f in changed)):
                out['voice_official'] = measure('voice_official', self.official_scan)
                with self.c:
                    archive.kv_set(self.c, 'voice_official_at', int(time.time()))
        with self.c:
            archive.kv_set(self.c, 'ingested_at', int(time.time()))
        return out
