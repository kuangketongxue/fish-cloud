"""小红书登录：开一个独立的 Chrome 窗口，你用 App 扫码，登录态加密存本地。

为什么不直接调接口：
  小红书的每个接口都要求 x-s / x-t 签名（按 URL + 时间戳 + cookie 里的 a1 实时算），
  光有 cookie 去请求会被判「伪造请求」。所以走浏览器：让页面自己的 JS 去签名，
  我们只保留登录态、只读页面拿回来的数据，不逆向任何签名算法。

用法：
  python xhs_login.py            # 开窗口，扫码登录
  python xhs_login.py --check    # 看还登录着没
  python xhs_login.py --logout   # 清掉本地登录态
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

from fish import config, redact, vault

STATE_FILE = config.STATE / "xhs_state.json"
HOME = "https://www.xiaohongshu.com/explore"


def _launch(p):
    """启动本机已装的 Chrome。

    单独 user-data-dir（Playwright 默认就是临时目录），绝不碰用户平常用的 profile。
    """
    return p.chromium.launch(
        channel="chrome", headless=False, chromium_sandbox=True)


def _new_ctx(b):
    ctx = b.new_context(
        locale="zh-CN", viewport={"width": 1280, "height": 900},
        user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"))
    # 去掉 webdriver 痕迹，减少被判定成自动化的概率
    ctx.add_init_script(
        "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
    return ctx


def _logged_in(page) -> bool:
    return "/login" not in page.url


def login(wait_seconds: int = 300) -> int:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = _launch(p)
        ctx = _new_ctx(b)
        page = ctx.new_page()
        page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
        print("窗口已打开。用小红书 App 扫码（App 里「扫一扫」），扫完在手机上点确认。",
              flush=True)

        deadline = time.time() + wait_seconds
        last = ""
        while time.time() < deadline:
            time.sleep(3)
            try:
                url = page.url
            except Exception:
                print("窗口被关掉了", flush=True)
                b.close()
                return 1
            # 顺手把窗口里的二维码存成图片，方便在聊天里直接扫
            try:
                page.screenshot(path=str(config.STATE / "xhs_qr.png"))
            except Exception:
                pass
            state = "已登录" if _logged_in(page) else "等扫码"
            if state != last:
                print(f"[{time.strftime('%H:%M:%S')}] {state}", flush=True)
                last = state
            if _logged_in(page):
                time.sleep(3)
                data = ctx.storage_state()
                vault.save(STATE_FILE, data)
                names = [c["name"] for c in ctx.cookies()]
                print(f"登录成功。cookie {len(names)} 个，含 web_session："
                      f"{'是' if 'web_session' in names else '否'}", flush=True)
                try:
                    nick = page.locator("span.user-name, div.user .name").first
                    if nick.count():
                        print("账号昵称：", nick.inner_text()[:30], flush=True)
                except Exception:
                    pass
                print(f"登录态已加密存到 {STATE_FILE.name}", flush=True)
                b.close()
                return 0
        print("等待超时，没扫上。重跑一次即可。", flush=True)
        b.close()
        return 2


def check() -> int:
    if not STATE_FILE.exists():
        print("还没有小红书登录态，先跑 python xhs_login.py")
        return 1
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = _launch(p)
        ctx = _new_ctx(b)
        ctx.add_cookies(vault.load(STATE_FILE).get("cookies") or [])
        page = ctx.new_page()
        page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
        time.sleep(4)
        ok = _logged_in(page)
        print("登录态：", "有效" if ok else "已失效（重新扫码）")
        print("当前地址：", redact.redact(page.url))
        b.close()
        return 0 if ok else 2


def logout() -> int:
    if STATE_FILE.exists():
        try:
            STATE_FILE.write_text("{}", encoding="utf-8")
        except OSError:
            pass
        print("本地登录态已清空")
    else:
        print("本来就没有登录态")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--logout", action="store_true")
    ap.add_argument("--wait", type=int, default=300, help="等扫码的秒数")
    a = ap.parse_args()
    if a.logout:
        return logout()
    if a.check:
        return check()
    return login(a.wait)


if __name__ == "__main__":
    sys.exit(main())
