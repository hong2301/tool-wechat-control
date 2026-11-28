# 实时鼠标坐标（标微信点位用）
# 双击运行，把鼠标移到目标位置，记下 X/Y，Ctrl+C 停止
Add-Type -AssemblyName System.Windows.Forms
Write-Host "移动鼠标读坐标，Ctrl+C 停止" -ForegroundColor Cyan
while ($true) {
    $p = [System.Windows.Forms.Cursor]::Position
    Write-Host ("`rX={0,-5} Y={1,-5}  " -f $p.X, $p.Y) -NoNewline
    Start-Sleep -Milliseconds 100
}
