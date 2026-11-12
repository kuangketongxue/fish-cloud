"""大肥鱼出门一趟。"""
from __future__ import annotations

import argparse
import json
import sys
import time

from fish import config, redact, store
from fish.fish import Fish
from fish.llm import usage_summary


def main() -> int:
    ap = argparse.ArgumentParser(description="让大肥鱼去B站刷一会儿")
    ap.add_argument("--dry-run", action="store_true", help="只读不写（不点赞不发弹幕）")
    ap.add_argument("--force", action="store_true", help="无视睡觉时间")
    ap.add_argument("--limit", type=int, default=0, help="这次最多看几条")
    ap.add_argument("--json", action="store_true", help="输出 JSON，给自动化用")
    ap.add_argument("--ignore-lock", action="store_true",
                    help="无视出门锁（残留锁卡住时用）")
    args = ap.parse_args()

    cfg = config.load()
    if args.limit:
        cfg["session"]["watch"] = [args.limit, args.limit]

    fish = Fish(cfg, dry_run=args.dry_run, verbose=not args.json)
    if not fish.bili.logged_in and not args.dry_run:
        print("[跳过] 鱼还没登录B站，先跑 python login.py --qr")
        return 0

    t0 = time.time()
    # 同一时刻只允许一趟；演练是只读的，不占锁也不被锁拦
    if args.ignore_lock:
        store.LOCK_FILE.write_text('{"pid":0,"ts":0,"done":true}', encoding="utf-8")
    if args.dry_run:
        result = fish.run(force=args.force)
    else:
        with store.outing(verbose=not args.json) as got:
            result = (fish.run(force=args.force) if got
                      else {"skipped": "已有一趟在跑，这趟不重复出门"})
    result["elapsed"] = round(time.time() - t0, 1)

    result = redact.deep(result)
    if args.json:
        store.safe_write_json(config.STATE / "last_run.json", result)
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0

    if result.get("skipped"):
        print(f"[跳过] {result['skipped']}")
        return 0

    print("\n" + "=" * 60)
    print(result["report"])
    print("=" * 60)
    st = result.get("stats") or {}
    print(f"\n动作：{ {a['kind']: ('成功' if a['ok'] else '失败') for a in result['actions']} }")
    print(f"扫描：B站 {st.get('bili_videos', 0)} 条视频 / 读了 "
          f"{st.get('bili_replies', 0)} 条热评 · GitHub "
          f"{st.get('github_issues', 0)} 条需求 · 投喂 "
          f"{st.get('pasted', 0)} 条需求")
    print(f"过筛需求：{len(result.get('scored') or [])} 条")
    print(f"今日额度：{json.dumps(result['quota'], ensure_ascii=False)}")
    print(f"动态：{result.get('dynamic')} · 用时 {result['elapsed']}s · {usage_summary()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
