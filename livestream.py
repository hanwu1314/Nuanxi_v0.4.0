"""Local-only OBS overlay, a deliberately bounded public danmaku queue.
The Bilibili connection opens an authorized interaction tool, not a broadcast."""
from dataclasses import dataclass
from collections import deque
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import json, threading, time, hmac, hashlib, uuid, urllib.request, urllib.parse, struct, zlib
from core import NoRedirect

ROOT=Path(__file__).resolve().parent
from reactions import ACTIONS, DOLL_CLIPS, Pages, clean_caption
STATES=set(ACTIONS.values()) | DOLL_CLIPS
BILI="https://live-open.biliapi.com"
MAX_PACKET=4*1024*1024

@dataclass(frozen=True)
class Danmaku:
    name:str
    message:str
    timestamp:float
    @classmethod
    def make(cls,name,message):
        # Remove control characters; never pass account IDs or credentials to the AI.
        def clean(v,n):return "".join(x for x in str(v) if x.isprintable()).strip()[:n]
        return cls(clean(name,30) or "观众",clean(message,200),time.monotonic())

class PublicQueue:
    def __init__(self, limit=12, interval=12, budget=60):
        self.pending=deque(maxlen=limit);self.interval=interval;self.budget=budget;self.count=0;self.last=-1e9
    def add(self,item):
        if not item.message:return False
        if any((i.name,i.message)==(item.name,item.message) for i in self.pending):return False
        self.pending.append(item);return True
    def pop(self,now=None):
        now=time.monotonic() if now is None else now
        while self.pending and now-self.pending[0].timestamp>60:self.pending.popleft()
        if not self.pending or self.count>=self.budget or now-self.last<self.interval:return None
        self.count+=1;self.last=now;return self.pending.popleft()
    def reset(self):
        self.pending.clear();self.count=0;self.last=-1e9

class Stage:
    def __init__(self):
        self._voice=None
        self._reaction=None
        self._pages=Pages("");self._started=0
        self._lock=threading.Lock();self._state={"mode":"idle","caption":"","speaker":"","expires":0,"character":False};self.server=None
    def set(self,mode="idle",caption="",speaker="",seconds=12,character=None):
        with self._lock:
            self._voice=None
            self._reaction=None
            caption=clean_caption(caption)
            self._pages=Pages(caption)
            self._started=time.monotonic()
            if seconds and len(self._pages.pages)>1:seconds=max(seconds,self._pages.duration)
            self._talk_end=time.monotonic()+max(1.5,min(6,len(caption)/8))
            self._state={"mode":mode if mode in STATES else "idle","caption":caption,"speaker":str(speaker)[:30],"expires":time.monotonic()+seconds if seconds else 0,"character":self._state["character"] if character is None else bool(character)}
    def bind_voice(self,caption,token):
        with self._lock:
            if self._state["mode"]=="talk" and self._state["caption"]==clean_caption(caption):
                self._voice=token

    def react(self,mode=None,seconds=0,caption=None):
        with self._lock:
            if caption is not None and self._state["caption"]!=clean_caption(caption):return
            if caption is not None:self._talk_end=0
            self._reaction=(mode,time.monotonic()+seconds) if mode in STATES else None

    def snapshot(self):
        with self._lock:
            s=dict(self._state)
            s["page"]=self._pages.at(time.monotonic()-self._started)
            talking=False
            reaction=self._reaction
            voice=self._voice
            if s["mode"]=="talk" and s["caption"]:
                talking=self._voice.active() if self._voice is not None else time.monotonic()<self._talk_end
                if not talking:s["mode"]="idle"
        if s["expires"] and time.monotonic()>s["expires"]:
            s.update(caption="",speaker="",page="")
            if not talking or voice is None:s["mode"]="idle"
        if reaction and time.monotonic()<reaction[1]:s["mode"]=reaction[0]
        s.pop("expires",None);return s
    def start(self,port=8765):
        if self.server:return self.url
        stage=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                if self.path=="/state":
                    data=json.dumps(stage.snapshot(),ensure_ascii=False).encode();typ="application/json; charset=utf-8"
                elif self.path in ("/","/stage.html"):
                    data=(ROOT/"stage.html").read_bytes();typ="text/html; charset=utf-8"
                elif self.path=="/assets/idle-preview.png":
                    data=(ROOT/"assets"/"idle-static.png").read_bytes();typ="image/png"
                elif self.path in ["/assets/"+n+".webm" for n in STATES]:
                    data=(ROOT/self.path.lstrip("/")).read_bytes();typ="video/webm"
                else:self.send_error(404);return
                self.send_response(200);self.send_header("Content-Type",typ);self.send_header("Content-Length",str(len(data)))
                self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff");self.end_headers()
                try:self.wfile.write(data)
                except (BrokenPipeError,ConnectionResetError):pass
        self.server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
        self.url=f"http://127.0.0.1:{self.server.server_address[1]}/"
        threading.Thread(target=self.server.serve_forever,daemon=True).start();return self.url
    def close(self):
        if self.server:
            self.server.shutdown();self.server.server_close();self.server=None

def signed_headers(body,access,secret,now=None,nonce=None):
    headers={"x-bili-accesskeyid":access,"x-bili-content-md5":hashlib.md5(body).hexdigest(),
     "x-bili-signature-method":"HMAC-SHA256","x-bili-signature-nonce":nonce or str(uuid.uuid4()),
     "x-bili-signature-version":"1.0","x-bili-timestamp":str(int(time.time() if now is None else now))}
    payload="\n".join(k+":"+headers[k] for k in sorted(headers)).encode()
    headers["Authorization"]=hmac.new(secret.encode(),payload,hashlib.sha256).hexdigest()
    headers.update({"Content-Type":"application/json","Accept":"application/json"})
    return headers

