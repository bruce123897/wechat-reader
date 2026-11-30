"""语音转文字：微信官方「转文字」优先，没有再用本地离线模型（SenseVoice）。

官方结果：用户在手机或电脑上点过「转文字」的语音，微信把文字存在消息的 packed_info_data 里，
入库时直接读出来写进 voices（source='wx'），并且一律覆盖本地模型的结果；本地模型只处理还没有官方结果的语音，
写入时也带条件，不会反过来盖掉官方结果。

后台程序发现有待转的语音时，单独起一个低优先级子进程跑 `python -m wxkit.voice`，转完就退出，
这样平时后台程序本身不用把 200MB 的模型留在内存里。
流程：media_*.db 的 VoiceInfo(svr_id → silk 数据) → silk-python 解码成 16k PCM → SenseVoice 识别。
解码库或识别库缺了（老版本装的 pilk、或安装时没装上）不把语音标成失败，留着等重新运行安装包补齐后再转。
结果写进档案库 voices 表，并补到对应消息的 text 里（[语音 7秒] 转写内容），这样搜索也能搜到。
"""
import array
import glob
import os
import shutil
import sqlite3
import sys
import tempfile
import time

from . import archive, config

MODEL_FILES = ('model.int8.onnx', 'tokens.txt')


def model_dir():
    from . import runtime

    d = os.path.join(config.DATA, 'models', 'sensevoice')
    if all(os.path.exists(os.path.join(d, f)) for f in MODEL_FILES):
        return d
    bundled = runtime.model_dir()
    if all(os.path.isfile(os.path.join(bundled, name)) for name in MODEL_FILES):
        return bundled
    # 本机已有的模型（例如以前装过的工具里带的）直接复制一份过来
    for old in glob.glob(os.path.expanduser(r'~/Documents/*/models/sensevoice')):
        if all(os.path.exists(os.path.join(old, f)) for f in MODEL_FILES):
            os.makedirs(d, exist_ok=True)
            for f in MODEL_FILES:
                shutil.copy2(os.path.join(old, f), d)
            return d
    return None


def _varint(b, i):
    r = s = 0
    while True:
        x = b[i]; i += 1
        r |= (x & 0x7f) << s; s += 7
        if x < 0x80:
            return r, i
        if s > 63:
            raise ValueError('varint')


def _fields(b):
    """极简 protobuf 拆字段：(字段号, 类型, 值)。格式不对抛 ValueError / IndexError。"""
    i = 0
    while i < len(b):
        k, i = _varint(b, i)
        f, w = k >> 3, k & 7
        if w == 0:
            v, i = _varint(b, i)
        elif w == 2:
            n, i = _varint(b, i)
            if i + n > len(b):
                raise ValueError('length')
            v = b[i:i + n]; i += n
        elif w == 5:
            v = b[i:i + 4]; i += 4
        elif w == 1:
            v = b[i:i + 8]; i += 8
        else:
            raise ValueError('wire type')
        yield f, w, v


def official_text(packed):
    """微信官方「转文字」结果：packed_info_data 第 5 段里的第 2 项（第 1 项是状态，2=已转）。没有返回 ''。"""
    if not isinstance(packed, (bytes, bytearray)) or not packed:
        return ''
    try:
        for f, w, v in _fields(bytes(packed)):
            if f == 5 and w == 2:
                for f2, w2, v2 in _fields(v):
                    if f2 == 2 and w2 == 2:
                        return v2.decode('utf-8', 'replace').strip()
    except (ValueError, IndexError):
        pass
    return ''


def record_official(c, items):
    """items：[(svrid, chat, ts, 文字)]。写成官方结果，覆盖本地模型和「无数据/失败」；返回改动条数。
    只写 voices，不开事务；调用方随后对这些 svrid 调 apply_text。"""
    items = [(s, ch, ts, t) for s, ch, ts, t in items if s and t]
    if not items:
        return 0
    before = c.total_changes
    c.executemany("insert into voices(svrid, chat, ts, txt, state, source) values(?,?,?,?,1,'wx') "
                  "on conflict(svrid) do update set txt=excluded.txt, state=1, source='wx' "
                  "where voices.source is not 'wx' or voices.txt is not excluded.txt or voices.state != 1", items)
    return c.total_changes - before


_rec = None


def recognizer(threads=2):
    global _rec
    if _rec is None:
        import sherpa_onnx
        d = model_dir()
        if not d:
            raise RuntimeError('没有语音模型：重新运行安装包（模型随包提供），或把 sensevoice 模型放到 ' + os.path.join(config.DATA, 'models'))
        _rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=os.path.join(d, 'model.int8.onnx'), tokens=os.path.join(d, 'tokens.txt'),
            use_itn=True, num_threads=threads)
    return _rec


def libs_ready():
    """解码库（silk-python，老环境里的 pilk 也行）和识别库都在才返回 True。"""
    import importlib, importlib.util
    importlib.invalidate_caches()   # 后台常驻进程里也要看得到重新安装后补齐的库
    has = lambda m: importlib.util.find_spec(m) is not None
    return (has('pysilk') or has('pilk')) and has('sherpa_onnx')


