"""wx 命令入口：python wx.py <命令> …（装好后直接 wx <命令>）。代码在 wxkit/ 里。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from wxkit import runtime  # noqa: E402

# 装过 Anaconda 等的电脑常设 PYTHONHOME/PYTHONPATH：本进程用 -E 已忽略，这里再清掉，后台子进程也继承干净的环境。
runtime.scrub_environment()
runtime.utf8_stdio()

if os.path.isfile(runtime.python()) and os.path.normcase(os.path.realpath(sys.executable)) != os.path.normcase(os.path.realpath(runtime.python())):
    import subprocess

    raise SystemExit(subprocess.call([
        *runtime.command(runtime.python()), '-B', '-X', 'utf8',
        os.path.abspath(__file__), *sys.argv[1:],
    ]))

from wxkit.cli import main  # noqa: E402

if __name__ == '__main__':
    main()
