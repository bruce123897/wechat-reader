"""查询接口：命令和脚本都用这里，不直接拼 SQL。

  db = DB()                    # 默认账号；DB('wxid_xxx') 指定
  db.resolve('AL')             # 按备注/昵称/微信号/wxid 找人或群 → [user, ...]（最像的在前）
  db.chat('AL')                # 从聊过的匹配里按优先级挑选会话
  db.msgs(chat=..., since=..., until=..., kinds=[...], q=..., limit=...)   # → [Row]
  db.display(user, room)       # 显示名：备注 > 群昵称 > 昵称 > wxid
每行消息 Row 的字段：id chat local_id svrid ts sender is_me kind text extra at recalled_at
"""
import json
import os
import re
import sqlite3

from . import archive, config, timeutil

# 微信内置账号，不算真正的会话
SYSTEM_USERS = {'weixin', 'fmessage', 'floatbottle', 'medianote', 'notifymessage', 'qmessage', 'qqmail', 'tmessage',
                'newsapp', 'brandsessionholder', 'brandservicesessionholder', '@placeholder_foldgroup', 'notification_messages',
                'opencustomerservicemsg', 'qqsafe', 'mphelper', 'exmail_tool', 'helper_folders'}


def is_noise(chat):
    return chat in SYSTEM_USERS or chat.startswith('gh_') or chat.startswith('@')


