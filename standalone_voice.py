"""Run a user-selected existing Python interpreter with a private stdin/stdout IPC worker."""
from dataclasses import dataclass, asdict
import base64
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

ROOT=Path(__file__).resolve().parent
TTS_STEP={"progress":"tts_step"}
TTS_TOTAL_LIMIT=900
RESIDENT=-1
BALANCED=600
SAVER=25
VOICE_MODES={"极速 · 常驻":RESIDENT,"均衡 · 10 分钟":BALANCED,"省显存 · 25 秒":SAVER}
CUSTOM="自定义"

def idle_label(seconds):
    return next((label for label,delay in VOICE_MODES.items() if seconds==delay),CUSTOM)

def check_idle(seconds):
    if seconds!=RESIDENT and not 0<=seconds<=3600:
        raise ValueError("自定义退出时间应为 0–3600 秒。")
    return seconds

def wait_for_result(messages,op,timeout):
    """Only completed CPU synthesis passes renew the stall timeout."""
    end=time.monotonic()+(TTS_TOTAL_LIMIT if op=="tts" else timeout)
    while True:
        remaining=end-time.monotonic()
        if remaining<=0:raise queue.Empty
        result=messages.get(timeout=min(timeout,remaining))
        if op=="tts" and result==TTS_STEP:continue
        return result

@dataclass(frozen=True)
class VoiceConfig:
    python:str=""
    asr_model:str=""
    tts_model:str=""
    reference:str=""
    ref_text:str=""
    device:str="auto"
    steps:int=16
    speed:float=1.3
    idle_seconds:int=BALANCED
    def checked(self):
        p=Path(self.python)
        if not self.python or not p.is_file() or p.name.lower() not in {"python.exe","python3.exe","python","python3"}:
            raise ValueError("请先选择 ComfyUI 整合包实际使用的 python.exe。")
        check_idle(self.idle_seconds)
        return self

def find_python(root):
    base=Path(root)
    for p in (base,base/"ComfyUI",base.parent):
        for name in ("python_embeded/python.exe","python_embedded/python.exe","python/python.exe","venv/Scripts/python.exe",".venv/Scripts/python.exe","python.exe"):
            candidate=p/name
            if candidate.is_file():return str(candidate.resolve())
    return ""

def find_models(python, asr_dir=""):
    """Suggest existing folders next to a selected runtime or saved ASR path."""
    roots=[]
    if asr_dir:
        roots.append(Path(asr_dir).parent)
    if python:
        folder=Path(python).parent
        for parent in (folder.parent,folder.parent.parent):
            roots.extend((parent/"ComfyUI"/"models",parent/"models"))
    def locate(name):
        return next((str(root/name) for root in roots if (root/name).is_dir()),"")
    return locate("Qwen3-ASR"),locate("omnivoice")

