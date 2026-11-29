' Start WeChat Controller in background (no console windows).
' Idempotent: if wechat_monitor.exe is already running, do nothing.
' (Without this, calling the launcher twice piles up multiple monitors,
'  and several of them writing reply_state.json corrupt each other.)
Set sh = CreateObject("WScript.Shell")
dir = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
sh.CurrentDirectory = dir

On Error Resume Next
Set wmi = GetObject("winmgmts:")
Set running = wmi.ExecQuery("SELECT ProcessId FROM Win32_Process WHERE Name='wechat_monitor.exe'")
On Error GoTo 0
If IsObject(running) Then
    If running.Count > 0 Then
        WScript.Quit 0
    End If
End If

sh.Run "wechat_monitor.exe", 0, False
WScript.Sleep 3000
sh.Run "wechat_reply.exe", 0, False
