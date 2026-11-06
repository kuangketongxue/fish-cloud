"""换 API key（不落进 config.yaml，也不进命令历史以外的任何地方）。

用法：
    python set_key.py sk-xxxxxxxx        # 简单但有命令历史
    python set_key.py --stdin            # 推荐：从标准输入读
"""
from __future__ import annotations

import sys

from fish import config, redact


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print("用法：python set_key.py sk-xxx  或  python set_key.py --stdin")
        print(f"现在用的来源：{config.load()['_key_source']}")
        return 1
    if args[0] == "--stdin":
        key = sys.stdin.read().strip()
    else:
        key = args[0].strip()
        print("提醒：明文参数会留在 shell 历史里，下次用 --stdin", file=sys.stderr)
    if not key.startswith("sk-") or len(key) < 16:
        print("这不像一个 key（应以 sk- 开头，长度 ≥16）")
        return 1
    config.save_api_key(key)
    print(f"已写入 state/secrets.json（打印为 {redact.redact(key)}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
