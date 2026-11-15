"""可跳过的语音模型安装；每个下载地址有完整超时，不影响文字功能。"""
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile


ARCHIVE = ('https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/'
           'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2')
URLS = ('https://gh.llkk.cc/' + ARCHIVE, 'https://gh-proxy.com/' + ARCHIVE, ARCHIVE)
FILES = ('model.int8.onnx', 'tokens.txt')


def install(on_status=print):
    """依次下载、只取两个常规文件；全部失败返回 False，供安装脚本继续。"""
    from . import config, platform
    model = Path(config.DATA) / 'models/sensevoice'
    if all((model / name).is_file() and (model / name).stat().st_size for name in FILES):
        on_status('语音模型已有，可以直接使用。')
        return True
    os.makedirs(config.DATA, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='voice-model-') as temporary:
        temporary = Path(temporary)
        for index, url in enumerate(URLS, 1):
            on_status('正在下载语音模型，尝试第 %d/%d 个地址；这个地址最多等两分钟。' % (index, len(URLS)))
            archive = temporary / 'download.tar.bz2'
            try:
                result = subprocess.run(
                    ['curl', '-fL', '--silent', '--show-error', '--connect-timeout', '10',
                     '--max-time', '120', '--speed-limit', '1024', '--speed-time', '15',
                     '-o', str(archive), url], capture_output=True, timeout=130,
                    **platform.background_options())
                if result.returncode:
                    continue
                with tarfile.open(archive, 'r:bz2') as package:
                    members = {}
                    for item in package.getmembers():
                        name = item.name.rsplit('/', 1)[-1]
                        if name in FILES and item.isfile() and 0 < item.size <= 512 * 1024 * 1024:
                            if name in members:
                                raise ValueError('下载包中模型文件重复')
                            members[name] = item
                    if set(members) != set(FILES):
                        raise ValueError('下载包中模型文件不完整')
                    for name, member in members.items():
                        with package.extractfile(member) as source, (temporary / name).open('wb') as target:
                            shutil.copyfileobj(source, target)
                model.mkdir(parents=True, exist_ok=True)
                for name in FILES:
                    shutil.copyfile(temporary / name, model / (name + '.tmp'))
                for name in FILES:
                    os.replace(model / (name + '.tmp'), model / name)
                on_status('语音模型已装好。')
                return True
            except (OSError, ValueError, tarfile.TarError, subprocess.TimeoutExpired):
                continue
    on_status('语音模型下载失败，已跳过，不影响文字和图片。以后网络好时运行 wx voice --install 再补。')
    return False
