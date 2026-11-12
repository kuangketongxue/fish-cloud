"""小红书采集：借浏览器环境读笔记正文和评论，产出「需求素材」进投喂队列。

为什么不直接用 requests：
  小红书每个接口都要求 x-s / x-t 签名（按 URL + 时间戳 + cookie 里的 a1 实时算），
  拿 cookie 直接请求会被判伪造请求。这里不逆向签名，让页面自己的 JS 去算，
  我们只读它渲染出来的内容和它拿回来的 JSON。

两个实测坑（2026-11-12）：
  1. 打开笔记**必须带 xsec_token**（从列表链接里带过来）。只拼 /explore/{id}
     会提示「当前笔记暂时无法浏览，请打开App扫码查看」——那是 token 缺失，不是风控。
  2. **搜索接口会软限**（返回空结果，不报错、不给验证码）。所以主路径走首页推荐流。

用法：
  python xhs.py                    # 采一轮：首页推荐流里挑几篇，读评论
  python xhs.py --notes 4          # 采几篇（默认 3）
  python xhs.py --show             # 只看会采到什么，不写队列
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime

from fish import config, store, vault

STATE_FILE = config.STATE / "xhs_state.json"
PROFILE = config.STATE / "xhs_profile"
HOME = "https://www.xiaohongshu.com/explore"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _queue_path():
    # 单一待办队列：18:00 采集、次日 9:30 消费，按日期分文件会读不到
    return config.STATE / "queue" / "pending.json"


def _load_queue() -> list[str]:
    p = _queue_path()
    if not p.exists():
        return []
    try:
        return [str(x) for x in (json.loads(p.read_text(encoding="utf-8")) or [])]
    except Exception:
        return []


def _push_queue(text: str) -> bool:
    p = _queue_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    items = _load_queue()
    items.append(text[:20000])
    return store.safe_write_json(p, items)


def _num(x) -> int:
    """点赞数可能是 '1.2万' / '4369' / 数字。"""
    if isinstance(x, (int, float)):
        return int(x)
    s = str(x or "").strip().replace("+", "")
    m = re.match(r"([\d.]+)\s*万", s)
    if m:
        return int(float(m.group(1)) * 10000)
    m = re.match(r"([\d.]+)\s*亿", s)
    if m:
        return int(float(m.group(1)) * 100000000)
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


def _cookies(cloud: bool) -> list:
    """云端从环境变量读登录态，本机从加密仓读。"""
    if cloud:
        try:
            return (json.loads(os.environ.get("XHS_STATE") or "{}")
                    .get("cookies") or [])
        except Exception:
            return []
    try:
        return (vault.load(STATE_FILE) or {}).get("cookies") or []
    except Exception:
        return []


class Xhs:
    def __init__(self, headless: bool = False, cloud: bool = False):
        from playwright.sync_api import sync_playwright
        self.cloud = cloud
        self._pw = sync_playwright().start()
        self.b = None
        if cloud:
            # 云端没有本机 Chrome：用 playwright 自带的 chromium，无头跑
            self.b = self._pw.chromium.launch(headless=True)
            self.ctx = self.b.new_context(
                locale="zh-CN", viewport={"width": 1280, "height": 900},
                user_agent=UA)
        else:
            PROFILE.mkdir(parents=True, exist_ok=True)
            # 持久化配置：复用同一个 profile，指纹/缓存稳定，比每次新开更不像机器人
            self.ctx = self._pw.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE), channel="chrome", headless=headless,
                chromium_sandbox=True,      # 不加这个 Chrome 顶部会弹「--no-sandbox」黄条
                locale="zh-CN", viewport={"width": 1280, "height": 900},
                user_agent=UA)
        ck = _cookies(cloud)
        if ck:
            try:
                self.ctx.add_cookies(ck)
            except Exception:
                pass
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.bag: list[dict] = []
        self.page.on("response", self._on_resp)

    def _on_resp(self, resp):
        if "/comment/" in resp.url:
            try:
                self.bag.append(resp.json())
            except Exception:
                pass

    def close(self):
        try:
            self.ctx.close()
        except Exception:
            pass
        if self.b is not None:
            try:
                self.b.close()
            except Exception:
                pass
        try:
            self._pw.stop()
        except Exception:
            pass

    # ---------- 首页推荐流 ----------
    def feed(self, scrolls: int = 3) -> list[dict]:
        self.page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
        time.sleep(6)
        for _ in range(scrolls):
            self.page.mouse.wheel(0, 1200)
            time.sleep(2)
        out, seen = [], set()
        cards = self.page.locator("section.note-item")
        n = min(cards.count(), 40)
        for i in range(n):
            try:
                href = cards.nth(i).locator("a.cover").first.get_attribute("href") or ""
            except Exception:
                continue
            if "/explore/" not in href:
                continue
            nid = href.split("/explore/")[-1].split("?")[0]
            if nid in seen:
                continue
            seen.add(nid)
            like, title = 0, ""
            try:
                txt = cards.nth(i).inner_text().strip().splitlines()
                if txt:
                    title = txt[0].strip()[:60]
                    m = re.search(r"(\d[\d.]*万?)", txt[-1])
                    if m:
                        like = _num(m.group(1))
            except Exception:
                pass
            out.append({
                "id": nid, "title": title,
                "url": href if href.startswith("http") else f"https://www.xiaohongshu.com{href}",
                "liked": like,
            })
        out.sort(key=lambda x: x["liked"], reverse=True)
        return out

    # ---------- 一篇笔记：标题 + 评论 ----------
    def note(self, item: dict, max_comments: int = 20) -> dict | None:
        self.bag.clear()
        self.page.goto(item["url"], wait_until="domcontentloaded", timeout=60000)
        time.sleep(8)
        for _ in range(5):
            self.page.mouse.wheel(0, 900)
            time.sleep(1.8)
        # 有「展开更多评论」就点一下
        for sel in ("text=展开更多评论", ".show-more", "div.end-container .btn"):
            try:
                loc = self.page.locator(sel).first
                if loc.count():
                    loc.click(timeout=3000)
                    time.sleep(2.5)
                    break
            except Exception:
                continue
        title = ""
        for sel in ("#detail-title", "div.title", "h1"):
            try:
                loc = self.page.locator(sel).first
                if loc.count():
                    title = loc.inner_text(timeout=3000).strip()
                    if title:
                        break
            except Exception:
                continue
        if not title:
            return None
        comments = []
        for payload in self.bag:
            for c in ((payload or {}).get("data") or {}).get("comments") or []:
                txt = (c.get("content") or "").strip()
                if txt:
                    comments.append({"text": txt, "like": _num(c.get("like_count"))})
        if not comments:      # 兜底：读 DOM
            try:
                items = self.page.locator(".comment-item")
                for i in range(min(items.count(), max_comments)):
                    t = items.nth(i).inner_text().strip()
                    if t:
                        comments.append({"text": t.replace("\n", " ")[:300], "like": 0})
            except Exception:
                pass
        # 评论自身也要有热度：几十赞的附和说明不了什么
        floor = int(((config.load().get("source") or {}).get("xiaohongshu") or {})
                    .get("comment_min_like", 100) or 0)
        if floor:
            kept = [c for c in comments if c["like"] >= floor]
            if kept:
                comments = kept
        comments.sort(key=lambda x: x["like"], reverse=True)
        return {"id": item["id"], "title": title,
                "liked": item.get("liked", 0),
                "comments": comments[:max_comments]}


def collect(n_notes: int = 3, show_only: bool = False, cloud: bool = False) -> int:
    x = Xhs(headless=False, cloud=cloud)
    blocks = []
    try:
        cfg = (config.load().get("source") or {}).get("xiaohongshu") or {}
        kws = [str(k) for k in (cfg.get("interest_keywords") or [])]

        print("走首页推荐流…")
        items = x.feed(scrolls=4)
        print(f"候选笔记 {len(items)} 篇")
        if not items:
            # 分清「登录失效」和「页面改版」：前者要你重新扫码，后者要改代码
            url = ""
            try:
                url = x.page.url or ""
            except Exception:
                pass
            if "/login" in url:
                print("❌ 小红书登录态已失效（页面跳到了登录页）")
                print("   续期：本机跑 python xhs_login.py 扫码，"
                      "再把 state/xhs_state.json 更新到 GitHub Secret XHS_STATE")
                return 2
            print("一篇都没拿到（可能是页面结构变了，或首页流为空）")
            return 1

        # 排序原则（2026-11-12 用户定）：**热度第一，兴趣只是加权**
        # 刚需只在热门笔记的评论区里看得出来；兴趣词只能把同类内容往前挪一点，
        # 不能因为它不命中就把高热的笔记筛掉。
        boost = float(cfg.get("interest_boost", 1.35) or 1.35)
        min_liked = int(cfg.get("min_liked", 500) or 0)
        for it in items:
            hay = (it.get("title") or "").lower()
            it["_hit"] = any(k.lower() in hay for k in kws) if kws else False
            it["_score"] = it.get("liked", 0) * (boost if it["_hit"] else 1.0)
        hot = [it for it in items if it.get("liked", 0) >= min_liked]
        if hot:
            items = hot
        else:
            print(f"  没有笔记过 {min_liked} 赞，先按现有热度排")
        items.sort(key=lambda x: x["_score"], reverse=True)
        print(f"候选按热度排序（≥{min_liked}赞 {len(items)} 篇，"
              f"其中命中兴趣 {sum(1 for i in items if i['_hit'])} 篇 ×{boost}）")
        for it in items[:max(n_notes * 3, 8)]:
            if len(blocks) >= n_notes:
                break
            d = x.note(it, max_comments=20)
            if not d:
                print(f"  跳过 {it['id']}（打不开）")
                continue
            if len(d["comments"]) < 2:
                print(f"  {d['title'][:24]} → 评论太少，跳过")
                continue
            lines = [f"小红书笔记《{d['title']}》（{d['liked']}赞，"
                     f"读了 {len(d['comments'])} 条热评）的评论，按赞排序："]
            for c in d["comments"]:
                lines.append(f"- [{c['like']}赞] {c['text']}")
            blocks.append("\n".join(lines))
            print(f"  {d['title'][:26]} → {len(d['comments'])} 条评论 ✅")
            time.sleep(4)
    finally:
        x.close()

    if not blocks:
        print("这轮没采到可用的评论区")
        return 1
    text = "\n\n".join(blocks)
    print(f"\n采集完成：{len(blocks)} 篇，{len(text)} 字")
    if show_only:
        print("\n--- 预览前 600 字 ---")
        print(text[:600])
        return 0
    ok = _push_queue(text)
    print(f"已进投喂队列，写盘{'成功' if ok else '失败'}")
    print("下一次 run.py 会把这些评论挖成需求、一起打分、进日报。")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--notes", type=int, default=3, help="采几篇")
    ap.add_argument("--show", action="store_true", help="只看结果，不写队列")
    ap.add_argument("--cloud", action="store_true",
                    help="云端模式：无头 chromium，登录态从环境变量 XHS_STATE 读")
    a = ap.parse_args()
    if not a.cloud and not STATE_FILE.exists():
        print("还没有小红书登录态，先跑 python xhs_login.py")
        return 1
    return collect(a.notes, a.show, cloud=a.cloud)


if __name__ == "__main__":
    sys.exit(main())
