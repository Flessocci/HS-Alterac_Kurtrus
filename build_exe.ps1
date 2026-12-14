# ============================================================
#  炉石随从高度叠加工具 —— 一键打包免安装单文件 exe（中文版）
#  用法：右键本文件 -> 使用 PowerShell 运行；
#        或在 PowerShell 里执行  powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
#  产物：dist\HearthHeightOverlay.exe
#
#  说明：本文件必须保存为「UTF-8 with BOM + CRLF」。
#  Windows PowerShell 5.1 只有在有 BOM 时才按 UTF-8 解析，
#  否则中文会显示成乱码。
# ============================================================
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

Write-Host "=== 炉石随从高度叠加工具 · 一键打包 ===" -ForegroundColor Cyan

# ---- 选择解释器：优先 python，其次 py -3 ----
$PyExe = $null
$PyPre = @()
$candidates = @(
    @{ Exe = "python"; Pre = @() },
    @{ Exe = "py";     Pre = @("-3") }
)
foreach ($c in $candidates) {
    try {
        & $c.Exe @($c.Pre) --version > $null 2>&1
        if ($LASTEXITCODE -eq 0) { $PyExe = $c.Exe; $PyPre = $c.Pre; break }
    } catch {
        # 该解释器不存在，试下一个
    }
}
if (-not $PyExe) {
    Write-Host "[错误] 未找到 Python。请安装 Python 3.9+ 并勾选 Add python.exe to PATH。" -ForegroundColor Red
    Write-Host "       下载：https://www.python.org/downloads/windows/"
    Read-Host "按回车退出"
    exit 1
}

Write-Host "[1/3] 解释器：" -NoNewline
& $PyExe @PyPre --version

Write-Host "[2/3] 安装依赖 ..."
& $PyExe @PyPre -m pip install --upgrade pip
& $PyExe @PyPre -m pip install -r requirements.txt
& $PyExe @PyPre -m pip install "pyinstaller>=6.0"

Write-Host "[3/3] 使用 PyInstaller 打包 ..."
& $PyExe @PyPre -m PyInstaller --noconfirm --clean hearth_height_overlay.spec
if ($LASTEXITCODE -ne 0) {
    Write-Host "[错误] 打包失败，请查看上方日志。" -ForegroundColor Red
    Read-Host "按回车退出"
    exit 1
}

Write-Host ""
Write-Host "完成！免安装程序：dist\HearthHeightOverlay.exe" -ForegroundColor Green
Write-Host "直接双击即可运行（目标电脑无需安装 Python）。"
Read-Host "按回车退出"
