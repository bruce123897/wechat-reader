"""状态、自检与运维命令；参数定义仍在 cli.build。"""
import os
import sys
import time

from . import archive, config, keys, platform, timeutil


def cmd_status(_db, a):
    from . import daemon, ocr, voice
    acct = config.account()
    st = daemon.read_status()
    run = daemon.is_running()
    hb = st.get('heartbeat', 0)
    print(f'账号：{acct.name}')
    print(f'后台同步：{"运行中" if run else "没运行"}' + (f'（pid {st.get("pid")}，心跳 {int(time.time() - hb)} 秒前，'
          f'上轮 {st.get("took")}s，累计 {st.get("cycles")} 轮）' if run and hb else '') +
          (f'；最近错误：{st["error"]}' if st.get('error') else ''))
    if os.path.exists(acct.archive):
        c = archive.connect(acct)
        n, last = c.execute('select count(*), max(ts) from msgs').fetchone()
        rec = c.execute('select count(*) from msgs where recalled_at is not null and kind != "recall"').fetchone()[0]
        print(f'档案库：{n} 条消息，最新 {timeutil.fmt(last) if last else "-"}；已保存撤回原文 {rec} 条；'
              f'大小 {os.path.getsize(acct.archive) >> 20}MB')
        print(f'图片文字：待识别 {ocr.pending(c)} 张')
        print(f'语音：待转 {voice.pending(c)} 条' + ('' if voice.model_dir() else '（没有语音模型）')
              + ('' if voice.libs_ready() else '（语音组件还没装上，可按需安装）'))
    else:
        print('档案库：还没建（wx sync）')
    print('密钥：' + ('已保存' if keys.load(acct).get('db') else '没有（wx key）') +
          '；图片密钥：' + ('有' if keys.load(acct).get('img_aes') else '没有（V2 图片解不开）'))



def cmd_doctor(_db, a):
    from . import daemon, media, voice
    ok = True

    def chk(name, good, hint=''):
        nonlocal ok
        ok &= bool(good)
        print(f'{"✓" if good else "✗"} {name}' + ('' if good else f' —— {hint}'))
    for mod in ('Crypto', 'zstandard'):
        try:
            __import__(mod); chk(f'依赖 {mod}', True)
        except ImportError:
            chk(f'依赖 {mod}', False, '重新运行安装脚本')
    chk('语音组件（silk-python、sherpa-onnx）', voice.libs_ready(),
        '可选组件自动下载由 extras_autoinstall 配置控制')
    try:
        acct = config.account(); chk(f'微信账号 {acct.name}', True)
    except SystemExit as e:
        chk('微信账号', False, str(e)); return
    try:
        keys.db_key(acct); chk('数据库密钥', True)
    except SystemExit as e:
        chk('数据库密钥', False, str(e))
    chk('图片密钥', keys.load(acct).get('img_aes'), '可通过已有密钥文件导入')
    chk('ffmpeg（部分图片需要）', media.ffmpeg(), '可用 wx config ffmpeg <路径>')
    good, reason = platform.ocr_available()
    chk('图片文字识别引擎', good, reason)
    chk('语音模型', voice.model_dir(), '可用 wx voice --install')
    chk('后台同步在运行', daemon.is_running(), 'wx daemon start；开机自启：wx daemon install')
    for name, good, hint in platform.doctor_extra(acct):
        chk(name, good, hint)
    from . import SIGN, CONTACT
    print('全部正常' if ok else f'有问题，按提示处理；可联系本项目维护者（{CONTACT}）')
    print(SIGN)



