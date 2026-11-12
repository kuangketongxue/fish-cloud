"""云端探测：GitHub Actions 的机房 IP + 无头 Chromium，能不能读小红书。

只做判定，不产出、不写队列。结论看最后那行 JSON。
用法（云端）：
  XHS_STATE='{...}' python xhs_cloud_probe.py
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import time

HOME = "https://www.xiaohongshu.com/explore"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def main() -> int:
    from playwright.sync_api import sync_playwright

    raw = os.environ.get("XHS_STATE") or ""
    try:
        state = json.loads(raw)
        cookies = state.get("cookies") or []
    except Exception:
        cookies = []
    out = {"cookies": len(cookies), "feed_cards": 0, "note_ok": False,
           "comments": 0, "note_title": "", "verdict": "unknown"}

    shots = pathlib.Path("shots")
    shots.mkdir(exist_ok=True)

    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        ctx = b.new_context(locale="zh-CN", viewport={"width": 1280, "height": 900},
                            user_agent=UA)
        if cookies:
            try:
                ctx.add_cookies(cookies)
            except Exception as e:
                out["cookie_error"] = str(e)[:120]
        page = ctx.new_page()
        page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
        time.sleep(8)
        out["url"] = page.url[:120]
        out["title"] = page.title()[:60]
        out["feed_cards"] = page.locator("section.note-item").count()
        page.screenshot(path=str(shots / "feed.png"))

        if out["feed_cards"]:
            href = None
            try:
                href = page.locator("section.note-item a.cover").first.get_attribute("href")
            except Exception:
                pass
            if href:
                full = href if href.startswith("http") else "https://www.xiaohongshu.com" + href
                try:
                    page.goto(full, wait_until="domcontentloaded", timeout=60000)
                    time.sleep(8)
                    for _ in range(3):
                        page.mouse.wheel(0, 1000)
                        time.sleep(2)
                    t = page.locator("#detail-title")
                    out["note_title"] = (t.first.inner_text(timeout=3000)[:40]
                                         if t.count() else "")
                    out["note_ok"] = bool(out["note_title"])
                    out["comments"] = page.locator(".comment-item").count()
                    page.screenshot(path=str(shots / "note.png"))
                except Exception as e:
                    out["note_error"] = str(e)[:120]

        b.close()

    if out["feed_cards"] >= 5 and out["comments"] >= 1:
        out["verdict"] = "cloud_ok"
    elif out["feed_cards"] >= 5:
        out["verdict"] = "feed_ok_comments_blocked"
    elif out["feed_cards"] > 0:
        out["verdict"] = "weak"
    else:
        out["verdict"] = "blocked"
    print("PROBE_RESULT " + json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
