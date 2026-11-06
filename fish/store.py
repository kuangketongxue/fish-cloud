"""并发与落盘。

两件事：
1. 出门锁：同一时刻只允许一个 run.py 在跑。定时任务和手动跑撞车时会重复
   点赞/发弹幕，还可能同时写同一个文件导致 PermissionError。
2. 安全落盘：辅助账本（额度、看过、种子、游标…）写失败不许拖垮整趟。
   原子写 + 短重试 + 失败只返回 False。

注意：cookie / API key 走 vault.py 的 DPAPI 加密仓，不经这里。
"""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import config

LOCK_FILE = config.STATE / "run.lock"
STALE_SECONDS = 8 * 60       # 超过 8 分钟视为上次崩了留下的死锁（一趟最长约 6 分钟）


def acquire_lock(verbose: bool = True) -> bool:
    """写一个带时间戳的锁。拿不到说明已经有一趟在跑。

    注意：**不删文件，只覆盖写**。WorkBuddy 环境有 safe-delete 守卫，
    工作区内的 unlink 会被拦截并卡住 10 秒。
    """
    config._ensure_dirs()
    now = time.time()
    if LOCK_FILE.exists():
        try:
            d = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
            age = now - float(d.get("ts") or 0)
            if not d.get("done") and age < STALE_SECONDS:
                if verbose:
                    print(f"[跳过] 已经有一趟在跑（{int(age)}秒前开始），这趟不重复出门")
                return False
        except Exception:
            pass
    safe_write_json(LOCK_FILE, {"pid": os.getpid(), "ts": now, "done": False})
    return True


def release_lock() -> None:
    """不删文件，只打完成标记，让下一次能直接覆盖。"""
    try:
        safe_write_json(LOCK_FILE, {"pid": os.getpid(),
                                    "ts": time.time(), "done": True})
    except Exception:
        pass


@contextmanager
def outing(verbose: bool = True):
    got = acquire_lock(verbose)
    try:
        yield got
    finally:
        if got:
            release_lock()


def safe_write_json(path: Path, obj: Any, retries: int = 3) -> bool:
    """原子写 JSON。失败只返回 False，绝不抛。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        for i in range(retries):
            try:
                os.replace(tmp, path)
                return True
            except OSError:
                time.sleep(0.15 * (i + 1))
        return False
    except Exception:
        return False
