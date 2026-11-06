"""记账：看过什么、说过什么、今天日记写成什么样。"""
from __future__ import annotations

import json
import time
from datetime import datetime

from . import config, redact, store


class Seen:
    def __init__(self, persist: bool = True):
        self.path = config.STATE / "seen.json"
        self.persist = persist
        self.data: dict[str, dict] = {}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {}

    def has(self, bvid: str) -> bool:
        return bvid in self.data

    def mark(self, bvid: str, title: str, verdict: str) -> None:
        self.data[bvid] = {"title": title, "verdict": verdict, "ts": int(time.time())}
        if not self.persist:
            return
        if len(self.data) > 800:
            keep = sorted(self.data.items(), key=lambda kv: kv[1].get("ts", 0))[-800:]
            self.data = dict(keep)
        if not store.safe_write_json(self.path, self.data):
            print("[warn] seen.json 没写上，本趟看过的记录可能丢", flush=True)

    def count_today(self) -> int:
        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        return sum(1 for v in self.data.values() if v.get("ts", 0) >= start)


def log_event(event: dict) -> None:
    day = datetime.now().strftime("%Y-%m-%d")
    p = config.LOGS / f"{day}.jsonl"
    payload = redact.deep({"ts": int(time.time()), **event})
    try:
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass


def append_daily(text: str) -> None:
    day = datetime.now().strftime("%Y-%m-%d")
    p = config.JOURNAL / f"{day}.md"
    if not p.exists():
        p.write_text(f"# {day} 大肥鱼出门记录\n\n", encoding="utf-8")
    with open(p, "a", encoding="utf-8") as f:
        f.write(text.rstrip() + "\n\n")


def today_entries() -> str:
    day = datetime.now().strftime("%Y-%m-%d")
    p = config.JOURNAL / f"{day}.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""
