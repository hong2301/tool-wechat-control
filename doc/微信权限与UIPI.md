# 微信权限与 UIPI（控制不到窗口的根因）

> 2026-12-12 实测。症状：`send --file` 报 `ERR_NO_FILE_DIALOG`、`status` 报未登录、
> 连 `SetWindowPos` 都移不动微信窗口。

---

## 一句话

**微信以 High（管理员）完整性运行，控制器是 Medium，Windows 的 UIPI 把跨权限的窗口操作全拦了。**

不是点位问题，不是隐藏桌面的问题，也不是代码问题。

---

## 现象

```
send --file          → ERR_NO_FILE_DIALOG（点文件按钮没反应）
status               → 微信已打开但未登录（明明登录着）
SetWindowPos(微信)   → 返回 False，错误码 5（Access Denied），窗口纹丝不动
ShowWindow(HIDE)     → 无效（IsWindowVisible 仍为 True）
SendMessage(WM_*)    → 无效
OpenProcess(微信)    → 错误码 5
```

**共同的错误码 5 = Access Denied**，这是 UIPI 的典型特征。

---

## 判定步骤（三条命令就能确认）

### ① 读两边的完整性级别

```python
# 见本文件末尾附录：il.py
il(os.getpid())          # 本进程
il(微信 pid)             # 每个 Weixin.exe 子进程
```

正常应该两边都是 `Medium`。出问题时：

```
本进程 (ctrl.exe)      Medium
微信子进程             High        ← 问题在这
微信主进程             连 token 都读不到
```

### ② 试一个无害的窗口操作

```python
user32.SetWindowPos(hwnd, 0, x+10, y, 0, 0,
                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOSIZE)
# 返回 False + 错误码 5  → 确认被 UIPI 拦
# GetWindowRect 再取一次，位置没变 → 强化确认
```

**这一步比看点位有效得多**：点位对不对是坐标问题，`SetWindowPos` 失败是权限问题，两者完全不同。

### ③ 排除 hidden_desk / explorer 的干扰

```powershell
Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('HiddenTray.exe','Console.exe') } |
  ForEach-Object { $_.ProcessId.ToString() + ' ' + $_.Name }
```

看它们的完整性级别——**如果 hidden_desk 的组件也是 Medium，就不是它提权启动的微信**。

实测结论：`HiddenTray.exe` / `Console.exe` 都是 Medium，微信的两个 exe manifest 也都是 `asInvoker`，
**所以微信是被别的东西提起来的**（见下节）。

---

## 根因：微信升级程序

```
微信 4.2.1.11（12-03 升级）
  ↓
升级程序需要管理员权限写 C:\Program Files\Tencent\Weixin
  ↓
写完后由它启动新版微信
  ↓
新微信继承 High 完整性
```

**为什么两台机器表现不同**（2026-12-12 对比实测）：

```
sun     微信装在 C:\Program Files\Tencent\Weixin    ← 升级要管理员权限写
        升级后微信变 High  →  UIPI 拦死

comet   微信装在 D:\Weixin\Weixin.exe                ← 普通目录，升级不需要提权
        一直是 Medium     →  从没出过这个问题
```

**所以「同一个版本、同样的代码，一台坏一台好」不奇怪——差异在安装位置。**

判断方法：**看微信主进程的父进程**

```powershell
Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'Weixin.exe' } |
  Select-Object ProcessId, ParentProcessId
# 再查父进程是谁——升级器的父进程通常已经退出
```

实测：微信主进程 5688 的父进程 12208 **已退出**，符合「升级器启动完就退」。

---

## 临时解法：重启微信（普通权限）

```
1. 杀掉所有 Weixin.exe
2. 用普通方式启动（双击 / 从启动器 / 任何非提权途径）
3. 确认 5 个进程全部 Medium
```

**实测有效**：重启后立刻恢复，发文件、窗口操作全部正常。

