"""给鱼登录B站：扫码，或者粘一坨 cookie。"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests

from fish import config, redact
from fish.bili import Bili, BiliError

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
COOKIE_FILE = config.STATE / "cookies.json"


def qr_login(wait: int = 180) -> int:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Referer": "https://www.bilibili.com/"})
    g = s.get("https://passport.bilibili.com/x/passport-login/web/qrcode/generate",
              params={"source": "main-fe-header"}, timeout=20).json()
    if g.get("code") != 0:
        print(redact.redact(f"拿二维码失败：{g}"))
        return 1
    url = g["data"]["url"]
    key = g["data"]["qrcode_key"]

    import qrcode
    img = qrcode.make(url)
    out = config.STATE / "login_qr.png"
    img.save(out)
    print(f"二维码已保存：{out}")
    print("用「鱼那个B站号」的手机App扫码（不是大号）")

    deadline = time.time() + wait
    last = None
    while time.time() < deadline:
        time.sleep(2.5)
        try:
            r = s.get("https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
                      params={"qrcode_key": key}, timeout=20).json()
        except requests.RequestException:
            continue
        code = (r.get("data") or {}).get("code")
        if code != last:
            msg = {86101: "还没扫", 86090: "扫了，手机点一下确认",
                   86038: "二维码过期了", 0: "好了"}.get(code, str(code))
            print(f"  [{msg}]")
            last = code
        if code == 0:
            b = Bili({c.name: c.value for c in s.cookies})
            b.ensure_buvid()
            try:
                me = b.me()
                name, uid = me.get("uname", ""), str(me.get("mid", ""))
            except BiliError:
                name, uid = "", ""
            b.save(COOKIE_FILE, uid)
            print(redact.redact(f"登录成功：{name}（UID {uid}）\n已存到 {COOKIE_FILE}"))
            return 0
        if code == 86038:
            print("二维码过期，重跑一次 login.py --qr")
            return 1
    print("等超时了，没扫上")
    return 1


def cookie_login(raw: str) -> int:
    raw = raw.strip()
    if "SESSDATA=" not in raw:
        print("这串里没有 SESSDATA，不是完整的 cookie")
        return 1
    cookies = {}
    for part in raw.replace("\n", ";").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            cookies[k.strip()] = v.strip()
    b = Bili(cookies)
    b.ensure_buvid()
    try:
        me = b.me()
    except BiliError as e:
        print(redact.redact(f"cookie 试了不行：{e}"))
        return 1
    b.save(COOKIE_FILE, str(me.get("mid", "")))
    print(redact.redact(f"登录成功：{me.get('uname')}（UID {me.get('mid')}）"
                        f"· 硬币 {me.get('money')}"))
    return 0


def status() -> int:
    b = Bili.from_file(COOKIE_FILE)
    if not b.logged_in:
        print("还没登录")
        return 1
    try:
        me = b.me()
    except BiliError as e:
        print(f"登录失效：{e}")
        return 1
    print(f"当前身份：{me.get('uname')}（UID {me.get('mid')}）"
          f" · 硬币 {me.get('money')} · 等级 {me.get('level')}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--qr", action="store_true", help="扫码登录")
    ap.add_argument("--cookie", type=str,
                    help="粘一整串 cookie（会留在命令历史里，能用 --cookie-stdin 就别用这个）")
    ap.add_argument("--cookie-stdin", action="store_true",
                    help="从标准输入读 cookie，不进命令历史（推荐）")
    ap.add_argument("--cookie-file", type=str, help="从文件读 cookie")
    ap.add_argument("--status", action="store_true", help="看现在是谁")
    ap.add_argument("--wait", type=int, default=180, help="扫码等多少秒")
    a = ap.parse_args()

    if a.qr:
        return qr_login(a.wait)
    if a.cookie_stdin:
        return cookie_login(sys.stdin.read())
    if a.cookie_file:
        return cookie_login(Path(a.cookie_file).read_text(encoding="utf-8"))
    if a.cookie:
        print("提醒：--cookie 明文会留在 shell 历史和进程列表里，"
              "下次用 --cookie-stdin 或 --cookie-file", file=sys.stderr)
        return cookie_login(a.cookie)
    return status()


if __name__ == "__main__":
    sys.exit(main())
