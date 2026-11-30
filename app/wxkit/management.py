"""状态、自检与运维命令；参数定义仍在 cli.build。"""
import os
import sys
import time

from . import archive, config, keys, platform, timeutil


def cmd_status(_db, a):
    from . import daemon, keys, ocr, voice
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
              + ('' if voice.libs_ready() else '（语音组件缺失：重新运行安装包）'))
    else:
        print('档案库：还没建（wx sync）')
    print('密钥：' + ('已保存' if keys.load(acct).get('db') else '没有（wx key）') +
          '；图片密钥：' + ('有' if keys.load(acct).get('img_aes') else '没有（可用 wx key --file PATH 导入）'))



def cmd_doctor(_db, a):
    if not getattr(a, 'report', False):
        _doctor_checks(print)
        return

    from pathlib import Path
    from tempfile import NamedTemporaryFile

    with NamedTemporaryFile(mode='w', encoding='utf-8', delete=False, dir=config.log_dir(),
                            prefix=timeutil.now().strftime('doctor-%Y%m%d-%H%M%S-'), suffix='.txt') as report:
        def emit(line):
            print(line, file=report)

        _doctor_report_metadata(emit)
        _doctor_checks(emit, report=True)
    print(f'诊断报告已保存：{Path(report.name).resolve()}')


def _doctor_report_metadata(emit):
    from . import NAME, __version__
    from .platform.diagnostics import system_description, wechat_install_info

    emit(f'{NAME} v{__version__}')
    emit(f'系统：{system_description()}')

    location, version = wechat_install_info()
    emit(f'微信安装位置：{location or "查询失败"}')
    emit(f'微信版本：{version or "查询失败"}')

    status = config.read_status()
    heartbeat = status.get('heartbeat') if isinstance(status, dict) else None
    try:
        latest = timeutil.fmt(heartbeat, '%Y-%m-%d %H:%M:%S') if heartbeat else None
    except (TypeError, ValueError, OverflowError, OSError):
        latest = None
    emit(f'最近后台心跳（北京时间）：{latest or "查询失败"}')
    import glob
    logs = sorted(glob.glob(os.path.join(config.log_dir(), 'install-*.log')))
    if not logs:
        emit('最近安装日志末尾：查询失败，没有找到 install-*.log（3.x 及更早的安装不写日志）。')
    else:
        try:
            with open(logs[-1], encoding='utf-8', errors='replace') as f:
                tail = f.read().splitlines()[-30:]
        except OSError as error:
            emit(f'最近安装日志末尾：查询失败，{logs[-1]} 读不了（{error}）')
        else:
            emit(f'最近安装日志末尾（{logs[-1]}）：')
            for line in tail:
                emit('  ' + line)


def _doctor_checks(emit, *, report=False):
    import shutil
    from importlib import import_module

    from . import components, voice
    ok = True

    def chk(name, good, hint=''):
        nonlocal ok
        ok &= bool(good)
        emit(f'{"✓" if good else "✗"} {name}' + ('' if good else f' —— {hint}'))
    from . import runtime
    bundled = os.path.normcase(os.path.abspath(sys.executable)).startswith(os.path.normcase(runtime.home()) + os.sep)
    emit(f'运行时：{sys.executable}' + ('（安装包自带）' if bundled else '（不是安装包自带的运行时，重新运行安装包可换成自带的）'))
    emit(f'Python 版本：{sys.version.split()[0]}')
    failed = set()
    for mod, name in (('Crypto.Cipher.AES', 'Crypto'), ('zstandard', 'zstandard'),
                      ('sherpa_onnx', 'sherpa_onnx'), ('pysilk', 'pysilk（silk-python）')):
        try:
            import_module(mod)
        except Exception as e:
            failed.add(name)
            detail = type(e).__name__ if report else f'{type(e).__name__}: {e}'
            chk(f'依赖 {name}', False, f'{detail}。重新运行安装脚本')
        else:
            chk(f'依赖 {name}', True)

    ffmpeg_path = components.ffmpeg()
    ffmpeg_exe = shutil.which(ffmpeg_path) if ffmpeg_path else None
    chk(f'ffmpeg（{ffmpeg_exe or ffmpeg_path or "未找到"}）', ffmpeg_exe,
        '核对 ffmpeg 文件；可用 wx config ffmpeg <路径> 指定')
    model_dir = voice.model_dir() or runtime.model_dir()
    for name in voice.MODEL_FILES:
        file = os.path.join(model_dir, name)
        chk(f'语音模型文件 {name}', os.path.isfile(file), f'未找到 {file}')

    configured = config.load().get('wechat_root')
    roots = [(root, '') for root in ([configured] if configured else platform.root_candidates())]

    seen = set()
    emit('已检查的微信数据根目录')
    for root, hint in roots:
        path = os.path.abspath(root)
        normalized = os.path.normcase(path)
        if normalized not in seen:
            emit(f'  {path}（{"存在" if os.path.isdir(path) else "不存在"}{hint}）')
            seen.add(normalized)

    accounts = config.accounts()
    emit('已发现的微信账号（消息库最近修改时间，北京时间）')
    if not accounts:
        emit('  查询失败：未找到账号目录。核对微信「设置 → 文件管理」中的路径后，'
             '用 wx config wechat_root <目录> 指定。')
    for name, path in accounts:
        modified = config.account_activity(path)
        updated = timeutil.fmt(modified, '%Y-%m-%d %H:%M:%S') if modified else '查询失败：无法读取消息库修改时间'
        emit(f'  {name}（{path}，{updated}）')

    try:
        acct = config.account()
    except SystemExit as e:
        chk('当前微信账号', False, '查询失败' if report else str(e))
    else:
        chk(f'当前微信账号 {acct.name}（{acct.path}）', True)
        if not report and not failed.intersection(('Crypto', 'zstandard')):
            from . import daemon, keys

            try:
                keys.db_key(acct); chk('数据库密钥', True)
            except SystemExit as e:
                chk('数据库密钥', False, str(e))
            chk('图片密钥', keys.load(acct).get('img_aes'), 'wx key --file PATH 导入已有图片密钥')
            good, reason = platform.ocr_available()
            chk('图片文字识别引擎', good, reason)
            chk('后台同步在运行', daemon.is_running(), 'wx daemon start；开机自启：wx daemon install')
            for name, good, hint in platform.doctor_extra(acct):
                chk(name, good, hint)
    if report:
        emit('报告内的检查项均通过' if ok else '部分检查项未通过，见上方记录。')
    else:
        from . import SIGN, CONTACT
        emit('全部正常' if ok else f'有问题，按提示处理；可用 wx doctor --report 保存报告发给开发者（{CONTACT}）')
        emit(SIGN)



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
    if not os.path.isfile(os.path.join(acct.mirror, 'contact.db')):
        # 新装还没拿到钥匙时，以前这里直接甩一大段 Python 报错（2026-11-29 沙盒实测），用户会以为装坏了。
        raise SystemExit('!! 还没有能同步的聊天库：钥匙还没拿到（先运行 wx key），或微信还没登录过、没生成聊天库。拿到钥匙后后台会自动同步。')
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
        print('4.0 起语音组件和模型都随安装包提供，不再单独下载。缺失时重新运行安装包；'
              '用 wx doctor 查看缺的是哪个文件。')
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
