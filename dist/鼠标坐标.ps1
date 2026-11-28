# 实时鼠标坐标（标微信点位用）
# 双击运行，鼠标移到目标位置读 X/Y，Ctrl+C 停止
# 必须先声明 DPI 感知：否则 125%/150% 缩放下读到的是逻辑像素，
# 会和程序（per-monitor aware，物理像素）差 1.25/1.5 倍。
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System.Runtime.InteropServices;
public class DpiAware {
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[DpiAware]::SetProcessDPIAware() | Out-Null

Write-Host "移动鼠标读坐标（物理像素），Ctrl+C 停止" -ForegroundColor Cyan
while ($true) {
    $p = [System.Windows.Forms.Cursor]::Position
    Write-Host ("`rX={0,-6} Y={1,-6}  " -f $p.X, $p.Y) -NoNewline
    Start-Sleep -Milliseconds 100
}