class StandaloneVoice:
    def __init__(self,idle_seconds=None):
        self.idle_seconds=idle_seconds;self._lock=threading.Lock();self._request=threading.Lock()
        self._process=None;self._path=None;self._messages=None;self._timer=None
        self._generation=0
        self._active=None
        self._loaded=None
        self._deadline=None
    def snapshot(self):
        with self._lock:
            p=self._process
            if p and p.poll() is None:
                return p.pid,self._active,self._loaded,self._deadline
            return None,None,None,None
    def _cancel_timer(self):
        if self._timer:self._timer.cancel();self._timer=None
        self._deadline=None
    def _schedule(self,seconds):
        self._cancel_timer()
        if seconds==RESIDENT or not self._process or self._active:return
        if seconds==0:
            self._close_locked()
            return
        self._deadline=time.monotonic()+seconds
        self._timer=threading.Timer(seconds,self._idle_close,args=(self._process,))
        self._timer.daemon=True
        self._timer.start()
    def set_idle(self,seconds):
        with self._lock:
            self.idle_seconds=check_idle(seconds)
            self._schedule(seconds)
    def _close_locked(self):
        self._cancel_timer()
        self._active=None
        self._loaded=None
        p,self._process=self._process,None;self._path=None;self._messages=None
        if p and p.poll() is None:
            try:p.kill()
            except OSError:pass
    def close(self):
        with self._lock:
            self._generation+=1
            self._close_locked()
    def _idle_close(self,p):
        with self._lock:
            if self._process is p and self._timer is threading.current_thread():
                self._close_locked()
    def _ensure(self,cfg):
        path=str(Path(cfg.python).resolve())
        if self._process and (self._process.poll() is not None or self._path!=path):self._close_locked()
        self._cancel_timer()
        if not self._process:
            env=dict(os.environ,PYTHONUTF8="1",PYTHONIOENCODING="utf-8",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1")
            # Chat credentials are not needed by local speech worker.
            for k in list(env):
                if "API_KEY" in k.upper() or "ACCESS_KEY" in k.upper() or k.upper() in {"HF_TOKEN","HUGGING_FACE_HUB_TOKEN"}:
                    env.pop(k,None)
            try:
                p=subprocess.Popen([path,"-u",str(ROOT/"voice_worker.py")],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,encoding="utf-8",text=True,bufsize=1,env=env,
                    creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            except OSError as e:raise ValueError("无法启动所选 Python：" + str(e)) from None
            messages=queue.Queue();self._process=p;self._messages=messages;self._path=path
            def read():
                try:
                    for line in p.stdout:
                        try:
                            obj=json.loads(line)
                            if isinstance(obj,dict) and ("ok" in obj or obj==TTS_STEP):messages.put(obj)
                        except ValueError:pass
                finally:
                    messages.put(None)
                    try:p.stdout.close();p.stdin.close()
                    except OSError:pass
                    try:p.wait(timeout=3)
                    except subprocess.TimeoutExpired:pass
            threading.Thread(target=read,daemon=True).start()
        return self._process,self._messages
    def request(self,cfg,op,timeout=180,cancel=None,**payload):
        cfg.checked()
        with self._lock:generation=self._generation
        with self._request:
            with self._lock:
                if generation!=self._generation or (cancel and cancel.is_set()):
                    raise ValueError("本地语音任务已取消。")
                p,messages=self._ensure(cfg)
                self._active=op
            try:
                config=asdict(cfg)
                if op!="tts":
                    config.pop("reference")
                    config.pop("ref_text")
                p.stdin.write(json.dumps({"op":op,"config":config,**payload},ensure_ascii=True)+"\n")
                p.stdin.flush()
                result=wait_for_result(messages,op,timeout)
                if result is None:raise ValueError("独立语音进程提前退出，请检测 Python 环境。")
                if not result.get("ok"):raise ValueError(result.get("error","本地语音失败。"))
                with self._lock:
                    if self._process is not p:raise ValueError("本地语音已释放。")
                    if op=="warmup":self._loaded=payload["family"]
                    elif op in ("asr","tts"):self._loaded="Qwen3-ASR" if op=="asr" else "OmniVoice"
                return result["result"]
            except queue.Empty:
                self.close();raise ValueError("本地语音推理超时，已结束语音进程；不会上传到云端。") from None
            except (OSError,ValueError):
                self.close();raise
            finally:
                with self._lock:
                    if self._process is p:
                        self._active=None
                        self._schedule(cfg.idle_seconds if self.idle_seconds is None else self.idle_seconds)
    def warmup(self,cfg,family,cancel=None):
        return self.request(cfg,"warmup",family=family,cancel=cancel)
    def probe(self,cfg):return self.request(cfg,"probe",timeout=45)
    def transcribe(self,cfg,wav):return self.request(cfg,"asr",audio=base64.b64encode(wav).decode("ascii"))["text"]
    def synthesize(self,cfg,text,cancel=None):return base64.b64decode(self.request(cfg,"tts",text=text,timeout=120,cancel=cancel)["wav"],validate=True)

class DirectASR:
    def __init__(self,runtime,config):self.runtime=runtime;self.config=config.checked()
    def transcribe(self,wav):return self.runtime.transcribe(self.config,wav)