def packet(op,body=b"",version=1):
    return struct.pack(">IHHII",16+len(body),16,version,op,1)+body

def unpack_packets(data,depth=0):
    if depth>3 or len(data)>MAX_PACKET:raise ValueError("弹幕包过大或层级异常")
    cursor=0
    while cursor<len(data):
        if len(data)-cursor<16:raise ValueError("弹幕包头不完整")
        length,header,ver,op,seq=struct.unpack_from(">IHHII",data,cursor)
        if not 16<=header<=length<=len(data)-cursor:raise ValueError("弹幕包长度异常")
        content=data[cursor+header:cursor+length];cursor+=length
        if ver==2 and op==5:
            dec=zlib.decompressobj();out=dec.decompress(content,MAX_PACKET+1)
            if dec.unconsumed_tail or len(out)>MAX_PACKET:raise ValueError("弹幕压缩包过大")
            yield from unpack_packets(out,depth+1)
        elif ver==3 and op==5:
            import brotli
            dec=brotli.Decompressor();out=bytearray()
            for i in range(0,len(content),4096):
                out.extend(dec.process(content[i:i+4096]))
                if len(out)>MAX_PACKET:raise ValueError("弹幕压缩包过大")
            yield from unpack_packets(out,depth+1)
        elif ver in (0,1):yield op,content

def decode_danmaku(raw):
    try:
        data=json.loads(raw)
        if data.get("cmd")!="LIVE_OPEN_PLATFORM_DM":return None
        d=data["data"];return Danmaku.make(d.get("uname","观众"),d.get("msg",""))
    except (ValueError,TypeError,AttributeError,KeyError):return None

class BiliClient:
    """Bilibili official open-platform app lifecycle; never sends danmaku or starts stream."""
    def __init__(self,app_id,access,secret,code,on_message,on_status):
        self.app_id=int(app_id)
        if self.app_id<=0 or not all(v.strip() for v in (access,secret,code)):raise ValueError("填写官方 App ID、AccessKey ID、Secret、主播身份码")
        self.access=access.strip();self.secret=secret.strip();self.code=code.strip()
        self.on_message=on_message;self.on_status=on_status;self.stop_event=threading.Event()
        self.ws=None;self.thread=None;self.opener=urllib.request.build_opener(NoRedirect())
    def post(self,path,obj):
        body=json.dumps(obj,separators=(",",":"),ensure_ascii=False).encode()
        req=urllib.request.Request(BILI+path,body,signed_headers(body,self.access,self.secret))
        try:
            with self.opener.open(req,timeout=10) as r:result=json.loads(r.read(1_000_001))
            code=int(result["code"])
            if code!=0:raise RuntimeError("B站开放平台错误码 "+str(code))
            return result.get("data") or {}
        except RuntimeError:raise
        except Exception:raise RuntimeError("B站官方接口连接失败") from None
    def start(self):
        self.thread=threading.Thread(target=self.run,daemon=False);self.thread.start()
    def stop(self):
        self.stop_event.set()
        if self.ws:
            try:self.ws.close(timeout=1)
            except Exception:pass
    def run(self):
        game_id=None;reason=""
        try:
            import websocket
            if self.stop_event.is_set():return
            data=self.post("/v2/app/start",{"code":self.code,"app_id":self.app_id})
            game_id=data["game_info"]["game_id"]
            info=data["websocket_info"];auth=info["auth_body"].encode()
            if self.stop_event.is_set():return
            for url in info["wss_link"]:
                # Only use the TLS addresses supplied by the official authenticated API.
                if urllib.parse.urlsplit(url).scheme!="wss":continue
                try:
                    self.ws=websocket.create_connection(url,timeout=5,enable_multithread=True);break
                except Exception:continue
            if self.ws is None:raise RuntimeError("B站长连连接失败")
            self.ws.send_binary(packet(7,auth));self.ws.settimeout(1)
            last_ws=last_app=time.monotonic();self.ws.send_binary(packet(2))
            authed=False;auth_deadline=time.monotonic()+10
            while not self.stop_event.is_set():
                now=time.monotonic()
                if not authed and now>auth_deadline:raise RuntimeError("B站长连认证超时")
                if now-last_ws>=20:self.ws.send_binary(packet(2));last_ws=now
                if now-last_app>=20:self.post("/v2/app/heartbeat",{"game_id":game_id});last_app=time.monotonic()
                try:raw=self.ws.recv()
                except websocket.WebSocketTimeoutException:continue
                if not raw:raise RuntimeError("B站长连已断开，请重新连接")
                if not isinstance(raw,bytes):continue
                for op,body in unpack_packets(raw):
                    if op==8:
                        if json.loads(body).get("code")!=0:raise RuntimeError("B站长连认证失败")
                        authed=True;self.on_status("B站弹幕已连接（仅接收）")
                    elif op==5 and authed and not self.stop_event.is_set():
                        msg=decode_danmaku(body)
                        if msg and msg.message:self.on_message(msg)
        except Exception as exc:
            if not self.stop_event.is_set():
                reason=str(exc) if isinstance(exc,RuntimeError) else "连接失败：请核对权限、凭据和网络。"
        finally:
            if self.ws:
                try:self.ws.close(timeout=1)
                except Exception:pass
            if game_id:
                try:self.post("/v2/app/end",{"app_id":self.app_id,"game_id":game_id})
                except Exception:reason=(reason+"；" if reason else "")+"互动项目关闭请求失败，将按心跳超时关闭。"
            self.access=self.secret=self.code=""
            self.on_status("B站弹幕已停止"+("："+reason if reason else ""))
