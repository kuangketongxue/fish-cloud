"""手动投喂：把小红书（或任何拿不到接口的平台）的评论粘进来，跟明天一起打分。

为什么不自动抓小红书：
  官方开放平台只给「昵称/头像」，笔记和评论接口至今标注「规划中」；
  自己爬要逆向签名 + 破反爬，2025 年已有两起判赔（110 万、490 万）。
  所以这里留一个人工入口：你粘，它挖，一次只要几秒。

用法：
  python feed.py                          # 回车后粘贴，最后按 Ctrl+D / Ctrl+Z
  python feed.py --file 评论.txt           # 从文件读
  python feed.py --text "……"              # 直接写在命令行（会留 shell 历史）
  python feed.py --list                   # 看今天喂了几段
  python feed.py --clear                  # 清空今天的队列

喂进去的内容会在下一次 run.py（每天 9:30 云端那次）里被挖成需求、一起打分、进日报。
想立刻跑一遍：python run.py --force
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

from fish import config, store


def _queue_path():
    # 单一待办队列：采集和消费不在同一天，按日期分文件会读不到
    return config.STATE / "queue" / "pending.json"


def _load() -> list[str]:
    p = _queue_path()
    if not p.exists():
        return []
    try:
        return [str(x) for x in (json.loads(p.read_text(encoding="utf-8")) or [])]
    except Exception:
        return []


def _save(items: list[str]) -> bool:
    p = _queue_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    return store.safe_write_json(p, items)


def main() -> int:
    ap = argparse.ArgumentParser(description="把小红书等平台的评论粘给大肥鱼")
    ap.add_argument("--file", help="从文件读")
    ap.add_argument("--text", help="直接给一段文字")
    ap.add_argument("--list", action="store_true", help="看今天喂了几段")
    ap.add_argument("--clear", action="store_true", help="清空今天的队列")
    a = ap.parse_args()

    if a.list:
        items = _load()
        print(f"今天已经喂了 {len(items)} 段：")
        for i, t in enumerate(items, 1):
            print(f"  {i}. {len(t)} 字｜{t[:60].replace(chr(10), ' ')}")
        return 0

    if a.clear:
        _save([])
        print("今天的队列已清空")
        return 0

    if a.file:
        raw = open(a.file, encoding="utf-8").read()
    elif a.text:
        raw = a.text
    else:
        print("粘贴内容，粘完按 Ctrl+D（Linux/Mac）或 Ctrl+Z 再回车（Windows）：",
              file=sys.stderr)
        raw = sys.stdin.read()

    raw = (raw or "").strip()
    if len(raw) < 20:
        print("太短了，没东西可挖", file=sys.stderr)
        return 1

    items = _load()
    items.append(raw[:20000])
    ok = _save(items)
    print(f"已进队列：现在 {len(items)} 段，共 {len(raw)} 字"
          f"（写盘{'成功' if ok else '失败'}）")
    print("下一次 run.py 会把它挖成需求、一起打分、进日报。想立刻跑：python run.py --force")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
