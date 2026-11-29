' Launch WeChat Controller in background (no console window).
Option Explicit
Dim fso, sh, dir
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir

If Not fso.FileExists(dir & "\wechat_monitor.exe") Then
    MsgBox "wechat_monitor.exe not found in " & dir, vbCritical, "WeChat Controller"
    WScript.Quit 1
End If
If Not fso.FileExists(dir & "\silent-start.vbs") Then
    MsgBox "silent-start.vbs not found in " & dir, vbCritical, "WeChat Controller"
    WScript.Quit 1
End If

' 0 = hidden window, False = do not wait
sh.Run "wscript.exe """ & dir & "\silent-start.vbs""", 0, False
