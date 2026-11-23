"""可选组件后台自动补齐：语音用的 Python 库、语音模型、图片转换组件（ffmpeg）。

安装时不等它们下载；后台发现缺了就开这个子进程去下，失败只记日志，过 RETRY 秒再试。
下好后不用做别的：语音转写和图片识字下一轮自己会用上。
"""
import importlib
import os
import subprocess
import sys

from . import config, media, platform, voice

RETRY = 6 * 3600
INDEXES = ('https://mirrors.aliyun.com/pypi/simple/', 'https://pypi.tuna.tsinghua.edu.cn/simple/', '')


def missing():
    """返回还缺的组件名。"""
    out = []
    if not voice.libs_ready():
        out.append('voice-libs')
    if not voice.model_dir():
        out.append('voice')
    if not media.ffmpeg():
        out.append('ffmpeg')
    if platform.NAME == 'macos':
        from .platform import macos_gadget
        if not macos_gadget.ready():
            out.append('mac-gadget')
    return out


def _pip(packages, ready, label, on_status=print):
    """把 packages 装进当前专用环境；只用现成安装包（--only-binary），绝不在用户电脑上编译。"""
    if ready():
        return True
    for index in INDEXES:
        cmd = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '-q',
               '--only-binary', ':all:', '--retries', '3', '--timeout', '60', *packages]
        if index:
            cmd += ['-i', index, '--trusted-host', index.split('/')[2]]
        on_status(f'正在下载{label}：' + (index or 'pypi.org'))
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=900, **platform.background_options())
        except (OSError, subprocess.TimeoutExpired):
            continue
        importlib.invalidate_caches()
        if result.returncode == 0 and ready():
            on_status(f'{label}已装好。')
            return True
        tail = (result.stderr or b'').decode('utf-8', 'replace').strip().splitlines()[-1:]
        if tail:
            on_status('  ' + tail[0])
    on_status(f'{label}没装上，过几小时后台会再试。')
    return False


def voice_packages():
    """requirements.txt 里「语音组件」那段，和安装脚本共用同一份清单。"""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'requirements.txt')
    try:
        with open(path, encoding='utf-8') as f:
            lines = f.read().splitlines()
    except OSError:
        return ['silk-python>=0.2.6', 'sherpa-onnx>=1.10']
    out, on = [], False
    for line in lines:
        line = line.strip()
        if line.startswith('#') and 'voice' in line:
            on = True
        elif on and line and not line.startswith('#'):
            out.append(line)
    return out or ['silk-python>=0.2.6', 'sherpa-onnx>=1.10']


def install_voice_libs(on_status=print):
    return _pip(voice_packages(), voice.libs_ready, '语音组件', on_status)


def install_ffmpeg(on_status=print):
    """从国内镜像装 imageio-ffmpeg（自带各平台的 ffmpeg），装进当前专用环境。"""
    return _pip(['imageio-ffmpeg'], media.ffmpeg, '图片转换组件', on_status)


def ensure(on_status=print):
    """补齐缺的组件；全部就绪返回 True。"""
    ok = install_voice_libs(on_status)
    if not voice.model_dir():
        from .voice_install import install
        ok = install(on_status) and ok
    if platform.NAME == 'macos':
        from .platform import macos_gadget
        try:
            macos_gadget.install(on_status)
        except RuntimeError:
            on_status('Mac 备用组件没下下来，过几小时后台会再试。')
            ok = False
    return install_ffmpeg(on_status) and ok


if __name__ == '__main__':
    from .daemon import Lock
    lock = Lock(os.path.join(config.DATA, 'extras.lock'))
    if not lock.acquire():
        sys.exit(0)
    platform.set_idle()
    ensure(lambda m: print(m, flush=True))
