"""联系人、群、群昵称、标签。从镜像里的 contact.db 读，结果写进档案库的 names / members / labels 表。

contact.local_type：1 = 好友，2 = 群，3 = 非好友（群成员、陌生人等）。
contact.extra_buffer 是 protobuf，字段 30 = 标签 id（逗号分隔）。
chat_room.ext_buffer 是 protobuf，重复字段 1 = 成员 {1: wxid, 2: 群昵称}。
"""
from contextlib import closing
import sqlite3

from . import sqlite_pages


def _varint(b, i):
    r = s = 0
    while True:
        x = b[i]; i += 1; r |= (x & 0x7f) << s; s += 7
        if x < 0x80:
            return r, i


def pb_fields(b):
    """最小 protobuf 解析：只拆一层，返回 [(字段号, 值)]，值是 int 或 bytes。"""
    out, i = [], 0
    try:
        while i < len(b):
            k, i = _varint(b, i); f, t = k >> 3, k & 7
            if t == 0:
                v, i = _varint(b, i)
            elif t == 2:
                n, i = _varint(b, i); v = b[i:i + n]; i += n
            elif t == 5:
                v = b[i:i + 4]; i += 4
            elif t == 1:
                v = b[i:i + 8]; i += 8
            else:
                break
            out.append((f, v))
    except IndexError:
        pass
    return out


def _s(v):
    try:
        return v.decode('utf-8') if isinstance(v, bytes) else ''
    except UnicodeDecodeError:
        return ''


TABLES = ('contact', 'stranger', 'chat_room', 'contact_label')
_FIELDS = {
    'contact': 'rowid,username,remark,nick_name,alias,local_type,extra_buffer',
    'stranger': 'rowid,username,remark,nick_name,alias',
    'chat_room': 'rowid,username,ext_buffer',
    'contact_label': 'rowid,label_id_,label_name_',
}


def read_rows(c, table, ids=None):
    """保存源 rowid 和归档键，以便更新、改名和删除时定位旧记录。"""
    found = {}
    try:
        for rowid, key, *rest in sqlite_pages.rows(c, table, _FIELDS[table], ids):
            if table in ('contact', 'stranger'):
                remark, nick, alias, *extra = rest
                kind, labels = 'other', ''
                if extra:
                    lt, eb = extra
                    kind = ('group' if key.endswith('@chatroom') else 'official' if key.startswith('gh_')
                            else 'friend' if lt == 1 else 'other')
                    labels = next((_s(v) for f, v in pb_fields(eb or b'') if f == 30), '')
                rows = [(key, remark or '', nick or '', alias or '', kind, labels)]
            elif table == 'chat_room':
                rows = []
                for f, value in pb_fields(rest[0] or b''):
                    if f == 1 and isinstance(value, bytes):
                        member = dict(pb_fields(value))
                        user = _s(member.get(1, b''))
                        if user:
                            rows.append((key, user, _s(member.get(2, b''))))
            else:
                rows = [(key, rest[0])]
            found[rowid] = key, rows
    except sqlite3.OperationalError as error:
        if table not in ('stranger', 'contact_label') or 'no such table' not in str(error).lower():
            raise
    return found


def projected(source, table, keys=None):
    if table == 'names':
        values = {}
        for name in ('stranger', 'contact'):
            for _, (key, rows) in sorted(source[name].items()):
                if keys is None or key in keys:
                    values[key] = rows[0]
        return list(values.values())
    return [row for key, rows in source[table].values() if keys is None or key in keys
            for row in rows]


def load(contact_db):
    """读出联系人、群成员和标签的归档行。"""
    with closing(sqlite3.connect(f'file:{contact_db}?mode=ro', uri=True)) as c:
        source = {name: read_rows(c, name) for name in TABLES}
    return [projected(source, name) for name in ('names', 'chat_room', 'contact_label')]
