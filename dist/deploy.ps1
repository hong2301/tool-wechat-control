# 微信控制器部署/换包脚本
#
# ===== 改这里：目标路径（每台机器不同）=====
param(
    [string]$TargetDir = "C:\Program Files\WeChatController",
    [string]$StageDir  = "$env:TEMP\wxctrl_stage",
    [string[]]$Only = @(),  # 只换这几个（空 = 三个全换）
    [switch]$NoStop,        # 只拷文件，不停/不起进程
    [switch]$KeepBackup     # 备份保留在 <TargetDir>\.bak\ 而不是 %TEMP%
)
# =========================================
#
# 用法：
#   1) 普通权限，把 dist 里的 exe 拷到暂存区：
#        mkdir -p "$TEMP/wxctrl_stage"
#        cp <共享盘>/dist/wechat_*.exe "$TEMP/wxctrl_stage/"
#   2) 提权跑本脚本：
#        powershell -Verb RunAs -File deploy.ps1
#      只换一个：powershell -Verb RunAs -File deploy.ps1 -Only wechat_reply.exe
#
# 不需要提权：
#   只要目标目录的 ACL 允许当前用户 Modify（Program Files 下的目录用
#   icacls /grant 授权过，用户目录天然可写），普通权限就能跑。
#   提权反而更容易出问题：Start-Process -Verb RunAs -Wait 的返回时机不可靠，
#   会出现「UAC 点了是、但脚本其实没执行」的静默失败（2026-11-30 comet 实测）。
#   正确用法：
#     powershell -NoProfile -ExecutionPolicy Bypass -File deploy.ps1 -Only xxx.exe
#
# 为什么不直接从共享盘拷：
#   · 提权进程看不到 Z: 这种用户映射盘
#   · UNC 路径（\\host\share\...）在提权进程里也是**概率性可用**
#     实测同一台机器、同一个目标：21:55 成功 / 22:00 失败
#     → 所以固定走 %TEMP% 中转，确定性 100%
#
# 设计原则：
#   1. 暂存区缺文件 → exit 1，明确说该拷什么。**不要 fallback 猜路径**
#      （fallback 猜错了，错误信息会指向别处，比如误报 "Cannot find drive Z"）
#   2. 拷完回读核对 MD5，打 MATCH / MISMATCH。**不看操作成功，看产物对**

$ErrorActionPreference = "Stop"

$AllExes = @("wechat_ctrl.exe", "wechat_monitor.exe", "wechat_reply.exe")
$Exes = if ($Only.Count -gt 0) {
    if ($Only -contains "all") { $AllExes } else { $Only }
} else { $AllExes }
$Out  = "$env:TEMP\wxctrl_deploy.log"

function L($m) {
    # 双写：屏幕 + 文件。文件写失败（权限/占用）时至少屏幕能看到，
    # 不会出现「脚本跑了但日志一行没写」这种假象。
    Write-Host $m
    try { $m | Out-File $Out -Append -Encoding utf8 -ErrorAction Stop } catch { }
}
"=== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') 部署 ===" | Out-File $Out -Encoding utf8
L "  TargetDir = $TargetDir"
L "  StageDir  = $StageDir"

# ---- 0) 校验暂存区 ----
L "--- 0) 校验暂存区 ---"
if (-not (Test-Path $StageDir)) {
    L "  FAIL 暂存区不存在: $StageDir"
    L "  先以普通权限执行:"
    L "    mkdir -p `"$StageDir`""
    L "    cp <共享盘>/dist/wechat_*.exe `"$StageDir/`""
    Write-Host "FAIL: 暂存区不存在 $StageDir" -ForegroundColor Red
    exit 1
}
foreach ($f in $Exes) {
    $p = Join-Path $StageDir $f
    if (Test-Path $p) {
        L ("  OK  {0,-22} {1,10} B  MD5={2}" -f $f, (Get-Item $p).Length,
            (Get-FileHash $p -Algorithm MD5).Hash.ToLower())
    } else {
        L "  FAIL 暂存区缺 $f"
        Write-Host "FAIL: 暂存区缺 $f" -ForegroundColor Red
        exit 1
    }
}

