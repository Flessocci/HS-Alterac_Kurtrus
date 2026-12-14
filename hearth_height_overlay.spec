# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：把内置模板和高度表一起打进单 exe。

用法（Windows）：
    pyinstaller --noconfirm hearth_height_overlay.spec
产物在 dist/HearthHeightOverlay.exe
"""
import os

block_cipher = None

# 以 .spec 文件所在目录为基准（PyInstaller 会注入 SPECPATH），
# 这样从任意工作目录调用都不会找不到 build_launcher.py / assets。
ROOT = os.path.abspath(globals().get("SPECPATH") or os.getcwd())

a = Analysis(
    [os.path.join(ROOT, "build_launcher.py")],
    pathex=[os.path.join(ROOT, "src")],
    binaries=[],
    datas=[
        (os.path.join(ROOT, "assets", "builtin_templates.npz"), "assets"),
        (os.path.join(ROOT, "assets", "height_table.txt"), "assets"),
    ],
    hiddenimports=[
        "pynput.keyboard._win32",
        "pynput.mouse._win32",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "scipy", "IPython", "jupyter"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="HearthHeightOverlay",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,            # 保留控制台窗口，方便看识别日志与错误
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
