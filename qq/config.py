"""QQ 采集配置。凭证走环境变量，不落盘。"""
from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent

DEFAULTS = {
    "napcat": {"ws_url": "ws://127.0.0.1:8080/ws", "token": ""},
    "group_id": 0,
    "daily": {"hour": 10, "model": "sensenova-6.8-flash", "max_msgs": 500},
    "llm": {"base_url": "https://token.sensenova.cn/v1"},
}


def load() -> dict:
    p = ROOT / "config.yaml"
    data = {k: (v.copy() if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    if p.exists():
        data.update(yaml.safe_load(p.read_text(encoding="utf-8")) or {})
    # 模型 key 跟大肥鱼共用环境变量，不写进配置文件
    data["llm"]["api_key"] = os.environ.get("FISH_API_KEY", "")
    return data
