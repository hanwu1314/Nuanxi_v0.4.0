"""Local game chat. Only the desktop app has access to API settings."""
import os
import threading
import time
import tkinter as tk
from core import Api

PIPE = r"\\.\pipe\Nuanxi.SevenDays.Chat.v1"
if os.name == "nt":
    import _winapi as win
    import ctypes as ct
    from ctypes import wintypes as wt
    from multiprocessing.connection import PipeConnection

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.GetNamedPipeClientProcessId.argtypes = (wt.HANDLE, ct.POINTER(wt.DWORD))
    kernel.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))
    kernel.CloseHandle.argtypes = (wt.HANDLE,)


def client_game(handle):
    """Accept this machine's game executable only. No remote clients or arbitrary browsers."""
    pid = wt.DWORD()
    if not kernel.GetNamedPipeClientProcessId(handle, ct.byref(pid)):
        return None
    process = kernel.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not process:
        return None
    try:
        size = wt.DWORD(32768)
        path = ct.create_unicode_buffer(size.value)
        if kernel.QueryFullProcessImageNameW(process, 0, path, ct.byref(size)):
            if os.path.basename(path.value).lower() == "7daystodie.exe":
                return pid.value
    finally:
        kernel.CloseHandle(process)
    return None


class Request:
    def __init__(self, pid, text):
        self.pid, self.text = pid, text
        self.done = threading.Event()
        self.answer = ""
        self.deadline = time.monotonic() + 63

    def reply(self, text):
        self.answer = text
        self.done.set()


