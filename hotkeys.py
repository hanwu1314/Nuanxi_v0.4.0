"""Win32 real global hotkeys with a dedicated thread, no keylogging."""
import os
import ctypes
import threading
from ctypes import wintypes

class Hotkeys:
    def __init__(self,events):
        self.events=events
        self.thread_id=None
        self.thread=None
    def start(self):
        if os.name!="nt": return
        self.thread=threading.Thread(target=self.loop,daemon=True)
        self.thread.start()
    def loop(self):
        u=ctypes.WinDLL("user32",use_last_error=True)
        k=ctypes.WinDLL("kernel32")
        self.thread_id=k.GetCurrentThreadId()
        msg=wintypes.MSG()
        u.PeekMessageW(ctypes.byref(msg),None,0,0,0)
        ids=[];events_by_id={}
        for id,key,event in ((1,0x77,"mic_hotkey"),(2,0x78,"stop_hotkey"),(3,0x76,"text_hotkey")):
            if u.RegisterHotKey(None,id,0x0002|0x0004|0x4000,key): ids.append(id);events_by_id[id]=event
            else: self.events.put(("notice","快捷键 Ctrl+Shift+F"+str(key-0x6f)+" 注册失败，可使用桌宠按钮。"))
        try:
            while u.GetMessageW(ctypes.byref(msg),None,0,0)>0:
                if msg.message==0x0312:
                    event=events_by_id.get(msg.wParam)
                    if event:self.events.put((event,None))
        finally:
            for i in ids: u.UnregisterHotKey(None,i)
    def stop(self):
        if self.thread_id and os.name=="nt":
            ctypes.WinDLL("user32").PostThreadMessageW(self.thread_id,0x0012,0,0)