代价：可能需要重新扫码（微信一般记住登录，实测没要求）。

---

## 长期免维护：三种方案

### 方案 A：控制器也用管理员跑（推荐，一劳永逸）

把开机自启从「HKCU Run」换成「**计划任务 + 最高权限**」：

```powershell
$action  = New-ScheduledTaskAction -Execute "wscript.exe" `
             -Argument '"D:\Program Files\WeChatController\silent-start.vbs"'
$trigger = New-ScheduledTaskTrigger -AtLogOn
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
             -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName "WeChatController" `
  -Action $action -Trigger $trigger -Principal $principal -Force

# 删掉旧的 HKCU Run 项
Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' `
  -Name 'WeChatController' -ErrorAction SilentlyContinue
```

**优点**：微信以后再升级成 High 也不怕，两边同级。
**代价**：每次登录弹一次 UAC（可以接受，登录时本来就要等），或者用「任务计划程序」的「不管用户是否登录都运行」规避。

**注意**：`silent-start.vbs` 不用改——它用 `WScript.ScriptFullName` 定位自己，跟着计划任务的权限走。

### 方案 B：微信降级 + 关自动更新

```
1. 卸载当前微信，装 4.2.1.11 之前的版本
2. 禁用微信自动更新（删/改名 WeChatUpdate.exe，或在设置里关）
```

**优点**：最小改动，什么都不用管。
**缺点**：微信可能强制升级；新版功能用不上。
**风险**：升级程序每次检查都会尝试提权，容易复发。

### 方案 C：每次升级后手动重启微信

不改任何东西，**微信升级后就重启一次**（普通权限）。

**优点**：零配置。
**缺点**：靠人记。症状是「突然发不出文件 + 窗口不动」。

---

## 判断「是不是又犯了这个毛病」

```powershell
# 最快的三条
wechat_ctrl.exe status          # 正常报已登录
wechat_ctrl.exe send --contact 文件传输助手 --text test   # 文本能发（走键盘消息）
wechat_ctrl.exe send --contact 文件传输助手 --file <小文件>  # 文件发不出去 ← 这条就是症状
```

**文本能发、文件发不出** = 大概率是 UIPI（发送文件要点按钮，文本只用键盘）。

> 注：这次实测中键盘消息**看起来**也还能用，但那是流程没检查返回值，不代表真的生效。
> 用「文件发不出去」当判断依据更可靠。

---

## 另一个受影响的：status 的登录检测

同一个 UIPI 会让 `OpenProcess` 失败，导致 `status` 误报「未登录」。

**已修**（`code/atom/wx_login.py`）：改用**独占打开数据库文件**判断，不需要任何进程权限。

```python
CreateFileW(path, GENERIC_READ|GENERIC_WRITE, share_mode=0, ...)
# 微信登录后以共享方式打开 db_storage 的库
# → 独占打开拿到 ERROR_SHARING_VIOLATION(32) → 被锁 → 已登录
```

判定顺序：

```
① 句柄归属（OpenProcess，需要权限，能定位账号目录）
② 独占打开（不需要权限，微信 High 时靠这条）
③ 都失败 → 未登录
```

**这条不依赖权限，以后微信再变 High，status 仍然准。**

---

## UIPI 是**单向**的：高可以控低，低控不了高

这条决定了「谁该是什么权限」：

```
控制器 High  + 微信 Medium   →  正常（高控低允许）
控制器 Medium + 微信 High    →  全挂（低控高被拦）
两边同级别（High/High 或 Medium/Medium） → 正常
```

**所以不是"必须提权"，而是"两边不能反向"。**

推论：

- 微信是普通权限（安装在非 Program Files 目录）→ **控制器也不需要提权**
- 微信被升级器提成 High → 要么把微信降回普通权限，要么把控制器也提到 High

### ⚠️ deploy.ps1 千万不要提权跑

`deploy.ps1` 用管理员权限执行时，它启动的 `wechat_monitor.exe` / `wechat_reply.exe`
**继承 High**。之后：

```
普通权限 Stop-Process  →  Access denied（停不掉）
普通权限读 ExecutablePath →  空（判断实例逻辑失效）
```

实测（comet 那边）：一次提权 deploy 之后，4 个服务进程全是 High，
普通权限 `Stop-Process` 全报 Access denied，得再提权一次才能清掉。

**正确做法**：`deploy.ps1` 用普通权限跑（它本来就不需要提权，只需要目录写权限——见下一节 ACL）。

---

## 部署到 Program Files 时的 ACL 坑

`C:\Program Files` 和 `D:\Program Files` 默认只有**管理员**能写，普通权限的
`silent-start.vbs` / 程序自己写 `log/` 会报 `PermissionError`。

**现象**：新目录建好后第一次 `status` 就失败，日志都写不进去。

**一次性授权**（用管理员 PowerShell 跑一次）：

```powershell
icacls "C:\Program Files\WeChatController" /grant "$env:USERNAME:(OI)(CI)M" /T
```

- `(OI)(CI)` = 继承到子文件和子目录
- `M` = Modify（读写改）
- `/T` = 递归应用到已有内容

**为什么不用整体提权**：程序本身不需要管理员权限，只是需要对自己的目录有写权限。
授一次 ACL 之后，普通权限跑就行（也避开了另一头的 UIPI 问题）。

> 实测：comet 那边改名后第一次 `status` 报 `PermissionError: log/...`，加这条 icacls 就好。
> sun 这边 `D:\Program Files\微信控制器` 早期部署时已经授权过，所以没遇到。

---

## 附录：读进程完整性级别

```python
# il.py
import ctypes, ctypes.wintypes as wt, os

