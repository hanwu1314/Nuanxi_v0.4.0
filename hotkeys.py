"""Register only the chosen Windows shortcuts on a dedicated message thread."""
import ctypes
from ctypes import wintypes
import os
import queue
import threading

ACTIONS={"text_hotkey":"快捷聊天","mic_hotkey":"开始 / 结束说话","stop_hotkey":"紧急停止","look_hotkey":"看一眼"}
DEFAULT_KEYS=dict(zip(ACTIONS,("Ctrl+Shift+F7","Ctrl+Shift+F8","Ctrl+Shift+F9","Ctrl+Shift+F10")))
MODIFIERS={"Ctrl":2,"Alt":1,"Shift":4}
KEYS={f"F{i}":0x6f+i for i in range(1,13)}
KEYS.update({c:ord(c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"})
KEYS.update({"Space":0x20,"Enter":0x0d,"Home":0x24,"End":0x23,"PageUp":0x21,"PageDown":0x22,
             "Insert":0x2d,"Up":0x26,"Down":0x28,"Left":0x25,"Right":0x27})
WM_UPDATE=0x8001

def parse_keys(settings):
    if not isinstance(settings,dict) or set(settings)!=set(ACTIONS):
        raise ValueError("请设置全部四个快捷键。")
    result={}
    for action,title in ACTIONS.items():
        name=settings[action]
        if not isinstance(name,str):raise ValueError("快捷键格式有误。")
        *mods,key=name.split("+")
        if key not in KEYS or mods!=[m for m in MODIFIERS if m in mods]:
            raise ValueError(f"{title} 的组合键无效。")
        mask=sum(MODIFIERS[m] for m in mods)
        if not mask&3 and not 0x70<=KEYS[key]<=0x7b:
            raise ValueError(f"{title} 请搭配 Ctrl 或 Alt，避免影响日常输入。")
        binding=mask,KEYS[key]
        if binding in result:
            raise ValueError(f"{title} 和{ACTIONS[result[binding]]}的快捷键重复。")
        result[binding]=action
    return result

def upgrade_keys(settings):
    if isinstance(settings,dict) and set(settings)==set(ACTIONS)-{"look_hotkey"}:
        for n in (10,11,6,5):
            name=f"Ctrl+Shift+F{n}"
            if name not in settings.values():
                settings=dict(settings,look_hotkey=name)
                break
    parse_keys(settings)
    return settings

def register_keys(user32,active,settings,initial=False):
    """Reuse existing registrations (including swaps). Reserve additions before dropping old keys."""
    wanted=parse_keys(settings)
    reserved={}
    taken=[]
    ids=set(active.values())
    for binding,action in wanted.items():
        if binding in active:continue
        ident=next(i for i in range(1,2*len(ACTIONS)+1) if i not in ids)
        mods,key=binding
        if user32.RegisterHotKey(None,ident,mods|0x4000,key):
            reserved[binding]=ident
            ids.add(ident)
        else:
            taken.append(settings[action])
    if taken and not initial:
        for ident in reserved.values():user32.UnregisterHotKey(None,ident)
        raise ValueError("以下按键已被占用或由系统保留，原快捷键未变更。"+"、".join(taken))
    for binding in list(active):
        if binding not in wanted:user32.UnregisterHotKey(None,active.pop(binding))
    active.update(reserved)
    return {ident:wanted[b] for b,ident in active.items()},taken

class Hotkeys:
    def __init__(self,events):
        self.events=events
        self.thread_id=None
        self.thread=None
        self.changes=queue.SimpleQueue()
        self.stopping=threading.Event()

    def start(self,settings=None):
        if os.name!="nt":return
        self.thread=threading.Thread(target=self.loop,args=(dict(settings or DEFAULT_KEYS),),daemon=True)
        self.thread.start()

    def change(self,settings):
        parse_keys(settings)
        if not self.thread_id or self.stopping.is_set():
            raise ValueError("Windows 快捷键服务尚未就绪。")
        self.changes.put(dict(settings))
        if not ctypes.WinDLL("user32").PostThreadMessageW(self.thread_id,WM_UPDATE,0,0):
            self.changes.get_nowait()
            raise ValueError("未能通知快捷键服务，请重试。")

    def loop(self,settings):
        u=ctypes.WinDLL("user32",use_last_error=True)
        msg=wintypes.MSG()
        u.PeekMessageW(ctypes.byref(msg),None,0,0,0)
        self.thread_id=ctypes.WinDLL("kernel32").GetCurrentThreadId()
        active={}
        try:
            by_id,taken=register_keys(u,active,settings,initial=True)
            if taken:self.events.put(("notice","快捷键已被占用，请在「快捷键设置」中更改。"+"、".join(taken)))
            while not self.stopping.is_set() and u.GetMessageW(ctypes.byref(msg),None,0,0)>0:
                if msg.message==0x0312 and msg.wParam in by_id:
                    self.events.put((by_id[msg.wParam],None))
                elif msg.message==WM_UPDATE:
                    proposal=self.changes.get()
                    try:
                        by_id,_=register_keys(u,active,proposal)
                    except ValueError as exc:self.events.put(("keys_applied",(None,str(exc))))
                    else:self.events.put(("keys_applied",(proposal,"")))
        finally:
            self.thread_id=None
            for ident in active.values():u.UnregisterHotKey(None,ident)

    def stop(self):
        self.stopping.set()
        if self.thread_id and os.name=="nt":
            ctypes.WinDLL("user32").PostThreadMessageW(self.thread_id,0x0012,0,0)

