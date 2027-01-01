"""Remember API keys only with Windows current-user DPAPI; never fall back to plaintext."""
import base64
import ctypes
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

KEY_PATH = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "WhaleBuddy" / "api_keys.dpapi.json"


def scope(endpoint):
    u = urlsplit(endpoint.strip())
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise ValueError("无效接口地址")
    if u.scheme == "http" and u.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("非本机接口必须使用 HTTPS")
    port = u.port
    host = u.hostname
    path = u.path.rstrip("/")
    if host == "api.deepseek.com" and u.scheme == "https" and port in (None, 443) and path in ("", "/v1"):
        return "https://api.deepseek.com"
    host = "[" + host + "]" if ":" in host else host
    if port is not None and port != (443 if u.scheme == "https" else 80):
        host += ":" + str(port)
    return u.scheme + "://" + host + path


def _dpapi(data, endpoint, decrypt=False):
    if os.name != "nt":
        raise OSError("仅 Windows 支持此加密存储")
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]
    def blob(raw):
        buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        return Blob(len(raw), buf), buf
    inp, inp_buf = blob(data)
    entropy, entropy_buf = blob(("WhaleBuddy API key v1:" + endpoint).encode("utf-8"))
    out = Blob()
    lib = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = lib.CryptUnprotectData if decrypt else lib.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob),
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not fn(ctypes.byref(inp), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(out)):
        raise OSError("Windows 加密存储操作失败")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        if out.pbData:
            kernel.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def _read():
    try:
        data = json.loads(KEY_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k,v in data.items()):
        raise ValueError("密钥存储格式无效")
    return data


def _write(data):
    KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="keys-", suffix=".tmp", dir=KEY_PATH.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=True)
        os.replace(name, KEY_PATH)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def save_key(endpoint, key):
    endpoint = scope(endpoint)
    if not key.strip():
        raise ValueError("请先输入 API Key")
    encrypted = _dpapi(key.strip().encode("utf-8"), endpoint)
    data = _read()
    data[endpoint] = base64.b64encode(encrypted).decode("ascii")
    _write(data)


def load_key(endpoint):
    try:
        endpoint = scope(endpoint)
        encrypted = _read().get(endpoint)
        if not encrypted:
            return ""
        return _dpapi(base64.b64decode(encrypted, validate=True), endpoint, True).decode("utf-8")
    except (OSError, ValueError, TypeError):
        return ""


def forget_key(endpoint):
    endpoint = scope(endpoint)
    data = _read()
    if endpoint in data:
        del data[endpoint]
        _write(data)


def _speech_scope(route):
    if route not in ("bailian_flash", "bailian_plan", "bailian_asr"):
        raise ValueError("未知语音服务。")
    return "speech:" + route


def load_speech_key(route):
    name = _speech_scope(route)
    try:
        value = _read().get(name)
        if not value:
            return ""
        return _dpapi(base64.b64decode(value, validate=True), name, True).decode("utf-8")
    except (OSError, ValueError, TypeError):
        return ""


def set_speech_key(route, key):
    name = _speech_scope(route)
    data = _read()
    if key.strip():
        encrypted = _dpapi(key.strip().encode("utf-8"), name)
        data[name] = base64.b64encode(encrypted).decode("ascii")
    else:
        data.pop(name, None)
    _write(data)
