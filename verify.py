"""验货：别信本地日志，直接去B站查鱼到底干了什么。

    python verify.py            # 查账本里所有发言
    python verify.py --today    # 只查今天

对每条「发弹幕 / 发评论」，去对应视频的弹幕池或评论区找原文 + 鱼自己的账号；
另外列出个人空间「最近点赞」的视频。查不到就明说查不到，不拿本地日志凑数。
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import time
import zlib
from pathlib import Path

from fish import config, redact
from fish.bili import Bili, BiliError

SAID = config.STATE / "recent_said.json"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", action="store_true")
    a = ap.parse_args()

    b = Bili.from_file(config.COOKIES)
    try:
        me = b.me()
    except BiliError as e:
        print("登录失效:", redact.redact(str(e)))
        return 1
    uid = int(me["mid"])
    print(f"账号：{me.get('uname')}（{uid}）· 硬币 {me.get('money')}")

    items = json.loads(SAID.read_text(encoding="utf-8")) if SAID.exists() else []
    if a.today:
        today = datetime.date.today()
        items = [x for x in items
                 if datetime.date.fromtimestamp(x["ts"]) == today]

    print(f"\n=== 发言反查（{len(items)} 条）===")
    cache: dict[str, tuple[list[str], list[str], str]] = {}

    def load(bvid: str):
        if bvid in cache:
            return cache[bvid]
        v = b.view(bvid)
        cid = v["cid"]
        # 弹幕池：主力走 comment 域名，api 域名容易 412 限流；限流必须如实标出来
        dms: list[str] = []
        limited = False
        for url, kw in ((f"https://comment.bilibili.com/{cid}.xml", {}),
                        ("https://api.bilibili.com/x/v1/dm/list.so", {"params": {"oid": cid}})):
            try:
                r = b.s.get(url, timeout=20, **kw)
                if r.status_code != 200:
                    limited = True
                    continue
                raw = r.content
                try:
                    txt = zlib.decompress(raw).decode("utf-8", "ignore")
                except Exception:
                    txt = raw.decode("utf-8", "ignore")
                found = re.findall(r"<d [^>]*>(.*?)</d>", txt, re.S)
                if found:
                    dms = found
                    limited = False
                    break
            except Exception:
                limited = True
            time.sleep(1)
        try:
            d = b._get("https://api.bilibili.com/x/v2/reply",
                       params={"type": 1, "oid": v["aid"], "sort": 0,
                               "ps": 20, "pn": 1}, where="reply")
            reps = [(x.get("content") or {}).get("message", "")
                    for x in ((d or {}).get("replies") or [])
                    if int((x.get("member") or {}).get("mid", 0) or 0) == uid]
        except BiliError:
            reps = []
        cache[bvid] = (dms, reps, v["title"][:26], limited)
        return cache[bvid]

    ok = miss = skip = unknown = 0
    for x in items:
        t = datetime.datetime.fromtimestamp(x["ts"]).strftime("%m-%d %H:%M")
        bv = x.get("bvid", "")
        if not bv:
            print(f"  ⚠️  {t} 没有视频编号，无法反查：{x['text'][:26]}")
            skip += 1
            continue
        dms, reps, title, limited = load(bv)
        if x["where"] == "danmaku" and limited and not dms:
            unknown += 1
            print(f"  ⚠️  {t} 弹幕池被限流，本次无法确认：{x['text'][:22]}")
            continue
        hay = dms if x["where"] == "danmaku" else reps
        hit = any(x["text"][:8] in h for h in hay)
        ok, miss = (ok + 1, miss) if hit else (ok, miss + 1)
        print(f"  {'✅' if hit else '❌'} {t} [{x['where']:<7}] "
              f"{x['text'][:24]:<26} @ {title}")

    print(f"\n结果：{ok} 条在B站查到 / {miss} 条确实没查到 / "
          f"{unknown} 条接口限流无法确认 / {skip} 条缺编号")

    print("\n=== 最近动态（日报发在这里）===")
    try:
        for d in b.own_dynamics(4):
            flag = "✅" if d["text_len"] > 0 else "⚠️ 空动态"
            print(f'  {flag} {d["time"]:<8} {d["text_len"]:>5}字  {d["id"]}')
            if d["text"]:
                print("     ", d["text"].splitlines()[0][:60])
    except BiliError as e:
        print("  查询失败:", redact.redact(str(e)))

    print("\n=== 最近点赞（个人空间）===")
    try:
        d = b._get("https://api.bilibili.com/x/space/like/video",
                   params={"vmid": uid, "pn": 1, "ps": 10}, where="like-list")
        for it in ((d or {}).get("list") or [])[:8]:
            print("  ·", (it.get("title") or "")[:50])
    except BiliError as e:
        print("  查询失败:", redact.redact(str(e)))
    return 0 if miss == 0 and skip == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
