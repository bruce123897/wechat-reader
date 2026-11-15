"""Windows / macOS 平台接口；每个实现必须完整提供 INTERFACE 中的函数。"""
import sys

if sys.platform == 'win32':
    NAME = 'windows'
else:
    raise RuntimeError('本项目的 v3.0.0 集成版支持 Windows')

INTERFACE = {
    'ocr_available': '检查图片文字引擎，返回可用标志和原因/处理办法。',
    'ocr_engine': '创建可复用的图片文字引擎，支持 recognize(path) 和 close。',
    'root_candidates': '返回微信账号数据根目录候选。',
    'secret_store': '尝试写入平台密钥库，返回是否成功。',
    'secret_fetch': '从平台密钥库读取内容；无记录时返回 None。',
    'secret_protect': '保护即将保存到文件的密钥内容。',
    'secret_unprotect': '解保护文件中的密钥内容。',
    'secure_file': '应用平台密钥文件权限。',
    'set_below_normal': '降低当前后台进程优先级。',
    'set_idle': '将当前语音进程设为空闲优先级。',
    'lock_file': '非阻塞独占锁定文件，失败抛 OSError。',
    'kill_pid': '停止指定后台进程。',
    'voice_python': '选择语音后台使用的 Python。',
    'background_options': '返回平台子进程窗口参数。',
    'daemon_spawn': '启动独立同步后台进程。',
    'autostart_install': '安装平台开机自启并启动后台。',
    'autostart_uninstall': '卸载平台开机自启。',
    'autostart_installed': '查询平台开机自启是否已安装。',
    'autostart_message': '返回平台开机自启成功说明。',
    'doctor_extra': '返回平台附加自检项。',
    'default_output_dir': '返回默认发布输出目录。',
}
__all__ = tuple(INTERFACE)


def __getattr__(name):
    """按需加载完整平台实现，不为缺失接口提供默认行为。"""
    if name not in INTERFACE:
        raise AttributeError(name)
    from importlib import import_module
    if name == 'root_candidates':
        module = import_module('.paths', __name__)
        return getattr(module, NAME + '_root_candidates')
    return getattr(import_module('.' + NAME, __name__), name)
