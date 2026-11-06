"""守着主人的B站私信，只回他一个。

用法：
    python chat.py            # 常驻，每 20-45 秒看一次
    python chat.py --once     # 只看一次就退出
    python chat.py --interval 60

注意：实时互动要求这个进程一直活着。
WorkBuddy 云端沙箱 180 秒无活动就休眠，挂在上面的话鱼会断线，
所以常驻要么放本机、要么放常开的服务器。
"""
from __future__ import annotations

import argparse
import random
import sys
import time

from fish import config, redact
from fish.fish import Fish


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="只看一次就退出")
    ap.add_argument("--interval", type=int, default=30, help="轮询间隔秒数（默认 30）")
    ap.add_argument("--self-test", action="store_true",
                    help="自测：模拟主人发来一条消息，走完整回复链路（会真发一条私信给主人）")
    a = ap.parse_args()

    cfg = config.load()
    fish = Fish(cfg, dry_run=False, verbose=True)

    uid = str(cfg["master"].get("uid") or "").strip()
    if not uid.isdigit():
        print("config.yaml 里 master.uid 没填或不是数字")
        return 1
    master = int(uid)

    if not fish.bili.logged_in:
        print("鱼还没登录B站，先跑 python login_web.py")
        return 1

    print(f"守着主人 {master} 的私信，只回他一个。Ctrl+C 停。")
    if a.self_test:
        sent = fish.chat_reply(["在吗？你今天干嘛了"], master)
        print("自测结果：", "✅ 发出去了，去大号看" if sent else "❌ 没发出去")
        return 0 if sent else 1
    if a.once:
        fish.chat_once(master)
        return 0

    while True:
        try:
            fish.chat_once(master)
        except Exception as e:
            print("一轮出错：", redact.redact(str(e)), flush=True)
        time.sleep(random.uniform(max(10, a.interval - 10), a.interval + 15))


if __name__ == "__main__":
    sys.exit(main())