class SevenChat:
    """One local pipe, one outstanding question, and a short game-only conversation."""
    def __init__(self, app):
        self.app = app
        self.info = tk.StringVar(master=app.root, value="七日杀 · 正在准备本机连接…")
        self.enabled = tk.BooleanVar(master=app.root, value=True)
        self.stopping = threading.Event()
        self.pending = None
        self.history = []
        self.session = None

    def start(self):
        if os.name == "nt":
            threading.Thread(target=self._listen, name="NuanxiSeven", daemon=True).start()
        else:
            self.info.set("七日杀聊天需要 Windows。")

    def close(self):
        self.stopping.set()
        self.cancel()

    def cancel(self):
        if self.pending is not None:
            self.pending.reply("已取消，或等待回答超时。")
            self.pending = None

    def _listen(self):
        announced = None
        while not self.stopping.is_set():
            try:
                h = win.CreateNamedPipe(
                    PIPE, win.PIPE_ACCESS_DUPLEX | win.FILE_FLAG_FIRST_PIPE_INSTANCE | win.FILE_FLAG_OVERLAPPED,
                    win.PIPE_TYPE_MESSAGE | win.PIPE_READMODE_MESSAGE | 8,  # PIPE_REJECT_REMOTE_CLIENTS
                    1, 8192, 4096, 1000, 0)
            except OSError:
                if announced is not False:
                    self.app.events.put(("seven_status", "七日杀 · 本机通道被占用，请只运行一个暖汐。"))
                announced = False
                self.stopping.wait(3)
                continue
            if not announced:
                self.app.events.put(("seven_status", "七日杀 · 本机通道就绪。游戏内输入 /nx ping 检查连接。"))
                announced = True
            try:
                with PipeConnection(h) as pipe:
                    ov = win.ConnectNamedPipe(h, overlapped=True)
                    while win.WaitForSingleObject(ov.event, 300) == win.WAIT_TIMEOUT:
                        if self.stopping.is_set():
                            ov.cancel()
                            ov.GetOverlappedResult(True)
                            return
                    _, err = ov.GetOverlappedResult(True)
                    if err or self.stopping.is_set():
                        continue
                    pid = client_game(h)
                    if pid:
                        self._exchange(pipe, pid)
            except (OSError, EOFError, UnicodeError, ValueError):
                # A disconnected client or oversized frame cannot affect the next request.
                continue

    def _exchange(self, pipe, pid):
        # Framed bytes only. Never unpickle game data.
        pipe.send_bytes(b"NX1")
        if not pipe.poll(4):
            return
        text = " ".join(pipe.recv_bytes(2048).decode("utf-8").split())
        if not text or len(text) > 400:
            return
        request = Request(pid, text)
        self.app.events.put(("seven_ask", request))
        while not request.done.wait(.15):
            if self.stopping.is_set():
                return
            if time.monotonic() >= request.deadline:
                request.reply("等待暖汐超时，请稍后再试。")
                break
            try:
                disconnected = pipe.poll(0)  # No further input is expected before our reply.
            except (EOFError, OSError):
                disconnected = True
            if disconnected:
                request.done.set()
                self.app.events.put(("seven_disconnect", request))
                return
        pipe.send_bytes(request.answer[:500].encode("utf-8", "replace"))
        if pipe.poll(1):
            pipe.recv_bytes(8)  # Acknowledge delivery before closing the handle.

    def handle(self, kind, data):
        # Called only on the GUI thread, including completion and cancellation.
        if kind == "seven_status":
            self.info.set(data)
        elif kind == "seven_ask":
            self._ask(data)
        elif kind == "seven_done":
            self._complete(*data)
        elif kind == "seven_disconnect":
            if data is self.pending:
                self.app.job_id += 1
                self.app.finish_job()
                self.app.status.set("七日杀已断开，已停止等待游戏回复。")

    def toggle(self):
        if not self.enabled.get():
            self.history.clear()
            if self.pending:
                self.app.job_id += 1
                self.app.finish_job()
            self.app.status.set("本次运行已关闭七日杀聊天。")
        else:
            self.app.status.set("已允许七日杀本机聊天。")

    def _ask(self, req):
        a = self.app
        if req.done.is_set() or a.closed or time.monotonic() >= req.deadline:
            return
        if not self.enabled.get():
            req.reply("请在暖汐「游戏陪看」页启用七日杀聊天。")
            return
        command = req.text.casefold()
        if command in ("clear", "清空"):
            self.history.clear()
            req.reply("已清空本次游戏对话上下文。")
            return
        try:
            cfg = None if a.demo else a.snapshot_config()
        except ValueError:
            req.reply("已连到暖汐，请先在「接口设置」中完成 AI 接口配置。")
            return
        if command in ("ping", "测试"):
            req.reply("本机连接正常，当前为离线体验。" if a.demo else "本机连接正常。输入 /nx 加问题即可聊天。")
            return
        if a.busy or a.mic or a.speaking or self.pending:
            req.reply("暖汐正在处理另一条请求或语音，稍后再问我吧。")
            return
        # No screenshots, microphone, private chat history, or saved personal memories.
        session = (req.pid, a.demo, (cfg.endpoint, cfg.model) if cfg else None)
        if session != self.session:
            self.history.clear()
            self.session = session
        history = self.history[-10:]
        req.share_caption = a.share_private.get() and a.stage.server is not None
        req.live_epoch = a.live_epoch
        self.pending = req
        jid = a.begin_job("seven", 60)
        a.add_log("你（七日杀）", req.text, "you")
        a.status.set("正在回答七日杀聊天…")
        if a.demo:
            self._complete(req, "（离线体验）我收到啦，今天一起在七日杀里生存吧！")
            return

        def chat():
            try:
                reply = Api(cfg).chat(history, req.text, game=True)
            except Exception:
                reply = None
            a.job_event(jid, "seven_done", (req, reply))
        threading.Thread(target=chat, daemon=True).start()

    def _complete(self, req, reply):
        if req is not self.pending:
            return
        a = self.app
        self.pending = None
        a.finish_job()
        if req.done.is_set() or not self.enabled.get() or time.monotonic() >= req.deadline:
            return
        if not reply:
            req.reply("AI 暂时没有回答，请在暖汐里测试聊天接口。")
            a.status.set("七日杀聊天失败，请检查聊天接口。")
            return
        self.history = (self.history + [{"role":"user","content":req.text},
                                        {"role":"assistant","content":reply}])[-10:]
        req.reply(reply)
        a.status.set("已回复七日杀聊天。")
        if req.share_caption and req.live_epoch == a.live_epoch:
            a.private_stage("talk", reply)
        a.show_reply(reply,interactive=True)
