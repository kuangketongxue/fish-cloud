"""磁盘加密：用 Windows DPAPI 把凭证锁在当前用户账户上。

效果：cookies.json / secrets.json 拷到别的机器、别的账户、上传网盘都解不开。
代价：换电脑要重新扫码登录（这本来就是应该的）。

非 Windows 或 DPAPI 不可用时，退化为明文并在文件里标注，不假装安全。
"""
from __future__ import annotations

import base64
import ctypes
import json
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Any

ENTROPY = b"bilifish-v1"
PREFIX = "dpapi1:"


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _dpapi(data: bytes, decrypt: bool) -> bytes | None:
    if sys.platform != "win32":
        return None
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        in_blob, _buf = _blob(data)
        ent_blob, _ebuf = _blob(ENTROPY)
        out = _BLOB()
        fn = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
        ok = fn(ctypes.byref(in_blob), None, ctypes.byref(ent_blob),
                None, None, 0, ctypes.byref(out))
        if not ok:
            return None
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            kernel32.LocalFree(out.pbData)
    except Exception:
        return None


def available() -> bool:
    probe = _dpapi(b"probe", decrypt=False)
    if not probe:
        return False
    return _dpapi(probe, decrypt=True) == b"probe"


def save(path: Path, obj: Any) -> None:
    """写盘。能用 DPAPI 就加密，不能就明文 + 标注。"""
    raw = json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
    enc = _dpapi(raw, decrypt=False)
    if enc:
        text = PREFIX + base64.b64encode(enc).decode("ascii")
    else:
        text = json.dumps({"plaintext_warning": "本机不支持DPAPI，凭证是明文",
                           "payload": obj}, ensure_ascii=False, indent=1)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    try:
        import os
        os.chmod(path, 0o600)
    except OSError:
        pass


def load(path: Path) -> dict:
    """读盘。解不开就返回空，绝不把密文当明文用。"""
    if not path.exists():
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    if text.startswith(PREFIX):
        try:
            enc = base64.b64decode(text[len(PREFIX):])
        except Exception:
            return {}
        raw = _dpapi(enc, decrypt=True)
        if raw is None:
            return {}
        try:
            return json.loads(raw.decode("utf-8")) or {}
        except Exception:
            return {}
    try:
        d = json.loads(text)
    except Exception:
        return {}
    if isinstance(d, dict) and "payload" in d:
        return d.get("payload") or {}
    return d if isinstance(d, dict) else {}
