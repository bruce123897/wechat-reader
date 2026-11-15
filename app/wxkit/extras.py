"""可选组件后台自动补齐：语音模型、图片转换组件（ffmpeg）。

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
    if not voice.model_dir():
        out.append('voice')
    if not media.ffmpeg():
        out.append('ffmpeg')
    return out


def install_ffmpeg(on_status=print):
    """从国内镜像装 imageio-ffmpeg（自带各平台的 ffmpeg），装进当前专用环境。"""
    if media.ffmpeg():
        return True
    for index in INDEXES:
        cmd = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '-q',
               '--retries', '3', '--timeout', '60', 'imageio-ffmpeg']
        if index:
            cmd += ['-i', index, '--trusted-host', index.split('/')[2]]
        on_status('正在下载图片转换组件：' + (index or 'pypi.org'))
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=900, **platform.background_options())
        except (OSError, subprocess.TimeoutExpired):
            continue
        importlib.invalidate_caches()
        if result.returncode == 0 and media.ffmpeg():
            on_status('图片转换组件已装好。')
            return True
    on_status('图片转换组件没下下来，过几小时后台会再试。')
    return False


def ensure(on_status=print):
    """补齐缺的组件；全部就绪返回 True。"""
    ok = True
    if not voice.model_dir():
        from .voice_install import install
        ok = install(on_status) and ok
    return install_ffmpeg(on_status) and ok


if __name__ == '__main__':
    from .daemon import Lock
    lock = Lock(os.path.join(config.DATA, 'extras.lock'))
    if not lock.acquire():
        sys.exit(0)
    platform.set_idle()
    ensure(lambda m: print(m, flush=True))
