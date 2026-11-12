"""从 GitHub 找需求：最近 N 天的高热度 issue。

GitHub 的 issue 本质上就是「别人写在明面上的需求」——有人要这个功能、有人在抱怨、
愿意为它花时间投票（reactions）和讨论（comments）。这是最干净的需求源：
公开、合法、自带热度信号。

限流：没 token 时 10 次/分钟；有 token 时 30 次/分钟搜索额度。
本地用 `gh auth token`，Actions 里用内置 GITHUB_TOKEN。
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta

import requests

API = "https://api.github.com"


def _token() -> str:
    return (os.environ.get("GITHUB_TOKEN")
            or os.environ.get("GH_TOKEN")
            or os.environ.get("FISH_GITHUB_TOKEN")
            or "")


def _headers() -> dict:
    h = {"Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28"}
    t = _token()
    if t:
        h["Authorization"] = f"Bearer {t}"
    return h


def search_issues(days: int = 7, min_reactions: int = 3,
                  per_query: int = 8,
                  queries: list[str] | None = None) -> list[dict]:
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    base = f"is:issue is:open created:>={since} reactions:>={min_reactions}"
    defaults = [
        f'{base} label:"feature request"',
        f"{base} label:enhancement",
        f"{base} comments:>=20",
    ]
    out, seen = [], set()
    for q in (queries or defaults):
        try:
            r = requests.get(f"{API}/search/issues", headers=_headers(),
                             params={"q": q, "sort": "reactions",
                                     "order": "desc", "per_page": per_query},
                             timeout=25)
            if r.status_code != 200:
                continue
            for it in (r.json().get("items") or []):
                url = it.get("html_url")
                if not url or url in seen:
                    continue
                seen.add(url)
                repo = (it.get("repository_url") or "").rstrip("/").split("/")[-2:]
                out.append({
                    "kind": "github",
                    "repo": "/".join(repo),
                    "title": it.get("title", ""),
                    "body": (it.get("body") or "")[:500],
                    "url": url,
                    "reactions": int(((it.get("reactions") or {})
                                      .get("total_count", 0)) or 0),
                    "comments": int(it.get("comments", 0) or 0),
                    "created": (it.get("created_at") or "")[:10],
                    "labels": [l.get("name") for l in (it.get("labels") or [])][:4],
                })
        except requests.RequestException:
            continue
        time.sleep(1.5)
    out.sort(key=lambda x: (x["reactions"], x["comments"]), reverse=True)
    return out
