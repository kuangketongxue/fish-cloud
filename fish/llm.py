"""SenseNova 客户端（OpenAI 兼容接口）。"""
from __future__ import annotations

import json
import re
import time
from typing import Any

import requests

from . import config, store


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, cfg: dict):
        c = cfg["llm"]
        self.url = c["base_url"].rstrip("/") + "/chat/completions"
        self.key = c["api_key"]
        self.model = c["model"]
        self.temp = c.get("temperature", 0.9)
        self.max_tokens = c.get("max_tokens", 1400)
        self.timeout = c.get("timeout", 120)
        self.usage_path = config.STATE / "usage.json"

    def chat(self, messages: list[dict], json_mode: bool = False,
             max_tokens: int | None = None, retries: int = 3) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temp,
            "max_tokens": max_tokens or self.max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        last = ""
        for attempt in range(retries):
            try:
                r = requests.post(
                    self.url,
                    headers={"Authorization": f"Bearer {self.key}",
                             "Content-Type": "application/json"},
                    json=body, timeout=self.timeout)
            except requests.RequestException as e:
                last = f"网络错误 {e}"
                time.sleep(2 + attempt * 3)
                continue

            if r.status_code == 429 or r.status_code >= 500:
                last = f"HTTP {r.status_code} {r.text[:120]}"
                time.sleep(3 + attempt * 5)
                continue
            if r.status_code != 200:
                raise LLMError(f"HTTP {r.status_code} {r.text[:200]}")

            d = r.json()
            self._record(d.get("usage") or {})
            msg = (d.get("choices") or [{}])[0].get("message") or {}
            text = (msg.get("content") or "").strip()
            if not text:
                last = "空回复"
                time.sleep(2)
                continue
            if (d.get("choices") or [{}])[0].get("finish_reason") == "length":
                # 被截断，放大额度再来一次
                body["max_tokens"] = int(body["max_tokens"] * 1.6)
                last = "被截断"
                continue
            return text
        raise LLMError(last or "调用失败")

    def ask_json(self, system: str, user: str, retries: int = 2) -> dict:
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": user}]
        raw = self.chat(messages, json_mode=True)
        for _ in range(retries + 1):
            data = _loads_loose(raw)
            if isinstance(data, dict):
                return data
            raw = self.chat(messages + [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": "只输出一个 JSON 对象，不要别的字。"},
            ], json_mode=True)
        raise LLMError("模型没给出可解析的 JSON")

    def _record(self, usage: dict) -> None:
        try:
            d = json.loads(self.usage_path.read_text(encoding="utf-8")) \
                if self.usage_path.exists() else {}
        except Exception:
            d = {}
        d["calls"] = int(d.get("calls", 0)) + 1
        d["prompt_tokens"] = int(d.get("prompt_tokens", 0)) + int(usage.get("prompt_tokens", 0))
        d["completion_tokens"] = int(d.get("completion_tokens", 0)) + int(usage.get("completion_tokens", 0))
        store.safe_write_json(self.usage_path, d)


def _loads_loose(raw: str) -> Any:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw).strip()
    try:
        return json.loads(raw)
    except Exception:
        pass
    m = re.search(r"\{.*\}", raw, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
    return None


def usage_summary() -> str:
    p = config.STATE / "usage.json"
    if not p.exists():
        return "还没吃过 token"
    d = json.loads(p.read_text(encoding="utf-8"))
    return (f"{d.get('calls',0)} 次调用 · 输入 {d.get('prompt_tokens',0)} "
            f"/ 输出 {d.get('completion_tokens',0)} token")
