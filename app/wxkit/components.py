"""运行时组件探测，不加载聊天、归档或密钥模块。"""
import shutil

from . import config


def ffmpeg():
    """依次查找配置路径、PATH 和 imageio-ffmpeg 提供的程序。"""
    found = config.load().get('ffmpeg') or shutil.which('ffmpeg')
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None
