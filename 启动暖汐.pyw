"""Alternative graphical bootstrap for environments where VBS/CMD are disabled."""
import sys, os, subprocess
from pathlib import Path
import ctypes
BASE=Path(__file__).resolve().parent
os.chdir(BASE)
def show(text,err=False):
    ctypes.windll.user32.MessageBoxW(None,text,"暖汐",0x10 if err else 0x40)
def call(args):
    return subprocess.run([str(a) for a in args],cwd=BASE,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode
try:
    py=BASE/".venv"/"Scripts"/"python.exe"
    pyw=py.with_name("pythonw.exe")
    if not py.is_file():
        show("首次启动需创建 Python 环境，点击确定后请等待。")
        system=Path(sys.executable).with_name("python.exe")
        if call([system,"-m","venv",BASE/".venv"]):raise RuntimeError("无法创建虚拟环境，请安装官方 Python 3.11/3.12。")
    if call([py,"-c","import tkinter,PIL,sounddevice,websocket,brotli"]):
        show("正在安装所需 Python 依赖，请耐心等待。")
        if call([py,"-m","pip","install","--disable-pip-version-check","-r","requirements.txt"]):raise RuntimeError("依赖安装失败，请检查网络。")
    if not pyw.is_file():raise RuntimeError("Python 环境不完整，请在新目录重新解压安装。")
    subprocess.Popen([str(pyw),str(BASE/"launcher.py")],cwd=BASE,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
except Exception as e:
    show("无法启动。请检查 Python 和网络，或使用新的解压目录。\n"+type(e).__name__,True)
