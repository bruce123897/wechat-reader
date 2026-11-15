"""微信 4.x 独立 OCR 进程的 MMMojo 协议；仅依赖标准库。

协议对照：https://github.com/swigger/wechat-ocr 及
https://github.com/MapleREHub/wechat_ocr_sdk（仅参考 ABI/字段，不链接其库）。
"""
import atexit
import ctypes as C
import glob
import os
import re
import threading


def _version(path):
    return tuple(int(n) for n in re.findall(r'\d+', os.path.basename(path)))


def discover():
    """寻找最新完整插件及微信运行库，缺失时给出处理办法。"""
    import winreg
    root = os.path.join(os.environ.get('APPDATA', ''), 'Tencent', 'xwechat', 'XPlugin', 'Plugins', 'WeChatOcr')
    plugins = sorted(glob.glob(os.path.join(root, '*')), key=_version, reverse=True)
    plugin = next((os.path.join(p, 'extracted') for p in plugins
                   if os.path.isfile(os.path.join(p, 'extracted', 'wxocr.dll'))), None)
    if not plugin:
        raise RuntimeError('未找到微信 OCR 插件；请在微信里对图片使用一次“提取文字”下载插件')
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Tencent\Weixin') as key:
            install = winreg.QueryValueEx(key, 'InstallPath')[0]
    except OSError as e:
        raise RuntimeError('未找到微信 InstallPath；请安装并登录微信 4.x') from e
    runtimes = sorted(glob.glob(os.path.join(install, '*')), key=_version, reverse=True) + [install]
    for runtime in runtimes:
        mojo = os.path.join(runtime, 'mmmojo_64.dll')
        host = next((p for p in (os.path.join(runtime, 'Weixin.exe'), os.path.join(install, 'Weixin.exe'))
                     if os.path.isfile(p)), None)
        if os.path.isfile(mojo) and host:
            if C.sizeof(C.c_void_p) != 8:
                raise RuntimeError('微信 OCR 需要 64 位 Python；请安装 64 位 Python 后重新运行安装脚本')
            return plugin, runtime, host
    raise RuntimeError('未找到 mmmojo_64.dll 或 Weixin.exe；请修复微信 4.x 安装')


def _varint(value):
    out = bytearray()
    while value > 127:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def _bytes(field, value):
    return _varint(field * 8 + 2) + _varint(len(value)) + value


def fields(data):
    """读取本协议用到的 protobuf 字段并拒绝截断数据。"""
    pos = 0
    def varint():
        nonlocal pos
        value = 0
        for shift in range(0, 70, 7):
            if pos >= len(data):
                raise ValueError('protobuf varint 截断')
            b = data[pos]; pos += 1
            value |= (b & 127) << shift
            if b < 128:
                return value
        raise ValueError('protobuf varint 超长')
    while pos < len(data):
        tag = varint(); field, wire = tag >> 3, tag & 7
        if not field:
            raise ValueError('protobuf 字段号为 0')
        if wire == 0:
            value = varint()
        elif wire in (1, 2, 5):
            size = varint() if wire == 2 else (8 if wire == 1 else 4)
            if pos + size > len(data):
                raise ValueError('protobuf 内容截断')
            value = data[pos:pos + size]; pos += size
        else:
            raise ValueError('protobuf wire type 不支持')
        yield field, value


def decode(data):
    """返回响应任务编号、错误码和保留换行的全文。"""
    outer = dict(fields(data))
    code = outer.get(2, 0)
    if code >= 2 ** 31:
        code = C.c_int32(code).value
    if 3 not in outer:
        return outer.get(1, 0), code or -1, ''
    lines = []
    for f, value in fields(outer[3]):
        if f == 3:
            text = dict(fields(value)).get(2, b'')
            lines.append(text.decode('utf-8', 'replace'))
    return outer.get(1, 0), code, '\n'.join(lines).strip()


# MMMojo 的 IPC 线程可能在 Stop 返回后回调；保留对象到进程退出，避免悬空函数指针。
_keepalive = []
_initialized = False


