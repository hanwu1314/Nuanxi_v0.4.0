"""Bailian synthesis transports. Each action has one billing route and no automatic retries."""
import json
import os
import socket
import ssl
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field

from core import NoRedirect

FLASH = "bailian_flash"
PLAN = "bailian_plan"
MODELS = {FLASH: "qwen-audio-3.1-tts-flash", PLAN: "qwen-audio-3.0-tts-plus"}
VOICES = {FLASH: "longanhuan_v3.1", PLAN: "longanlingxin"}
REGIONS = {"北京": "cn-beijing", "新加坡": "ap-southeast-1", "法兰克福": "eu-central-1"}
PLAN_URL = "https://token-plan.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer"
RATE = 24000
MAX_AUDIO = 12 * 1024 * 1024


class SpeechError(Exception):
    """Only messages authored here may be displayed. Server responses can contain secrets."""


@dataclass(frozen=True)
class Options:
    route: str
    key: str = field(repr=False)
    voice: str
    rate: float = 1.0
    workspace: str = ""
    region: str = "北京"

    def checked(self):
        if self.route not in MODELS:
            raise ValueError("请重新选择朗读服务。")
        if not self.key or not self.key.isascii() or any(not 33 <= ord(c) <= 126 for c in self.key):
            raise ValueError("请在「语音设置」填写对应的百炼密钥。")
        if self.key.startswith("sk-sp-") != (self.route == PLAN):
            raise ValueError("请区分 Token Plan 专用密钥和百炼普通密钥。")
        if self.route == FLASH:
            if (self.region not in REGIONS or self.workspace.lower().startswith("sk-")
                    or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", self.workspace)):
                raise ValueError("请输入 Flash 的业务空间 ID 并选择对应地域。")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,180}", self.voice) or self.voice.startswith("sk-"):
            raise ValueError("请填写该模型对应的音色 ID。")
        if self.voice == VOICES[PLAN if self.route == FLASH else FLASH]:
            raise ValueError("所选音色与当前模型不匹配，请在「选音色」中重新选择。")
        if not .5 <= self.rate <= 2.0:
            raise ValueError("百炼语速范围是 0.5 到 2.0。")
        return self

    def parameters(self):
        return {"voice":self.voice, "format":"pcm", "sample_rate":RATE, "rate":self.rate}


def _failure(code):
    if code == "AllocationQuota.FreeTierOnly":
        return SpeechError("该模型免费额度已用尽，已停止朗读。")
    if code in (401, 403, "InvalidApiKey", "AccessDenied"):
        return SpeechError("百炼拒绝访问，请检查对应密钥、地域、权限和剩余额度。")
    if code in (429, "Throttling"):
        return SpeechError("百炼当前限流，请稍后再试。")
    return SpeechError("百炼合成失败，请核对模型权限、音色和剩余额度。")


def _plan(cfg, text, emit, cancel):
    # A single interactive Token Plan command. Never send the bearer token to the audio host.
    opener = urllib.request.build_opener(NoRedirect())
    payload = {"model": MODELS[PLAN], "input": dict(cfg.parameters(), text=text)}
    request = urllib.request.Request(PLAN_URL, json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Authorization":"Bearer " + cfg.key, "Content-Type":"application/json"})
    try:
        with opener.open(request, timeout=25) as response:
            result = json.loads(response.read(262144))
        if cancel.is_set():
            return
        if result.get("code"):
            raise _failure(result["code"])
        url = result.get("output", {}).get("audio", {}).get("url", "")
        dest = urllib.parse.urlsplit(url)
        if (dest.scheme != "https" or not dest.hostname or dest.username or dest.password
                or dest.port not in (None, 443) or not dest.hostname.endswith((".aliyuncs.com",".aliyun.com"))):
            raise SpeechError("未获得有效的阿里云音频地址。")
        # New request, no auth headers, no redirects, no files written to disk.
        with opener.open(urllib.request.Request(url), timeout=15) as audio:
            while not cancel.is_set():
                part = audio.read(8192)
                if not part:
                    break
                emit(part)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise _failure(exc.code) from None


def _system_proxy(host):
    """websocket-client reads environment variables but not Windows Internet Settings."""
    if os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY"):
        return {}
    raw = urllib.request.getproxies().get("https")
    if not raw or urllib.request.proxy_bypass(host):
        return {}
    try:
        proxy = urllib.parse.urlsplit(raw)
        if proxy.scheme != "http" or not proxy.hostname or proxy.username is not None:
            raise ValueError
        return {"http_proxy_host":proxy.hostname, "http_proxy_port":proxy.port or 80}
    except ValueError:
        raise SpeechError("当前系统代理配置不支持百炼 WebSocket，请检查 HTTPS 代理设置。") from None


def _transport_error(exc, phase):
    # Do not expose remote messages, signed URLs, credentials or proxy addresses.
    status = getattr(exc, "status_code", None)
    if status == 407 or type(exc).__name__ == "WebSocketProxyException":
        return SpeechError("百炼代理连接失败，请检查系统代理是否运行、是否需要登录。")
    if status:
        return _failure(status)
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, ssl.SSLError):
        return SpeechError("百炼安全连接失败，请检查系统时间和证书信任设置。")
    if isinstance(reason, socket.gaierror):
        return SpeechError("百炼域名解析失败，请检查网络、业务空间 ID 和地域。")
    if isinstance(reason, TimeoutError) or type(exc).__name__ == "WebSocketTimeoutException":
        return SpeechError(f"百炼{phase}超时，请检查网络和系统代理。")
    if isinstance(reason, ConnectionRefusedError):
        return SpeechError("百炼连接被拒绝，请检查网络和系统代理是否运行。")
    if isinstance(exc, (json.JSONDecodeError, UnicodeError)):
        return SpeechError("百炼返回的数据格式异常，无法读取语音。")
    return SpeechError(f"百炼{phase}失败，请检查网络和系统代理。")


