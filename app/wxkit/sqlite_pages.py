"""从镜像已写的 SQLite 表页定位受影响的行，字段解码仍由 SQLite 完成。

记录表树和溢出页的归属。用旧叶页找删除的行，用新叶页找当前行；
分裂、合并和溢出链改动都从当前页重新读取。格式见 https://www.sqlite.org/fileformat2.html。
"""
from array import array
from dataclasses import dataclass
import logging
import os
import sqlite3
import struct


def _varint(data, pos):
    value = 0
    for _ in range(8):
        b = data[pos]
        pos += 1
        value = (value << 7) | (b & 127)
        if b < 128:
            return value, pos
    return (value << 8) | data[pos], pos + 1


@dataclass(slots=True)
class _Leaf:
    ids: array
    overflow: dict


class _DatabasePages:
    def __init__(self, stream):
        self.stream = stream
        head = stream.read(100)
        if len(head) != 100 or head[:16] != b'SQLite format 3\x00':
            raise ValueError('SQLite header')
        self.size = 65536 if head[16:18] == b'\x00\x01' else int.from_bytes(head[16:18], 'big')
        self.usable = self.size - head[20]
        self.cookie = head[40:44]
        self.last = os.fstat(stream.fileno()).st_size // max(1, self.size)
        if not 512 <= self.size <= 65536 or self.size & (self.size - 1) or self.usable < 480:
            raise ValueError('SQLite page size')

    def read(self, pg, size):
        if not 0 < pg <= self.last:
            raise ValueError('SQLite page number')
        self.stream.seek((pg - 1) * self.size)
        data = self.stream.read(size)
        if len(data) != size:
            raise ValueError('incomplete SQLite page')
        return data

    def node(self, pg):
        page = self.read(pg, self.size)
        head = 100 if pg == 1 else 0
        kind = page[head]
        count = struct.unpack_from('>H', page, head+3)[0]
        start = head + (12 if kind == 5 else 8)
        if start + 2*count > self.usable:
            raise ValueError('SQLite cell count')
        cells = struct.unpack_from(f'>{count}H', page, start)
        if any(cell < start + 2*count or cell >= self.usable for cell in cells):
            raise ValueError('SQLite cell slot')
        if kind == 5:
            return tuple(struct.unpack_from('>I', page, cell)[0] for cell in cells) + (
                struct.unpack_from('>I', page, head+8)[0],)
        if kind != 13:
            raise ValueError('table has no SQLite rowid tree')
        ids = array('q')
        overflow = {}
        maximum = self.usable - 35
        minimum = (self.usable - 12) * 32 // 255 - 23
        for cell in cells:
            payload, pos = _varint(page, cell)
            rowid, pos = _varint(page, pos)
            if rowid >= 1 << 63:
                rowid -= 1 << 64
            ids.append(rowid)
            if payload <= maximum:
                if pos + payload > self.usable:
                    raise ValueError('SQLite row payload')
                continue
            local = minimum + (payload - minimum) % (self.usable - 4)
            if local > maximum:
                local = minimum
            if pos + local + 4 > self.usable:
                raise ValueError('SQLite overflow slot')
            nxt = struct.unpack_from('>I', page, pos+local)[0]
            remain = payload - local
            while remain > 0:
                if nxt in overflow:
                    raise ValueError('SQLite overflow cycle')
                overflow[nxt] = rowid
                nxt = int.from_bytes(self.read(nxt, 4), 'big')
                remain -= self.usable - 4
            if nxt:
                raise ValueError('SQLite overflow tail')
        return _Leaf(ids, overflow)


class _Table:
    def __init__(self, root):
        self.root = root
        self.nodes = {}
        self.overflow = {}

    def update(self, db, changes):
        if self.nodes and self.nodes.keys().isdisjoint(changes) and self.overflow.keys().isdisjoint(changes):
            return set()
        old = self.nodes
        affected = set()
        invalid = set(changes)
        for pg in self.overflow.keys() & changes:
            leaf, rowid = self.overflow[pg]
            invalid.add(leaf)
            affected.add(rowid)
        nodes, overflow = {}, {}
        todo = [self.root]
        while todo:
            page = todo.pop()
            if page in nodes:
                raise ValueError('SQLite table cycle')
            before = old.get(page)
            entry = db.node(page) if before is None or page in invalid else before
            nodes[page] = entry
            if entry is not before:
                if isinstance(before, _Leaf):
                    affected.update(before.ids)
                if isinstance(entry, _Leaf):
                    affected.update(entry.ids)
            if isinstance(entry, _Leaf):
                overflow.update((pg, (page, i)) for pg, i in entry.overflow.items())
            else:
                todo.extend(entry)
        for pg in old.keys() - nodes.keys():
            if isinstance(old[pg], _Leaf):
                affected.update(old[pg].ids)
        self.nodes, self.overflow = nodes, overflow
        return affected


class Reader:
    """镜像由主同步线程串行写入。释放 SQLite 页缓存后再查询外部改过的文件。"""
    def __init__(self, path):
        self.path = path
        self.identity = os.stat(path).st_ino
        self.c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        self.tables = {}
        self.cookie = None
        self._warned = False

    def close(self):
        self.c.close()

    def changes(self, pages, match):
        if pages is None:
            self.tables.clear()
            self.cookie = None
        self.c.execute('PRAGMA shrink_memory')
        try:
            with open(self.path, 'rb', buffering=0) as raw:
                db = _DatabasePages(raw)
                cold = self.cookie is None
                if self.cookie != db.cookie:
                    roots = dict((name, root) for name, root in self.c.execute(
                        "select name,rootpage from sqlite_schema where type='table' and rootpage>0") if match(name))
                    existing = self.tables
                    self.tables = {name: existing[name] if name in existing and existing[name].root == root
                                   else _Table(root) for name, root in roots.items()}
                    cold |= bool(existing.keys() - self.tables.keys()) or any(
                        old.root != self.tables[name].root for name, old in existing.items() if name in self.tables)
                    self.cookie = db.cookie
                if cold:
                    for table in self.tables.values():
                        table.update(db, pages or set())
                    return None
                return {name: diff for name, table in self.tables.items()
                        if (diff := table.update(db, pages))}
        except (ValueError, IndexError, struct.error) as error:
            if not self._warned:
                logging.getLogger('wxkit').warning('镜像 %s 无法定位变更页，改用 SQLite 查询：%s',
                                                   os.path.basename(self.path), error)
                self._warned = True
            self.tables.clear()
            self.cookie = None
            return None


def rows(c, table, cols, ids=None):
    """字段由调用方固定，表名来自受筛选的 SQLite schema。"""
    name = '"' + table.replace('"', '""') + '"'
    query = f'select {cols} from {name}'
    if ids is None:
        yield from c.execute(query)
        return
    ids = sorted(ids)
    for offset in range(0, len(ids), 400):
        batch = ids[offset:offset+400]
        placeholders = ','.join('?' for _ in batch)
        yield from c.execute(f'{query} where rowid in ({placeholders})', batch)
