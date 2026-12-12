# 技能包（给 pi 加载）

`skill/SKILL.md` 是这份技能的**源**（git 管理）。改它，跑
`python code/build_exe.py ctrl` 会同步到 `dist/skill/`。

## 三个位置的关系

```
项目 skill/SKILL.md                     源（git 管理，唯一改的地方）
  ↓ build_exe.py ctrl
项目 dist/skill/                        打包快照（SKILL.md + wechat_ctrl.exe）
  ↓ 手动同步
library/repository/skills/wechat-ctrl/  技能收集库（所有项目的技能汇总在这）
  ↓ 部署
~/.pi/agent/skills/wechat-ctrl/         部署产物（pi 实际加载的位置）
```

**`library/repository/skills/` 是所有技能（不只这个）的收集目录**，
分散在 `basic / qichacha-api / 媒体 / 论文 / wechat-ctrl`。
这个项目改动后要同步一份过去，别只留项目里一份——那是「收集」的用途，不是重复源。

## 技能目录里只放两个文件

```
SKILL.md              技能说明（功能函数 + 使用习惯）
wechat_ctrl.exe       命令级 exe
```

不要放：

```
data/  log/           跑命令时自动生成的运行产物（不属于技能包）
鼠标坐标.ps1          点位标定临时工具（换分辨率/窗口位置时才用）
config.example.json   配置在 ~/.wechat_controller/，靠 SKILL.md 说明就够
```

## 同步命令

```powershell
$src = "Z:\library\chocolate_factory\tool\微信控制器\dist\skill"
Copy-Item "$src\*" "Z:\library\repository\skills\wechat-ctrl\" -Force
Copy-Item "$src\*" "$env:USERPROFILE\.pi\agent\skills\wechat-ctrl\" -Force
```
