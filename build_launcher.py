"""PyInstaller 打包专用入口（与 run.py 等价，但路径处理兼容冻结环境）。"""
import os
import sys


def _bootstrap():
    if getattr(sys, "frozen", False):
        return
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
    if src not in sys.path:
        sys.path.insert(0, src)


_bootstrap()

from hearth_height_overlay.main import main  # noqa: E402

if __name__ == "__main__":
    main()
