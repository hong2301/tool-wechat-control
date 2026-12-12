# 技能包（给 pi 加载）

这个目录是 **wechat_ctrl 技能的唯一源**。改了这里，跑
`python code/build_exe.py ctrl` 会把它同步到 `dist/skill/`。

## 部署到 pi

```
skill/SKILL.md  →  ~/.pi/agent/skills/wechat-ctrl/SKILL.md
dist/wechat_ctrl.exe →  ~/.pi/agent/skills/wechat-ctrl/wechat_ctrl.exe
```

目录里**只有两个文件**：

```
SKILL.md              技能说明（功能函数 + 使用习惯）
wechat_ctrl.exe       命令级 exe
```

不要往里放：

```
data/  log/           运行产物（跑命令时会自动生成，不属于技能包）
鼠标坐标.ps1          点位标定工具（只在换分辨率/窗口位置时临时用）
config.example.json   配置模板（配置在 ~/.wechat_controller/，靠 SKILL.md 说明就够）
```

## 为什么不再单独放「技能仓库」

技能是这个项目的产物（SKILL.md 和 exe 都跟着项目走），
放在 `library/repository/skills/` 会变成两份源，改的时候容易漏一边。

现在只有两份，职责清楚：

```
项目 skill/        源（git 管理）
~/.pi/agent/skills/   部署产物（pi 实际加载的位置）
```

comet 那边从 `<共享盘>/微信控制器/dist/skill/` 拷。
