"""B站接口封装：只看公开数据也能跑，登录后才有手（点赞/弹幕/评论/私信）。"""
from __future__ import annotations

import json
import random
import re
import time
from typing import Any

import requests

from . import redact, vault, wbi

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

API = "https://api.bilibili.com"
PASSPORT = "https://passport.bilibili.com"


class BiliError(RuntimeError):
    def __init__(self, code: int, message: str, where: str = ""):
        super().__init__(redact.redact(f"[{where}] code={code} {message}"))
        self.code = code
        self.message = message
        self.where = where


FRIENDLY = {
    -101: "没登录（cookie 过期了）",
    -403: "被风控挡住了，先歇一会",
    -400: "参数不对",
    -404: "东西不在了",
    -352: "触发风控校验",
    -509: "请求太频繁，被限流",
    34005: "这条视频不让评论",
    34002: "评论发太快了",
    34003: "评论内容不合规",
    36703: "弹幕发太快了",
    36704: "弹幕内容被拦",
}


class Bili:
    def __init__(self, cookies: dict[str, str] | None = None):
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": UA,
            "Referer": "https://www.bilibili.com/",
            "Origin": "https://www.bilibili.com",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        self._wbi: tuple[str, str] | None = None
        self.cookies = cookies or {}
        # cookie 值登记给脱敏器：之后任何日志/终端输出都不会带出登录凭证
        redact.register_many(self.cookies.values())
        for k, v in self.cookies.items():
            self.s.cookies.set(k, v, domain=".bilibili.com")

    # ---------- cookie ----------
    @classmethod
    def from_file(cls, path) -> "Bili":
        if not path.exists():
            return cls()
        data = vault.load(path)
        return cls({k: str(v) for k, v in (data.get("cookies") or {}).items()
                    if k in {"SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5",
                             "sid", "buvid3", "buvid4", "b_nut", "LIVE_BUVID"}})

    def save(self, path, uid: str = "") -> None:
        cookies = {c.name: c.value for c in self.s.cookies}
        redact.register_many(cookies.values())
        # DPAPI 加密：拷到别的机器/账户解不开
        vault.save(path, {"uid": uid, "cookies": cookies,
                          "saved_at": int(time.time())})

    @property
    def logged_in(self) -> bool:
        return bool(self.s.cookies.get("SESSDATA"))

    @property
    def csrf(self) -> str:
        return self.s.cookies.get("bili_jct", "")

    # ---------- 基础 ----------
    def _get(self, url: str, params: dict | None = None, where: str = "get",
             wbi_sign: bool = False) -> Any:
        if wbi_sign:
            img, sub = self.wbi_keys()
            params = wbi.sign(params or {}, img, sub)
        try:
            r = self.s.get(url, params=params, timeout=20)
        except requests.RequestException as e:
            raise BiliError(-1, f"网络错误 {redact.redact(str(e))}", where)
        if r.status_code != 200:
            raise BiliError(r.status_code, f"HTTP {r.status_code}", where)
        return self._unwrap(r, where)

    def _post(self, url: str, data: dict, where: str = "post") -> Any:
        try:
            r = self.s.post(url, data=data, timeout=20)
        except requests.RequestException as e:
            raise BiliError(-1, f"网络错误 {redact.redact(str(e))}", where)
        if r.status_code != 200:
            # 404 多半是接口被换掉了，要原样报出来，别吞
            raise BiliError(r.status_code, f"HTTP {r.status_code} 接口不存在或被拒", where)
        return self._unwrap(r, where)

    @staticmethod
    def _unwrap(r: requests.Response, where: str) -> Any:
        try:
            j = r.json()
        except ValueError:
            raise BiliError(-1, f"返回的不是 JSON（可能被风控页拦了）：{redact.redact(r.text[:80])}", where)
        if j.get("code") != 0:
            code = j.get("code")
            msg = j.get("message") or j.get("msg") or ""
            raise BiliError(code, f"{msg} {FRIENDLY.get(code, '')}".strip(), where)
        return j.get("data")

    def wbi_keys(self) -> tuple[str, str]:
        if self._wbi:
            return self._wbi
        r = self.s.get(f"{API}/x/web-interface/nav", timeout=20).json()
        imgs = (r.get("data") or {}).get("wbi_img") or {}
        if not imgs:
            raise BiliError(-1, "拿不到 wbi 密钥", "nav")
        img = re.search(r"/([0-9a-f]+)\.png", imgs.get("img_url", "")).group(1)
        sub = re.search(r"/([0-9a-f]+)\.png", imgs.get("sub_url", "")).group(1)
        self._wbi = (img, sub)
        return self._wbi

    def ensure_buvid(self) -> None:
        if self.s.cookies.get("buvid3"):
            return
        try:
            r = self.s.get(f"{API}/x/frontend/finger/spi", timeout=15).json()
            d = r.get("data") or {}
            if d.get("b_3"):
                self.s.cookies.set("buvid3", d["b_3"], domain=".bilibili.com")
                self.s.cookies.set("buvid4", d.get("b_4", ""), domain=".bilibili.com")
        except Exception:
            pass

    def me(self) -> dict:
        data = self._get(f"{API}/x/web-interface/nav", where="nav")
        if not data or not data.get("isLogin"):
            raise BiliError(-101, "账号未登录", "nav")
        return data

    # ---------- 读 ----------
    def feed(self, ps: int = 10, fresh_idx: int = 1) -> list[dict]:
        """首页推荐流。不登录也能拿到。"""
        params = {"ps": ps, "fresh_type": 4, "fresh_idx": fresh_idx,
                  "fresh_idx_1h": fresh_idx, "feed_version": "V8",
                  "homepage_ver": 1, "brush": 0, "platform": "web"}
        try:
            data = self._get(f"{API}/x/web-interface/wbi/index/top/feed/rcmd",
                             params=params, where="feed", wbi_sign=True)
        except BiliError:
            data = self._get(f"{API}/x/web-interface/wbi/index/top/feed/rcmd",
                             params=params, where="feed")
        out = []
        for it in (data or {}).get("item") or []:
            if it.get("goto") != "av" or not it.get("bvid"):
                continue
            out.append({
                "bvid": it["bvid"],
                "cid": it.get("cid"),
                "title": it.get("title", ""),
                "up": (it.get("owner") or {}).get("name", ""),
                "up_mid": (it.get("owner") or {}).get("mid"),
                "duration": it.get("duration", 0),
                "view": (it.get("stat") or {}).get("view", 0),
                "like": (it.get("stat") or {}).get("like", 0),
                "danmaku": (it.get("stat") or {}).get("danmaku", 0),
                "src": "首页推荐",
            })
        return out

    def search(self, keyword: str, page: int = 1, tid: int | None = None) -> list[dict]:
        """搜索（要登录 + wbi）。tid 传分区号 = 只搜该分区。"""
        params = {"search_type": "video", "keyword": keyword, "page": page}
        if tid:
            params["typeid"] = tid
        data = self._get(f"{API}/x/web-interface/search/type", params=params,
                         where="search", wbi_sign=True)
        out = []
        for it in (data or {}).get("result") or []:
            if not it.get("bvid"):
                continue
            out.append({
                "bvid": it["bvid"],
                "cid": None,
                "title": re.sub(r"<[^>]+>", "", it.get("title", "")),
                "up": it.get("author", ""),
                "up_mid": it.get("mid"),
                "duration": _hms(it.get("duration", "0:00")),
                "view": it.get("play", 0),
                "like": it.get("like", 0),
                "danmaku": it.get("video_review", 0),
                "src": f"搜「{keyword}」",
            })
        return out

    def search_hot(self, keyword: str, tid: int, days: int = 7,
                   page: int = 1) -> list[dict]:
        """近期 + 热门：按播放量排序，限定分区和时间窗。

        这是「最近热门」的判据——近期越热门，说明评论区活人多、真人多。
        """
        now = int(time.time())
        params = {"search_type": "video", "keyword": keyword, "order": "click",
                  "typeid": tid, "page": page,
                  "pubtime_begin_s": now - days * 86400, "pubtime_end_s": now}
        data = self._get(f"{API}/x/web-interface/search/type", params=params,
                         where="search-hot", wbi_sign=True)
        out = []
        for it in (data or {}).get("result") or []:
            if not it.get("bvid"):
                continue
            out.append({
                "bvid": it["bvid"], "cid": None,
                "title": re.sub(r"<[^>]+>", "", it.get("title", "")),
                "up": it.get("author", ""), "up_mid": it.get("mid"),
                "duration": _hms(it.get("duration", "0:00")),
                "view": it.get("play", 0), "like": it.get("like", 0),
                "danmaku": it.get("video_review", 0),
                "pubdate": it.get("pubdate", 0),
                "src": f"近{days}天搜「{keyword}」",
            })
        return out

    def ranking(self, rid: int, n: int = 30) -> list[dict]:
        """分区排行榜。rid: 36知识 / 188科技 / 177纪录片。"""
        data = self._get(f"{API}/x/web-interface/ranking/v2",
                         params={"rid": rid, "type": "all"}, where="ranking")
        out = []
        for it in ((data or {}).get("list") or [])[:n]:
            if not it.get("bvid"):
                continue
            st = it.get("stat") or {}
            out.append({
                "bvid": it["bvid"], "cid": None,
                "title": it.get("title", ""),
                "up": (it.get("owner") or {}).get("name", ""),
                "up_mid": (it.get("owner") or {}).get("mid"),
                "duration": it.get("duration", 0),
                "view": st.get("view", 0), "like": st.get("like", 0),
                "danmaku": st.get("danmaku", 0),
                "src": f"分区榜{rid}",
            })
        return out

    def fav_folders(self) -> list[dict]:
        mid = self.me().get("mid")
        d = self._get(f"{API}/x/v3/fav/folder/created/list-all",
                      params={"up_mid": mid, "type": 2}, where="fav-folder")
        # 这个接口把列表放在 data.list 里（不是裸列表）
        items = (d or {}).get("list") if isinstance(d, dict) else d
        return [{"id": f.get("id"), "title": f.get("title", "")}
                for f in (items or [])]

    def favorite(self, bvid: str, add: bool = True) -> None:
        """收藏 / 取消收藏（默认收藏夹）。"""
        v = self.view(bvid)
        folders = self.fav_folders()
        if not folders:
            raise BiliError(-1, "账号下没有收藏夹", "fav")
        fid = folders[0]["id"]
        self._post(f"{API}/x/v3/fav/resource/deal",
                   {"rid": v["aid"], "type": 2,
                    "add_media_ids": str(fid) if add else "",
                    "del_media_ids": "" if add else str(fid),
                    "csrf": self.csrf}, "fav")

    def related(self, bvid: str, n: int = 8) -> list[dict]:
        """相关推荐。公开接口，靠一个种子视频扩散同类内容。"""
        d = self._get(f"{API}/x/web-interface/archive/related",
                      params={"bvid": bvid}, where="related")
        out = []
        for it in (d or [])[:n]:
            if not it.get("bvid"):
                continue
            out.append({
                "bvid": it["bvid"], "cid": None,
                "title": it.get("title", ""),
                "up": (it.get("owner") or {}).get("name", ""),
                "up_mid": (it.get("owner") or {}).get("mid"),
                "duration": it.get("duration", 0),
                "view": (it.get("stat") or {}).get("view", 0),
                "like": (it.get("stat") or {}).get("like", 0),
                "danmaku": (it.get("stat") or {}).get("danmaku", 0),
                "src": "相关推荐",
            })
        return out

    def view(self, bvid: str) -> dict:
        d = self._get(f"{API}/x/web-interface/view", params={"bvid": bvid}, where="view")
        return {
            "bvid": d["bvid"], "aid": d["aid"], "cid": d["cid"],
            "title": d["title"], "desc": (d.get("desc") or "").strip(),
            "duration": d.get("duration", 0), "tname": d.get("tname", ""),
            "tid": d.get("tid", 0), "up": (d.get("owner") or {}).get("name", ""),
            "up_mid": (d.get("owner") or {}).get("mid"),
            "pubdate": d.get("pubdate", 0),
            "stat": d.get("stat") or {},
            "pages": [{"cid": p["cid"], "part": p.get("part", "")}
                      for p in d.get("pages") or []],
        }

    def hot_replies(self, aid: int, limit: int = 8) -> list[dict]:
        try:
            d = self._get(f"{API}/x/v2/reply",
                          params={"type": 1, "oid": aid, "sort": 2, "ps": limit, "pn": 1},
                          where="replies")
        except BiliError:
            return []
        out = []
        for r in (d or {}).get("replies") or []:
            c = r.get("content") or {}
            out.append({
                "user": (r.get("member") or {}).get("uname", ""),
                "text": (c.get("message") or "").strip(),
                "like": r.get("like", 0),
                "replies": r.get("rcount", 0),
            })
        return out

    def danmaku_sample(self, cid: int, n: int = 15) -> list[str]:
        try:
            r = self.s.get(f"{API}/x/v1/dm/list.so", params={"oid": cid}, timeout=20)
            r.encoding = "utf-8"
            texts = re.findall(r"<d [^>]*>(.*?)</d>", r.text, re.S)
        except Exception:
            return []
        if not texts:
            return []
        return random.sample(texts, min(n, len(texts)))

    def subtitle(self, bvid: str, cid: int, aid: int) -> str:
        """有字幕就取一份（需要登录，且 UP 传了 CC 字幕）。"""
        if not self.logged_in:
            return ""
        try:
            d = self._get(f"{API}/x/player/wbi/v2",
                          params={"bvid": bvid, "cid": cid, "aid": aid},
                          where="player", wbi_sign=True)
        except BiliError:
            return ""
        subs = ((d or {}).get("subtitle") or {}).get("subtitles") or []
        if not subs:
            return ""
        url = subs[0].get("subtitle_url", "")
        if url.startswith("//"):
            url = "https:" + url
        try:
            body = self.s.get(url, timeout=20).json().get("body") or []
        except Exception:
            return ""
        text = "".join(b.get("content", "") for b in body)
        return text[:3000]

    # ---------- 写（登录 + csrf） ----------
    def like(self, bvid: str, on: bool = True) -> None:
        self._post(f"{API}/x/web-interface/archive/like",
                   {"bvid": bvid, "like": 1 if on else 2, "csrf": self.csrf}, "like")

    def coin(self, bvid: str, n: int = 1) -> None:
        self._post(f"{API}/x/web-interface/coin/add",
                   {"bvid": bvid, "multiply": n, "select_like": 0, "csrf": self.csrf},
                   "coin")

    def send_danmaku(self, bvid: str, cid: int, msg: str, duration: int) -> None:
        progress = int(duration * random.uniform(0.2, 0.8) * 1000)
        self._post(f"{API}/x/v2/dm/post", {
            "type": 1, "oid": cid, "msg": msg, "bvid": bvid,
            "progress": progress, "mode": 1, "fontsize": 25,
            "color": 16777215, "pool": 0, "rnd": int(time.time()),
            "csrf": self.csrf,
        }, "danmaku")

    def send_comment(self, aid: int, msg: str) -> None:
        self._post(f"{API}/x/v2/reply/add", {
            "type": 1, "oid": aid, "message": msg, "plat": 1, "csrf": self.csrf,
        }, "comment")

    def send_dm(self, to_uid: int, msg: str) -> None:
        uid = self.s.cookies.get("DedeUserID", "")
        dev_id = (self.s.cookies.get("buvid3") or "").upper() or uid
        if not uid:
            raise BiliError(-101, "没有 DedeUserID，先登录", "dm")
        payload = {
            "msg[sender_uid]": uid,
            "msg[receiver_id]": str(to_uid),
            "msg[receiver_type]": 1,
            "msg[msg_type]": 1,
            "msg[dev_id]": dev_id,
            "msg[timestamp]": int(time.time()),
            "msg[content]": json.dumps({"content": msg}, ensure_ascii=False),
            "csrf": self.csrf,
            "csrf_token": self.csrf,
        }
        # B站换过接口：旧的 web_im_svr/v1/web_im_svr_send_msg 已 404，
        # 当前是 web_im/v1/web_im/send_msg（需要 w_sender_uid/w_receiver_id/w_dev_id）
        payload["msg[msg_status]"] = 0
        payload["msg[new_face_version]"] = 0
        payload["from_firework"] = 0
        payload["build"] = 0
        payload["mobi_app"] = "web"
        query = (f"w_sender_uid={uid}&w_receiver_id={to_uid}"
                 f"&w_dev_id={dev_id}&csrf={self.csrf}")
        try:
            self._post("https://api.vc.bilibili.com/web_im/v1/web_im/send_msg?" + query,
                       payload, "dm")
        except BiliError as e:
            raise BiliError(e.code, f"私信接口失败（{e.message}），报告已存本地", "dm")


    # ---------- 私信接收（实时互动用） ----------
    def sessions(self, size: int = 20, session_type: int = 4) -> list[dict]:
        """会话列表。session_type=4 是所有会话。"""
        d = self._get("https://api.vc.bilibili.com/session_svr/v1/session_svr/get_sessions",
                      params={"session_type": session_type, "size": size},
                      where="sessions")
        out = []
        for s in (d or {}).get("session_list") or []:
            out.append({
                "talker_id": int(s.get("talker_id", 0) or 0),
                "session_type": s.get("session_type"),
                "unread": int(s.get("unread_count", 0) or 0),
                "last_text": _msg_text((s.get("last_msg") or {}).get("content", "")),
            })
        return out

    def session_msgs(self, talker_id: int, size: int = 50,
                     session_type: int = 1) -> list[dict]:
        """会话历史消息（新的在前）。"""
        d = self._get("https://api.vc.bilibili.com/svr_sync/v1/svr_sync/fetch_session_msgs",
                      params={"talker_id": talker_id, "session_type": session_type,
                              "size": size, "mobi_app": "web"},
                      where="session-msgs")
        out = []
        for m in (d or {}).get("messages") or []:
            out.append({
                "seqno": int(m.get("msg_seqno", 0) or 0),
                "sender": int(m.get("sender_uid", 0) or 0),
                "text": _msg_text(m.get("content", "")),
            })
        return out

    def ack(self, talker_id: int, session_type: int = 1) -> None:
        """把会话标为已读。"""
        self._post("https://api.vc.bilibili.com/session_svr/v1/session_svr/update_ack",
                   {"talker_id": talker_id, "session_type": session_type,
                    "ack_seqno": "", "csrf_token": self.csrf, "csrf": self.csrf,
                    "build": 0, "mobi_app": "web"}, "ack")

    # ---------- 动态与评论互动 ----------
    def publish_dynamic(self, content: str) -> int:
        """发纯文字动态。

        2026-11 实测：旧的 dynamic_svr/create（type=4）虽然返回 dynamic_id，
        但正文被丢掉，B站只建了一条空的「图文动态」——等于没发。
        现行接口是 x/dynamic/feed/create/dyn，body 是 JSON，正文在
        dyn_req.content.contents[].raw_text 里。
        """
        body = {
            "dyn_req": {
                "content": {"contents": [{"raw_text": content,
                                         "type": 1, "biz_id": ""}]},
                "scene": 1,
                "meta": {"app_meta": {"from": "create.dynamic.web",
                                      "mobi_app": "web"}},
            }
        }
        r = self.s.post("https://api.bilibili.com/x/dynamic/feed/create/dyn",
                        params={"csrf": self.csrf},
                        data=json.dumps(body, ensure_ascii=False),
                        headers={"Content-Type": "application/json"},
                        timeout=25)
        d = self._unwrap(r, "dynamic")
        did = (d or {}).get("dyn_id_str") or (d or {}).get("dyn_id")
        return int(did or 0)

    def dynamic_text(self, dynamic_id: int | str) -> str:
        """读一条动态的正文。

        坑：不带 features=itemOpusStyle 时，动态返回 MAJOR_TYPE_DRAW 且正文为空，
        很容易误判成「发布时把字丢了」。实际正文在 major.opus.summary.text 里。
        """
        d = self._get("https://api.bilibili.com/x/polymer/web-dynamic/v1/detail",
                      params={"id": str(dynamic_id),
                              "features": "itemOpusStyle"}, where="dyn-detail")
        it = (d or {}).get("item") or {}
        md = (it.get("modules") or {}).get("module_dynamic") or {}
        maj = md.get("major") or {}
        op = maj.get("opus") or {}
        return (((op.get("summary") or {}).get("text"))
                or ((md.get("desc") or {}).get("text")) or "")

    def own_dynamics(self, n: int = 5) -> list[dict]:
        """自己最近的 n 条动态（带正文）。"""
        mid = self.me().get("mid")
        d = self._get("https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space",
                      params={"host_mid": mid, "page": 1,
                              "features": "itemOpusStyle"}, where="own-dyn")
        out = []
        for it in ((d or {}).get("items") or [])[:n]:
            did = it.get("id_str")
            if not did:
                continue
            try:
                txt = self.dynamic_text(did)
            except BiliError:
                txt = ""
            auth = ((it.get("modules") or {}).get("module_author") or {})
            out.append({"id": did, "time": auth.get("pub_time", ""),
                        "text_len": len(txt), "text": txt})
        return out

    def delete_dynamic(self, dynamic_id: int) -> None:
        """删除一条动态（清理测试用）。body 是 JSON，字段名 dyn_id_str。"""
        r = self.s.post("https://api.bilibili.com/x/dynamic/feed/operate/remove",
                        params={"csrf": self.csrf, "platform": "web"},
                        data=json.dumps({"dyn_id_str": str(dynamic_id)}),
                        headers={"Content-Type": "application/json"}, timeout=20)
        self._unwrap(r, "dynamic-del")

    def my_dynamics(self, page: int = 1) -> list[dict]:
        """自己的动态列表（找刚发的 dynamic_id）。"""
        d = self._get("https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/own",
                      params={"page": page}, where="own-dynamic")
        items = (d or {}).get("items") or []
        return [{"dynamic_id": it.get("id_str") or it.get("dynamic_id"),
                 "text": ((it.get("modules") or {}).get("module_dynamic") or {})
                         .get("desc", {}).get("text", "") if isinstance(
                         (it.get("modules") or {}).get("module_dynamic"), dict) else ""}
                for it in items]

    def replies_to_me(self, num: int = 10) -> list[dict]:
        """「回复我的」列表。"""
        d = self._get("https://api.bilibili.com/x/msgfeed/reply",
                      params={"build": 0, "num": num}, where="msgfeed")
        out = []
        for it in ((d or {}).get("items") or []):
            out.append({
                "id": it.get("id"), "oid": it.get("oid"),
                "type": it.get("type"),
                "root": it.get("root"), "parent": it.get("parent"),
                "content": (it.get("content") or {}).get("message", ""),
                "user": (it.get("user") or {}).get("name", ""),
                "mid": (it.get("user") or {}).get("mid"),
                "ts": it.get("time"),
            })
        return out

    def reply_comment(self, oid: int, root: int, parent: int, message: str,
                      typ: int = 1) -> None:
        """回复一条评论（root=根评论rpid, parent=被回复的评论rpid）。"""
        self._post("https://api.bilibili.com/x/v2/reply/add",
                   {"type": typ, "oid": oid, "root": root, "parent": parent,
                    "message": message, "plat": 1, "csrf": self.csrf}, "reply")

def _msg_text(content) -> str:
    """私信 content 可能是 JSON 字符串，也可能是 dict，取出里面的文字。"""
    if isinstance(content, dict):
        c = content
    else:
        s = str(content or "").strip()
        if not s.startswith("{"):
            return s
        try:
            c = json.loads(s)
        except Exception:
            return s
    if not isinstance(c, dict):
        return str(c)
    for k in ("text", "content", "title"):
        v = c.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _hms(s: str) -> int:
    parts = [p for p in str(s).split(":") if p.strip().isdigit()]
    total = 0
    for p in parts:
        total = total * 60 + int(p)
    return total


