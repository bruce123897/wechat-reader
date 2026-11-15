"""轻量数据目录探测，查询无需加载密钥和进程运维实现。"""
import glob
import os


def windows_root_candidates():
    """返回微信账号数据根目录候选。"""
    out = []
    base = os.path.join(os.environ.get('APPDATA', ''), 'Tencent', 'xwechat', 'config')
    for ini in glob.glob(os.path.join(base, '*.ini')):
        try:
            p = open(ini, encoding='utf-8', errors='ignore').read().strip()
        except OSError:
            continue
        for cand in (os.path.join(p, 'xwechat_files'), p):
            out.append(cand)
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
