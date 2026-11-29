' Start wechat controller in background (no console windows).
Set sh = CreateObject("WScript.Shell")
dir = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
sh.CurrentDirectory = dir
sh.Run "wechat_monitor.exe", 0, False
WScript.Sleep 3000
sh.Run "wechat_reply.exe", 0, False
