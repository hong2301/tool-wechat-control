' Start WeChat Controller in background (no console windows).
'
' Idempotent, scoped to THIS folder: if this folder's wechat_monitor.exe is
' already running, do nothing.
'
' Why path-based and not name-based: on 2026-11-30 boot there were two Run
' keys pointing at two different installs. The old one started first, so a
' name-only check made the new one skip starting reply -- the service ran a
' stale monitor with no reply at all.
Set sh = CreateObject("WScript.Shell")
dir = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
sh.CurrentDirectory = dir

On Error Resume Next
Set wmi = GetObject("winmgmts:")
Set running = wmi.ExecQuery("SELECT ProcessId, ExecutablePath FROM Win32_Process WHERE Name='wechat_monitor.exe'")
On Error GoTo 0
If IsObject(running) Then
    mine = LCase(dir)
    For Each p In running
        If Not IsNull(p.ExecutablePath) Then
            If InStr(LCase(p.ExecutablePath), mine) > 0 Then
                WScript.Quit 0
            End If
        End If
    Next
End If

sh.Run "wechat_monitor.exe", 0, False
WScript.Sleep 3000
sh.Run "wechat_reply.exe", 0, False