def _guard_child():
    """只给当前 Python 的独立 Weixin OCR 子进程降优先级并加退出清理。"""
    from ctypes import wintypes as W
    class Process(C.Structure):
        _fields_ = [('size', W.DWORD), ('usage', W.DWORD), ('pid', W.DWORD), ('heap', C.c_size_t),
                    ('module', W.DWORD), ('threads', W.DWORD), ('parent', W.DWORD),
                    ('priority', W.LONG), ('flags', W.DWORD), ('exe', W.WCHAR * 260)]
    class Basic(C.Structure):
        _fields_ = [('process_time', C.c_int64), ('job_time', C.c_int64), ('flags', W.DWORD),
                    ('min_working', C.c_size_t), ('max_working', C.c_size_t), ('active', W.DWORD),
                    ('affinity', C.c_size_t), ('priority', W.DWORD), ('scheduling', W.DWORD)]
    class Extended(C.Structure):
        _fields_ = [('basic', Basic), ('io', C.c_uint64 * 6), ('process_memory', C.c_size_t),
                    ('job_memory', C.c_size_t), ('peak_process', C.c_size_t), ('peak_job', C.c_size_t)]
    kernel = C.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = W.HANDLE
    kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]; kernel.OpenProcess.restype = W.HANDLE
    kernel.CloseHandle.argtypes = [W.HANDLE]
    kernel.CreateJobObjectW.argtypes = [C.c_void_p, W.LPCWSTR]; kernel.CreateJobObjectW.restype = W.HANDLE
    kernel.SetInformationJobObject.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    kernel.SetPriorityClass.argtypes = [W.HANDLE, W.DWORD]
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [W.HANDLE, C.POINTER(Process)]
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == W.HANDLE(-1).value:
        raise OSError(C.get_last_error(), 'OCR 子进程枚举失败')
    job = None
    try:
        entry = Process(); entry.size = C.sizeof(entry)
        good = kernel.Process32FirstW(snapshot, C.byref(entry))
        while good:
            # 微信主进程和它的插件均不属于当前 Python；只处理我们刚启动的子进程。
            if entry.parent == os.getpid() and entry.exe.lower() == 'weixin.exe':
                process = kernel.OpenProcess(0x101 | 0x200, False, entry.pid)
                if not process:
                    raise OSError(C.get_last_error(), '打开独立 OCR 子进程失败')
                try:
                    if not kernel.SetPriorityClass(process, 0x40):
                        raise OSError(C.get_last_error(), 'OCR 子进程降优先级失败')
                    if job is None:
                        job = kernel.CreateJobObjectW(None, None)
                        info = Extended(); info.basic.flags = 0x2000  # KILL_ON_JOB_CLOSE
                        if not job or not kernel.SetInformationJobObject(job, 9, C.byref(info), C.sizeof(info)):
                            raise OSError(C.get_last_error(), 'OCR 退出清理设置失败')
                    if not kernel.AssignProcessToJobObject(job, process):
                        raise OSError(C.get_last_error(), 'OCR 子进程加入退出清理失败')
                finally:
                    kernel.CloseHandle(process)
            good = kernel.Process32NextW(snapshot, C.byref(entry))
        if job is None:
            raise RuntimeError('未找到本实例启动的独立 OCR 子进程')
        return kernel, job
    except BaseException:
        if job:
            kernel.CloseHandle(job)
        raise
    finally:
        kernel.CloseHandle(snapshot)