def _connect_flash(cfg):
    import websocket
    host = cfg.workspace + "." + REGIONS[cfg.region] + ".maas.aliyuncs.com"
    try:
        return websocket.create_connection("wss://" + host + "/api-ws/v1/inference",
            header={"Authorization":"Bearer " + cfg.key}, timeout=12, redirect_limit=0,
            **_system_proxy(host))
    except SpeechError:
        raise
    except Exception as exc:
        raise _transport_error(exc, "实时连接") from None


def _flash(cfg, text, emit, cancel):
    ws = _connect_flash(cfg)
    task = uuid.uuid4().hex
    started = False

    def send(action, data):
        header = {"action":action, "task_id":task, "streaming":"duplex"}
        ws.send(json.dumps({"header":header, "payload":data}, ensure_ascii=False))

    try:
        if cancel.is_set():
            return
        send("run-task", {"task_group":"audio", "task":"tts", "function":"SpeechSynthesizer",
             "model":MODELS[FLASH], "input":{}, "parameters":dict(cfg.parameters(), text_type="PlainText")})
        while not cancel.is_set():
            frame = ws.recv()
            if cancel.is_set():
                break
            if not frame:
                raise SpeechError("百炼连接提前断开。")
            if isinstance(frame, bytes):
                if not started:
                    raise SpeechError("百炼返回了意外的音频数据。")
                emit(frame)
                continue
            header = json.loads(frame).get("header", {})
            if header.get("task_id") not in (None, task):
                continue
            event = header.get("event")
            if event == "task-failed":
                raise _failure(header.get("error_code"))
            if event == "task-started" and not started:
                started = True
                send("continue-task", {"input":{"text":text}})
                send("finish-task", {"input":{}})
            elif event == "task-finished":
                return
    finally:
        try:
            if started and cancel.is_set():
                send("finish-task", {"input":{"directive":"cancel"}})
        finally:
            try:ws.close(timeout=.2)
            except Exception:pass  # Closing a finished socket must not obscure the task result.


def speak(cfg, text, cancel):
    """Called on the speech thread. Return seconds to first audio, or None on stop."""
    if cancel.is_set():
        return None
    cfg.checked()
    if not text.strip() or len(text)>500:
        raise SpeechError("单次朗读需要 1 到 500 个字符。")
    import sounddevice as sd
    chunks = queue.Queue(32)
    stopped = threading.Event()
    start = time.monotonic()

    class Stop:
        @staticmethod
        def is_set():
            return cancel.is_set() or stopped.is_set()
    def put(value):
        while not Stop.is_set():
            try:
                chunks.put(value, timeout=.05)
                return
            except queue.Full:
                continue
    def receive():
        size = 0
        def emit(block):
            nonlocal size
            size += len(block)
            if size > MAX_AUDIO:
                raise SpeechError("音频过长，已停止。")
            put((time.monotonic(), block))
        try:
            if not Stop.is_set():
                (_flash if cfg.route == FLASH else _plan)(cfg, text, emit, Stop)
                put(None)
        except SpeechError as exc:
            put(exc)
        except Exception as exc:
            put(_transport_error(exc, "音频读取" if size else "合成响应"))

    stream = sd.RawOutputStream(samplerate=RATE, channels=1, dtype="int16", latency="low")
    first, tail = None, b""
    try:
        threading.Thread(target=receive, daemon=True, name="NuanxiTTS").start()
        limit = start + 40
        while not cancel.is_set():
            if time.monotonic() > limit:
                raise SpeechError("等待百炼语音超时。")
            try:
                item = chunks.get(timeout=.04)
            except queue.Empty:
                continue
            if cancel.is_set():
                break
            if isinstance(item, SpeechError):
                raise item
            if item is None:
                if first is None or tail:
                    raise SpeechError("未收到完整的 PCM 音频。")
                stream.stop()
                return first
            when, block = item
            limit = time.monotonic() + 20
            if first is None:
                first = when - start
                stream.start()
            block = tail + block
            size = len(block) & ~1
            tail = block[size:]
            for pos in range(0, size, 960):
                if cancel.is_set():
                    return None
                chunk = block[pos:min(pos+960, size)]
                if hasattr(cancel, "pulse"):
                    cancel.pulse(chunk)
                stream.write(chunk)
    finally:
        stopped.set()
        try:
            if stream.active:
                stream.abort()
        finally:
            stream.close()
    return None
