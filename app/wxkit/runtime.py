"""随安装包提供的 Python 运行时：位置、启动参数和组件自检。

4.0 起用户电脑上不再建 venv、不再 pip：运行时（Python 3.12 + 全部依赖 + ffmpeg）在打包时装好，
项目安装脚本解到 data/customized/runtime/。所有启动本工具的地方都用 FLAGS：
  -E  忽略 PYTHONHOME / PYTHONPATH 等环境变量（装过 Anaconda 的电脑常设这两个，会让自带 Python 读错标准库）
  -s  不加载用户级 site-packages
不能用 -I：它会去掉脚本所在目录，wx.py 找不到 wxkit。
"""
import os
import sys

FLAGS = ('-E', '-s')
POLLUTING = ('PYTHONHOME', 'PYTHONPATH')


def scrub_environment(environ=None):
    """去掉会污染自带 Python 的环境变量；子进程继承干净的环境。"""
    environ = os.environ if environ is None else environ
    for name in POLLUTING:
        environ.pop(name, None)


def utf8_stdio():
    """-E 会让 PYTHONIOENCODING 失效；这里补回“输出一律 UTF-8”，AI 读管道输出和安装日志都不乱码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError, OSError):
            pass


def home():
    return os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'data', 'customized', 'runtime'))


def python(root=None, windowless=False):
    """自带运行时的 Python 路径（不检查是否存在）。"""
    root = root or home()
    from . import platform
    if platform.NAME == 'windows':
        return os.path.join(root, 'pythonw.exe' if windowless else 'python.exe')
    return os.path.join(root, 'bin', 'python3')


def command(python_exe=None):
    """启动本工具用的解释器前缀：[python, -E, -s]。"""
    return [python_exe or sys.executable, *FLAGS]


def model_dir():
    return os.path.join(os.path.dirname(home()), 'models', 'sensevoice')


def self_check():
    """返回 [(项目, 是否通过, 说明)]：依赖能导入、ffmpeg 可执行、语音模型能被 sherpa-onnx 加载。"""
    from importlib import import_module
    out = []
    for module, label in (('Crypto.Cipher.AES', 'pycryptodome'), ('zstandard', 'zstandard'),
                          ('pysilk', 'silk-python'), ('sherpa_onnx', 'sherpa-onnx'),
                          ('imageio_ffmpeg', 'imageio-ffmpeg')):
        try:
            import_module(module)
        except Exception as error:   # 缺 DLL 时是 ImportError/OSError，原样报出来
            out.append((label, False, f'{type(error).__name__}: {error}'))
        else:
            out.append((label, True, ''))
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        out.append(('ffmpeg', os.path.isfile(exe) and os.access(exe, os.X_OK), exe))
    except Exception as error:
        out.append(('ffmpeg', False, f'{type(error).__name__}: {error}'))
    model = model_dir()
    from .voice import MODEL_FILES
    missing = [name for name in MODEL_FILES if not os.path.isfile(os.path.join(model, name))]
    if missing:
        out.append(('语音模型', False, '缺少 ' + '、'.join(os.path.join(model, name) for name in missing)))
    else:
        try:
            import sherpa_onnx
            sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=os.path.join(model, 'model.int8.onnx'), tokens=os.path.join(model, 'tokens.txt'),
                num_threads=1, use_itn=True)
            out.append(('语音模型', True, model))
        except Exception as error:
            out.append(('语音模型', False, f'{type(error).__name__}: {error}'))
    return out


def main(argv=None):
    """python -E -s -m wxkit.runtime：安装脚本和发版检查用的自检，全部通过退出码 0。"""
    scrub_environment()
    utf8_stdio()
    ok = True
    print(f'运行时：{sys.executable}（Python {sys.version.split()[0]}）')
    for label, good, detail in self_check():
        ok &= good
        print(('✓ ' if good else '✗ ') + label + (f'：{detail}' if detail and not good else ''))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
