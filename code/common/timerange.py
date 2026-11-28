# -*- coding: utf-8 -*-
"""时间范围解析。

调用方给的是「人话」，这里统一成 Unix 秒级时间戳（本机时区）。

支持写法
--------
============ ==========================================================
``None`` / ``''``  不限
``2026-09-30``     该日 00:00:00；作为**结束**时自动含当天 23:59:59
``2026/9/30`` ``2026.09.30``  同上（宽松分隔符）
``2026-09-30 14:30`` / ``2026-09-30 14:30:05``  精确到分/秒
``1759200000``     已经是时间戳
``今天`` ``昨日`` ``前天``  本机自然日
``7d`` ``24h`` ``30m`` ``2w``  从现在往前推（等价 ``-7d``）
``now``            此刻
============ ==========================================================

解析失败抛 ``ValueError``（由调用方转成 ``ERR_BAD_DATE``）。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

# 项目以本机时区为准（微信库里的 create_time 是 UTC 秒，显示用本地时间）
LOCAL_TZ = datetime.now().astimezone().tzinfo or timezone(timedelta(hours=8))

_REL_RE = re.compile(r"^([+-]?)\s*(\d+)\s*(s|m|h|d|w)$", re.IGNORECASE)
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}

_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%Y.%m.%d %H:%M:%S",
    "%Y.%m.%d %H:%M",
    "%Y.%m.%d",
)

_DAY_WORDS = {"今天": 0, "today": 0, "昨天": 1, "昨日": 1, "yesterday": 1,
              "前天": 2, "the day before yesterday": 2}


def now_ts() -> int:
    return int(datetime.now(tz=LOCAL_TZ).timestamp())


def format_ts(ts: Optional[int], fmt: str = "%Y-%m-%d %H:%M:%S") -> Optional[str]:
    if not ts:
        return None
    return datetime.fromtimestamp(int(ts), tz=LOCAL_TZ).strftime(fmt)


def _day_bounds(days_ago: int) -> Tuple[int, int]:
    d = datetime.now(tz=LOCAL_TZ) - timedelta(days=days_ago)
    start = d.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1) - timedelta(seconds=1)
    return int(start.timestamp()), int(end.timestamp())


def parse_point(value, end_of_day: bool = False, now: int = None):
    """把单个时间点解析成时间戳；空值返回 None。

    Args:
        end_of_day: 仅对「纯日期」生效——结束边界补到当天 23:59:59。
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)

    s = str(value).strip()
    if not s:
        return None
    low = s.lower()
    now = now if now is not None else now_ts()

    if low in ("now", "此刻", "现在"):
        return now

    if low in _DAY_WORDS:
        start, end = _day_bounds(_DAY_WORDS[low])
        return end if end_of_day else start

    m = _REL_RE.match(s)
    if m:
        sign = -1 if m.group(1) == "-" else 1
        n = int(m.group(2))
        unit = m.group(3).lower()
        # "7d" 和 "-7d" 都是「从现在往前 7 天」，只是语义上更自然
        return now - sign * n * _UNIT_SECONDS[unit]

    # 纯数字时间戳
    if re.fullmatch(r"\d{10,13}", s):
        v = int(s)
        return v // 1000 if len(s) == 13 else v

    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(s, fmt)
        except ValueError:
            continue
        dt = dt.replace(tzinfo=LOCAL_TZ)
        ts = int(dt.timestamp())
        if end_of_day and len(fmt) <= 10:  # 只有日期，没有时分秒
            ts += 86399
        return ts

    raise ValueError(
        f"无法识别的时间: {value!r}（支持 2026-09-30 / 2026-09-30 14:30 / "
        f"今天 / 昨天 / 7d / 24h / 时间戳）"
    )


def parse_range(date_from=None, date_to=None,
                now: int = None) -> Tuple[Optional[int], Optional[int]]:
    """解析起止时间，返回 ``(start_ts, end_ts)``；未给的为 None。

    Raises:
        ValueError: 格式无法识别，或起点晚于终点。
    """
    start = parse_point(date_from, end_of_day=False, now=now)
    end = parse_point(date_to, end_of_day=True, now=now)
    if start is not None and end is not None and start > end:
        raise ValueError(f"起始时间 {date_from} 晚于结束时间 {date_to}")
    return start, end


def describe_range(start: Optional[int], end: Optional[int]) -> str:
    left = format_ts(start) or "不限"
    right = format_ts(end) or "不限"
    return f"{left} ~ {right}"