class DB:
    def __init__(self, account=None):
        self.acct = config.account(account)
        self.c = archive.connect(self.acct)
        self.c.row_factory = sqlite3.Row
        self.me = self.acct.wxid
        self._names = None
        self._gnick = {}
        self._ocr_exists = None
        self._ocr_cache = {}

    # ---------- 名字 ----------
    @property
    def names(self):
        if self._names is None:
            self._names = {r['user']: r for r in self.c.execute('select * from names')}
        return self._names

    def display(self, user, room=None):
        """显示名：备注 > 群昵称 > 昵称 > wxid（没名字的群用前几个成员名代替，和微信一样）。"""
        if user == self.me:
            return '我'
        n = self.names.get(user)
        name = n['remark'] if n else ''
        if room and not name:
            if room not in self._gnick:
                self._gnick[room] = {u: g for u, g in self.c.execute('select user, gnick from members where room=?', (room,)) if g}
            name = self._gnick[room].get(user, '')
        if not name and n:
            name = n['nick']
        if not name and user.endswith('@chatroom'):
            ms = [u for (u,) in self.c.execute('select user from members where room=? and user!=? limit 3', (user, self.me))]
            name = '群:' + '、'.join(self.display(u) for u in ms) if ms else ''
        return ' '.join((name or user).split())

    def kind_of(self, user):
        n = self.names.get(user)
        return n['kind'] if n else ('group' if user.endswith('@chatroom') else 'other')

    def last_ts(self, chat):
        r = self.c.execute('select max(ts) from msgs where chat=?', (chat,)).fetchone()
        return r[0] or 0

    def aliases(self):
        """账号级别名；只在显式 alias 命令中写入。"""
        try:
            with open(os.path.join(self.acct.home, 'aliases.json'), encoding='utf-8') as f:
                data = json.load(f)
            return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def set_alias(self, name, target=None, remove=False):
        name = name.strip()
        if not name:
            raise SystemExit('!! 别名不能为空')
        data = self.aliases()
        if remove:
            if name not in data:
                raise SystemExit(f'!! 没有别名 "{name}"')
            del data[name]
        else:
            candidates = self.resolve(target)
            talked = [u for u in candidates if self.last_ts(u)]
            candidates = [self.chat(target)] if talked else candidates
            if len(candidates) != 1:
                raise SystemExit('!! 别名目标无法唯一确定，请使用 wxid：' + '；'.join(self.brief(u) for u in candidates[:10]))
            data[name] = candidates[0]
        path = os.path.join(self.acct.home, 'aliases.json')
        with open(path + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(path + '.tmp', path)
        return data.get(name)

    def resolve(self, q):
        """别名优先；保留完全/包含匹配，有记录优先，同层完全一致优先，再按最近聊天排序。"""
        q = q.strip()
        alias = self.aliases().get(q)
        if alias:
            return [alias]
        if q in self.names or self.c.execute('select 1 from msgs where chat=? limit 1', (q,)).fetchone():
            return [q]
        exact, part = set(), set()
        ql = q.lower()
        for u, n in self.names.items():
            fields = [n['remark'], n['nick'], n['alias'], u]
            if any(f and f.lower() == ql for f in fields):
                exact.add(u)
            elif any(f and ql in f.lower() for f in fields):
                part.add(u)
        # 中文和 ASCII 用 SQLite 先过滤，避免把全部群昵称搬进 Python。
        # SQLite lower 只处理 ASCII；有其他带大小写的字母时保留 Python 匹配。
        if all(ord(ch) < 128 or ch.lower() == ch.upper() for ch in ql):
            nicknames = self.c.execute('select user, gnick from members where instr(lower(gnick), ?) > 0', (ql,))
        else:
            nicknames = self.c.execute("select user, gnick from members where gnick != ''")
        for u, nick in nicknames:
            if nick.lower() == ql:
                exact.add(u)
            elif ql in nick.lower():
                part.add(u)
        times = {u: self.last_ts(u) for u in exact | part}
        return sorted(times, key=lambda u: (not bool(times[u]), u not in exact, -times[u], u))

    def chat(self, q):
        cands = self.resolve(q)
        talked = [u for u in cands if self.last_ts(u)]
        if talked:
            return talked[0]
        if not cands:
            raise SystemExit(f'!! 找不到 "{q}"。试试 wx find {q[:2]}（备注、昵称、微信号都能搜）')
        raise SystemExit(f'!! "{q}" 找到了联系人但没有聊天记录：' + '；'.join(self.brief(u) for u in cands[:5]))

    def brief(self, u):
        n = self.names.get(u)
        bits = [self.display(u)]
        if n and n['remark'] and n['nick'] and n['nick'] != n['remark']:
            bits.append(f'昵称:{n["nick"]}')
        bits.append(u)
        return ' | '.join(bits)

    # ---------- 消息 ----------
    def has_image_text(self):
        """只读探测可选结果表，旧档案不做迁移。"""
        if self._ocr_exists is None:
            self._ocr_exists = self.c.execute(
                "select 1 from sqlite_master where type='table' and name='ocrs'").fetchone() is not None
        return self._ocr_exists

    def image_text(self, mid):
        """只取至少四个非空白字的成功全文及来源，不改变消息/JSON 字段。"""
        if not self.has_image_text():
            return '', ''
        if mid not in self._ocr_cache:
            row = self.c.execute('select txt,source from ocrs where msg_id=? and state=1 and chars>=4',
                                 (mid,)).fetchone()
            self._ocr_cache[mid] = tuple(row) if row else ('', '')
        return self._ocr_cache[mid]

    def msgs(self, chat=None, since=None, until=None, kinds=None, not_kinds=None, q=None, sender=None,
             limit=None, newest=False, chats=None, include_images=True):
        """newest=True：取最新的 limit 条（结果仍按时间正序）。q 支持多个词（空格分开，都要包含）和 re:正则。"""
        w, a = [], []
        if chat:
            w.append('chat=?'); a.append(chat)
        if chats is not None:
            w.append(f'chat in ({",".join("?" * len(chats))})'); a += list(chats)
        if since:
            w.append('ts>=?'); a.append(since)
        if until:
            w.append('ts<?'); a.append(until)
        if kinds:
            w.append(f'kind in ({",".join("?" * len(kinds))})'); a += list(kinds)
        if not_kinds:
            w.append(f'kind not in ({",".join("?" * len(not_kinds))})'); a += list(not_kinds)
        if sender:
            w.append('sender=?'); a.append(sender)
        rx = None
        if q and (q.startswith('re:') or q.split()):
            if q.startswith('re:'):
                rx = re.compile(q[3:], re.I)
            else:
                terms = q.split()
                text_where = ' and '.join('text like ?' for _ in terms)
                args = [f'%{term}%' for term in terms]
                if include_images and self.has_image_text():
                    image_where = ' and '.join('txt like ?' for _ in terms)
                    w.append('((' + text_where + ') or (kind=\'image\' and id in '
                             '(select msg_id from ocrs where state=1 and chars>=4 and ' + image_where + ')))')
                    a += args + args
                else:
                    w.append('(' + text_where + ')'); a += args
        sql = 'select * from msgs' + (' where ' + ' and '.join(w) if w else '')
        sql += ' order by ts desc, local_id desc' if newest else ' order by ts, local_id'
        if limit and not rx:
            sql += f' limit {int(limit)}'
        rows = []
        for r in self.c.execute(sql, a):
            if rx:
                text = r['text'] or ''
                if include_images and r['kind'] == 'image':
                    text += '\n' + self.image_text(r['id'])[0]
                if not rx.search(text):
                    continue
            rows.append(r)
            if rx and limit and len(rows) >= limit:
                break
        return rows[::-1] if newest else rows

    def history_notice(self, since=None, until=None, chats=None):
        requested = [t for t in (since, until) if t is not None]
        if not requested:
            return ''
        where, args = '', []
        if chats is not None:
            where = f' where chat in ({",".join("?" * len(chats))})'
            args = list(chats)
        first = self.c.execute('select min(ts) from msgs' + where, args).fetchone()[0]
        if first is not None and min(requested) < first:
            return f'本地最早只到 {timeutil.fmt(first, "%Y-%m-%d")}，更早的记录电脑上没有'
        return ''

    def get(self, mid):
        return self.c.execute('select * from msgs where id=?', (mid,)).fetchone()


def extra(r):
    return json.loads(r['extra']) if r['extra'] else {}


def _window(db, hit, n):
    """命中行在同一会话里前后各 n 条（按 ts, local_id 顺序），结果含命中行、按时间正序。"""
    chat, ts, lid = hit['chat'], hit['ts'], hit['local_id']
    before = db.c.execute('select * from msgs where chat=? and (ts<? or (ts=? and local_id<?)) '
                          'order by ts desc, local_id desc limit ?', (chat, ts, ts, lid, n)).fetchall()
    after = db.c.execute('select * from msgs where chat=? and (ts>? or (ts=? and local_id>?)) '
                         'order by ts, local_id limit ?', (chat, ts, ts, lid, n)).fetchall()
    return before[::-1] + [hit] + after



def _ctx_blocks(db, hits, n):
    """把每条命中的上下文窗口按会话聚合，重叠/相邻的合并成一段。返回 [(chat, rows)] 和命中 id 集合。"""
    hit_ids = {r['id'] for r in hits}
    per_chat = {}
    for h in hits:
        per_chat.setdefault(h['chat'], []).append(h)
    blocks = []
    for chat, hs in per_chat.items():
        rows, contig = {}, set()
        for h in hs:
            win = _window(db, h, n)
            for r in win:
                rows[r['id']] = r
            for a_, b_ in zip(win, win[1:]):
                contig.add((a_['id'], b_['id']))   # 同一窗口内相邻 → 之间没有缺口
        cur = []
        for r in sorted(rows.values(), key=lambda r: (r['ts'], r['local_id'])):
            if cur and (cur[-1]['id'], r['id']) not in contig:
                blocks.append((chat, cur)); cur = []
            cur.append(r)
        if cur:
            blocks.append((chat, cur))
    blocks.sort(key=lambda b: b[1][0]['ts'])
    return blocks, hit_ids