def _decode(data):
    """silk → 16k 单声道 PCM。v3.0.3 起用 silk-python（各平台都有现成安装包），老环境没补装前退回 pilk。"""
    i = data.find(b'#!SILK_V3')
    if 0 <= i < 16:
        data = data[i:]
    try:
        import pysilk
    except ImportError:
        pysilk = None
    if pysilk:
        import io
        out = io.BytesIO()
        pysilk.decode(io.BytesIO(data), out, 16000)
        return out.getvalue()
    import pilk
    d = tempfile.mkdtemp()
    try:
        s, p = os.path.join(d, 'a.silk'), os.path.join(d, 'a.pcm')
        with open(s, 'wb') as f:
            f.write(data)
        pilk.decode(s, p, pcm_rate=16000)
        with open(p, 'rb') as f:
            return f.read()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def transcribe(data):
    pcm = array.array('h', _decode(data))
    st = recognizer().create_stream()
    st.accept_waveform(16000, [v / 32768 for v in pcm])
    recognizer().decode_stream(st)
    return st.result.text.strip()


def import_legacy(c):
    """旧工具的转写缓存（~/wxdb/voice_cache.db）直接导入，不用重转。"""
    p = os.path.expanduser('~/wxdb/voice_cache.db')
    if archive.kv_get(c, 'voice_legacy') or not os.path.exists(p):
        return 0
    old = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    rows = [(t, s) for s, t in old.execute('select svr_id, txt from v') if t]
    old.close()
    with c:
        c.executemany("update voices set txt=?, state=1, source='local' where svrid=? and source is not 'wx'", rows)
        archive.kv_set(c, 'voice_legacy', len(rows))
    apply_text(c)
    return len(rows)


def apply_text(c, svrids=None):
    """把转写结果补进消息正文。"""
    q = ("update msgs set text = substr(text, 1, instr(text, ']')) || ' ' || "
         "(select txt from voices v where v.svrid = msgs.svrid) "
         "where kind='voice' and svrid in (select svrid from voices where state=1 and txt != ''"
         + (f" and svrid in ({','.join(map(str, svrids))})" if svrids else '') + ')')
    with c:
        c.execute(q)


def _blob(mirror, svrid, conns):
    for m in conns:
        r = m.execute('select voice_data from VoiceInfo where svr_id=?', (svrid,)).fetchone()
        if r and r[0]:
            return r[0]
    return None


def requeue_missing_libs(c):
    """以前因为缺库被标成“识别失败”的语音重新排队（库补上之后调用）。返回条数。"""
    with c:
        return c.execute("update voices set state=0, txt='' where state=2 and source is not 'wx' "
                         "and txt in ('(识别失败:ModuleNotFoundError)', '(识别失败:ImportError)')").rowcount


def pending(c):
    return c.execute("select count(*) from voices where state=0 and source is not 'wx'").fetchone()[0]


def work(acct, limit=None, budget=None):
    """转写待处理语音，新的优先。budget：最多跑多少秒。返回处理条数。"""
    c = archive.connect(acct, write=True)
    if not libs_ready():   # 缺库时一条都不碰，免得整批被标成“识别失败”；重新运行安装包补齐后自动接着转
        c.close()
        return 0
    requeue_missing_libs(c)
    conns = [sqlite3.connect(f'file:{f}?mode=ro', uri=True)
             for f in sorted(glob.glob(os.path.join(acct.mirror, 'media_*.db')))]
    t0 = time.time(); n = 0; done = []
    rows = c.execute("select svrid from voices where state=0 and source is not 'wx' order by ts desc"
                     + (f' limit {int(limit)}' if limit else '')).fetchall()
    for (svrid,) in rows:
        if budget and time.time() - t0 > budget:
            break
        data = _blob(acct.mirror, svrid, conns)
        if not data:
            # 电脑版没下载过这条语音；最近 3 天的先留着，可能稍后才下载
            old = c.execute('select ts from voices where svrid=?', (svrid,)).fetchone()[0] < time.time() - 3 * 86400
            if old:
                with c:
                    c.execute("update voices set state=2 where svrid=? and source is not 'wx'", (svrid,))
            continue
        try:
            txt = transcribe(data); st = 1
        except Exception as e:
            txt = f'(识别失败:{e.__class__.__name__})'; st = 2
        with c:   # 转写期间官方结果可能已经到了：带条件写，绝不覆盖官方
            c.execute("update voices set txt=?, state=?, source='local' where svrid=? and source is not 'wx'",
                      (txt, st, svrid))
        done.append(svrid); n += 1
        if len(done) >= 20:
            apply_text(c, done); done = []
    if done:
        apply_text(c, done)
    for m in conns:
        m.close()
    c.close()
    return n


def _low_priority():
    from . import platform
    platform.set_idle()


if __name__ == '__main__':
    from .daemon import Lock
    if not Lock(os.path.join(config.DATA, 'voice.lock')).acquire():
        sys.exit(0)   # 已经有一个在转了
    _low_priority()
    print(work(config.account(), budget=float(sys.argv[1]) if len(sys.argv) > 1 else None))
