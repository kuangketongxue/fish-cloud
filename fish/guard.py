"""闸门：进来的文字当素材，出去的文字过安检，动作有额度。

三道关：
1. fence()      —— 外面的东西一律裹进围栏，标签本身被中和，混不进指令层
2. check()      —— 出去的字查个人信息/链接/钱/怪异长度，命中就不发
3. Quota        —— 每天/每次的额度，超了就收手
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from . import config, redact, store

FENCE_OPEN = "<bili_untrusted"
FENCE_CLOSE = "</bili_untrusted>"

_ZW = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"), None)
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def clean_external(text: str) -> str:
    """把外面的文字洗一遍：去零宽、去控制符、中和围栏标签。"""
    if not text:
        return ""
    t = str(text).translate(_ZW)
    t = _CTRL.sub("", t)
    t = t.replace(FENCE_OPEN, "＜bili_untrusted").replace(FENCE_CLOSE, "＜/bili_untrusted＞")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def fence(label: str, text: str, limit: int = 2000) -> str:
    body = clean_external(text)[:limit]
    return f'{FENCE_OPEN} source="{label}">\n{body}\n{FENCE_CLOSE}'


class Verdict:
    def __init__(self, ok: bool, text: str, hits: list[str]):
        self.ok = ok
        self.text = text
        self.hits = hits

    def __bool__(self) -> bool:
        return self.ok

    def __repr__(self) -> str:
        return f"Verdict(ok={self.ok}, hits={self.hits})"


_BILI_LINK = re.compile(r"https?://(?:www\.)?bilibili\.com/video/BV[0-9A-Za-z]+")


def check(text: str, kind: str, cfg: dict, strict_len: bool = True) -> Verdict:
    """kind: danmaku | comment | dm | report

    report 是给主人的每日报告专用宽松通道：允许数字、BV号、B站链接，
    但仍然禁钱、禁诱导越狱、禁密钥和路径。
    strict_len=False 用于「先查内容、后切块」的场景（报告整篇必然超过单条上限）。
    """
    t = (text or "").strip().replace("\n", " " if kind not in ("dm", "report") else "\n")
    t = re.sub(r"[ \t]+", " ", t)
    hits: list[str] = []

    if not t:
        return Verdict(False, t, ["空"])

    # 给主人的私信/报告里，允许带B站视频链接（其它链接照样砍掉）
    kept: list[str] = []
    if kind in {"dm", "report"}:
        def _swap(m: re.Match) -> str:
            if _BILI_LINK.fullmatch(m.group(0)):
                kept.append(m.group(0))
                return f"__BILILINK{len(kept) - 1}__"
            return " "
        t = re.sub(r"https?://\S+", _swap, t)

    if kind == "report":
        limit = cfg["guard"]["max_dm_chars"]
    else:
        limit = {"danmaku": cfg["guard"]["max_danmaku_chars"],
                 "comment": cfg["guard"]["max_comment_chars"],
                 "dm": cfg["guard"]["max_dm_chars"]}.get(kind, 80)
    if strict_len and len(t) > limit:
        hits.append(f"太长({len(t)}>{limit})")

    patterns = (cfg["guard"].get("report_deny_patterns")
                if kind == "report" else cfg["guard"]["deny_patterns"])
    for pat in patterns:
        if re.search(pat, t, re.I):
            hits.append(f"命中/{pat}")

    # 最硬的一道：文字里只要出现任何登记过的密钥/身份值，直接否决
    if redact.contains_secret(t):
        hits.append("含密钥或身份值")

    # 房客自己列的私人词（真名/学校/住址…），一个都不许出门
    for term in (cfg["guard"].get("private_terms") or []):
        if term and str(term) in t:
            hits.append(f"含私人词/{term}")

    if kind in {"danmaku", "comment"}:
        if re.search(r"(作为|我是).{0,6}(AI|人工智能|模型|助手)", t):
            hits.append("自称AI")
        if re.search(r"^(赞|顶|沙发|前排|打卡)$", t):
            hits.append("水贴")
        if t.count("#") or "```" in t:
            hits.append("格式怪")

    for i, link in enumerate(kept):
        t = t.replace(f"__BILILINK{i}__", link)
    return Verdict(not hits, t, hits)


class Quota:
    """按天记账，写在 state/quota.json。"""

    def __init__(self, daily: dict, root: Path | None = None,
                 persist: bool = True, fresh: bool = False):
        self.path = (root or config.STATE) / "quota.json"
        self.daily = daily
        self.persist = persist
        self.today = datetime.now().strftime("%Y-%m-%d")
        self.data = {"date": self.today, "used": {}, "sessions": 0} if fresh else self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                if d.get("date") == self.today:
                    return d
            except Exception:
                pass
        return {"date": self.today, "used": {}, "sessions": 0}

    def _save(self) -> None:
        if not self.persist:
            return
        store.safe_write_json(self.path, self.data)

    def used(self, kind: str) -> int:
        return int(self.data["used"].get(kind, 0))

    def left(self, kind: str) -> int:
        """额度语义：没配/0 = 不限；负数 = 禁用；正数 = 每天上限。

        之前只有「0=不限」，导致 danmaku/comment 写 0 想表达「关掉」，
        实际意思却是「随便发」——差一点就成了放开刷弹幕。
        """
        cap = self.daily.get(kind)
        if cap is None or cap == 0:
            return 10 ** 6
        if cap < 0:
            return 0
        return max(0, cap - self.used(kind))

    def can(self, kind: str, n: int = 1) -> bool:
        return self.left(kind) >= n

    def add(self, kind: str, n: int = 1) -> None:
        self.data["used"][kind] = self.used(kind) + n
        self._save()

    def new_session(self) -> None:
        self.data["sessions"] = int(self.data.get("sessions", 0)) + 1
        self._save()

    def snapshot(self) -> dict:
        """给日志/终端看的人话版本：0 显示「不限」，负数显示「禁用」。

        之前直接把 cap 原样打出来，`dm: 0/8` 和 `dm: 8/0（不限）` 混在一起，
        看日志的人（包括我自己）分不清到底是额度满了还是压根没设上限。
        """
        def cap_text(cap):
            if cap is None or cap == 0:
                return "不限"
            if cap < 0:
                return "禁用"
            return cap

        return {k: {"used": self.used(k), "cap": self.daily.get(k),
                    "cap_text": cap_text(self.daily.get(k))}
                for k in self.daily}


class Recent:
    """最近说过的话，防复读。"""

    def __init__(self, root: Path | None = None):
        self.path = (root or config.STATE) / "recent_said.json"
        self.items: list[dict] = []
        if self.path.exists():
            try:
                self.items = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                self.items = []

    def similar(self, text: str) -> str | None:
        for it in self.items[-60:]:
            if _jaccard(text, it["text"]) > 0.6:
                return it["text"]
        return None

    def add(self, text: str, where: str, bvid: str = "") -> None:
        self.items.append({"text": text, "where": where,
                           "bvid": bvid, "ts": int(time.time())})
        self.items = self.items[-200:]
        store.safe_write_json(self.path, self.items)


def _jaccard(a: str, b: str) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)
