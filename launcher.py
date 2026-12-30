"""Windows double click entry: no cmd.exe required; show safe diagnostic on failure."""
import sys, traceback
from pathlib import Path
import os
ROOT=Path(__file__).resolve().parent
os.chdir(ROOT)
def popup(title,msg):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,msg,title,0x10)
    except Exception:
        print(msg,file=sys.stderr)
def run():
    try:
        import verify_install
        import app
        app.main()
    except BaseException as e:
        # No exception text, local paths, settings, API credentials or variable values.
        frames=traceback.extract_tb(e.__traceback__)
        details=type(e).__name__+"\n"+"\n".join(Path(f.filename).name+":"+str(f.lineno)+" "+f.name for f in frames[-6:])
        try:(ROOT/"启动错误.txt").write_text(details,encoding="utf-8")
        except OSError:pass
        popup("暖汐启动失败","启动失败，请发我安装目录中的「启动错误.txt」。\n\n"+details)
        return 1
    return 0
if __name__=="__main__":sys.exit(run())
