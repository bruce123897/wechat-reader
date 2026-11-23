"""朋友圈与收藏 → 档案库。

朋友圈：sns.db SnsTimeLine 每行一条动态（content 是 XML）。只增不删：别人删掉的动态档案库里还留着。
  点赞 <like_user_list>、评论 <comment_user_list> 也在这段 XML 里（只有电脑版刷到过的才有）。
朋友圈消息：SnsMessage_tmp3 = 别人给我点赞/评论的通知。
收藏：favorite.db fav_db_item，content 是 <favitem> XML。
"""
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing, nullcontext

from . import archive, parse, snsmedia, sqlite_pages

SCHEMA = '''
CREATE TABLE IF NOT EXISTS sns(tid INTEGER PRIMARY KEY, user TEXT, ts INT, text TEXT, media INT, loc TEXT,
  link TEXT, likes TEXT, comments TEXT, gone INT DEFAULT 0, media_json TEXT);
CREATE INDEX IF NOT EXISTS sns_user_ts ON sns(user, ts);
CREATE INDEX IF NOT EXISTS sns_live_ts ON sns(ts) WHERE gone=0;
CREATE INDEX IF NOT EXISTS sns_prefetch_ts ON sns(ts DESC, tid DESC) WHERE media>0 AND gone=0;
CREATE TABLE IF NOT EXISTS sns_content(tid INTEGER PRIMARY KEY, digest BLOB, ts INT);
CREATE TABLE IF NOT EXISTS sns_notes(id INTEGER PRIMARY KEY, ts INT, type INT, feed INT, user TEXT, nick TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS favs(id INTEGER PRIMARY KEY, type INT, ts INT, src TEXT, text TEXT);
'''
_S = re.S


def _sns_row(tid, user, x):
    t = re.search(r'<createTime>(\d+)</createTime>', x)
    desc = parse.tag(x, 'contentDesc')
    co = re.search(r'<ContentObject>(.*?)</ContentObject>', x, _S)
    co = co.group(1) if co else ''
    media = len(re.findall(r'<media>', co))
    title = parse.tag(co, 'title'); url = parse.tag(co, 'contentUrl')
    link = (title + ' ' + url).strip() if (title or url) and not media else ''
    loc = re.search(r'<location[^>]*\bpoiName="([^"]*)"', x)
    def people(block):
        inner = re.search(rf'<{block}>(.*?)</{block}>', x, _S)
        return re.findall(r'<user_comment>(.*?)</user_comment>', inner.group(1), _S) if inner else []
    likes = '、'.join(parse.tag(m, 'nickname') for m in people('like_user_list'))
    comments = ' ／ '.join(f'{parse.tag(m, "nickname")}: {parse.tag(m, "content")}' for m in people('comment_user_list'))
    items = snsmedia.parse_media(co)
    media_json = json.dumps(items, ensure_ascii=False) if items else None
    return (tid, user, int(t.group(1)) if t else 0, desc, media, loc.group(1) if loc else '', link, likes, comments, media_json)


def _migrate(c):
    """老库没有 media_json 列就补上（无痛迁移）；已有则跳过。"""
    cols = [r[1] for r in c.execute('pragma table_info(sns)')]
    if cols and 'media_json' not in cols:
        c.execute('ALTER TABLE sns ADD COLUMN media_json TEXT')


def needs_refresh(c):
    """升级后 sns 表还没有 media_json 列 → 要全量刷新一次（迁移+回填），不必等 sns.db 变化。"""
    cols = [r[1] for r in c.execute('pragma table_info(sns)')]
    return bool(cols) and 'media_json' not in cols


