"""本地实时二维码页：打开网页就能扫，码永远是新鲜的。

为什么不用聊天里推图：B站扫码密钥 180 秒硬超时，从生成那刻算起。
聊天推图 + 掏手机 + 扫码，这段延迟就把码耗完了（实测扫上时只剩 9 秒，来不及点确认）。

这个页面的做法：
- 浏览器每 15 秒拉一张新码（新 key + 新 session，申请与轮询同 session）
- 后台同时轮询所有在飞��的 key，谁先确认成功算谁
- 成功后 cookie 立刻用 DPAPI 加密落盘，页面只显示"成了"，不显示任何凭证
- 只绑定 127.0.0.1，不出本机
"""
from __future__ import annotations

import io
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import qrcode
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fish.bili import Bili, BiliError          # noqa: E402
from fish import redact                         # noqa: E402
from login import COOKIE_FILE                  # noqa: E402

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
PORT = 8899
TTL = 180          # 官方给的硬超时
REFRESH = 15       # 页面换码间隔（秒），留足确认时间

STATE = {"status": "waiting", "msg": "还没扫", "name": "", "uid": ""}
LOCK = threading.Lock()
LIVE: dict[str, requests.Session] = {}   # key -> 同一个 session（申请与轮询必须同源）


def new_key() -> tuple[str, requests.Session, bytes]:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Referer": "https://www.bilibili.com/"})
    g = s.get("https://passport.bilibili.com/x/passport-login/web/qrcode/generate",
              params={"source": "main-fe-header"}, timeout=20).json()
    if g.get("code") != 0:
        raise RuntimeError(f"申请失败 {g}")
    d = g["data"]
    key = d["qrcode_key"]
    img = qrcode.make(d["url"])
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return key, s, buf.getvalue()


def poller() -> None:
    """后台轮询所有在飞的 key。"""
    while True:
        with LOCK:
            items = list(LIVE.items())
        for key, sess in items:
            try:
                r = sess.get("https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
                             params={"qrcode_key": key}, timeout=20).json()
            except Exception:
                continue
            code = (r.get("data") or {}).get("code")
            if code == 86101:
                with LOCK:
                    if STATE["status"] == "waiting":
                        STATE["msg"] = "还没扫"
            elif code == 86090:
                with LOCK:
                    STATE["status"] = "scanned"
                    STATE["msg"] = "扫到了！请在手机上点确认"
            elif code == 0:
                _finish(sess, r)
                return
            elif code == 86038:
                with LOCK:
                    LIVE.pop(key, None)
        time.sleep(2)


def _finish(sess: requests.Session, r: dict) -> None:
    """确认成功：落地 cookie，加密保存。"""
    data = r.get("data") or {}
    url = data.get("url") or ""
    if url:
        try:                      # 官方流程：再跟一次跳转，cookie 才完整落地
            sess.get(url, timeout=20, allow_redirects=True)
        except Exception:
            pass
    b = Bili({c.name: c.value for c in sess.cookies})
    b.ensure_buvid()
    try:
        me = b.me()
    except BiliError as e:
        with LOCK:
            STATE["status"] = "error"
            STATE["msg"] = f"登录态异常 {redact.redact(str(e))}"
        return
    b.save(COOKIE_FILE, str(me.get("mid", "")))
    with LOCK:
        STATE["status"] = "ok"
        STATE["name"] = str(me.get("uname", ""))
        STATE["uid"] = str(me.get("mid", ""))
        STATE["msg"] = "登录成功，凭证已加密保存"


PAGE = """<!doctype html><html><head><meta charset="utf-8">
<title>给大肥鱼登录</title>
<style>
 body{background:#111;color:#eee;font-family:system-ui,"Microsoft YaHei",sans-serif;
      display:flex;flex-direction:column;align-items:center;justify-content:center;
      height:100vh;margin:0;gap:18px}
 img{width:300px;height:300px;background:#fff;padding:12px;border-radius:12px}
 #s{font-size:19px} .k{color:#888;font-size:13px;max-width:520px;text-align:center;line-height:1.7}
 .ok{color:#6f6} .bad{color:#f66} .wait{color:#fc0}
</style></head><body>
<img id="q" src="/qr.png">
<div id="s">正在取码…</div>
<div class="k">用「鱼那个B站小号」的App 扫这张码，扫完在手机上点一下「确认登录」。
<br>这张码每 15 秒自动换一张，看到的就是新的，随时扫都行。</div>
<script>
async function tick(){
  try{
    const r=await fetch('/qr.png?t='+Date.now());
    if(r.ok){const b=await r.blob();document.getElementById('q').src=URL.createObjectURL(b);}
    const j=await (await fetch('/status')).json();
    const e=document.getElementById('s');
    e.textContent=j.msg;
    e.className=j.status==='ok'?'ok':(j.status==='error'?'bad':'wait');
    if(j.status==='ok'||j.status==='error'){return;}
  }catch(err){}
  setTimeout(tick,1500);
}
tick();
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):    # 不打访问日志
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.startswith("/qr.png"):
            try:
                key, sess, png = new_key()
            except Exception as e:
                self._send(500, b"", "text/plain")
                return
            with LOCK:
                LIVE[key] = sess
                # 只保留最近 6 个，避免无限堆积
                if len(LIVE) > 6:
                    LIVE.pop(next(iter(LIVE)))
            self._send(200, png, "image/png")
            return
        if self.path.startswith("/status"):
            with LOCK:
                self._send(200, json.dumps(STATE, ensure_ascii=False).encode(),
                           "application/json")
            return
        self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")


def main() -> int:
    threading.Thread(target=poller, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(f"打开 http://127.0.0.1:{PORT}/  （只能用本机浏览器访问）", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
