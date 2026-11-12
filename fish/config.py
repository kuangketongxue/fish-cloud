"""读配置 + 管路径 + 收拢密钥。

密钥查找顺序（越靠前越优先）：
1. 环境变量 FISH_API_KEY
2. state/secrets.json（推荐，已被 .gitignore 排除）
3. config.yaml 的 llm.api_key（兼容旧写法，但文件容易被分享出去，不建议）

读到之后立刻登记给 redact，之后任何打印/落盘都会自动打码。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import yaml

from . import redact, vault

ROOT = Path(__file__).resolve().parent.parent


def _set_tz() -> None:
    """把进程时区固定成北京时间。

    GitHub Actions 的 runner 是 UTC：9:30（北京）在那边是 02:30，
    不设时区就会被 quiet_hours 当成「鱼在睡觉」直接跳过——云端等于白跑。
    Windows 上 time.tzset 不存在（本机本来就是本地时间），忽略即可。
    """
    if os.name == "nt":
        # Windows 的 TZ 走 POSIX 字符串解析，写 "Asia/Shanghai" 会被算成 UTC，
        # 反而把本机时间搞错 8 小时。本机本来就是北京时间，直接不动。
        return
    try:
        import time as _t
        os.environ["TZ"] = os.environ.get("FISH_TZ") or "Asia/Shanghai"
        _t.tzset()
    except (AttributeError, OSError):
        pass


_set_tz()

STATE = ROOT / "state"
LOGS = ROOT / "logs"
JOURNAL = STATE / "journal"

SECRETS = STATE / "secrets.json"
COOKIES = STATE / "cookies.json"


def _ensure_dirs() -> None:
    for d in (STATE, LOGS, JOURNAL):
        d.mkdir(parents=True, exist_ok=True)


def _read_json(path: Path) -> dict:
    """读加密仓（兼容老的明文 JSON）。"""
    return vault.load(path)


def _pick_api_key(cfg: dict) -> tuple[str, str]:
    """返回 (key, 来源)。来源只用来提示，绝不把 key 本身写出来。"""
    env = os.environ.get("FISH_API_KEY", "").strip()
    if env:
        return env, "env"
    if SECRETS.exists():
        k = str(_read_json(SECRETS).get("api_key") or "").strip()
        if k:
            return k, "secrets.json"
    k = str((cfg.get("llm") or {}).get("api_key") or "").strip()
    return k, ("config.yaml" if k else "none")


def load() -> dict[str, Any]:
    _ensure_dirs()
    with open(ROOT / "config.yaml", "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    key, source = _pick_api_key(cfg)
    cfg.setdefault("llm", {})["api_key"] = key
    cfg["_key_source"] = source

    # 主人 UID 也算身份信息：优先环境变量，其次加密仓，最后才看 config.yaml。
    # 这样公开分享 config.yaml 也不会带出账号。
    master = cfg.setdefault("master", {})
    uid = (os.environ.get("FISH_MASTER_UID")
           or str(_read_json(SECRETS).get("master_uid") or "")
           or str(master.get("uid") or ""))
    master["uid"] = uid.strip()

    # 敏感值一次性登记，之后 redact 全自动打码
    redact.register(key)
    redact.register(str((cfg.get("master") or {}).get("uid") or ""))
    for v in (_read_json(COOKIES).get("cookies") or {}).values():
        redact.register(v)

    return cfg


def get(cfg: dict, path: str, default: Any = None) -> Any:
    cur: Any = cfg
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def save_api_key(key: str) -> None:
    """把 key 写进 state/secrets.json（不进 git），并登记给 redact。"""
    data = _read_json(SECRETS)
    data["api_key"] = key.strip()
    vault.save(SECRETS, data)   # DPAPI 加密后落盘
    redact.register(key)
