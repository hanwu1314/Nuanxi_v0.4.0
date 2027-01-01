"""One duplex DashScope ASR session per microphone turn, no chat or TTS calls."""
import json
import queue
import re
import threading
import uuid
import time

from bailian_tts import REGIONS, _system_proxy

MODEL = "qwen-audio-3.1-asr-flash-streaming"
ROUTE = "bailian_asr"


class RecognitionError(RuntimeError):
    pass


def validate(workspace, region, key):
    if (region not in REGIONS or workspace.lower().startswith("sk-") or
            not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", workspace)):
        raise ValueError("请核对百炼识别的业务空间 ID 和地域。")
    if not key or key.startswith("sk-sp-") or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("请填写百炼识别 API Key，不支持 Token Plan 专用密钥。")


def connect(workspace, region, key):
    import websocket
    host = workspace + "." + REGIONS[region] + ".maas.aliyuncs.com"
    return websocket.create_connection("wss://" + host + "/api-ws/v1/inference",
        header={"Authorization": "Bearer " + key, "X-DashScope-WorkSpace":workspace,
                "User-Agent":"Nuanxi/0.6.0"}, timeout=12, redirect_limit=0,
        **_system_proxy(host))


def task(task_id, vocabulary=None):
    start = vocabulary is not None
    payload = {"input": {}}
    if start:
        params = {"format":"pcm", "sample_rate":16000}
        if vocabulary:
            params["vocabulary"] = dict(vocabulary)
        payload.update(task_group="audio", task="asr", function="recognition",
                       model=MODEL, parameters=params)
    return json.dumps({"header":{"action":"run-task" if start else "finish-task",
                       "task_id":task_id, "streaming":"duplex"}, "payload":payload}, ensure_ascii=True)


def failure(code):
    if code in (401,403,"InvalidApiKey","AccessDenied","Forbidden"):
        return "百炼识别鉴权失败，请核对地域、业务空间、模型权限和密钥。"
    if code in (429,"Throttling","AllocationQuota.FreeTierOnly","Arrearage"):
        return "百炼识别额度不足或限流，请检查模型额度。"
    if code in ("InvalidParameter","InvalidParameter.Value","InvalidArgument"):
        return "百炼识别参数无效，请检查热词、权重和模型可用性。"
    if code == "ModelNotFound":
        return "当前地域或业务空间无法使用百炼 3.1 流式识别。"
    return "百炼流式识别失败，请检查连接、代理、业务空间和模型权限。"


class Transcript:
    def __init__(self):
        self.parts = {}
        self.final = set()

    def add(self, sentence):
        if sentence.get("heartbeat"):
            return ""
        i = sentence.get("sentence_id", sentence.get("begin_time"))
        if i is None:
            i = len(self.final)
        text = sentence.get("text", "")
        if not isinstance(text, str) or i in self.final:
            return ""
        self.parts[i] = text
        if sentence.get("sentence_end") is True:
            self.final.add(i)
        return "".join(self.parts.values())

    def result(self):
        text = "".join(v for i,v in self.parts.items() if i in self.final).strip()
        if not text:
            raise RecognitionError("百炼未返回完整语句，请再说一次。")
        return text


class Session:
    def __init__(self, workspace, region, key, vocabulary, notify):
        validate(workspace, region, key)
        self.params = (workspace, region, key)
        self.vocabulary = dict(vocabulary)
        self.notify = notify
        self.audio = queue.Queue()
        self.cancelled = threading.Event()
        self.finishing = threading.Event()
        self.sock = None
        self.sent_frames = 0
        self.task_id = uuid.uuid4().hex

    def feed(self, raw):
        if not self.cancelled.is_set():
            self.audio.put_nowait(raw)

    def start(self, rate):
        threading.Thread(target=self.run, args=(rate,), daemon=True).start()

    def finish(self):
        self.audio.put_nowait(None)

    def cancel(self):
        self.cancelled.set()
        self.finish()
        sock = self.sock
        if sock:
            try:
                sock.abort()
            except Exception:
                pass

    def _send(self, sock, rate, done):
        # Pace frames queued while the WebSocket handshake was in progress.
        next_frame = 0.
        pending = bytearray()
        state = None
        try:
            while not self.cancelled.is_set() and not done.is_set():
                chunk = self.audio.get()
                if done.is_set() or self.cancelled.is_set():
                    return
                if chunk is None:
                    if pending:
                        sock.send_binary(bytes(pending))
                    self.finishing.set()
                    sock.send(task(self.task_id))
                    return
                if rate != 16000:
                    import audioop
                    chunk, state = audioop.ratecv(chunk, 2, 1, rate, 16000, state)
                pending.extend(chunk)
                while len(pending) >= 3200 and not self.cancelled.is_set() and not done.is_set():
                    if self.cancelled.wait(max(0.,next_frame-time.monotonic())) or done.is_set():
                        return
                    sock.send_binary(bytes(pending[:3200]))
                    self.sent_frames += 1
                    next_frame = time.monotonic() + .095
                    del pending[:3200]
        except Exception:
            try:
                sock.abort()
            except Exception:
                pass

    def _receive(self, sock, rate, done):
        transcript = Transcript()
        started = False
        while not self.cancelled.is_set():
            packet = sock.recv()
            if not packet:
                raise RecognitionError("百炼识别连接提前关闭，未提交临时转写。请检查网络和代理。")
            msg = json.loads(packet)
            header = msg["header"]
            if header.get("task_id") != self.task_id:
                raise RecognitionError("百炼识别任务不匹配，已停止。")
            event = header["event"]
            if event == "task-failed":
                raise RecognitionError(failure(header.get("error_code")))
            if event == "task-started" and not started:
                started = True
                sock.settimeout(45)
                threading.Thread(target=self._send, args=(sock,rate,done), daemon=True).start()
            elif event == "result-generated" and started:
                sentence = msg["payload"]["output"].get("sentence", {})
                text = transcript.add(sentence)
                if text:
                    self.notify(self, "preview", text[-100:])
            elif event == "task-finished":
                if not self.finishing.is_set():
                    raise RecognitionError("百炼提前结束了识别，请重新录音。")
                return transcript.result()

    def run(self, rate):
        done = threading.Event()
        kind, value = "error", failure(None)
        try:
            if self.cancelled.is_set():
                return
            self.sock = sock = connect(*self.params)
            if self.cancelled.is_set():
                return
            sock.send(task(self.task_id, self.vocabulary))
            value = self._receive(sock, rate, done)
            kind = "final"
        except RecognitionError as exc:
            value = str(exc)
        except Exception as exc:
            if type(exc).__name__ == "WebSocketConnectionClosedException":
                value = "百炼识别连接中断，未收到最终结果。请检查网络和系统代理。"
            elif isinstance(exc, TimeoutError) or type(exc).__name__ == "WebSocketTimeoutException":
                value = "百炼识别连接或接收超时，请检查网络和代理。"
            else:
                value = failure(getattr(exc,"status_code",None))
        finally:
            done.set()
            self.finish()
            if not self.cancelled.is_set():
                self.notify(self, kind, value)
            if self.sock:
                try:
                    self.sock.close(timeout=1)
                except Exception:
                    pass
