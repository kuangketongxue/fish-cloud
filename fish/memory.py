"""三源共用的短期记忆：B站 / 小红书 / GitHub 挖到的东西 + 主人说过的话。

解决的问题：
  三个源各自挖需求，但**跨天没有记忆** —— 今天推「留学信息差」，明天还推一遍；
  主人昨天在私信里说「这个不做」，今天报告照样推给他。

存什么（state/memory.json）：
  reports: 最近 14 天推过的需求（need / score / source / date），用来跨天去重
  chat:    主人最近说的 30 句（截断 120 字），用来理解他当下的偏好
  prefs:   skip（明确说不做）/ want（明确说想做），可由对话自动累积

谁在用：
  - score_needs / daily_report：把 brief() 塞进提示词，避免重复、贴合近况
  - chat_reply：回话前读同一份记忆，聊起来才连贯（人设和记忆共用）
  - run()：跑完把本次结果写回去
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

from . import config, store

# 需求账本：要进仓库（云端靠它去重），里面只有需求名和分数，没有隐私
PATH = config.STATE / "memory.json"
# 主人私信原文：**只留本机**，绝不进仓库
CHAT_PATH = config.STATE / "chat_memory.json"
MAX_REPORT_DAYS = 14
MAX_CHAT = 30


def _empty() -> dict:
    return {"reports": [], "chat": [], "prefs": {"skip": [], "want": []}}


def _read(path) -> dict:
    if not path.exists():
        return {}
    try:
        import json
        return json.loads(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def load() -> dict:
    d = _read(PATH)
    d.setdefault("reports", [])
    d.setdefault("prefs", {})
    d["prefs"].setdefault("skip", [])
    d["prefs"].setdefault("want", [])
    # 聊天记录单独一个文件（不进仓库）
    d["chat"] = _read(CHAT_PATH).get("chat") or []
    return d


def save(d: dict) -> bool:
    ok = store.safe_write_json(PATH, {k: v for k, v in d.items() if k != "chat"})
    store.safe_write_json(CHAT_PATH, {"chat": d.get("chat") or []})
    return ok


def add_report(scored: list[dict]) -> None:
    """跑完记一笔：今天推了哪些需求，分数多少，来自哪个源。"""
    if not scored:
        return
    d = load()
    today = datetime.now().strftime("%Y-%m-%d")
    items = [{"need": str(x.get("need") or "")[:80],
              "score": int(x.get("score") or 0),
              "source": str(x.get("source") or "")} for x in scored]
    d["reports"] = [r for r in d["reports"] if r.get("date") != today]
    d["reports"].append({"date": today, "items": items})
    cutoff = (datetime.now() - timedelta(days=MAX_REPORT_DAYS)).strftime("%Y-%m-%d")
    d["reports"] = [r for r in d["reports"] if r.get("date", "") >= cutoff]
    save(d)


def add_chat(text: str, who: str = "master") -> None:
    """记一句对话（只记主人的话，截断，别让它变成聊天记录库）。"""
    t = (text or "").strip().replace("\n", " ")[:120]
    if not t:
        return
    c = _read(CHAT_PATH).get("chat") or []
    c.append({"ts": int(time.time()), "who": who, "text": t})
    store.safe_write_json(CHAT_PATH, {"chat": c[-MAX_CHAT:]})

    # 原文只留本机；但「偏好」要能被云端读到（否则云端回话会忘了你的态度）。
    # 只提规则能认的短句，不搬原文，避免把私聊搬进仓库。
    low = t.lower()
    if any(k in t for k in ("不做", "不要做", "别做", "没兴趣", "没那经历")):
        _add_pref("skip", t[:40])
    elif any(k in t for k in ("想做", "可以做", "想要", "试试", "靠谱")):
        _add_pref("want", t[:40])


def _add_pref(kind: str, text: str) -> None:
    d = _read(PATH)
    prefs = d.setdefault("prefs", {})
    arr = prefs.setdefault(kind, [])
    if text and text not in arr:
        arr.append(text)
    prefs[kind] = arr[-10:]
    store.safe_write_json(PATH, {k: v for k, v in d.items() if k != "chat"})


def days_ago(date_str: str) -> int:
    try:
        return (datetime.now() - datetime.strptime(date_str, "%Y-%m-%d")).days
    except Exception:
        return 99


def recent_need_texts(days: int = 7) -> list[str]:
    d = load()
    out = []
    for r in d["reports"]:
        if days_ago(r.get("date", "")) <= days:
            out += [i.get("need", "") for i in (r.get("items") or [])]
    return [x for x in out if x]


def brief(days: int = 7) -> str:
    """给模型看的一小段：最近推过什么 + 主人最近说过什么。要短，别抢正文预算。"""
    d = load()
    lines: list[str] = []

    rec = []
    for r in sorted(d["reports"], key=lambda x: x.get("date", ""), reverse=True):
        if days_ago(r.get("date", "")) > days:
            continue
        for i in (r.get("items") or []):
            rec.append(f'{r["date"][5:]} {i.get("need","")[:40]}（{i.get("score")}分）')
    if rec:
        lines.append("【最近 %d 天已经推过的——别重复推，除非有新的硬证据】" % days)
        lines += [f"- {x}" for x in rec[:12]]

    chats = [c for c in d["chat"][-12:] if c.get("who") == "master"]
    if chats:
        lines.append("【主人最近在私信里说过】")
        lines += [f'- {c["text"][:60]}' for c in chats]

    prefs = d.get("prefs") or {}
    if prefs.get("skip"):
        lines.append("【主人明确说过不做】" + "、".join(prefs["skip"][:10]))
    if prefs.get("want"):
        lines.append("【主人明确说过想做】" + "、".join(prefs["want"][:10]))

    return "\n".join(lines)
