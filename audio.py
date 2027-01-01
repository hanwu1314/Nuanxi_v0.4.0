"""Hold-to-start/stop microphone and local Windows SAPI playback."""
import os
import subprocess
import time
import threading
from core import wav_from_bytes

class Recorder:
    def __init__(self):
        self.stream=None
        self.frames=[]
        self.started=0
        self.rate=16000
    def start(self, feed=None):
        import sounddevice as sd
        self.frames=[]
        self.started=time.monotonic()
        def callback(indata,frames,time_info,status):
            # Hard cap on memory even if UI stalls.
            if time.monotonic()-self.started <= 30:
                if feed is None:self.frames.append(bytes(indata))
                else:feed(bytes(indata))
        try:
            self.stream=sd.RawInputStream(samplerate=16000,channels=1,dtype="int16",callback=callback)
        except Exception:
            self.rate=int(sd.query_devices(kind="input")["default_samplerate"])
            self.stream=sd.RawInputStream(samplerate=self.rate,channels=1,dtype="int16",callback=callback)
        else:
            self.rate=16000
        try: self.stream.start()
        except Exception:
            self.stream.close(); self.stream=None; raise
    def stop(self):
        if self.stream:
            stream,self.stream=self.stream,None
            try: stream.stop()
            finally: stream.close()
        raw=b"".join(self.frames); self.frames=[]
        return wav_from_bytes(raw,self.rate) if len(raw)>self.rate//2 else None
    def cancel(self):
        try: self.stop()
        except Exception: pass
        self.frames=[]

class Playback(threading.Event):
    """A cancellation token with a short activity window for queued PCM samples."""
    until=0.0

    def pulse(self,pcm):
        samples=memoryview(pcm).cast("h")
        if any(abs(v)>120 for v in samples):
            self.until=time.monotonic()+0.18

    def active(self):
        return not self.is_set() and time.monotonic()<self.until


class Speaker:
    def __init__(self):
        self.lock=threading.Lock()
        self.process=None
    def speak(self,text):
        if os.name!="nt": return
        # Text is passed via UTF-8 stdin, not interpolated into PowerShell code.
        script="""[Console]::InputEncoding=[System.Text.UTF8Encoding]::new($false); Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; $v=$s.GetInstalledVoices() | Where-Object {$_.Enabled -and $_.VoiceInfo.Culture.Name -like 'zh*'} | Select-Object -First 1; if($v){$s.SelectVoice($v.VoiceInfo.Name)}; $s.Rate=1; $s.Speak([Console]::In.ReadToEnd()); $s.Dispose()"""
        with self.lock:
            p=subprocess.Popen(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-Command",script],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            self.process=p
        try:
            p.communicate(text.encode("utf-8"),timeout=25)
            if p.returncode: raise RuntimeError("系统语音不可用（检查 Windows 中文语音包）。")
        except subprocess.TimeoutExpired:
            p.kill(); p.communicate()
        finally:
            with self.lock:
                if self.process==p: self.process=None
    def play_wave(self,wav_bytes,cancel):
        import io,wave
        import sounddevice as sd
        with wave.open(io.BytesIO(wav_bytes),"rb") as w:
            channels=w.getnchannels();rate=w.getframerate()
            if w.getsampwidth()!=2:raise RuntimeError("本地音频必须是 16 位 PCM WAV。")
            if cancel.is_set():return
            with sd.RawOutputStream(samplerate=rate,channels=channels,dtype="int16") as stream:
                while not cancel.is_set():
                    chunk=w.readframes(1024)
                    if not chunk:break
                    if hasattr(cancel,"pulse"):cancel.pulse(chunk)
                    stream.write(chunk)
    def stop(self):
        with self.lock:
            if self.process and self.process.poll() is None:
                try: self.process.terminate()
                except OSError: pass
