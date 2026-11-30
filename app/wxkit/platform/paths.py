"""轻量数据目录探测，查询无需加载密钥和进程运维实现。"""
import glob
import os


def windows_documents_root_candidates():
    """系统“文档”文件夹的真实位置（注册表 User Shell Folders / Shell Folders 的 Personal，加 OneDrive 文档）。"""
    import winreg

    explorer = r'Software\Microsoft\Windows\CurrentVersion\Explorer'
    documents = []
    for name in ('User Shell Folders', 'Shell Folders'):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, explorer + '\\' + name) as key:
                personal, kind = winreg.QueryValueEx(key, 'Personal')
        except OSError:
            continue
        if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and personal:
            documents.append(os.path.expandvars(personal))

    for name in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial'):
        if os.environ.get(name):
            documents.append(os.path.join(os.environ[name], 'Documents'))
    return [os.path.join(path, 'xwechat_files') for path in documents]


def _read_ini_path(data):
    """微信 config/*.ini 里只有一行数据根目录；依次试 utf-8-sig、utf-16、gbk，去掉空白和结尾的 \\0。"""
    for encoding in ('utf-8-sig', 'utf-16', 'gbk'):
        try:
            path = data.decode(encoding).strip().rstrip('\0').strip()
        except UnicodeError:
            continue
        if path and '\0' not in path and os.path.isdir(path):
            return path
    return None


def windows_ini_roots():
    """%APPDATA%\\Tencent\\xwechat\\config\\*.ini 指向的数据根目录；读不了、解不出、目录不存在都跳过，不抛异常。"""
    from pathlib import Path

    appdata = os.environ.get('APPDATA')
    if not appdata:
        return []
    out = []
    for ini in sorted((Path(appdata) / 'Tencent' / 'xwechat' / 'config').glob('*.ini')):
        try:
            path = _read_ini_path(ini.read_bytes())
        except OSError:
            continue
        if path:
            out += [os.path.join(path, 'xwechat_files'), path]
    return out


def windows_diagnostic_ini_candidates():
    """ini 指向且存在的目录，供 doctor 展示。"""
    return [path for path in windows_ini_roots() if os.path.isdir(path)]


def windows_root_candidates():
    """返回微信账号数据根目录候选：微信自己的 ini → 系统“文档”真实位置（可能被挪到 D 盘或 OneDrive）→ 老位置。"""
    out = windows_ini_roots()
    try:
        out += windows_documents_root_candidates()
    except (OSError, ImportError):
        pass
    out.append(os.path.join(os.path.expanduser('~'), 'Documents', 'xwechat_files'))
    out += [f'{d}:\\xwechat_files' for d in 'CDEFG']
    return out

def macos_root_candidates():
    """返回微信账号数据根目录候选。"""
    home = os.path.expanduser('~')
    CONTAINER = os.path.join(home, 'Library/Containers/com.tencent.xinWeChat/Data')
    out = [
        os.path.join(CONTAINER, 'Documents', 'xwechat_files'),
        os.path.join(home, 'Library', 'Containers', 'com.tencent.xinWeChat',
                     'Data', 'Documents', 'xwechat_files'),
        os.path.join(home, 'Documents', 'xwechat_files'),
        os.path.join(home, 'Library', 'Application Support', 'xwechat_files'),
    ]
    # 老的 WeChat 3.x（com.tencent.xinWeChat 之前）偶尔也放这里，一并探测
    out += glob.glob(os.path.join(home, 'Library', 'Containers', '*WeChat*',
                                  'Data', 'Documents', 'xwechat_files'))
    return out
