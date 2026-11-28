@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo.
echo   微信控制器
echo   ----------
echo   监听 + 回复 两个窗口，关掉窗口就停
echo.

if not exist "wechat_monitor.exe" (
    echo   [x] 找不到 wechat_monitor.exe
    pause
    exit /b 1
)
if not exist "wechat_reply.exe" (
    echo   [x] 找不到 wechat_reply.exe
    pause
    exit /b 1
)

start "微信-监听" cmd /c "wechat_monitor.exe"
timeout /t 3 >nul
start "微信-回复" cmd /c "wechat_reply.exe"

echo   已启动。日志在同目录 log\ 下。
timeout /t 3 >nul
exit /b 0
