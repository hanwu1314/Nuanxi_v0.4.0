"""User-selected, foreground-only Windows capture. No input injection."""
import ctypes
import os
from dataclasses import dataclass
from ctypes import wintypes
from PIL import ImageGrab, ImageStat
from core import jpeg_for_image, thumbnail_for_delta

WINDOWS=os.name=="nt"
user32=ctypes.WinDLL("user32",use_last_error=True) if WINDOWS else None
if WINDOWS:
    user32.GetForegroundWindow.restype=wintypes.HWND
    user32.GetWindowTextLengthW.argtypes=[wintypes.HWND]
    user32.GetWindowTextW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
    user32.GetClientRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
    user32.ClientToScreen.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.POINT)]
    user32.IsWindow.argtypes=[wintypes.HWND]
    user32.IsWindowVisible.argtypes=[wintypes.HWND]
    user32.IsIconic.argtypes=[wintypes.HWND]
    user32.GetAncestor.argtypes=[wintypes.HWND,wintypes.UINT]
    user32.GetAncestor.restype=wintypes.HWND
    user32.SetForegroundWindow.argtypes=[wintypes.HWND]
    user32.GetWindowLongW.argtypes=[wintypes.HWND,ctypes.c_int]
    user32.GetWindowLongW.restype=wintypes.LONG
    user32.SetWindowLongW.argtypes=[wintypes.HWND,ctypes.c_int,wintypes.LONG]
    user32.SetWindowLongW.restype=wintypes.LONG
    user32.SetWindowPos.argtypes=[wintypes.HWND,wintypes.HWND,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,wintypes.UINT]
    user32.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
    user32.SetWindowDisplayAffinity.argtypes=[wintypes.HWND,wintypes.DWORD]

@dataclass(frozen=True)
class Target:
    hwnd: int
    pid: int
    title: str

def dpi_aware():
    if WINDOWS:
        try: ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        except Exception:
            try: user32.SetProcessDPIAware()
            except Exception: pass

def pid_of(hwnd):
    pid=wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
    return pid.value

def window_list():
    if not WINDOWS: return []
    windows=[]
    enum=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    def add(hwnd,_):
        if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd) and pid_of(hwnd)!=os.getpid():
            n=user32.GetWindowTextLengthW(hwnd)
            if n>0:
                text=ctypes.create_unicode_buffer(n+1)
                user32.GetWindowTextW(hwnd,text,n+1)
                title=text.value.strip()
                if title: windows.append(Target(int(hwnd),pid_of(hwnd),title[:180]))
        return True
    user32.EnumWindows(enum(add),0)
    return sorted(windows,key=lambda w:w.title.lower())

def is_target_foreground(target):
    if not WINDOWS or not target: return False
    return bool(user32.IsWindow(target.hwnd) and not user32.IsIconic(target.hwnd) and pid_of(target.hwnd)==target.pid and user32.GetForegroundWindow()==target.hwnd)

def exclude_from_capture(hwnd, enabled=True):
    if not WINDOWS: return False
    try:
        root=user32.GetAncestor(hwnd,2) or hwnd
        return bool(user32.SetWindowDisplayAffinity(root,0x11 if enabled else 0))
    except Exception: return False

def mark_capture_window(hwnd, enabled, original_bits=None):
    """Expose our borderless root in window pickers; preserve all other ex-style bits."""
    if not WINDOWS:return original_bits
    try:
        root=user32.GetAncestor(hwnd,2) or hwnd
        if pid_of(root)!=os.getpid():return original_bits
        mask=0x00000080|0x00040000  # TOOLWINDOW | APPWINDOW
        flags=user32.GetWindowLongW(root,-20)
        if enabled:
            if original_bits is None:original_bits=flags&mask
            value=(flags&~mask)|0x00040000
        elif original_bits is not None:
            value=(flags&~mask)|original_bits
        else:return None
        user32.SetWindowLongW(root,-20,value)
        user32.SetWindowPos(root,None,0,0,0,0,0x0001|0x0002|0x0004|0x0010|0x0020)
        return original_bits if enabled else None
    except Exception:return original_bits

def foreground_window():
    if not WINDOWS:return None
    try:
        hwnd=user32.GetForegroundWindow()
        if hwnd and user32.IsWindow(hwnd):return Target(int(hwnd),pid_of(hwnd),"")
    except Exception:pass
    return None

def foreground_is(hwnd):
    if not WINDOWS:return False
    try:return user32.GetForegroundWindow()==(user32.GetAncestor(hwnd,2) or hwnd)
    except Exception:return False

def restore_foreground(target):
    """Best-effort restore only the exact window active before the popup."""
    if not WINDOWS or not target:return False
    try:
        if user32.IsWindow(target.hwnd) and not user32.IsIconic(target.hwnd) and pid_of(target.hwnd)==target.pid:
            return bool(user32.SetForegroundWindow(target.hwnd))
    except Exception:pass
    return False

def window_rect(target):
    if not WINDOWS or not target:return None
    try:
        r=wintypes.RECT()
        if user32.GetWindowRect(target.hwnd,ctypes.byref(r)):
            return r.left,r.top,r.right,r.bottom
    except Exception:pass
    return None

def capture(target):
    if not is_target_foreground(target): return None
    r=wintypes.RECT(); origin=wintypes.POINT(0,0)
    if not user32.GetClientRect(target.hwnd,ctypes.byref(r)) or not user32.ClientToScreen(target.hwnd,ctypes.byref(origin)):
        return None
    width,height=r.right-r.left,r.bottom-r.top
    if width<120 or height<80: return None
    im=ImageGrab.grab(bbox=(origin.x,origin.y,origin.x+width,origin.y+height),all_screens=True)
    if not is_target_foreground(target): return None
    # A black capture often means exclusive fullscreen or protected surfaces.
    if max(ImageStat.Stat(im.convert("RGB")).mean)<2: return None
    return jpeg_for_image(im), thumbnail_for_delta(im)
