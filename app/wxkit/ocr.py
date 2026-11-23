"""图片文字后台任务；查询只读 ocrs，不修改消息原文。"""
from contextlib import ExitStack
import os
import sqlite3
import sys
import tempfile
import time

from . import archive, config, media, platform

LIMIT = 100
BUDGET = 60
MAX_ATTEMPTS = 3
RETRY_DELAY = 900
RECENT = 3 * 86400


def exists(c):
    """旧档案没有结果表时保持可读，不创建或迁移表。"""
    return c.execute("select 1 from sqlite_master where type='table' and name='ocrs'").fetchone() is not None


def seed(c):
    """首次回填历史图，随后只检查新入库的消息 ID 范围。"""
    cursor = int(archive.kv_get(c, 'ocr_seed_id', 0))
    newest = c.execute('select max(id) from msgs').fetchone()[0] or 0
    if newest <= cursor:
        return
    with c:
        table = 'msgs not indexed' if cursor else 'msgs'
        c.execute("insert or ignore into ocrs(msg_id,svrid,chat,ts) "
                  f"select id,svrid,chat,ts from {table} where id>? and id<=? and kind='image'",
                  (cursor, newest))
        archive.kv_set(c, 'ocr_seed_id', newest)


def _due(now):
    return "(state=0 or (state=3 and attempts<3) or (state=2 and ts>=?)) and next_try<=?", (now - RECENT, now)


def pending(c):
    """待识别数量含尚未回填的历史图；无表时仍可只读统计。"""
    if not exists(c):
        return c.execute("select count(*) from msgs where kind='image'").fetchone()[0]
    where, args = _due(time.time())
    known = c.execute('select count(*) from ocrs where ' + where, args).fetchone()[0]
    unknown = c.execute("select count(*) from msgs m where m.kind='image' "
                        "and not exists(select 1 from ocrs o where o.msg_id=m.id)").fetchone()[0]
    return known + unknown


def has_pending(c):
    seed(c)
    now = time.time()
    for state, condition, args in ((0, '', ()), (2, 'and ts>=?', (now - RECENT,)),
                                   (3, 'and attempts<3', ())):
        if c.execute('select 1 from ocrs where state=? and next_try<=? ' + condition + ' limit 1',
                     (state, now, *args)).fetchone():
            return True
    return False


def candidates(acct, row):
    """原图、高清图优先；缩略图排最后，并单独标记来源。"""
    files = media.files_for(acct, row)
    return sorted(files, key=lambda p: p.endswith('_t.dat'))


def work(acct, limit=LIMIT, budget=BUDGET):
    """从新到旧识别，达到数量或时间预算即停；每条独立提交可续跑。"""
    c = archive.connect(acct, write=True)
    c.row_factory = sqlite3.Row
    engine = None
    start = time.monotonic()
    n = 0
    try:
        seed(c)
        where, args = _due(time.time())
        jobs = c.execute('select msg_id from ocrs where ' + where + ' order by ts desc,msg_id desc limit ?',
                         args + (int(limit),)).fetchall()
        with ExitStack() as cleanup:
            tmp = cleanup.enter_context(tempfile.TemporaryDirectory(prefix='wxocr_'))
            for (mid,) in jobs:
                if time.monotonic() - start >= budget:
                    break
                row = c.execute("select * from msgs where id=? and kind='image'",
                                (mid,)).fetchone()
                if row is None:
                    continue
                row = dict(row)
                files = candidates(acct, row)
                if not files:
                    with c:
                        c.execute('update ocrs set state=2,next_try=? where msg_id=?',
                                  (time.time() + RETRY_DELAY, mid))
                    n += 1
                    continue
                if engine is None:
                    # 引擎整体不可用不消耗每张图的重试额度。
                    engine = platform.ocr_engine()
                    cleanup.callback(engine.close)  # 先停引擎释放图片句柄，再清临时目录。
                error, waiting = '', False
                for index, src in enumerate(files):
                    try:
                        path = media.save_image(acct, src, os.path.join(tmp, f'{mid}-{index}'))
                        text = engine.recognize(path).strip()
                        source = 'thumb' if src.endswith('_t.dat') else 'original'
                        with c:
                            c.execute('update ocrs set txt=?,chars=?,source=?,state=1,error="",next_try=0 where msg_id=?',
                                      (text, len(''.join(text.split())), source, mid))
                        error = ''
                        break
                    except media.NeedFfmpeg as e:
                        error, waiting = str(e), True
                    except Exception as e:
                        error = str(e)
                if error and waiting:
                    # 等后台下载图片转换组件，不算失败次数。
                    with c:
                        c.execute('update ocrs set state=3,error=?,next_try=? where msg_id=?',
                                  (error, time.time() + RETRY_DELAY, mid))
                elif error:
                    with c:
                        c.execute('update ocrs set state=3,attempts=attempts+1,error=?,next_try=? where msg_id=?',
                                  (error, time.time() + RETRY_DELAY, mid))
                n += 1
                time.sleep(0.1)  # 给交互应用留出空隙；OCR 子进程继承空闲优先级。
        return n
    finally:
        c.close()


if __name__ == '__main__':
    from .daemon import Lock
    lock = Lock(os.path.join(config.DATA, 'ocr.lock'))
    if not lock.acquire():
        sys.exit(0)
    platform.set_idle()
    print(work(config.account(), budget=float(sys.argv[1]) if len(sys.argv) > 1 else BUDGET))
