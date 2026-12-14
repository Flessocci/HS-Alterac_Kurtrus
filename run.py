"""源码方式启动入口：python run.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from hearth_height_overlay.main import main

if __name__ == "__main__":
    main()
