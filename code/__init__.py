# -*- coding: utf-8 -*-
"""微信控制器 —— 读取本机微信数据库（只读，不含客户端自动化）。

结构
----
::

    code/
      common/   公共层：结果结构 / 路径 / 配置 / 时间 / 输出 / 引擎注入
      atom/     原子函数：只做一件事
      func/     功能函数：由原子函数组合而成
      cli.py    命令行入口

三层的关系::

    cli.py  →  func.*  →  atom.*  →  common.*  →  code/vendor/src（解析引擎精简副本）

用法
----
::

    python -m code.cli status
    python -m code.cli parse --source "D:/xwechat_files/wxid_xxx/db_storage" \\
        --from 2025-01-01 --to 2025-12-31

库调用::

    from code.func import f_status, f_parse
    f_status.status()
    f_parse.parse_database(date_from="2025-01-01", write=False)
"""

__version__ = "0.2.0"
