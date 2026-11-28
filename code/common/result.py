# -*- coding: utf-8 -*-
"""统一结果结构与错误码。

所有原子函数 / 功能函数对外只返回这个结构，调用方（CLI、agent、别的脚本）
不需要记住每个函数各自的返回格式：

    {"ok": bool, "code": str, "message": str, "data": Any}

- ``ok``      : 是否成功
- ``code``     : 机器可读的错误码，见 :class:`EC`
- ``message``  : 给人看的一句话
- ``data``     : 成功时的载荷（dict / list / None）

失败时**不抛异常**（除 KeyboardInterrupt），把原因编码进 ``code`` + ``message``，
这样 agent 可以直接把结果贴给用户。
"""

from __future__ import annotations

from typing import Any, Optional


class EC:
    """错误码全集。新增码时同步 doc/04-错误码.md。"""

    OK = "OK"

    # 通用
    ERR_INTERNAL = "ERR_INTERNAL"                      # 未预期异常
    ERR_NOT_WINDOWS = "ERR_NOT_WINDOWS"                # 非 Windows 平台
    ERR_NO_DEPS = "ERR_NO_DEPS"                        # 缺第三方依赖
    ERR_NO_ENGINE = "ERR_NO_ENGINE"                    # 找不到解析引擎（code/vendor/src）
    ERR_UNSUPPORTED = "ERR_UNSUPPORTED"                # 不支持的输入 / 参数

    # 微信客户端状态
    ERR_WECHAT_NOT_RUNNING = "ERR_WECHAT_NOT_RUNNING"  # 微信进程没起
    ERR_WECHAT_NOT_LOGGED_IN = "ERR_WECHAT_NOT_LOGGED_IN"  # 起了但没登录
    ERR_NO_MAIN_WINDOW = "ERR_NO_MAIN_WINDOW"          # 登录了但找不到主窗口
    ERR_WX_MULTIPLE_WINDOWS = "ERR_WX_MULTIPLE_WINDOWS"  # 微信有多个可见窗口
    ERR_NO_POINT = "ERR_NO_POINT"                      # 缺少点位（points.json）
    ERR_INPUT = "ERR_INPUT"                            # 输入消息发送失败
    ERR_NO_FILE_DIALOG = "ERR_NO_FILE_DIALOG"          # 点击文件按钮后没出现选择器
    ERR_FILE_SEND_FAILED = "ERR_FILE_SEND_FAILED"      # 文件发送失败（选择器没关闭）

    # 数据目录
    ERR_NO_DB_DIR = "ERR_NO_DB_DIR"                    # 传入路径不存在
    ERR_NO_WECHAT_DATA = "ERR_NO_WECHAT_DATA"          # 路径下不是微信库
    ERR_AMBIGUOUS_ACCOUNT = "ERR_AMBIGUOUS_ACCOUNT"    # 本机多个微信账号

    # 密钥 / 解密
    ERR_NO_KEYS = "ERR_NO_KEYS"                        # 无可用密钥
    ERR_DECRYPT = "ERR_DECRYPT"                        # 解密失败
    ERR_NO_DECRYPTED_DIR = "ERR_NO_DECRYPTED_DIR"      # 已解密目录无效
    ERR_NOT_DECRYPTED = "ERR_NOT_DECRYPTED"            # 目标库仍是加密的

    # 查询 / 解析
    ERR_BAD_DATE = "ERR_BAD_DATE"                      # 时间范围格式错误
    ERR_NO_CONTACT = "ERR_NO_CONTACT"                  # 找不到联系人
    ERR_AMBIGUOUS_CONTACT = "ERR_AMBIGUOUS_CONTACT"    # 联系人匹配到多个
    ERR_CHAT_NOT_FOUND = "ERR_CHAT_NOT_FOUND"          # 找不到会话的消息表
    ERR_NO_CHATS = "ERR_NO_CHATS"                      # 库里没有任何会话
    ERR_NO_MESSAGES = "ERR_NO_MESSAGES"                # 时间范围内没有消息
    ERR_QUERY = "ERR_QUERY"                            # 读库失败

    # 产出
    ERR_OUTPUT = "ERR_OUTPUT"                          # 写文件失败

    _LABELS = {
        OK: "成功",
        ERR_INTERNAL: "未预期异常",
        ERR_NOT_WINDOWS: "当前系统不是 Windows",
        ERR_NO_DEPS: "缺少第三方依赖",
        ERR_NO_ENGINE: "找不到解析引擎",
        ERR_UNSUPPORTED: "不支持的输入或参数",
        ERR_WECHAT_NOT_RUNNING: "微信未启动",
        ERR_WECHAT_NOT_LOGGED_IN: "微信未登录",
        ERR_NO_MAIN_WINDOW: "找不到微信主窗口",
        ERR_WX_MULTIPLE_WINDOWS: "微信有多个可见窗口",
        ERR_NO_POINT: "缺少点位配置",
        ERR_INPUT: "输入失败",
        ERR_NO_FILE_DIALOG: "未出现文件选择器",
        ERR_FILE_SEND_FAILED: "文件发送失败",
        ERR_NO_DB_DIR: "路径不存在",
        ERR_NO_WECHAT_DATA: "未找到微信数据库",
        ERR_AMBIGUOUS_ACCOUNT: "本机存在多个微信账号",
        ERR_NO_KEYS: "没有可用的数据库密钥",
        ERR_DECRYPT: "数据库解密失败",
        ERR_NO_DECRYPTED_DIR: "已解密数据目录无效",
        ERR_NOT_DECRYPTED: "目标库仍是加密状态",
        ERR_BAD_DATE: "时间范围格式错误",
        ERR_NO_CONTACT: "未找到联系人",
        ERR_AMBIGUOUS_CONTACT: "联系人匹配到多个结果",
        ERR_CHAT_NOT_FOUND: "未找到该会话的消息表",
        ERR_NO_CHATS: "库里没有任何会话",
        ERR_NO_MESSAGES: "该时间范围内没有消息",
        ERR_QUERY: "读取聊天数据失败",
        ERR_OUTPUT: "写出结果文件失败",
    }

    @staticmethod
    def label(code: str) -> str:
        return EC._LABELS.get(code, code)


def result(ok: bool, code: str, message: str = "", data: Any = None) -> dict:
    return {"ok": bool(ok), "code": code, "message": message, "data": data}


def ok(message: str = "", data: Any = None) -> dict:
    return result(True, EC.OK, message, data)


def fail(code: str, message: str = "", data: Any = None) -> dict:
    return result(False, code, message or EC.label(code), data)


def is_ok(r: Optional[dict]) -> bool:
    return bool(r) and bool(r.get("ok"))
