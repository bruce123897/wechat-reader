"""Windows 平台实现。原 Windows 版的平台相关逻辑集中在这里，行为保持不变。

密钥库：keys.bin 用 DPAPI 加密（只有当前 Windows 用户能解）。
密钥提取：仅用 wx_key.dll 挂钩捕获。
自启：计划任务 wechat-reader-daemon。
"""
import os
import sys
import time

def ocr_available():
    """检查图片文字引擎，返回可用标志和原因/处理办法。"""
    from .windows_ocr import Engine
    try:
        with Engine():
            return True, ''
    except (OSError, RuntimeError) as e:
        return False, str(e) + '；请更新微信并对图片使用一次“提取文字”后重试'


def ocr_engine():
    """创建可复用的图片文字引擎，支持 recognize(path) 和 close。"""
    from .windows_ocr import Engine
    return Engine()


TASK = 'wechat-reader-bruce-daemon'
OLD_TASKS = ('wxkit-daemon',)


# ---------- 数据目录候选 ----------
def root_candidates():
    """返回微信账号数据根目录候选。"""
    from .paths import windows_root_candidates
    return windows_root_candidates()


# ---------- DPAPI 密钥库（文件 keys.bin） ----------
def _blob_cls():
    import ctypes
    import ctypes.wintypes as W

    class B(ctypes.Structure):
        _fields_ = [('n', W.DWORD), ('p', ctypes.POINTER(ctypes.c_char))]
    return B


def _dpapi(data, protect):
    import ctypes
    B = _blob_cls()
    i = B(len(data), ctypes.create_string_buffer(data, len(data))); o = B()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(i), None, None, None, None, 0, ctypes.byref(o)):
        raise OSError('DPAPI 失败')
    out = ctypes.string_at(o.p, o.n); ctypes.windll.kernel32.LocalFree(o.p)
    return out


def secret_protect(blob):
    """保护即将保存到文件的密钥内容。"""
    return _dpapi(blob, True)


def secret_unprotect(data):
    """解保护文件中的密钥内容。"""
    return _dpapi(data, False)


# ---------- 导入来源：旧工具 k.txt、其他 Electron 工具用 safeStorage 存的配置 ----------
















# ---------- 进程优先级 ----------
def set_below_normal():
    """降低当前后台进程优先级。"""
    import ctypes
    ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)


def set_idle():
    """将当前语音进程设为空闲优先级。"""
    import ctypes
    ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x40)


def voice_python(exe):
    """选择语音后台使用的 Python。"""
    if exe.lower().endswith('python.exe'):
        w = exe[:-10] + 'pythonw.exe'
        return w if os.path.exists(w) else exe
    return exe


def daemon_spawn(python_exe, entry, cwd):
    """启动独立同步后台进程。"""
    import subprocess
    w = os.path.join(os.path.dirname(python_exe), 'pythonw.exe')
    return subprocess.Popen([w if os.path.exists(w) else python_exe, '-E', '-s', entry, 'daemon', 'run'], cwd=cwd,
                            creationflags=0x00000008 | 0x00000200,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, close_fds=True)


# ---------- 开机自启（计划任务） ----------
def autostart_install(python_exe, entry, cwd):
    """安装 Windows 计划任务并启动后台。"""
    import subprocess
    exe = python_exe
    w = os.path.join(os.path.dirname(exe), 'pythonw.exe')
    exe = w if os.path.exists(w) else exe
    ps = f'''
$a = New-ScheduledTaskAction -Execute '{exe}' -Argument '-E -s "{entry}" daemon run' -WorkingDirectory '{cwd}'
$t1 = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -Priority 7
$k = New-ScheduledTask -Action $a -Trigger $t1,$t2 -Settings $s -Description 'WeChat for AI 后台同步：把微信新消息实时整理进本地档案库（只读）。维护者 Bruce，微信 bruce_jaychou'
$k.Author = 'Bruce'
Register-ScheduledTask -TaskName '{TASK}' -InputObject $k -Force | Out-Null
Start-ScheduledTask -TaskName '{TASK}'
'''
    r = subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit('!! 计划任务创建失败：' + (r.stderr or r.stdout)[-500:])


def autostart_uninstall():
    """卸载平台开机自启。"""
    import subprocess
    subprocess.run(['powershell', '-NoProfile', '-Command',
                    f"Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false"], capture_output=True)


def autostart_installed():
    """查询平台开机自启是否已安装。"""
    import subprocess
    r = subprocess.run(['schtasks', '/query', '/tn', TASK], capture_output=True)
    return r.returncode == 0


def kill_pid(pid):
    """停止指定后台进程，连同它开的图片识字、语音转写子进程一起停（/T），不留进程占着技能目录。"""
    import subprocess
    subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True)


def secret_store(acct, blob):
    """Windows 使用 DPAPI 文件存储，由公共层原子落盘。"""
    return False


def secret_fetch(acct):
    """Windows 没有独立钥匙串，返回 None 以读取 DPAPI 文件。"""
    return None


def secure_file(path):
    """Windows 密钥文件由 DPAPI 保护，无需 POSIX 权限。"""
    pass


def lock_file(file):
    """以非阻塞方式独占锁文件，关闭句柄时释放。"""
    import msvcrt
    file.seek(0)
    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)


def background_options():
    """返回隐藏子进程窗口的参数。"""
    import subprocess
    return {'creationflags': subprocess.CREATE_NO_WINDOW}


def doctor_extra(acct):
    """返回 Windows 自检的计划任务状态。"""
    return [('开机自启计划任务', autostart_installed(), 'wx daemon install')]


def autostart_message():
    """返回 Windows 开机自启成功说明。"""
    return f'已设置开机自启（计划任务 {TASK}，每 5 分钟检查一次，挂了自动拉起），并已启动'


def default_output_dir():
    """返回默认成品输出目录。"""
    return os.path.join(os.path.expanduser('~'), 'Desktop')
