"""Read system and WeChat installation details for local diagnostic reports."""
import json
import platform
import re
import subprocess


def system_description():
    return f'{platform.system()} {platform.release()} {platform.machine()}'


def wechat_install_info():
    command = (
        'Get-Process Weixin,WeChat -ErrorAction SilentlyContinue '
        '| Where-Object { $_.Path } | Select-Object -First 1 '
        '| ForEach-Object { @{location=$_.Path; version=$_.FileVersionInfo.ProductVersion} } '
        '| ConvertTo-Json -Compress'
    )
    try:
        result = subprocess.run(
            ['powershell', '-NoProfile', '-NonInteractive', '-Command', command],
            capture_output=True, text=True, timeout=8, check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        info = json.loads(result.stdout) if result.stdout.strip() else {}
    except (OSError, UnicodeError, ValueError, subprocess.SubprocessError):
        return None, None
    version = info.get('version')
    match = re.fullmatch(r'\d+(?:\.\d+){1,4}', version) if isinstance(version, str) else None
    return info.get('location'), match.group() if match else None