def cmd_sync(_db, a):
    from . import daemon, ingest, mirror
    acct = config.account()
    if daemon.is_running() and not a.reparse:
        hb = daemon.read_status().get('last_cycle', 0)
        t0 = time.time()
        while time.time() - t0 < 25:
            if daemon.read_status().get('last_cycle', 0) > max(hb, t0 - 1):
                break
            time.sleep(0.5)
        print('后台同步在运行，已是最新（上一轮 ' + timeutil.fmt(daemon.read_status().get('last_cycle', 0), '%H:%M:%S') + '）')
        return
    lk = daemon.Lock(daemon.lock_path())
    if not lk.acquire():
        raise SystemExit('!! 后台程序正在运行，--reparse 前先 wx daemon stop')
    t = time.time()
    mirrors = mirror.Mirror(acct)
    changed = mirrors.update_all()
    while mirrors.scans:
        previous = mirrors.scans.copy()
        changed.update(mirrors.update_all())
        if mirrors.scans == previous:
            raise SystemExit('!! 微信数据正在写入，镜像校对已保存进度。请稍后重新运行 wx sync。')
    ing = ingest.Ingest(acct)
    res = ing.reparse() if a.reparse else ing.run(changed)
    new = sum(v[0] for k, v in res.items() if k.startswith(('message_', 'biz_message_')))
    print(f'同步完成：新消息 {new} 条，用时 {time.time() - t:.1f}s' + ('（已按新规则重新整理全部消息）' if a.reparse else ''))



def cmd_daemon(_db, a):
    from . import daemon
    if a.action == 'run':
        daemon.Daemon().run()
    elif a.action == 'start':
        if daemon.is_running():
            print('已经在运行'); return
        import subprocess
        platform.daemon_spawn(sys.executable, daemon._entry(), os.path.dirname(daemon._entry()))
        for _ in range(20):
            time.sleep(0.5)
            if daemon.is_running():
                print('已启动'); return
        print('!! 没启动起来，看日志 ' + os.path.join(config.log_dir(), 'daemon.log'))
    elif a.action == 'stop':
        pid = daemon.stop(); print(f'已停止 pid {pid}' if pid else '本来就没运行')
    elif a.action == 'install':
        daemon.install_task(); print(platform.autostart_message())
    elif a.action == 'uninstall':
        daemon.uninstall_task(); print('已取消开机自启（后台程序本身用 wx daemon stop 停）')
    else:
        cmd_status(None, a)



def cmd_key(_db, a):
    acct = config.account()
    if a.file:
        try:
            matched = keys.import_file(acct, a.file)
        except keys.KeyFileValidationError as error:
            raise SystemExit(f'!! 导入失败：{error}') from None
        except (OSError, ValueError, TypeError):
            raise SystemExit('!! 导入失败，请检查密钥文件是否属于当前 Windows 用户和微信账号。') from None
        print(f'已导入并验证 {matched} 个数据库的密钥')
    paths = keys.database_paths(acct)
    if not paths:
        raise SystemExit('!! 当前账号没有可验证的加密数据库。')
    for path in paths:
        keys.db_key(acct, path)
    print(f'{len(paths)} 个数据库密钥校验通过')



def cmd_config(_db, a):
    cfg = config.load()
    if a.k is None:
        for k, v in cfg.items():
            print(f'{k} = {v}')
        return
    if a.k not in config.DEFAULTS:
        raise SystemExit(f'!! 没有配置项 {a.k}，可选：' + '、'.join(config.DEFAULTS))
    v = a.v
    if isinstance(config.DEFAULTS[a.k], bool) and v is not None:
        v = str(v).strip().lower() in ('1', 'true', 'yes', 'on', '是', '开')
    elif isinstance(config.DEFAULTS[a.k], int) and v is not None:
        v = int(v)
    cfg[a.k] = v if v not in ('none', 'None', '') else None
    config.save(cfg); print(f'{a.k} = {cfg[a.k]}')



def cmd_voice(db, a):
    if getattr(a, 'install', False):
        from .voice_install import install
        install()
        return
    from . import voice
    c = db.c
    st = dict(c.execute('select state, count(*) from voices group by state').fetchall())
    cols = {r[1] for r in c.execute('pragma table_info(voices)')}
    wx = c.execute("select count(*) from voices where source='wx'").fetchone()[0] if 'source' in cols else 0
    print(f'语音：已转 {st.get(1, 0)}（其中微信官方 {wx}），待转 {voice.pending(c) if wx else st.get(0, 0)}，'
          f'本地没有数据 {st.get(2, 0)}' + ('' if voice.model_dir() else '；没有语音模型'))
    if a.run:
        acct = config.account()
        print(f'转写了 {voice.work(acct, budget=a.run)} 条')
