"""唯一出口：任何要打印、写日志、发出去、落盘的文字，都必须过一遍 redact()。

为什么要有这个：散在各处的 print/log 迟早漏一处。把脱敏做成单一收口，
新增代码只要走 say() / log_event() / save_json() 就自动安全。

两级：
1. 已知值（运行时注册：API key、cookie 值、主人 UID）——直接按字符串替换，最可靠
2. 形态（正则：sk-xxx、SESSDATA=xxx、Bearer xxx…）——兜住没注册到的
"""
from __future__ import annotations

import re
from typing import Any

_REGISTERED: set[str] = set()

# 太短的值不注册，否则会把正常文字打码
MIN_SECRET_LEN = 8

_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "sk-***"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{20,}\b"), "***JWT***"),
    (re.compile(r"(?i)\b(SESSDATA|bili_jct|DedeUserID__ckMd5|DedeUserID|"
                r"bili_ticket|sid|buvid3|buvid4|access_key)=([^;&\s\"']{6,})"),
     r"\1=***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1***"),
    (re.compile(r"(?i)(authorization[\"']?\s*[:=]\s*)[^\s,}\"']+"), r"\1***"),
    (re.compile(r"qrcode_key=[0-9a-f]{8,}"), "qrcode_key=***"),
    (re.compile(r"(?i)(api[_-]?key[\"']?\s*[:=]\s*)[\"']?[A-Za-z0-9_\-]{12,}"),
     r"\1***"),
]


def register(value: Any) -> None:
    """登记一个必须永远打码的值。"""
    v = str(value or "").strip()
    if len(v) >= MIN_SECRET_LEN:
        _REGISTERED.add(v)


def register_many(values) -> None:
    for v in values or []:
        register(v)


def registered_count() -> int:
    return len(_REGISTERED)


def contains_secret(text: Any) -> bool:
    """文字里有没有出现已登记的密钥/身份值（用于出站前拦一道）。"""
    t = str(text or "")
    if not t:
        return False
    for s in _REGISTERED:
        if s in t:
            return True
    return any(p.search(t) for p, _ in _PATTERNS[:2])


def redact(text: Any) -> str:
    """把密钥、cookie、身份值换成 ***。除了给人看的地方，一律先过这里。"""
    if text is None:
        return ""
    t = text if isinstance(text, str) else str(text)
    # 长的先替换，避免短值先替换把长值切碎
    for s in sorted(_REGISTERED, key=len, reverse=True):
        if s in t:
            t = t.replace(s, "***")
    for pat, rep in _PATTERNS:
        t = pat.sub(rep, t)
    return t


def deep(value: Any) -> Any:
    """递归脱敏一个 dict/list/str 结构，用于日志和 JSON 落盘。"""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: deep(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [deep(v) for v in value]
    return value