def refresh_sns(c, mirror_dir, *, reader=None, changes=None, page_ids=None):
    p = os.path.join(mirror_dir, 'sns.db')
    if not os.path.exists(p):
        return 0
    if changes is None:
        c.executescript(SCHEMA)
        _migrate(c)
    conn = nullcontext(reader) if reader else closing(sqlite3.connect(f'file:{p}?mode=ro', uri=True))
    with conn as s, c:
        ids = None if changes is None else changes.get('SnsTimeLine', ())
        notes_ids = None if changes is None else changes.get('SnsMessage_tmp3', ())
        source = sqlite_pages.rows(s, 'SnsTimeLine', 'rowid,tid,user_name,cast(content as blob)', ids)
        if ids is None:
            previous = {tid: (digest, ts, gone) for tid, digest, ts, gone in c.execute(
                'select sns_content.tid, digest, sns_content.ts, gone from sns_content join sns using(tid)')}
            live = {}
        else:
            previous = {}
            source = list(source)
            for _, tid, _, _ in source:
                row = c.execute('select digest,sns_content.ts,gone from sns_content join sns using(tid) '
                                'where sns_content.tid=?', (tid,)).fetchone()
                if row:
                    previous[tid] = row
            live = page_ids.copy()
            for rowid in ids:
                live.pop(rowid, None)

        rows, fingerprints, restored = [], [], []
        for rowid, tid, user, content in source:
            raw = content or b''
            digest = hashlib.sha256(raw).digest()[:16]
            old = previous.get(tid)
            if old and old[0] == digest:
                live[rowid] = tid, old[1]
                if old[2]:
                    restored.append((tid,))
                continue
            row = _sns_row(tid, user, raw.decode('utf-8'))
            live[rowid] = tid, row[2]
            rows.append(row)
            fingerprints.append((tid, digest, row[2]))

        c.executemany('insert into sns(tid,user,ts,text,media,loc,link,likes,comments,gone,media_json) '
                      'values(?,?,?,?,?,?,?,?,?,0,?) '
                      'on conflict(tid) do update set likes=excluded.likes, comments=excluded.comments, '
                      'gone=0, media_json=excluded.media_json', rows)
        c.executemany('insert or replace into sns_content values(?,?,?)', fingerprints)
        c.executemany('update sns set gone=0 where tid=?', restored)
        gone = []
        if live and (ids is None or ids):
            minimum = min(ts for _, ts in live.values())
            if ids is None:
                tids = {tid for tid, _ in live.values()}
                gone = [(tid,) for tid, in c.execute('select tid from sns where ts>=? and gone=0', (minimum,))
                        if tid not in tids]
            else:
                tids = {tid for tid, _ in live.values()}
                missing = {page_ids[i][0] for i in ids if i in page_ids}
                previous_floor = min((ts for _, ts in page_ids.values()), default=None)
                if previous_floor is None:
                    missing.update(tid for tid, in c.execute('select tid from sns where gone=0 and ts>=?',
                                                             (minimum,)))
                elif minimum < previous_floor:
                    missing.update(tid for tid, in c.execute(
                        'select tid from sns where gone=0 and ts>=? and ts<?', (minimum, previous_floor)))
                gone = [(tid,) for tid in missing - tids]
            c.executemany('update sns set gone=1 where tid=? and ts>=? and gone=0',
                          ((tid, minimum) for tid, in gone))
        if rows or restored or gone:
            archive.kv_set(c, 'sns_prefetch_revision', time.time_ns())
        notes = sqlite_pages.rows(s, 'SnsMessage_tmp3',
                                  'local_id,create_time,type,feed_id,from_username,from_nickname,content', notes_ids)
        c.executemany('insert or replace into sns_notes values(?,?,?,?,?,?,?)', notes)
    if page_ids is not None:
        page_ids.clear()
        page_ids.update(live)
    return len(live)


def refresh_favs(c, mirror_dir):
    p = os.path.join(mirror_dir, 'favorite.db')
    if not os.path.exists(p):
        return 0
    c.executescript(SCHEMA)
    f = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    rows = []
    for lid, typ, ts, x, frm in f.execute('select local_id, type, update_time, content, fromusr from fav_db_item'):
        x = x or ''
        title = parse.tag(x, 'title') or parse.tag(x, 'desc')
        items = [parse.tag(d, 'datadesc') or parse.tag(d, 'datatitle')
                 for d in re.findall(r'<dataitem\b[^>]*>(.*?)</dataitem>', x, _S)]
        text = ' ／ '.join(t for t in [title] + items if t)
        rows.append((lid, typ, ts, frm or '', parse.short(text, 2000)))
    f.close()
    with c:
        c.executemany('insert or replace into favs values(?,?,?,?,?)', rows)
    return len(rows)