k32 = ctypes.WinDLL('kernel32', use_last_error=True)
adv = ctypes.WinDLL('advapi32', use_last_error=True)

class SIA(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wt.DWORD)]
class TML(ctypes.Structure):
    _fields_ = [("Label", SIA)]

adv.GetTokenInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                    wt.DWORD, ctypes.POINTER(wt.DWORD)]
adv.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
adv.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
adv.GetSidSubAuthority.restype = ctypes.POINTER(wt.DWORD)
adv.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wt.DWORD]
adv.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]

NAMES = {0x1000: "Low", 0x2000: "Medium", 0x3000: "High", 0x4000: "System"}

def il(pid):
    h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return f"OpenProcess 失败 err={ctypes.get_last_error()}"
    tok = wt.HANDLE()
    if not adv.OpenProcessToken(h, 0x0008, ctypes.byref(tok)):   # TOKEN_QUERY
        k32.CloseHandle(h)
        return f"OpenProcessToken 失败 err={ctypes.get_last_error()}"
    size = wt.DWORD(0)
    adv.GetTokenInformation(tok, 25, None, 0, ctypes.byref(size))  # TokenIntegrityLevel
    buf = ctypes.create_string_buffer(size.value)
    adv.GetTokenInformation(tok, 25, buf, size, ctypes.byref(size))
    tml = ctypes.cast(buf, ctypes.POINTER(TML)).contents
    cnt = adv.GetSidSubAuthorityCount(tml.Label.Sid).contents.value
    rid = adv.GetSidSubAuthority(tml.Label.Sid, cnt - 1).contents.value
    k32.CloseHandle(tok); k32.CloseHandle(h)
    return NAMES.get(rid, hex(rid))
```

**踩过的坑**：不设 `argtypes` 时，`Sid` 指针会被当 int 传，报
`OverflowError: int too long to convert`。上面每个函数都显式声明了 argtypes。

---

## 一句话总结

> **控制不到窗口先别怀疑点位，先读两边的完整性级别。**
> `SetWindowPos` 返回错误码 5 = UIPI = 权限不同级，跟坐标无关。
