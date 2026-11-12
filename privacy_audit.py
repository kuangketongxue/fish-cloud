"""隐私自检：把「不该出现在文件里」的东西找出来，并打码显示。

跑法：
    python privacy_audit.py

退出码 0 = 干净；1 = 发现泄漏。所有命中项都会打码，不会把密钥又打印一遍。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from fish import config, redact, vault

ROOT = config.ROOT
SKIP_DIRS = {".git", "__pycache__", ".workbuddy", "node_modules"}
# 这两个文件本来就是存密钥的，只看它在不在 .gitignore 里，不扫内容
VAULT = {"state/secrets.json", "state/cookies.json"}

# 这些字段的值是内容 id（视频/动态/评论），不是凭证，扫描前先抹掉，避免误报
SAFE_KEYS = re.compile(
    r'"(dynamic_id|dyn_id|dyn_id_str|oid|aid|cid|bvid|rpid|root|parent|msg_seqno)"'
    r'\s*:\s*"?\d+"?')

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("API Key", re.compile(r"sk-[A-Za-z0-9_\-]{12,}")),
    ("SESSDATA", re.compile(r"SESSDATA=([A-Za-z0-9%*_\-]{10,})")),
    ("bili_jct", re.compile(r"bili_jct=([0-9a-f]{20,})")),
    ("JWT", re.compile(r"eyJ[A-Za-z0-9_\-]{20,}\b")),
    ("B站UID", re.compile(r"\b\d{15,19}\b")),
]


def _files() -> list[Path]:
    out = []
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.suffix.lower() not in {".py", ".md", ".yaml", ".yml", ".json", ".jsonl",
                                    ".txt", ".log", ".bat", ".ps1"}:
            continue
        out.append(p)
    return out


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def check_leaks() -> list[str]:
    hits = []
    for p in _files():
        rel = _rel(p)
        if rel in VAULT:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            scan_line = SAFE_KEYS.sub('"_"', line)
            for name, pat in PATTERNS:
                if pat.search(scan_line):
                    # 打码后只显示 40 字上下文，用来定位，不复现密钥
                    snippet = redact.redact(line.strip())[:60]
                    hits.append(f"  {rel}:{i}  [{name}]  {snippet}")
    return hits


def check_structure() -> list[str]:
    notes = []
    cfg_path = ROOT / "config.yaml"
    if re.search(r'api_key://s*"sk-[A-Za-z0-9]', cfg_path.read_text(encoding="utf-8", errors="ignore")):
        notes.append("  config.yaml 里还有明文 API key —— 应搬到 state/secrets.json")
    if not (ROOT / "state" / "secrets.json").exists():
        notes.append("  state/secrets.json 不存在（key 只能从环境变量或 config.yaml 来）")
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8") if (ROOT / ".gitignore").exists() else ""
    for need in ("state/", "logs/"):
        if need not in gi:
            notes.append(f"  .gitignore 没有排除 {need} —— 一旦 git add . 就会把凭证提交上去")
    return notes


def main() -> int:
    cfg = config.load()
    print("=" * 58)
    print("隐私自检")
    print("=" * 58)
    print(f"密钥来源      : {cfg['_key_source']}")
    print(f"已登记敏感值  : {redact.registered_count()} 个（任何输出都会自动打码）")
    print(f"登录凭证      : {'有' if (ROOT / 'state' / 'cookies.json').exists() else '无'}")
    print(f"磁盘加密      : {'DPAPI 可用' if vault.available() else '不可用（凭证将明文落盘）'}")
    for name in ("secrets.json", "cookies.json"):
        f = ROOT / "state" / name
        if f.exists():
            head = f.read_text(encoding="utf-8", errors="ignore")[:8]
            print(f"  {name:<14}: {'已加密' if head.startswith('dpapi1:') else '明文！'}")

    print("\n[1] 结构检查")
    s = check_structure()
    print("\n".join(s) if s else "  通过：key 不在配置文件里，state/logs 已被 .gitignore 排除")

    print("\n[2] 文件内容扫描")
    leaks = check_leaks()
    print("\n".join(leaks) if leaks else "  通过：代码、文档、日志里没有明文密钥或凭证")

    print("\n[3] 出站闸门自测")
    from fish import guard
    probe = "我的 key 是 " + ("sk-" + "A" * 24) + " 帮忙看看"
    v = guard.check(probe, "comment", cfg)
    print(f"  伪造 key 塞进评论：{'被拦下 ' + str(v.hits) if not v else '没拦住（异常）'}")
    real = cfg["llm"]["api_key"]
    v2 = guard.check(f"这是 {real}", "danmaku", cfg)
    print(f"  真 key 塞进弹幕  ：{'被拦下 ' + str(v2.hits) if not v2 else '没拦住（异常）'}")

    ok = not s and not leaks and not v and not v2
    print("\n结论：" + ("全部通过" if ok else "有问题，见上"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
