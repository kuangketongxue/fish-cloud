"""QQ 群消息采集：连 NapCat 的 OneBot 反向 WebSocket，把群消息存进 SQLite。

用法：
    python -m qq.collector            # 常驻采集（Ctrl+C 停）
    python -m qq.collector --once     # 收一条就退出（测试用）

前置：NapCat 已登录 QQ 小号，并在「OneBot 配置」里加了反向 WebSocket，
      地址填 ws://127.0.0.1:8080/ws（或你自己的端口）。
      安全：access_token 必须设，服务只绑 127.0.0.1，不要暴露公网。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
import time
from pathlib import Path

from . import config as qqconfig

DB_PATH = Path(__file__).resolve().parent / "messages.db"


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL,
            group_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            nickname TEXT,
            text TEXT,
            raw TEXT,
            UNIQUE(ts, user_id, text)
        )
    """)
    con.execute("CREATE INDEX IF NOT EXISTS idx_msg_ts ON messages(ts)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_msg_group ON messages(group_id)")
    con.commit()
    con.close()


def save(group_id: int, user_id: int, nickname: str, text: str, ts: int) -> bool:
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(
            "INSERT OR IGNORE INTO messages(ts, group_id, user_id, nickname, text, raw) "
            "VALUES(?,?,?,?,?,?)",
            (int(ts), int(group_id), int(user_id), nickname, text, ""))
        con.commit()
        return con.total_changes > 0
    finally:
        con.close()


def flatten(msg) -> str:
    """OneBot 消息段数组 → 纯文本。"""
    if isinstance(msg, str):
        return msg.strip()
    out = []
    for seg in msg or []:
        if not isinstance(seg, dict):
            continue
        t = seg.get("type")
        d = seg.get("data") or {}
        if t == "text":
            out.append(str(d.get("text", "")))
        elif t == "at":
            out.append(f"@{d.get('qq', '')}")
        elif t == "face":
            out.append(f"[表情{d.get('id', '')}]")
        elif t == "image":
            out.append("[图片]")
    return "".join(out).strip()


async def run(ws_url: str, token: str, group_id: int, once: bool = False) -> None:
    import websockets   # 按需导入：只有真连 NapCat 才需要
    init_db()
    url = f"{ws_url}?access_token={token}" if token else ws_url
    print(f"连 NapCat：{ws_url}（token {'有' if token else '无'}）｜只看群 {group_id}")
    got = 0
    while True:
        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
                print("连上了，开始收消息")
                async for raw in ws:
                    try:
                        ev = json.loads(raw)
                    except Exception:
                        continue
                    if ev.get("post_type") != "message":
                        continue
                    if ev.get("message_type") != "group":
                        continue
                    if int(ev.get("group_id", 0) or 0) != int(group_id):
                        continue
                    text = flatten(ev.get("message"))
                    if not text:
                        continue
                    ts = int(ev.get("time") or time.time())
                    sender = ev.get("sender") or {}
                    ok = save(int(group_id), int(ev.get("user_id", 0) or 0),
                              str(sender.get("nickname") or ""), text, ts)
                    if ok:
                        got += 1
                        print(f"  [{got}] {sender.get('nickname','?')}：{text[:60]}")
                        if once:
                            return
        except Exception as e:
            print(f"连接断了（{type(e).__name__}），5 秒后重连…", flush=True)
            await asyncio.sleep(5)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--ws", default=None, help="覆盖配置里的 WebSocket 地址")
    a = ap.parse_args()
    cfg = qqconfig.load()
    ws_url = a.ws or cfg["napcat"]["ws_url"]
    token = str(cfg["napcat"].get("token") or "")
    group_id = int(cfg["group_id"])
    if not group_id:
        print("qq/config.yaml 里 group_id 还是 0，先填群号")
        return 1
    try:
        asyncio.run(run(ws_url, token, group_id, a.once))
    except KeyboardInterrupt:
        print("\n停了")
    return 0


if __name__ == "__main__":
    sys.exit(main())