class Engine:
    """一轮复用同一个独立 OCR 工作进程；close 只关闭本实例环境。"""
    def __init__(self, timeout=15):
        global _initialized
        plugin, runtime, host = discover()
        self.env = None
        self._job = None
        self.reason = ''
        self.ready = threading.Event()
        self.result = threading.Event()
        self.lock = threading.Lock()
        self.task = 1
        self.answer = None
        self.dll = C.CDLL(os.path.join(runtime, 'mmmojo_64.dll'))
        def fn(name, restype, *args):
            f = getattr(self.dll, name)
            f.restype, f.argtypes = restype, list(args)
            return f
        p, i, u = C.c_void_p, C.c_int, C.c_uint32
        self.create = fn('CreateMMMojoEnvironment', p)
        self.callbacks = fn('SetMMMojoEnvironmentCallbacks', None, p, i, p)
        # 这两个 API 是变参；固定前两个参数，第三个显式传 ctypes 类型。
        self.params = fn('SetMMMojoEnvironmentInitParams', None, p, i)
        self.switch = fn('AppendMMSubProcessSwitchNative', None, p, C.c_char_p, C.c_wchar_p)
        self.start = fn('StartMMMojoEnvironment', None, p)
        self.stop = fn('StopMMMojoEnvironment', None, p)
        self.remove = fn('RemoveMMMojoEnvironment', None, p)
        self.write = fn('CreateMMMojoWriteInfo', p, i, C.c_bool, u)
        self.buffer = fn('GetMMMojoWriteInfoRequest', p, p, C.c_size_t)
        self.send = fn('SendMMMojoWriteInfo', C.c_bool, p, p)
        self.free_write = fn('RemoveMMMojoWriteInfo', None, p)
        self.read = fn('GetMMMojoReadInfoRequest', p, p, C.POINTER(u))
        self.free_read = fn('RemoveMMMojoReadInfo', None, p)
        if not _initialized:
            fn('InitializeMMMojo', None, i, p)(0, None)
            _initialized = True
        def push(req, info, user):
            try:
                size = u()
                ptr = self.read(info, C.byref(size))
                data = C.string_at(ptr, size.value) if ptr and size.value else b''
                if req == 10001:
                    if not dict(fields(data)).get(1):
                        self.reason = '微信 OCR 插件报告不支持识别；请更新微信和 OCR 插件'
                    self.ready.set()
                elif req == 10011:
                    task, code, txt = decode(data)
                    if task == self.task:
                        self.answer = (code, txt)
                        self.result.set()
            except Exception as e:
                self.reason = f'OCR 协议解析失败：{e}'
                self.ready.set(); self.result.set()
            finally:
                self.free_read(info)
        def failed(*args):
            self.reason = '微信 OCR 工作进程断开或启动失败；请更新微信后重试'
            self.ready.set(); self.result.set()
        self._cb = [C.CFUNCTYPE(None, u, p, p)(push),
                    C.CFUNCTYPE(None, C.c_bool, p)(lambda connected, user: None if connected else failed()),
                    C.CFUNCTYPE(None, p)(failed),
                    C.CFUNCTYPE(None, p)(lambda user: None),
                    C.CFUNCTYPE(None, i, p)(failed),
                    C.CFUNCTYPE(None, p, i, p)(lambda data, size, user: None)]
        _keepalive.append(self)
        try:
            self.env = self.create()
            if not self.env:
                raise RuntimeError('CreateMMMojoEnvironment 返回空指针')
            for index, cb in [(1, self._cb[0]), (2, self._cb[0]), (3, self._cb[0]),
                              (4, self._cb[1]), (5, self._cb[2]), (6, self._cb[3]),
                              (7, self._cb[4]), (8, self._cb[5])]:
                self.callbacks(self.env, index, C.cast(cb, p))
            self.params(self.env, 0, i(1))
            self.params(self.env, 2, C.c_wchar_p(host))
            for key, value in [(b'no-sandbox', ''), (b'user-lib-dir', runtime),
                               (b'app-path', plugin), (b'type', 'wxocr')]:
                self.switch(self.env, key, value)
            self.start(self.env)
            if not self.ready.wait(timeout):
                raise RuntimeError('微信 OCR 握手超时（15 秒）；请更新微信并在图片上试一次提取文字')
            if self.reason:
                raise RuntimeError(self.reason)
            self._job = _guard_child()
        except BaseException:
            self.close()
            raise
        atexit.register(self.close)

    def recognize(self, path, timeout=30):
        with self.lock:
            if not self.env or self.reason:
                raise RuntimeError(self.reason or 'OCR 引擎已关闭')
            path = os.path.abspath(os.fspath(path))
            if not os.path.isfile(path):
                raise FileNotFoundError(path)
            self.task += 1
            self.answer = None; self.result.clear()
            data = b'\x08' + _varint(self.task) + _bytes(2, path.encode('utf-8'))
            data += _bytes(6, b'\x08\x01\x10\x01\x18\x00')
            info = self.write(1, False, 10010)
            if not info:
                raise RuntimeError('CreateMMMojoWriteInfo 返回空指针')
            ptr = self.buffer(info, len(data))
            if not ptr:
                self.free_write(info)
                raise RuntimeError('GetMMMojoWriteInfoRequest 返回空指针')
            C.memmove(ptr, data, len(data))
            if not self.send(self.env, info):
                self.free_write(info)
                raise RuntimeError('SendMMMojoWriteInfo 失败')
            if not self.result.wait(timeout):
                self.reason = '微信 OCR 单张识别超时（30 秒）'
                raise RuntimeError(self.reason)
            if self.reason or self.answer is None:
                raise RuntimeError(self.reason or '微信 OCR 响应为空')
            code, text = self.answer
            if code:
                raise RuntimeError(f'微信 OCR 错误码 {code}')
            return text

    def close(self):
        if self.env:
            env, self.env = self.env, None
            self.stop(env)
            self.remove(env)
        if self._job:
            kernel, job = self._job
            self._job = None
            kernel.CloseHandle(job)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