# ---- 1) 停进程（onefile 运行时文件被锁）----
if (-not $NoStop) {
    L "--- 1) 停进程 ---"
    foreach ($n in @("wechat_reply", "wechat_monitor")) {
        Get-Process -Name $n -ErrorAction SilentlyContinue | ForEach-Object {
            L "  停 $n PID $($_.Id)"
            Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Sleep -Seconds 4
    $still = Get-Process -Name "wechat_monitor", "wechat_reply" -ErrorAction SilentlyContinue
    if ($still) {
        L "  WARN 残留 $($still.Id -join ',')，再等 3 秒"
        Start-Sleep -Seconds 3
    } else {
        L "  已全停"
    }
} else {
    L "--- 1) 跳过停进程（-NoStop）---"
}

# ---- 2) 备份旧 exe ----
L "--- 2) 备份旧 exe ---"
$Bak = if ($KeepBackup) { Join-Path $TargetDir ".bak" } else { "$env:TEMP\wxctrl_exe_bak" }
New-Item -ItemType Directory -Path $Bak -Force | Out-Null
$Ts = Get-Date -Format 'HHmmss'
foreach ($f in $Exes) {
    $p = Join-Path $TargetDir $f
    if (Test-Path $p) {
        Copy-Item $p -Destination (Join-Path $Bak "$f.$Ts") -Force
        L "  备份 $f -> $Bak\$f.$Ts"
    }
}

# ---- 3) 拷（从暂存区）----
L "--- 3) 拷 ---"
foreach ($f in $Exes) {
    try {
        Copy-Item -Path (Join-Path $StageDir $f) -Destination (Join-Path $TargetDir $f) -Force -ErrorAction Stop
        $dst = Join-Path $TargetDir $f
        L ("  OK  {0,-22} {1,10} B  MD5={2}" -f $f, (Get-Item $dst).Length,
            (Get-FileHash $dst -Algorithm MD5).Hash.ToLower())
    } catch {
        L "  FAIL $f : $($_.Exception.Message)"
    }
}

# ---- 4) 回读核对（不看操作成功，看产物对）----
L "--- 4) 回读核对 ---"
$allOk = $true
foreach ($f in $Exes) {
    $src = Join-Path $StageDir $f
    $dst = Join-Path $TargetDir $f
    if ((Test-Path $dst) -and (Test-Path $src)) {
        $ok = ((Get-FileHash $src -Algorithm MD5).Hash -eq (Get-FileHash $dst -Algorithm MD5).Hash)
        if (-not $ok) { $allOk = $false }
        L ("  {0,-22} {1}" -f $f, $(if ($ok) { "MATCH" } else { "MISMATCH" }))
    } else {
        $allOk = $false
        L ("  {0,-22} MISSING" -f $f)
    }
}

if ($allOk) {
    L "  结果: 全部 MATCH"

    # ---- 5) 起进程（之前漏了这步：只停不起，服务会一直挂着）----
    if (-not $NoStop) {
        L "--- 5) 起进程 ---"
        $vbs = Join-Path $TargetDir "silent-start.vbs"
        if (Test-Path $vbs) {
            Start-Process -FilePath "wscript.exe" -ArgumentList "`"$vbs`"" -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 8
            $m = @(Get-Process wechat_monitor -ErrorAction SilentlyContinue)
            $r = @(Get-Process wechat_reply -ErrorAction SilentlyContinue)
            # onefile 刚启动时只看到父进程（子进程还在解包），等 5 秒复查一次，
            # 免得打印出「reply 1 个」让人以为出问题（comet 2026-11-30 实测）。
            if ($r.Count -lt 2 -and $m.Count -ge 1) {
                Start-Sleep -Seconds 5
                $m = @(Get-Process wechat_monitor -ErrorAction SilentlyContinue)
                $r = @(Get-Process wechat_reply -ErrorAction SilentlyContinue)
            }
            L "  monitor: $($m.Count) 个  $($m.Id -join ',')"
            L "  reply:   $($r.Count) 个  $($r.Id -join ',')"
            if ($m.Count -ge 1 -and $r.Count -ge 1) {
                Write-Host "OK: 已启动 monitor $($m.Count) / reply $($r.Count)" -ForegroundColor Green
            } else {
                Write-Host "WARN: 启动后进程数不对（monitor $($m.Count) / reply $($r.Count)），手动查" -ForegroundColor Yellow
            }
        } else {
            L "  WARN 找不到 silent-start.vbs，跳过启动"
            Write-Host "WARN: 目标目录没有 silent-start.vbs，请手动启动" -ForegroundColor Yellow
        }
    } else {
        L "--- 5) 跳过起进程（-NoStop）---"
    }

    Write-Host "OK: 部署完成" -ForegroundColor Green
    exit 0
} else {
    Write-Host "FAIL: 有文件不一致，看 $Out" -ForegroundColor Red
    L "  结果: 有不一致"
    exit 1
}
