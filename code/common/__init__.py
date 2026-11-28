# -*- coding: utf-8 -*-
"""公共层：所有模块只依赖它，它不依赖 atom/func。

- :mod:`common.result`     统一结果结构 + 错误码
- :mod:`common.paths`      项目 / data / 个人配置目录
- :mod:`common.config`     配置、密钥、点位读写
- :mod:`common.engine`     定位并注入解析引擎（code/vendor/src）
- :mod:`common.timerange`  时间范围解析
- :mod:`common.output`     json / jsonl / csv / xlsx / md 写出
"""

from .result import EC, fail, is_ok, ok, result  # noqa: F401
