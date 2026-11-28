# -*- coding: utf-8 -*-
"""结果写出：json / jsonl / csv / xlsx / md。

消息记录里有嵌套字段（``xml_parsed`` / ``media_info``），表格类格式
（csv / xlsx）会自动扁平化：嵌套 dict 取常用标量、其余转成 JSON 字符串。
"""

from __future__ import annotations

import csv
import json
import os
import re
from typing import Iterable, Optional

_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# 表格输出时的列顺序（只写存在的列）
MESSAGE_COLUMNS = [
    "id", "time", "timestamp", "type", "type_name", "side", "sender", "sender_wxid",
    "content", "chat_id", "chat_name", "is_group",
]

SUPPORTED_FORMATS = ("json", "jsonl", "csv", "tsv", "xlsx", "md")


def safe_filename(name: str, maxlen: int = 60, fallback: str = "output") -> str:
    s = _INVALID_FILENAME.sub("_", str(name or "")).strip().strip(".")
    s = re.sub(r"\s+", "_", s)
    s = s[:maxlen].strip("._")
    return s or fallback


def ensure_parent(path: str) -> str:
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    return path


def build_path(out_dir: str, name: str, fmt: str, suffix: str = None) -> str:
    """``<out_dir>/<safe name>[-suffix].<fmt>``。"""
    ext = fmt.lower()
    base = safe_filename(name)
    if suffix:
        base = f"{base}_{safe_filename(suffix, 40)}"
    return ensure_parent(os.path.join(out_dir, f"{base}.{ext}"))


def _flatten_value(v):
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if isinstance(v, (list, tuple)):
        if all(isinstance(x, (str, int, float, bool)) for x in v):
            return "; ".join(str(x) for x in v)
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def flatten_record(rec: dict) -> dict:
    return {k: _flatten_value(v) for k, v in (rec or {}).items()}


def collect_columns(records: Iterable[dict], preferred: Iterable[str] = None) -> list:
    seen = []
    preferred = list(preferred or [])
    for rec in records:
        for k in rec:
            if k not in seen:
                seen.append(k)
    cols = [c for c in preferred if c in seen]
    cols += [c for c in seen if c not in cols]
    return cols


def write_records(records: list, path: str, fmt: str,
                  columns: Iterable[str] = None,
                  sheet_name: str = "Sheet1") -> str:
    """把记录列表写成文件，返回路径。``fmt`` 见 :data:`SUPPORTED_FORMATS`。"""
    fmt = (fmt or "json").lower()
    if fmt not in SUPPORTED_FORMATS:
        raise ValueError(f"不支持的格式: {fmt}（可选 {', '.join(SUPPORTED_FORMATS)}）")
    ensure_parent(path)

    if fmt == "json":
        with open(path, "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=False, indent=2)
        return path

    if fmt == "jsonl":
        with open(path, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return path

    flat = [flatten_record(r) for r in records]
    cols = list(columns) if columns else collect_columns(flat)
    cols = [c for c in cols if any(c in r for r in flat)]

    if fmt in ("csv", "tsv"):
        delimiter = "," if fmt == "csv" else "\t"
        # utf-8-sig：Excel 直接双击打开不乱码
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=cols, delimiter=delimiter,
                                   extrasaction="ignore")
            writer.writeheader()
            for r in flat:
                writer.writerow({c: r.get(c, "") for c in cols})
        return path

    if fmt == "xlsx":
        from openpyxl import Workbook
        wb = Workbook(write_only=True)
        ws = wb.create_sheet(title=sheet_name[:31] or "Sheet1")
        ws.append(cols)
        for r in flat:
            ws.append([r.get(c, "") for c in cols])
        wb.save(path)
        return path

    # md：按记录逐条列出（适合直接贴给 agent / 人看）
    lines = []
    for rec in records:
        for k, v in rec.items():
            if isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False)
            lines.append(f"- **{k}**: {'' if v is None else v}")
        lines.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path


def write_json(path: str, obj) -> str:
    return write_records(obj if isinstance(obj, list) else [obj], path, "json")


def append_jsonl(path: str, records: Iterable[dict]) -> str:
    ensure_parent(path)
    with open(path, "a", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


def preview_path(path: Optional[str]) -> Optional[str]:
    return os.path.abspath(path) if path else None
