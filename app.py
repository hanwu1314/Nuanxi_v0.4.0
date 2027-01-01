import os, sys, math, json, time, threading, queue, webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk, messagebox, filedialog
import random
import reactions
import companion
import game_buddy
import bailian_asr as ba
from asr_words import Lexicon
import bailian_tts as bt
from speech_ui import SpeechSettings, DEFAULTS as SPEECH_DEFAULTS
from standalone_voice import (StandaloneVoice, VoiceConfig, find_python, find_tts_model,
                              VOICE_MODES, RESIDENT, BALANCED, CUSTOM, idle_label, check_idle)
from voice_memory import VoiceMemory
from core import Api, Config, changed
from seven_chat import SevenChat
import platform_win as win
import secret_store
from audio import Recorder, Speaker, Playback
from hotkeys import Hotkeys, ACTIONS, DEFAULT_KEYS, KEYS, MODIFIERS, parse_keys, upgrade_keys
from memory_store import MemoryStore
from memory_ui import MemoryPanel
from livestream import Stage, BiliClient, PublicQueue, Danmaku
from PIL import Image, ImageTk, ImageSequence

BG="#131F32"; PANEL="#1E2E46"; INK="#E7F1FF"; MUTE="#A7BBD2"; AQUA="#FFB17A"; ACCENT="#F9C659"; TRANS="#FF00FF"
VERSION="0.6.0-dev"
SETTING_PATH=Path(os.environ.get("LOCALAPPDATA",str(Path.home())))/"WhaleBuddy"/"settings.json"

CHAT_DEFAULTS = {
    "deepseek": ("https://api.deepseek.com", "deepseek-flash", "DeepSeek ASR（自动）", False),
    "openai": ("https://api.openai.com/v1", "gpt-5.4-mini", "gpt-transcribe", True),
}
PROFILE_FIELDS = ("endpoint", "model", "stt_model", "openai_style")


def profile_kind(endpoint):
    if not isinstance(endpoint,str):return None
    try:
        scope=secret_store.scope(endpoint)
    except ValueError:
        return None
    if scope=="https://api.deepseek.com":return "deepseek"
    if scope in ("https://api.openai.com","https://api.openai.com/v1"):return "openai"
    return "compatible"


def chat_profiles(previous, active):
    """Remember settings only. Older installations have just the active profile."""
    profiles={}
    def add(record,expected=None):
        if not isinstance(record,dict):return
        kind=profile_kind(record.get("endpoint"))
        if not kind or (expected and kind!=expected):return
        if not all(isinstance(record.get(k),str) for k in PROFILE_FIELDS[:3]):return
        if not isinstance(record.get("openai_style"),bool):return
        profiles[kind]={k:record[k] for k in PROFILE_FIELDS}
    if isinstance(previous,dict):
        for kind in ("deepseek","openai","compatible"):
            add(previous.get(kind),kind)
    add(active)
    return profiles


def desktop_frame(image, color_key=True):
    """Win32/Tk uses color-key transparency, not per-pixel-alpha windows.

    Tk otherwise blends semi-transparent edge pixels with #FF00FF before
    Windows removes the exact key color, leaving a purple/magenta outline.
    Keep the authored RGB and cut the alpha at its midpoint for desktop only.
    OBS still renders the untouched original alpha WebM assets.
    """
    frame=image.convert("RGBA")
    if color_key:
        frame.putalpha(frame.getchannel("A").point([0]*128+[255]*128))
    return frame


PET_SIZES=(75,100,125,150,175,200,225,250,275,300)


def fit_pet_size(percent,sw,sh):
    sizes=[v for v in PET_SIZES if 270*v<=sw*100 and 234*v<=sh*100]
    return min(sizes or [75],key=lambda v:abs(v-percent))


class App:
    def __init__(self,root,demo=False):
        self.root=root; self.demo=demo; self.events=queue.Queue()
        self.asr_session=None;self.asr_context=None
        self.recorder=Recorder(); self.speaker=Speaker(); self.hotkeys=Hotkeys(self.events)
        self.local_runtime=StandaloneVoice();self.local_speech_cancel=threading.Event();self.local_speech_active=False;self.voice_panel=None
        self.meter=VoiceMemory();self.warm_cancel=threading.Event();self.warm_error=""
        self.key_panel=None;self.key_pending=False
        self.history=[]; self.targets=[]; self.target=None; self.watching=False
        self.watch_epoch=0; self.watch_count=0; self.approved_capture=None; self.last_thumb=None; self.next_scan=0
        self.busy=False; self.speaking=False; self.mic=False; self.closed=False
        self.plan_job=None;self.skip_speech_job=None
        self.job_id=0; self.private_job_id=None; self.job_kind=""; self.job_deadline=0; self.speech_id=0
        self.quick_open=False;self.quick_previous=None;self.quick_popup=None
        self.look_permission=None;self.look_prompt=False
        self.after_once=None; self.watch_range=(30,60); self.last_spoke=0
        self.settings=self.load_settings(); self.memory=MemoryStore(SETTING_PATH.parent/"memory.json"); self.frame=0; self.bubble="点我，陪你打游戏！"
        self.companion=companion.Companion(self.settings["companion"])
        self.asr_words=Lexicon(SETTING_PATH.with_name("asr_words.json"))
        self.comments=companion.Commentary()
        self.director=game_buddy.Director(self.settings["game_buddy"])
        self.auto_job=self.silenced_job=self.watch_speech_id=None
        self.bubble_until=0; self.bubble_public=False; self.drag_origin=None
        self.stage=Stage(); self.public=PublicQueue();self.bili=None;self.live_epoch=0;self.live_active=False
        self.public_pending=False;self.live_status=None;self.actor_frames={};self.actor_timing={}
        self.q_character=False;self.public_speaking=False;self.private_stage_active=False
        self.action_mode="idle";self.action_until=0;self.action_frame_start=0; self.actor_mode=""
        self.next_idle=time.monotonic()+reactions.delay()
        self.resting=False;self.manual_nap=False;self.mic_doll=None
        self.doll=tk.StringVar(value=self.settings["sleep_doll"])
        self.active_doll=None
        self.previous_idle=None;self.pending_expression=None
        self.auto_actions=tk.BooleanVar(value=self.settings.get("auto_actions",True))
        self.idle_actions=tk.BooleanVar(value=self.settings.get("idle_actions",True))
        self.head_pat=reactions.HeadPat()
        self.seven=SevenChat(self)
        self.init_ui()
        self.seven.start()
        self.hotkeys.start(self.bindings)
        self.root.after(400,self.refresh_voice)
        if not demo:self.root.after(850,self.startup_voice)
        self.root.after(100,self.read_events)
        self.root.after(500,self.tick)
        self.root.after(70,self.draw_pet)
        self.root.protocol("WM_DELETE_WINDOW",self.close)

    def load_settings(self):
        default={"endpoint":"https://api.deepseek.com","model":"deepseek-flash","stt_model":"DeepSeek ASR（自动）","interval":30,"openai_style":False,"voice":True,"asr_backend":"off","asr_backend_version":2,"stage_private_voice":False,"local_python":"","direct_tts_model":VoiceConfig().tts_model,"reference":"","ref_text":"","local_device":"auto","tts_backend":"system","voice_steps":16,"voice_speed":1.3,"voice_idle":25}
        default.update(SPEECH_DEFAULTS)
        default.update(game_buddy={},companion={},pet_percent=100,sleep_doll="DeepSeek娘",interval_max=None,auto_actions=True,idle_actions=True,voice_idle=BALANCED,hotkeys=dict(DEFAULT_KEYS),chat_profiles={})
        try:
            stored=json.loads(SETTING_PATH.read_text(encoding="utf-8"))
            default.update({k:v for k,v in stored.items() if k in default})
            if not stored.get("asr_backend_version") or default["asr_backend"] not in ("cloud",ba.ROUTE):
                default["asr_backend"]="off"
            default["asr_backend_version"]=2
            if default["tts_backend"] not in ("system","omni",bt.FLASH,bt.PLAN):
                default["tts_backend"]="system"
            default["flash_background"]=default["flash_background"] is True
        except (OSError,ValueError,AttributeError): pass
        try:
            low=max(15,min(299,int(default["interval"])))
            high=int(default["interval_max"] or min(300,low*2))
            if not low<high<=300:raise ValueError
        except (ValueError,TypeError,OverflowError):low,high=30,60
        if default["pet_percent"] not in PET_SIZES:default["pet_percent"]=100
        if default["sleep_doll"] not in reactions.DOLL_OPTIONS:default["sleep_doll"]="DeepSeek娘"
        default.update(interval=low,interval_max=high)
        default["chat_profiles"]=chat_profiles(default["chat_profiles"],default)
        try:default["voice_idle"]=check_idle(int(default["voice_idle"]))
        except (TypeError,ValueError):default["voice_idle"]=BALANCED
        try:default["hotkeys"]=upgrade_keys(default["hotkeys"])
        except ValueError:default["hotkeys"]=dict(DEFAULT_KEYS)
        return default

    def save_settings(self):
        try:self.read_idle();speech_settings=self.speech_ui.settings();bounds=self.watch_bounds()
        except ValueError as e:
            self.status.set(str(e))
            if self.voice_panel:self.direct_status.set(str(e))
            return False
        try:secret_store.scope(self.endpoint.get())
        except ValueError:
            self.status.set("设置未保存。请填写有效接口根地址，不要在地址中包含凭据或查询参数。")
            return False
        previous=self.settings.get("chat_profiles")
        self.settings={"endpoint":self.endpoint.get().strip(),"model":self.model.get().strip(),"stt_model":self.stt_model.get().strip(),"interval":bounds[0],"interval_max":bounds[1],"openai_style":self.openai_style.get(),"voice":self.voice.get(),"asr_backend":self.asr_backend.get(),"asr_backend_version":2,"stage_private_voice":self.stage_private_voice.get(),"local_python":self.local_python.get().strip(),"direct_tts_model":self.direct_tts_model.get(),"reference":self.reference.get(),"ref_text":self.ref_text.get(),"local_device":self.local_device.get(),"tts_backend":self.tts_backend.get(),"voice_steps":self.voice_steps.get(),"voice_speed":self.voice_speed.get(),"voice_idle":self.voice_idle.get()}
        self.settings["chat_profiles"]=chat_profiles(previous,self.settings)
        self.settings.update(speech_settings)
        self.settings["game_buddy"]=self.director.settings()
        self.settings["companion"]=dict(self.companion.options)
        self.settings.update(pet_percent=self.pet_percent,sleep_doll=self.doll.get(),auto_actions=self.auto_actions.get(),idle_actions=self.idle_actions.get())
        self.settings["hotkeys"]=dict(self.bindings)
        self.local_runtime.set_idle(self.read_idle())
        saved=self.write_settings()
        if saved:self.apply_bounds(bounds)
        if self.voice_panel:self.direct_status.set("设置已保存。" if saved else "写入失败，仅本次会话有效。")
        return saved

    def write_settings(self):
        try:
            SETTING_PATH.parent.mkdir(parents=True,exist_ok=True)
            temporary=SETTING_PATH.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.settings,ensure_ascii=False,indent=2),encoding="utf-8")
            temporary.replace(SETTING_PATH)
            self.status.set("非敏感设置已保存；Key 仅通过“记住 Key”单独加密保存。")
            return True
        except OSError:
            self.status.set("无法保存设置，仍可使用本次会话。")
            return False

    def add_tab(self, title, padding=12):
        # Keep the bottom controls accessible on shorter screens and at high DPI.
        page=ttk.Frame(self.nb)
        self.nb.add(page,text=title)
        return self.scroll_body(page,self.panel,padding)

    def scroll_body(self,page,window,padding=12):
        canvas=tk.Canvas(page,bg=BG,highlightthickness=0,width=1,height=1)
        bar=ttk.Scrollbar(page,orient="vertical",command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left",fill="both",expand=True)
        content=ttk.Frame(canvas,padding=padding)
        item=canvas.create_window(0,0,anchor="nw",window=content)
        def resize(_):
            w,h=canvas.winfo_width(),canvas.winfo_height()
            required=content.winfo_reqheight()
            if required>h:
                if not bar.winfo_manager():bar.pack(side="right",fill="y",before=canvas)
            elif bar.winfo_manager():
                bar.pack_forget()
                canvas.yview_moveto(0)
            height=max(h,required)
            canvas.itemconfigure(item,width=w,height=height)
            canvas.configure(scrollregion=(0,0,w,height))
        def wheel(event):
            if not bar.winfo_ismapped() or not str(event.widget).startswith(str(page)+"."):return
            if isinstance(event.widget,(tk.Text,ttk.Treeview,ttk.Combobox)):return
            canvas.yview_scroll(-int(event.delta/120),"units")
        window.bind("<MouseWheel>",wheel,add="+")
        canvas.bind("<Configure>",resize)
        content.bind("<Configure>",resize)
        return content

    def init_ui(self):
        r=self.root
        r.title("暖汐 · 桌宠"); r.configure(bg=TRANS); r.overrideredirect(True)
        r.attributes("-topmost",True)
        if win.WINDOWS:
            try:r.attributes("-transparentcolor",TRANS)
            except tk.TclError:r.configure(bg=BG)
        else: r.configure(bg=BG)
        self.pet_percent=fit_pet_size(self.settings["pet_percent"],r.winfo_screenwidth(),r.winfo_screenheight())
        self.size_label=tk.StringVar(value=f"{self.pet_percent}%")
        self.hd_image=None;self.hd_photo=None;self.hd_name=None
        self.zoom_pending=None
        w,h=self.scaled(270),self.scaled(234)
        r.geometry(f"{w}x{h}+{max(0,r.winfo_screenwidth()-w-30)}+{max(0,r.winfo_screenheight()-h-100)}")
        self.cv=tk.Canvas(r,width=w,height=h,bg=TRANS if win.WINDOWS else BG,highlightthickness=0)
        self.cv.pack()
        self.cv.bind("<MouseWheel>",self.pet_wheel)
        self.bubble_font=tkfont.Font(root=r,family="Microsoft YaHei UI",size=-self.scaled(14))
        self.bubble_start=time.monotonic()
        self.bubble_pages=reactions.Pages(self.bubble,self.line_width)
        self.bubble_until=self.bubble_start+8
        self.stage_hold=""
        self.cv.bind("<ButtonPress-1>",self.pet_down); self.cv.bind("<B1-Motion>",self.pet_drag); self.cv.bind("<ButtonRelease-1>",self.pet_up)
        self.cv.bind("<Motion>",self.pet_hover)
        self.cv.bind("<Leave>",lambda _:self.head_pat.reset())
        self.cv.bind("<Button-3>",lambda _:self.open_panel())
        self.panel=tk.Toplevel(r); self.panel.title("暖汐")
        sw,sh=r.winfo_screenwidth(),r.winfo_screenheight()
        scale=max(1.,r.winfo_fpixels("1i")/96)
        pw,ph=min(sw-35,int(640*scale)),min(sh-110,int(880*scale))
        self.panel.geometry(f"{pw}x{ph}+{max(0,(sw-pw)//2)}+{max(0,(sh-ph-80)//2)}")
        self.panel.minsize(min(pw,605),min(ph,540)); self.panel.configure(bg=BG)
        self.panel.protocol("WM_DELETE_WINDOW",self.panel.withdraw)
        self.panel.bind("<Unmap>",lambda event:self.close_keys() if event.widget is self.panel else None,add="+")
        self.panel.withdraw()
        self.status=tk.StringVar(value="待机 · 未录音 · 未发送游戏画面")
        self.endpoint=tk.StringVar(value=self.settings["endpoint"])
        self.key=tk.StringVar(value=secret_store.load_key(self.settings["endpoint"]) or self.env_key(self.settings["endpoint"]))
        self.previous_endpoint=self.endpoint.get()
        self.model=tk.StringVar(value=self.settings["model"])
        self.stt_model=tk.StringVar(value=self.settings["stt_model"])
        self.asr_backend=tk.StringVar(value=self.settings["asr_backend"])
        self.local_python=tk.StringVar(value=self.settings["local_python"])
        self.direct_tts_model=tk.StringVar(value=self.settings["direct_tts_model"])
        self.suggest_voice_models()
        self.reference=tk.StringVar(value=self.settings["reference"])
        self.ref_text=tk.StringVar(value=self.settings["ref_text"])
        self.local_device=tk.StringVar(value=self.settings["local_device"])
        self.tts_backend=tk.StringVar(value=self.settings["tts_backend"])
        self.voice_steps=tk.StringVar(value=str(self.settings["voice_steps"]))
        self.voice_speed=tk.StringVar(value=str(self.settings["voice_speed"]))
        self.voice_idle=tk.StringVar(value=str(self.settings["voice_idle"]))
        self.voice_mode=tk.StringVar(value=idle_label(self.settings["voice_idle"]))
        self.voice_info=tk.StringVar(value="语音未加载")
        self.bindings=dict(self.settings["hotkeys"])
        self.look_label=tk.StringVar()
        self.key_hint=tk.StringVar()
        self.quick_label=tk.StringVar()
        self.refresh_key_labels()
        self.interval_max=tk.StringVar(value=str(self.settings["interval_max"]))
        self.interval=tk.StringVar(value=str(self.settings["interval"]))
        self.openai_style=tk.BooleanVar(value=bool(self.settings["openai_style"]))
        self.voice=tk.BooleanVar(value=bool(self.settings["voice"]))
        self.stage_private_voice=tk.BooleanVar(value=bool(self.settings["stage_private_voice"]))
        self.protect_capture=tk.BooleanVar(value=True)
        self.obs_pet_capture=tk.BooleanVar(value=False);self.obs_capture_compat=tk.BooleanVar(value=False);self.obs_original_style=None
        self.share_private=tk.BooleanVar(value=False)
        self.watchlabel=tk.StringVar(value="开启自动陪看")
        self.miclabel=tk.StringVar(value="🎙 开始说话")
        self.targetlabel=tk.StringVar(value="")
        self.statusline=tk.StringVar(value="画面 OFF   |   麦克风 OFF")
        style=ttk.Style(self.panel)
        try: style.theme_use("clam")
        except tk.TclError: pass
        style.configure("TFrame",background=BG); style.configure("TLabel",background=BG,foreground=INK,font=("Microsoft YaHei UI",10))
        style.configure("Muted.TLabel",foreground=MUTE); style.configure("Heading.TLabel",foreground=AQUA,font=("Microsoft YaHei UI",16,"bold"))
        style.configure("TButton",background=PANEL,foreground=INK,padding=7,font=("Microsoft YaHei UI",10))
        style.map("TButton",background=[("active","#2C4562")],foreground=[("active","white")])
        style.configure("Accent.TButton",background="#B65B31",foreground="white")
        style.configure("TCheckbutton",background=BG,foreground=INK,font=("Microsoft YaHei UI",10))
        style.configure("TNotebook",background=BG,borderwidth=0);style.configure("TNotebook.Tab",background=PANEL,foreground=MUTE,padding=(7,8))
        style.map("TNotebook.Tab",background=[("selected","#304D61")],foreground=[("selected",INK)])
        self.panel.grid_columnconfigure(0,weight=1); self.panel.grid_rowconfigure(2,weight=1)
        header=ttk.Frame(self.panel,padding=(16,8));header.grid(row=0,column=0,sticky="ew")
        ttk.Button(header,text="快捷键设置",command=self.open_keys).pack(side="right")
        ttk.Label(header,textvariable=self.statusline,style="Muted.TLabel").pack(anchor="w")
        ttk.Label(header,textvariable=self.voice_info,style="Muted.TLabel").pack(anchor="w")
        self.nb=ttk.Notebook(self.panel); self.nb.grid(row=2,column=0,sticky="nsew",padx=12)
        chat=self.add_tab("  对话  "); game=self.add_tab("  游戏陪看  "); conf=self.add_tab("  接口设置  ")
        live=self.add_tab(" B站直播 ")
        self.init_live(live)
        stt=self.add_tab(" 语音设置 ")
        self.speech_ui=SpeechSettings(self,stt)
        mem=self.add_tab(" 记忆/人格 ",10)
        self.memory_notice=tk.StringVar()
        self.memory_result=""
        self.memory_reason=""
        self.reply_entry=None
        self.memory_panel=MemoryPanel(mem,self.memory,self.status,self.memory_notice,self.memory_changed)
        companion.setup(self)
        self.refresh_memory_notice()
        chat.grid_columnconfigure(0,weight=1);chat.grid_rowconfigure(1,weight=1)
        ttk.Label(chat,textvariable=self.key_hint,style="Muted.TLabel",wraplength=550).grid(row=0,column=0,sticky="ew",pady=(0,8))
        self.logbox=tk.Text(chat,wrap="word",width=30,height=6,state="disabled",background=PANEL,foreground=INK,relief="flat",font=("Microsoft YaHei UI",11),padx=12,pady=12)
        self.logbox.grid(row=1,column=0,sticky="nsew")
        self.logbox.tag_config("pet",foreground=AQUA); self.logbox.tag_config("you",foreground=ACCENT);self.logbox.tag_config("notice",foreground=MUTE)
        row=ttk.Frame(chat);row.grid(row=2,column=0,sticky="ew",pady=(10,0)); row.grid_columnconfigure(0,weight=1)
        self.text=tk.Entry(row,font=("Microsoft YaHei UI",11),bg="#EDF6FF",fg="#172A40",relief="flat")
        self.text.grid(row=0,column=0,sticky="ew",ipady=8);self.text.bind("<Return>",lambda _:self.send_text())
        ttk.Button(row,textvariable=self.speech_ui.send_label,style="Accent.TButton",command=self.send_text).grid(row=0,column=1,padx=(7,0))
        controls=ttk.Frame(chat);controls.grid(row=3,column=0,sticky="ew",pady=(8,0))
        ttk.Button(controls,textvariable=self.miclabel,command=self.toggle_mic).pack(side="left")
        ttk.Checkbutton(controls,text="语音朗读",variable=self.voice).pack(side="left",padx=6)
        ttk.Button(controls,text="静音",command=self.mute).pack(side="left")
        ttk.Button(controls,text="取消等待",command=self.cancel_current).pack(side="left",padx=3)
        ttk.Button(controls,text="清空对话",command=self.clear_chat).pack(side="right")
        ttk.Checkbutton(chat,text="OBS 舞台开启时也朗读私聊（直播可能收音）",variable=self.stage_private_voice).grid(row=4,column=0,sticky="w",pady=5)
        ttk.Checkbutton(chat,text="在 OBS 舞台显示我的聊天回复（仅 AI 回复，直播可能公开）",variable=self.share_private,command=self.private_share_changed).grid(row=5,column=0,sticky="w",pady=3)
        actions=ttk.Frame(chat);actions.grid(row=6,column=0,sticky="ew",pady=3)
        ttk.Button(actions,textvariable=self.quick_label,command=self.toggle_quick).pack(side="left",fill="x",expand=True,padx=(0,4))
        ttk.Button(actions,text="测试聊天接口",command=self.test_chat).pack(side="left",fill="x",expand=True)
        row=ttk.Frame(chat);row.grid(row=7,column=0,sticky="ew",pady=(4,0))
        ttk.Label(row,text="动作：").pack(side="left")
        self.action_label=tk.StringVar(value="庆祝")
        ttk.Combobox(row,textvariable=self.action_label,state="readonly",values=tuple(reactions.ACTIONS),width=13).pack(side="left",padx=4)
        ttk.Button(row,text="朗读上一条",command=lambda:self.speech_ui.read_command("/朗读")).pack(side="right")
        ttk.Button(row,text="播放动作",command=self.preview_action).pack(side="left",padx=4)
        ttk.Label(chat,textvariable=self.memory_notice,style="Muted.TLabel",wraplength=530).grid(
            row=8,column=0,sticky="w",pady=(5,0))
        actions=ttk.Frame(chat);actions.grid(row=9,column=0,sticky="w")
        ttk.Checkbutton(actions,text="回复自动选动作",variable=self.auto_actions).pack(side="left")
        ttk.Checkbutton(actions,text="随机待机动作（间隔 8–20 秒）",variable=self.idle_actions).pack(side="left",padx=8)
        toys=ttk.Frame(chat);toys.grid(row=10,column=0,sticky="ew",pady=(3,0))
        ttk.Label(toys,text="睡觉玩偶").pack(side="left")
        picker=ttk.Combobox(toys,textvariable=self.doll,state="readonly",values=reactions.DOLL_OPTIONS,width=14)
        picker.pack(side="left",padx=6)
        picker.bind("<<ComboboxSelected>>",self.save_doll)
        ttk.Button(toys,text="预览玩偶",command=self.preview_doll).pack(side="left")
        self.size_controls(chat,True).grid(row=11,column=0,sticky="ew",pady=(4,0))
        self.add_log("暖汐","嗨！我是暖汐，给我接好 AI 接口，我就能陪你聊游戏啦。","pet")
        ttk.Checkbutton(game,text="允许七日杀聊天（本次运行）",variable=self.seven.enabled,command=self.seven.toggle).pack(anchor="w")
        ttk.Label(game,textvariable=self.seven.info,wraplength=505,style="Muted.TLabel").pack(anchor="w",pady=(2,5))
        ttk.Label(game,text="用 /nx 加问题，只把游戏对话交给已配置的 AI。无需开启画面陪看。",wraplength=505,style="Muted.TLabel").pack(anchor="w",pady=(0,10))
        ttk.Label(game,text="选定要看的游戏窗口",style="Heading.TLabel").pack(anchor="w")
        ttk.Label(game,text="只截取选中的、处于前台的游戏客户区；切出游戏会暂停。非前台不采集。画面中叠加的其他窗口也可能显示，勿在游戏窗口输入隐私信息。",wraplength=505,style="Muted.TLabel").pack(anchor="w",pady=8)
        self.combo=ttk.Combobox(game,textvariable=self.targetlabel,state="readonly",font=("Microsoft YaHei UI",10)); self.combo.pack(fill="x")
        self.combo.bind("<<ComboboxSelected>>",self.target_changed)
        ttk.Button(game,text="刷新窗口列表",command=self.refresh_windows).pack(anchor="w",pady=8)
        timer=ttk.Frame(game);timer.pack(fill="x",pady=(4,4))
        ttk.Label(timer,text="随机观察间隔").pack(side="left")
        ttk.Entry(timer,textvariable=self.interval,width=6).pack(side="left",padx=4)
        ttk.Label(timer,text="至").pack(side="left")
        ttk.Entry(timer,textvariable=self.interval_max,width=6).pack(side="left",padx=4)
        ttk.Label(timer,text="秒（15–300）").pack(side="left")
        ttk.Button(timer,text="保存间隔",command=self.save_bounds).pack(side="left",padx=6)
        ttk.Label(game,text="仅在画面有明显变化时请求模型；最多 60 次 / 每次开关会话。模型判断不值得评论时保持安静。",wraplength=505,style="Muted.TLabel").pack(anchor="w",pady=(4,10))
        game_buddy.setup(self,game)
        ttk.Label(game,text="点击开启或说「开启陪看」即允许将选中的前台游戏画面发送给当前聊天接口，可能计费。叫汐汐睡觉会停止陪看。",wraplength=510,style="Muted.TLabel").pack(anchor="w",pady=4)
        ttk.Button(game,textvariable=self.watchlabel,style="Accent.TButton",command=self.toggle_watch).pack(fill="x",pady=5)
        ttk.Button(game,textvariable=self.look_label,command=self.once).pack(fill="x",pady=5)
        ttk.Button(game,text="停止陪看 / 取消待截图",command=self.stop_watch).pack(fill="x",pady=5)
        ttk.Label(game,text="推荐游戏显示模式：无边框窗口。全屏独占模式可能无法捕获；不注入游戏、不模拟按键。",wraplength=505,style="Muted.TLabel").pack(anchor="w",pady=12)
        fields=[("接口根地址（DeepSeek 无需 /v1）",self.endpoint,False),("API Key（默认仅本次运行，可记住）",self.key,True),("视觉聊天模型",self.model,False),("语音转文字模型",self.stt_model,False)]
        conf.grid_columnconfigure(0,weight=1)
        presets=ttk.Frame(conf);presets.grid(row=0,column=0,sticky="ew",pady=(0,6))
        ttk.Button(presets,text="DeepSeek 一键配置",style="Accent.TButton",command=self.deepseek_preset).pack(side="left",fill="x",expand=True,padx=(0,5))
        ttk.Button(presets,text="OpenAI 配置",command=self.openai_preset).pack(side="left",fill="x",expand=True)
        ttk.Button(presets,text="OpenAI 官方",command=self.official_openai_preset).pack(side="left",fill="x",expand=True,padx=(5,0))
        for i,(label,var,secret) in enumerate(fields):
            ttk.Label(conf,text=label).grid(row=i*2+1,column=0,sticky="w",pady=(8,3))
            if secret:
                row=ttk.Frame(conf);row.grid(row=i*2+2,column=0,sticky="ew")
                ttk.Entry(row,textvariable=var,show="●").pack(side="left",fill="x",expand=True,ipady=4)
                ttk.Button(row,text="记住 Key",command=self.remember_key).pack(side="left",padx=(4,0))
                ttk.Button(row,text="读取",command=self.restore_key).pack(side="left",padx=(4,0))
                ttk.Button(row,text="清除记住",command=self.forget_key).pack(side="left",padx=(4,0))
            else:
                ttk.Entry(conf,textvariable=var).grid(row=i*2+2,column=0,sticky="ew",ipady=4)
        ttk.Checkbutton(conf,text="OpenAI 参数（兼容服务若报 400 可取消勾选）",variable=self.openai_style).grid(row=9,column=0,sticky="w",pady=8)
        self.profile_hint=tk.StringVar()
        ttk.Label(conf,textvariable=self.profile_hint,wraplength=510,style="Muted.TLabel").grid(row=10,column=0,sticky="w")
        self.endpoint.trace_add("write",self.update_profile_hint)
        self.model.trace_add("write",self.update_profile_hint)
        self.update_profile_hint()
        ttk.Button(conf,text="保存非敏感设置",style="Accent.TButton",command=self.save_settings).grid(row=11,column=0,sticky="ew",pady=(10,4))
        ttk.Button(conf,text="离线体验（模拟对话，不识图）",command=self.toggle_demo).grid(row=12,column=0,sticky="ew",pady=4)
        ttk.Button(conf,text="退出桌宠",command=self.close).grid(row=13,column=0,sticky="ew",pady=4)
        footer=ttk.Frame(self.panel,padding=(16,8));footer.grid(row=3,column=0,sticky="ew")
        footer.grid_columnconfigure(0,weight=1)
        ttk.Label(footer,textvariable=self.status,style="Muted.TLabel",wraplength=440).grid(row=0,column=0,sticky="ew")
        ttk.Button(footer,text="复制状态",command=self.copy_status).grid(row=0,column=1,padx=(5,0))
        ttk.Checkbutton(footer,text="防截图保护（关闭后可用 Snipaste；暂停陪看）",variable=self.protect_capture,command=self.toggle_capture_protection).grid(row=1,column=0,columnspan=2,sticky="w",pady=5)
        self.endpoint.trace_add("write",self.endpoint_changed)
        self.refresh_windows()
        self.root.after(300,self.apply_capture_protection)
        self.toggle_character_default()
        self.init_quick()
        self.open_panel()
        self.root.after_idle(self.open_panel)

    def refresh_key_labels(self):
        self.key_hint.set("  ｜  ".join(f"{label}  {self.bindings[action]}" for label,action in
                        zip(("打字","说话","紧急停止","看一眼"),ACTIONS)))
        self.look_label.set(f"看一眼（3 秒后截图）　快捷键 {self.bindings['look_hotkey']}")
        self.quick_label.set(f"快捷聊天 ({self.bindings['text_hotkey']})")

    def open_keys(self):
        if self.key_panel:
            self.key_panel.deiconify();self.key_panel.lift()
            return
        q=self.key_panel=tk.Toplevel(self.panel)
        q.withdraw()
        q.title("暖汐 · 快捷键设置");q.configure(bg=BG);q.resizable(False,False)
        q.protocol("WM_DELETE_WINDOW",self.close_keys)
        form=ttk.Frame(q,padding=18);form.pack(fill="both",expand=True)
        ttk.Label(form,text="全局快捷键",style="Heading.TLabel").grid(row=0,column=0,columnspan=5,sticky="w")
        ttk.Label(form,text="勾选组合键，再选择主键。F1–F12 可单独使用，其他键需搭配 Ctrl 或 Alt。",
                  style="Muted.TLabel",wraplength=430).grid(row=1,column=0,columnspan=5,sticky="w",pady=(5,12))
        self.key_fields={}
        for i,(action,title) in enumerate(ACTIONS.items(),2):
            ttk.Label(form,text=title).grid(row=i,column=0,sticky="w",padx=(0,18),pady=10)
            flags={m:tk.BooleanVar() for m in MODIFIERS}
            key=tk.StringVar()
            self.key_fields[action]=(flags,key)
            for col,(m,var) in enumerate(flags.items(),1):
                ttk.Checkbutton(form,text=m,variable=var).grid(row=i,column=col,padx=4,sticky="w")
            ttk.Combobox(form,textvariable=key,values=list(KEYS),width=10,state="readonly").grid(row=i,column=4,padx=(12,0))
        self.fill_keys(self.bindings)
        self.key_status=tk.StringVar(value="保存后立即生效。冲突时保留原有按键。")
        ttk.Label(form,textvariable=self.key_status,style="Muted.TLabel",wraplength=430).grid(row=6,column=0,columnspan=5,sticky="w",pady=10)
        ttk.Button(form,text="恢复默认",command=lambda:self.fill_keys(DEFAULT_KEYS)).grid(row=7,column=0,sticky="ew",padx=(0,8))
        self.key_apply=ttk.Button(form,text="保存并应用",style="Accent.TButton",command=self.apply_keys)
        self.key_apply.grid(row=7,column=1,columnspan=4,sticky="ew")
        q.update_idletasks()
        q.deiconify();q.lift()
        q.after(120,self.apply_capture_protection)

    def close_keys(self):
        if self.key_panel is not None:
            self.key_panel.destroy()
            self.key_panel=None

    def fill_keys(self,values):
        for action,(flags,key) in self.key_fields.items():
            *mods,name=values[action].split("+")
            key.set(name)
            for m,var in flags.items():var.set(m in mods)
        if hasattr(self,"key_status"):self.key_status.set("点击「保存并应用」确认恢复默认。")

    def apply_keys(self):
        if self.key_pending:return
        wanted={k:"+".join([m for m,var in flags.items() if var.get()]+[key.get()])
                for k,(flags,key) in self.key_fields.items()}
        try:self.hotkeys.change(wanted)
        except ValueError as exc:
            self.key_status.set(str(exc));return
        self.key_pending=True
        self.key_apply.state(["disabled"])
        self.key_status.set("正在检查 Windows 快捷键占用…")

    def keys_applied(self,settings,error):
        self.key_pending=False
        if self.key_panel is not None:self.key_apply.state(["!disabled"])
        if error:self.status.set(error);self.key_status.set(error);return
        self.bindings=settings
        self.settings["hotkeys"]=dict(settings)
        self.refresh_key_labels()
        msg="快捷键已保存并生效。" if self.write_settings() else "快捷键已更改，保存失败，仅本次会话有效。"
        self.status.set(msg);self.key_status.set(msg)

    def init_quick(self):
        q=tk.Toplevel(self.root);self.quick_popup=q;q.withdraw();q.title("暖汐 · 快捷聊天")
        q.configure(bg=BG);q.resizable(False,False);q.attributes("-topmost",True)
        q.protocol("WM_DELETE_WINDOW",self.close_quick)
        frame=ttk.Frame(q,padding=10);frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="暖汐 · 快捷聊天",style="Heading.TLabel").pack(anchor="w")
        self.quick_text=tk.StringVar()
        self.quick_entry=ttk.Entry(frame,textvariable=self.quick_text,font=("Microsoft YaHei UI",12))
        self.quick_entry.pack(fill="x",ipady=7,pady=(6,5));self.quick_entry.bind("<Return>",self.submit_quick)
        self.quick_status=tk.StringVar(value="输入文字，Enter 发送 · Esc 取消")
        row=ttk.Frame(frame);row.pack(fill="x")
        ttk.Label(row,textvariable=self.quick_status,wraplength=355,style="Muted.TLabel").pack(side="left",fill="x",expand=True)
        ttk.Button(row,textvariable=self.speech_ui.send_label,style="Accent.TButton",command=self.submit_quick).pack(side="right")
        q.bind("<Escape>",lambda _:(self.close_quick(),"break")[1])
    def toggle_quick(self):
        if self.quick_open:self.close_quick();return
        q=self.quick_popup
        self.quick_previous=win.foreground_window()
        self.quick_open=True;self.quick_status.set("Enter 发送 · Esc 取消 · 不发送到游戏聊天")
        q.update_idletasks()
        bounds=win.window_rect(self.quick_previous)
        if not bounds:bounds=(0,0,self.root.winfo_screenwidth(),self.root.winfo_screenheight())
        x1,y1,x2,y2=bounds;w=min(510,max(360,x2-x1-24));h=150
        x=x1+max(0,(x2-x1-w)//2);y=y2-h-55
        if y<y1:y=y1+20
        q.geometry(f"{w}x{h}{x:+d}{y:+d}")
        q.deiconify();q.lift();q.attributes("-topmost",True)
        win.exclude_from_capture(q.winfo_id(),self.protect_capture.get())
        self.quick_entry.focus_force()
    def close_quick(self,clear=False):
        if not self.quick_open:return
        q=self.quick_popup;previous=self.quick_previous
        restore=win.foreground_is(q.winfo_id())
        self.quick_open=False;self.quick_previous=None;q.withdraw()
        if clear:self.quick_text.set("")
        if restore and previous:win.restore_foreground(previous)
    def submit_quick(self,event=None):
        text=self.quick_text.get().strip()
        if not text:return "break"
        if self.game_command(text) or self.rest_request(text):
            self.close_quick(clear=True);return "break"
        if len(text)>1000:self.quick_status.set("最多输入 1000 字。");return "break"
        if self.busy or self.mic:
            self.quick_status.set("其他任务处理中，请稍后再发。输入已保留。");return "break"
        if self.speech_ui.read_command(text):
            self.close_quick(clear=True);return "break"
        try:
            if not self.demo:self.snapshot_config()
        except ValueError as e:self.quick_status.set(str(e));return "break"
        if self.speaking:
            self.speech_id+=1;self.speaking=False;self.public_speaking=False;self.stop_audio()
        self.close_quick(clear=True)
        self.ask(text,plan=self.speech_ui.plan_action())
        return "break"
    def voice_controls(self,parent):
        row=ttk.Frame(parent);row.pack(fill="x",pady=(3,6))
        ttk.Label(row,textvariable=self.voice_info,style="Muted.TLabel").pack(side="left")
        ttk.Button(row,text="释放显存",command=self.release_voice).pack(side="right")
        ttk.Button(row,text="预热",command=self.preheat).pack(side="right",padx=5)

    def read_idle(self):
        mode=self.voice_mode.get()
        if mode in VOICE_MODES:return VOICE_MODES[mode]
        try:delay=int(self.voice_idle.get())
        except ValueError:raise ValueError("空闲退出秒数请填写 0–3600 的整数。") from None
        if delay<0:raise ValueError("自定义时间不能为负。常驻请选择极速模式。")
        return check_idle(delay)

    def choose_mode(self,event=None):
        mode=self.voice_mode.get()
        if mode==CUSTOM:
            if self.voice_idle.get()=="-1":self.voice_idle.set("120")
            self.idle_group.pack(side="left",padx=8)
        else:
            self.idle_group.pack_forget()
            self.voice_idle.set(str(VOICE_MODES[mode]))
        self.mode_info.set({
            RESIDENT:"启动时后台预热，常驻到手动释放、紧急停止或退出。",
            BALANCED:"启动时后台预热，空闲 10 分钟后释放。推荐日常聊天使用。",
            25:"用到时加载，空闲 25 秒后释放。适合显存紧张的游戏。"
        }.get(VOICE_MODES.get(mode),"按需加载，0 秒表示立即释放。范围为 0–3600 秒。"))
        if event is not None:
            self.local_runtime.set_idle(self.read_idle())
            self.direct_status.set("当前模式已切换，点「保存」可在下次启动时继续使用。")
            if mode in VOICE_MODES and self.read_idle() in (RESIDENT,BALANCED):self.startup_voice()

    def startup_voice(self):
        if self.closed or self.demo or self.warm_cancel.is_set():return
        if self.voice_mode.get() not in VOICE_MODES:return
        if self.read_idle() in (RESIDENT,BALANCED) and not self.local_runtime.snapshot()[0]:
            self.preheat(automatic=True)

    def preheat(self,automatic=False):
        if self.busy or self.speaking or self.mic or self.local_runtime.snapshot()[1]:
            if not automatic:self.status.set("请等当前任务完成后再预热。")
            return
        if automatic and (self.tts_backend.get()!="omni" or not self.voice.get()):return
        try:
            cfg=self.snapshot_voice_config()
            if not cfg.idle_seconds:raise ValueError("当前设置会立即释放模型，请先选择其他模式。")
            path=cfg.tts_model
            if not path or not Path(path).is_dir():raise ValueError("请先选择本地模型目录。")
        except ValueError as exc:
            self.status.set(str(exc))
            if self.voice_panel:self.direct_status.set(str(exc))
            return
        self.warm_error=""
        self.warm_cancel.set()
        token=self.warm_cancel=threading.Event()
        def work():
            try:
                self.local_runtime.warmup(cfg,token)
            except Exception as e:
                if not token.is_set():self.events.put(("warm_failed",(token,str(e)[:250])))
        threading.Thread(target=work,daemon=True).start()

    def refresh_voice(self):
        if self.closed:return
        pid,op,model,deadline=self.local_runtime.snapshot()
        size=self.meter.read(pid)
        if not pid:
            text=self.warm_error or "独立语音未加载"
        else:
            text={"warmup":"预热中","probe":"检测中","tts":"合成中"}.get(op,model or "语音进程")
            if not op:
                if deadline is None:text+=" · 常驻"
                else:
                    seconds=max(0,math.ceil(deadline-time.monotonic()))
                    text+=f" · {seconds//60}:{seconds%60:02d} 后释放"
        size_text="不可用" if size is None else f"{size/(1024**3):.2f} GB"
        self.voice_info.set(f"{text}  |  显存 {size_text}")
        self.root.after(1000,self.refresh_voice)

    def release_voice(self):
        self.warm_cancel.set()
        self.warm_error=""
        if self.local_speech_active:
            self.speech_id+=1;self.speaking=False;self.public_speaking=False
            self.stop_audio()
        self.local_runtime.close()
        msg="已停止独立语音进程，下次使用时重新加载。"
        self.status.set(msg)
        if self.voice_panel:self.direct_status.set(msg)

    def snapshot_voice_config(self):
        try:steps=int(self.voice_steps.get());speed=float(self.voice_speed.get());idle=int(self.voice_idle.get())
        except ValueError:raise ValueError("生成步数、语速、空闲秒数必须为数字。")
        idle=self.read_idle()
        return VoiceConfig(self.local_python.get().strip(),
            self.direct_tts_model.get().strip(),self.reference.get().strip(),self.ref_text.get().strip(),
            self.local_device.get(),steps,speed,idle).checked()
    def open_voice_panel(self):
        if self.voice_panel is not None:
            self.voice_panel.deiconify();self.voice_panel.lift();win.exclude_from_capture(self.voice_panel.winfo_id(),self.protect_capture.get());return
        q=tk.Toplevel(self.panel);self.voice_panel=q
        q.title("本地朗读 · OmniVoice")
        scale=max(1.,q.winfo_fpixels("1i")/96)
        q.geometry(f"{min(int(700*scale),q.winfo_screenwidth()-35)}x{min(int(775*scale),q.winfo_screenheight()-95)}")
        q.configure(bg=BG)
        q.protocol("WM_DELETE_WINDOW",q.withdraw)
        form=self.scroll_body(q,q)
        ttk.Label(form,text="本地语音 · 不启动 ComfyUI",style="Heading.TLabel").pack(anchor="w")
        for label,var,kind in (("整合包实际使用的 python.exe",self.local_python,"python"),
                ("OmniVoice-bf16 模型目录",self.direct_tts_model,"folder"),
                ("参考音频（WAV / MP3，需有权使用）",self.reference,"audio")):
            ttk.Label(form,text=label).pack(anchor="w",pady=(7,1))
            row=ttk.Frame(form);row.pack(fill="x")
            ttk.Entry(row,textvariable=var).pack(side="left",fill="x",expand=True,ipady=3)
            ttk.Button(row,text="选择",command=lambda v=var,k=kind:self.choose_voice_path(v,k)).pack(side="right",padx=4)
            if kind=="python":ttk.Button(row,text="从整合包目录查找",command=self.find_runtime).pack(side="right",padx=3)
        ttk.Label(form,text="参考音频实际说出的文字（不要填生成目标文字）").pack(anchor="w",pady=(7,1))
        ttk.Entry(form,textvariable=self.ref_text).pack(fill="x",ipady=3)
        row=ttk.Frame(form);row.pack(fill="x",pady=8)
        ttk.Label(row,text="设备：").pack(side="left")
        ttk.Combobox(row,state="readonly",values=("auto","cpu","gpu"),textvariable=self.local_device,width=7).pack(side="left")
        ttk.Label(row,text="TTS 步数：").pack(side="left",padx=(8,0))
        ttk.Entry(row,textvariable=self.voice_steps,width=5).pack(side="left")
        ttk.Label(row,text="语速：").pack(side="left",padx=(8,0))
        ttk.Entry(row,textvariable=self.voice_speed,width=5).pack(side="left")
        row=ttk.Frame(form);row.pack(fill="x",pady=(2,4))
        ttk.Label(row,text="显存模式  ").pack(side="left")
        self.mode_combo=ttk.Combobox(row,state="readonly",values=[*VOICE_MODES,CUSTOM],textvariable=self.voice_mode,width=20)
        self.mode_combo.pack(side="left")
        self.mode_combo.bind("<<ComboboxSelected>>",self.choose_mode)
        self.idle_group=ttk.Frame(row)
        ttk.Entry(self.idle_group,textvariable=self.voice_idle,width=6).pack(side="left")
        ttk.Label(self.idle_group,text=" 秒后退出").pack(side="left")
        self.mode_info=tk.StringVar()
        ttk.Label(form,textvariable=self.mode_info,style="Muted.TLabel").pack(anchor="w")
        self.choose_mode()
        self.voice_controls(form)
        ttk.Label(form,text="试听只测试克隆音色。聊天朗读请在「语音设置」选 OmniVoice 并保存。显存仅统计本实例的独立语音进程。",wraplength=620,style="Muted.TLabel").pack(anchor="w",pady=5)
        row=ttk.Frame(form);row.pack(fill="x")
        ttk.Button(row,text="检测 Python / 模型",command=self.probe_voice,style="Accent.TButton").pack(side="left",fill="x",expand=True)
        ttk.Button(row,text="试听克隆音色",command=self.preview_voice).pack(side="left",padx=4)
        ttk.Button(row,text="保存",command=self.save_settings).pack(side="left")
        self.direct_status=tk.StringVar(value="请选择模型与 Python 路径，不会修改现有整合包。")
        ttk.Label(form,textvariable=self.direct_status,wraplength=620,style="Muted.TLabel").pack(anchor="w",pady=7)
        ttk.Button(form,text="复制检测结果",command=self.copy_voice_result).pack(anchor="w")
        q.after(150,lambda:win.exclude_from_capture(q.winfo_id(),self.protect_capture.get()))
    def choose_voice_path(self,var,kind):
        if kind=="folder":value=filedialog.askdirectory(parent=self.voice_panel)
        else:
            types=[("Python","python.exe")] if kind=="python" else [("音频","*.wav *.mp3 *.flac *.ogg"),("所有文件","*.*")]
            value=filedialog.askopenfilename(parent=self.voice_panel,filetypes=types)
        if value:
            var.set(value)
            if var is self.local_python:self.suggest_voice_models()
    def suggest_voice_models(self):
        if not self.direct_tts_model.get():self.direct_tts_model.set(find_tts_model(self.local_python.get()))
    def find_runtime(self):
        path=filedialog.askdirectory(parent=self.voice_panel,title="选择 ComfyUI 整合包根目录")
        if not path:return
        result=find_python(path)
        if result:
            self.local_python.set(result);self.suggest_voice_models()
            self.direct_status.set("已找到 Python，请核对模型目录后检测环境。")
        else:self.direct_status.set("未找到常见内置 Python，请手动选择 python.exe。")
    def copy_voice_result(self):
        self.root.clipboard_clear();self.root.clipboard_append(self.direct_status.get())
    def probe_voice(self):
        try:
            cfg=self.snapshot_voice_config()
        except ValueError as e:self.direct_status.set(str(e));return
        if self.busy or self.speaking:self.direct_status.set("等待当前语音/对话结束后再检测。");return
        self.direct_status.set("正在检测 Python、模型路径和 GPU…")
        def work():
            try:
                r=self.local_runtime.probe(cfg)
                text=f"Python: {r['python']}\nPyTorch: {r['torch']} | GPU: {r['gpu']} | HIP: {r['hip']}\n"
                text+="依赖："+", ".join(k+(" OK" if v is True else " 缺失" if v is False else " "+str(v)) for k,v in r["modules"].items())
                text+="\n"+"\n".join(k+": "+v for k,v in r["models"].items())
            except Exception as e:text=str(e)
            self.events.put(("voice_probe",text))
        threading.Thread(target=work,daemon=True).start()
    def preview_voice(self):
        if self.busy or self.speaking or self.mic:self.direct_status.set("请先等待当前任务结束。");return
        try:cfg=self.snapshot_voice_config()
        except ValueError as e:self.direct_status.set(str(e));return
        self.direct_status.set("正在生成试听音频（可能需要加载模型）…")
        self.start_speech("大家好呀，我是暖汐，今天也陪你一起玩游戏！",force_local=cfg,preview=True)
    def scaled(self,value):
        return round(value*self.pet_percent/100)

    def line_width(self,text):
        return self.bubble_font.measure(text)*100/self.pet_percent

    def size_controls(self,parent,link=False):
        row=ttk.Frame(parent)
        ttk.Label(row,text="桌宠大小").pack(side="left")
        box=ttk.Combobox(row,textvariable=self.size_label,state="readonly",
                         values=[f"{v}%" for v in PET_SIZES],width=7)
        box.pack(side="left",padx=6)
        box.bind("<<ComboboxSelected>>",lambda _:self.resize_pet(int(self.size_label.get()[:-1])))
        ttk.Button(row,text="恢复 100%",command=lambda:self.resize_pet(100)).pack(side="left")
        ttk.Label(row,text="鼠标放在桌宠上滚轮缩放",style="Muted.TLabel").pack(side="left",padx=8)
        if link:
            ttk.Button(row,text="采集设置",command=lambda:self.nb.select(3)).pack(side="left")
        return row

    def pet_wheel(self,event):
        if event.delta and not self.drag_origin:
            self.resize_pet(self.pet_percent+(25 if event.delta>0 else -25))
        return "break"

    def resize_pet(self,requested):
        root=self.root
        sw,sh=root.winfo_screenwidth(),root.winfo_screenheight()
        percent=fit_pet_size(requested,sw,sh)
        self.size_label.set(f"{percent}%")
        if percent==self.pet_percent:return
        cx=root.winfo_x()+self.scaled(135)
        foot=root.winfo_y()+self.scaled(205)
        self.pet_percent=percent
        w,h=self.scaled(270),self.scaled(234)
        x=max(0,min(sw-w,cx-self.scaled(135)))
        y=max(0,min(sh-h,foot-self.scaled(205)))
        root.geometry(f"{w}x{h}+{x}+{y}")
        self.cv.configure(width=w,height=h)
        self.head_pat.reset()
        self.hd_photo=None;self.fallback_photo=None
        self.bubble_font.configure(size=-self.scaled(14))
        if self.bubble:
            self.bubble_pages=reactions.Pages(self.bubble,self.line_width)
            self.bubble_until=max(self.bubble_until,self.bubble_start+self.bubble_pages.duration)
        self.settings["pet_percent"]=percent
        if self.zoom_pending:root.after_cancel(self.zoom_pending)
        self.zoom_pending=root.after(350,self.save_size)
        self.status.set(f"桌宠 {percent}% · 窗口 {w}×{h}")

    def save_size(self):
        self.zoom_pending=None
        if self.write_settings():
            self.status.set(f"已保存桌宠大小 {self.pet_percent}% · {self.scaled(270)}×{self.scaled(234)}")

    def scaled_frame(self,mode,idx,elapsed):
        # Decode only the current HD clip, retaining just one resized Tk frame.
        if self.hd_name!=mode:
            if self.hd_image:self.hd_image.close()
            self.hd_name=mode;self.hd_image=None;self.hd_photo=None;self.hd_index=-1
            try:
                self.hd_image=Image.open(Path(__file__).parent/"assets"/"hd"/(mode+".webp"))
                self.hd_index=-1;self.hd_until=elapsed
            except (OSError,ValueError):pass
        im=self.hd_image
        if im is not None:
            try:
                while elapsed>=self.hd_until:
                    if self.hd_index==im.n_frames-1 and reactions.single_duration(mode):break
                    self.hd_index=(self.hd_index+1)%im.n_frames
                    im.seek(self.hd_index);im.load()
                    self.hd_until+=max(.016,im.info.get("duration",83)/1000)
                    self.hd_photo=None
                if self.hd_photo is None:
                    side=self.scaled(174)
                    image=im.convert("RGBA").resize((side,side),Image.Resampling.LANCZOS)
                    self.hd_photo=ImageTk.PhotoImage(desktop_frame(image,color_key=win.WINDOWS))
                return self.hd_photo
            except (OSError,ValueError,EOFError):
                im.close();self.hd_image=None;self.hd_photo=None
        if self.hd_photo is None or self.hd_index!=idx:
            frame=self.actor_frames.get(mode,self.actor_frames["idle"])[idx]
            image=ImageTk.getimage(frame).resize((self.scaled(264),self.scaled(168)),Image.Resampling.LANCZOS)
            self.hd_photo=ImageTk.PhotoImage(desktop_frame(image,color_key=win.WINDOWS))
            self.hd_index=idx
        return self.hd_photo

    def init_live(self,live):
        ttk.Label(live,text="B站 · Q版陪玩直播",style="Heading.TLabel").pack(anchor="w")
        self.character_var=tk.BooleanVar(value=True)
        ttk.Label(live,text="窗口源选「暖汐 · 桌宠」和 Windows 图形捕获，自动模式可能出现紫底。",wraplength=520).pack(anchor="w",pady=4)
        self.size_controls(live).pack(anchor="w",pady=3)
        ttk.Checkbutton(live,text="允许 OBS 窗口采集可拖动桌宠（含回复气泡）",variable=self.obs_pet_capture,command=self.toggle_obs_capture_main).pack(anchor="w",pady=3)
        ttk.Checkbutton(live,text="窗口黑屏/不透明时：紫色抠像兼容背景（OBS 用颜色键）",variable=self.obs_capture_compat,command=self.toggle_obs_capture).pack(anchor="w",pady=2)
        line=ttk.Frame(live);line.pack(fill="x",pady=5)
        ttk.Button(line,text="打开本地 OBS 舞台",style="Accent.TButton",command=self.open_stage).pack(side="left",fill="x",expand=True)
        ttk.Button(line,text="复制网址",command=self.copy_stage).pack(side="left",padx=4)
        ttk.Button(line,text="关闭舞台",command=self.close_stage).pack(side="left")
        self.share_game=tk.BooleanVar(value=False)
        ttk.Checkbutton(live,text="允许游戏自动评论显示在直播舞台（不含截图）",variable=self.share_game).pack(anchor="w")
        self.live_caption=tk.StringVar(value="观众：暖汐，今天玩什么呀？")
        ttk.Entry(live,textvariable=self.live_caption).pack(fill="x",pady=(7,3))
        ttk.Button(live,text="本地模拟弹幕（不连B站）",command=self.simulate_danmaku).pack(fill="x")
        ttk.Label(live,text="正式弹幕：B站直播开放平台开发者凭据（仅本次运行；不使用Cookie）",wraplength=505,style="Muted.TLabel").pack(anchor="w",pady=(9,4))
        self.bili_vars=[tk.StringVar() for _ in range(4)]
        for name,var,secret in zip(("项目 App ID","AccessKey ID","AccessKey Secret","主播身份码"),self.bili_vars,(False,True,True,True)):
            line=ttk.Frame(live);line.pack(fill="x",pady=2)
            ttk.Label(line,text=name,width=18).pack(side="left")
            ttk.Entry(line,textvariable=var,show="●" if secret else "").pack(side="left",fill="x",expand=True)
        line=ttk.Frame(live);line.pack(fill="x",pady=5)
        ttk.Button(line,text="连接授权直播间",command=self.connect_bili).pack(side="left",fill="x",expand=True)
        ttk.Button(line,text="停止弹幕 / 清空字幕",command=self.stop_live).pack(side="left",padx=3)
        self.live_status=tk.StringVar(value="未连接；不会开播，不向B站发送消息。")
        ttk.Label(live,textvariable=self.live_status,wraplength=510,style="Muted.TLabel").pack(anchor="w",pady=(4,2))
        ttk.Label(live,text="每12秒最多一条回复，60次/会话；舞台运行时私聊默认不朗读、不上字幕；可在对话页单独开启。OBS 浏览器源 640×480，声音由 Windows 系统输出。",wraplength=505,style="Muted.TLabel").pack(anchor="w")
    def toggle_character_default(self):
        self.character_var.set(True);self.toggle_character()
    def load_action(self,name):
        # Keep common states resident and at most four recent optional clips.
        if name in self.actor_frames:
            self.actor_frames[name]=self.actor_frames.pop(name)
            return
        try:
            with Image.open(Path(__file__).parent/"assets"/"desktop"/(name+".png")) as im:
                frames=[];ends=[];end=0
                for f in ImageSequence.Iterator(im):
                    frames.append(ImageTk.PhotoImage(desktop_frame(f, color_key=win.WINDOWS)))
                    end+=max(0.016,float(f.info.get("duration",83))/1000)
                    ends.append(end)
        except (OSError,ValueError,SyntaxError,tk.TclError):
            self.live_status.set(f"动作 {name} 读取失败，已回退到待机。")
            return
        self.actor_frames[name]=frames;self.actor_timing[name]=ends
        if len(self.actor_frames)>10:
            oldest=next(key for key in self.actor_frames if key not in self.common_actions)
            del self.actor_frames[oldest],self.actor_timing[oldest]

    common_actions=("idle","talk","think","happy","surprise","sleep")

    def toggle_character(self):
        self.q_character=self.character_var.get()
        if self.q_character and "idle" not in self.actor_frames:
            self.load_action("idle")
            if "idle" in self.actor_frames:
                for name in self.common_actions[1:]:self.load_action(name)
        self.stage_update("idle")
    def save_doll(self,event=None):
        self.settings["sleep_doll"]=self.doll.get()
        if self.write_settings():self.status.set("已保存睡觉玩偶，下次入睡时生效。")

    def sleep_clip(self,mode):
        if mode not in ("nap","wake"):return mode
        if mode=="nap" or self.active_doll is None or not (self.action_mode=="nap" and (self.resting or self.doll.get()=="随机轮换")):
            self.active_doll=reactions.pick_doll(self.doll.get(),self.active_doll)
        return reactions.doll_clip(mode,self.active_doll)

    def preview_doll(self):
        if self.busy or self.speaking or self.mic:
            self.status.set("请先结束对话，再预览玩偶。");return
        self.end_rest()
        self.action_label.set("睡觉")
        self.preview_action()

    def preview_action(self):
        if self.busy or self.speaking or self.mic:
            self.status.set("请先结束对话，再播放动作。");return
        self.end_rest()
        mapping=reactions.ACTIONS
        mode=mapping.get(self.action_label.get(),"idle")
        clip=self.sleep_clip(mode)
        self.companion.follow=None
        duration=reactions.single_duration(mode) or 6
        self.action_mode=mode;self.action_until=time.monotonic()+duration;self.actor_mode=""
        self.stage_update(clip,seconds=duration)
        self.status.set("正在播放动作："+self.action_label.get())
    def stage_update(self,mode="idle",caption="",speaker="",seconds=12):
        self.private_stage_active=False
        self.stage.set(mode,caption,speaker,seconds,character=self.q_character)
    def private_share_changed(self):
        if not self.share_private.get() and self.private_stage_active:
            self.stage_update("idle")
        elif self.share_private.get():
            self.status.set("已启用 OBS 私聊回复展示（仅 AI 回复）；公开直播时观众可能看到。")
    def private_stage(self,mode,caption=""):
        if self.share_private.get() and self.stage.server is not None:
            self.stage_update(mode,caption,"",seconds=15 if caption else 60)
            self.private_stage_active=True
    def suspend_private_output(self):
        # When changing from private to a shared surface, clear an existing private
        # bubble/voice and prevent in-flight private replies from being delivered.
        self.comments.reset()
        self.companion.topic=""
        self.companion.follow=None
        if not self.bubble_public:
            self.bubble="";self.bubble_until=0
            if self.speaking and not self.public_speaking:
                self.speech_id+=1;self.speaking=False;self.public_speaking=False;self.stop_audio()
    def ensure_stage(self):
        self.suspend_private_output()
        try:
            if self.stage.server is None:self.stage_update("idle")
            url=self.stage.start()
            self.speech_ui.update_send()
            return url
        except OSError:
            self.live_status.set("本地端口8765被占用；请关闭其他使用它的程序。");return None
    def open_stage(self):
        url=self.ensure_stage()
        if url:
            self.stage_update("idle");webbrowser.open(url);self.live_status.set("本地舞台已启动："+url)
    def copy_stage(self):
        url=self.ensure_stage()
        if url:self.root.clipboard_clear();self.root.clipboard_append(url);self.live_status.set("已复制："+url)
    def close_stage(self):
        self.stop_live();self.stage.close();self.speech_ui.update_send();self.live_status.set("已关闭本地舞台，私聊语音恢复到原设置。")
    def enqueue_public(self,item):
        if self.public.add(item):self.live_status.set("待回复弹幕："+str(len(self.public.pending))+" 条 / 已使用 "+str(self.public.count)+"/60")
    def simulate_danmaku(self):
        if not self.ensure_stage():return
        if not self.live_active:
            self.live_active=True;self.public.reset()
        raw=self.live_caption.get();name,sep,msg=raw.partition("：")
        self.enqueue_public(Danmaku.make(name if sep else "测试观众",msg if sep else raw))
    def connect_bili(self):
        if self.bili and self.bili.thread and self.bili.thread.is_alive():
            self.live_status.set("有连接正在运行或正在关闭，请稍候。");return
        if self.demo:self.live_status.set("请先关闭离线体验，再连接B站。");return
        try:cfg=self.snapshot_config()
        except ValueError as e:self.live_status.set(str(e));return
        if not self.ensure_stage():return
        if not messagebox.askyesno("B站弹幕连接","仅使用官方授权接口接收弹幕；弹幕昵称与文字会发送到已配置的AI接口，回复可能通过OBS公开播出。请真人值守。不会自动开播、自动发弹幕或上传私聊。继续？",parent=self.panel):return
        self.stop_live(); self.live_epoch+=1;epoch=self.live_epoch
        try:
            self.bili=BiliClient(*(v.get() for v in self.bili_vars),on_message=lambda d:self.events.put(("danmaku",(epoch,d))),on_status=lambda s:self.events.put(("bili_status",(epoch,s))))
            # Keep only the thread's memory copy; no credentials are saved.
            for var in self.bili_vars:var.set("")
            self.live_active=True;self.public.reset();self.live_status.set("正在连接B站官方开放平台…")
            self.bili.start()
        except (ValueError,TypeError):self.live_status.set("请填写合法的官方项目ID与三个凭据。")
    def stop_live(self):
        self.live_epoch+=1;self.live_active=False;self.public.reset();self.share_game.set(False)
        if self.bubble_public:
            self.bubble="";self.bubble_until=0;self.bubble_public=False
        if self.bili:self.bili.stop()
        self.stage_update("idle");self.public_speaking=False
        if self.speaking:self.stop_audio()
        if self.live_status:self.live_status.set("已停止接收/生成公开回复，舞台字幕已清空。已发API请求无法撤回。")
    def live_tick(self):
        if not self.live_active or self.busy or self.mic or self.speaking or self.quick_open:return
        if not self.demo:
            try: cfg=self.snapshot_config()
            except ValueError as e:self.live_status.set(str(e));return
        item=self.public.pop()
        if item is None:return
        epoch=self.live_epoch
        self.stage_update("think",seconds=45)
        self.live_status.set("正在回复观众弹幕…")
        if self.demo:
            self.stage_update("talk","（离线彩排）欢迎来看我陪玩，给你比个心！",item.name,seconds=10)
            self.show_reply("（离线彩排）欢迎来看我陪玩，给你比个心！",public=True);return
        jid=self.begin_job("public",60);self.public_pending=True
        def worker():
            try:
                reply=Api(cfg).chat([],json.dumps({"观众昵称":item.name,"弹幕":item.message},ensure_ascii=False),public=True)
                self.job_event(jid,"public_reply",(epoch,item,reply,None))
            except Exception as e:self.job_event(jid,"public_reply",(epoch,item,"",str(e)[:160]))
        threading.Thread(target=worker,daemon=True).start()

    @staticmethod
    def env_key(endpoint):
        kind=profile_kind(endpoint)
        if kind=="deepseek":return os.environ.get("DEEPSEEK_API_KEY","")
        if kind=="openai":return os.environ.get("OPENAI_API_KEY","")
        return ""

    def update_profile_hint(self,*_):
        address=self.endpoint.get().strip()
        try:scope=secret_store.scope(address)
        except ValueError:scope=""
        if scope=="https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1":
            hint="当前为百炼 Token Plan。「OpenAI 配置」保留此地址和密钥。"
            if self.model.get().strip()==CHAT_DEFAULTS["openai"][1]:
                hint+="聊天模型仍是 OpenAI 预设，请按套餐核对模型 ID。"
        elif profile_kind(address)=="compatible":
            hint="「OpenAI 配置」保留当前兼容地址和模型。切换到官方地址请点「OpenAI 官方」。"
        elif "compatible" in self.settings["chat_profiles"]:
            hint="点击「OpenAI 配置」可恢复上次保存的兼容接口。每个地址单独记住 Key。"
        else:
            hint="使用百炼等兼容服务时，填入服务地址、模型和 Key，点「记住 Key」。未设置兼容服务时使用官方预设。"
        self.profile_hint.set(hint)

    def endpoint_changed(self,*_):
        if self.endpoint.get().strip()==self.previous_endpoint.strip():return
        if self.busy or self.mic or self.speaking:
            self.endpoint.set(self.previous_endpoint)
            self.status.set("请先结束本次对话再切换接口。")
            return
        previous=self.previous_endpoint
        self.previous_endpoint=self.endpoint.get()
        try:
            if secret_store.scope(previous)==secret_store.scope(self.previous_endpoint):return
        except ValueError:pass
        # Never send old provider credentials or transcript context to a new provider.
        self.comments.reset()
        self.companion.topic=""
        self.key.set("");self.history.clear();self.speech_ui.last=""
        self.stop_watch();self.stop_live()
        self.status.set("接口已切换：输入该服务的 Key，或点击“读取”。")

    def set_preset(self,kind):
        if self.busy or self.mic or self.speaking:
            self.status.set("请先结束本次对话再切换接口。");return
        current=self.endpoint.get().strip()
        # A second click on this profile must leave edited fields and unsaved keys alone.
        if profile_kind(current)==kind:
            if not self.key.get().strip():
                self.key.set(secret_store.load_key(current) or self.env_key(current))
            self.status.set("已保留当前地址、模型和 Key。" if self.key.get().strip() else
                            "已保留当前地址和模型。此地址没有可读取的 Key，请输入后点「记住 Key」。")
            return
        saved=self.settings["chat_profiles"].get(kind)
        if saved:
            endpoint,model,stt,oa=(saved[k] for k in PROFILE_FIELDS)
        else:
            endpoint,model,stt,oa=CHAT_DEFAULTS[kind]
        # endpoint_changed clears the previous credentials and private conversation.
        self.endpoint.set(endpoint)
        self.key.set(secret_store.load_key(endpoint) or self.env_key(endpoint))
        self.model.set(model);self.stt_model.set(stt);self.openai_style.set(oa)
        self.status.set("已切换接口并读取对应的 Key。" if self.key.get().strip() else
                        "此地址没有已保存的 Key。请填写该服务的 Key，其他接口的密钥仍保留。")

    def remember_key(self):
        try:
            c=self.snapshot_config()
            secret_store.save_key(c.endpoint,c.api_key)
            if self.save_settings():
                self.status.set("已加密记住当前接口的 Key；重启自动读取。")
            else:
                self.status.set("Key 已加密，但接口设置未保存。下次请选择对应接口后读取。")
        except (OSError,ValueError):
            self.status.set("未能记住 Key；请检查接口、Key 和 Windows 加密存储。")
    def restore_key(self):
        key=secret_store.load_key(self.endpoint.get())
        if key:
            self.key.set(key);self.status.set("已读取当前接口的加密 Key。")
        else:
            self.status.set("当前接口没有可读取的已记住 Key。")
    def forget_key(self):
        try:
            secret_store.forget_key(self.endpoint.get())
            self.status.set("已清除当前接口的记住 Key；本次仍可使用（环境变量不受影响）。")
        except (OSError,ValueError):
            self.status.set("无法清除已记住 Key；请检查 Windows 存储权限。")
    def deepseek_preset(self):
        self.set_preset("deepseek")

    def openai_preset(self):
        current=self.endpoint.get().strip()
        kind=profile_kind(current)
        if current and not kind:
            self.status.set("当前地址无效，输入内容已保留。请更正地址或点「OpenAI 官方」。")
            return
        if kind=="compatible" or "compatible" in self.settings["chat_profiles"]:
            self.set_preset("compatible")
        else:
            self.official_openai_preset()

    def official_openai_preset(self):
        self.set_preset("openai")

    def watch_bounds(self):
        try:
            low,high=int(self.interval.get()),int(self.interval_max.get())
            if 15<=low<high<=300:return low,high
        except ValueError:pass
        raise ValueError("请填写 15–300 秒内的两个整数，最短间隔要小于最长间隔。")

    def schedule_scan(self):
        self.next_scan=time.monotonic()+random.randint(*self.watch_range)

    def apply_bounds(self,bounds):
        if self.watch_range!=bounds:
            self.watch_range=bounds
            if self.watching:self.schedule_scan()

    def save_bounds(self):
        try:bounds=self.watch_bounds()
        except ValueError as e:self.status.set(str(e));return
        self.settings.update(interval=bounds[0],interval_max=bounds[1])
        self.apply_bounds(bounds)
        self.status.set("随机观察间隔已保存。" if self.write_settings() else "间隔已生效，写入失败，仅本次运行有效。")
    def snapshot_config(self):
        return Config(self.endpoint.get().strip(),self.key.get().strip(),self.model.get().strip(),self.stt_model.get().strip(),self.openai_style.get(),auto_actions=self.auto_actions.get()).checked()
    def toggle_demo(self):
        self.stop_watch();self.stop_live();self.demo=not self.demo;self.speech_ui.update_send()
        self.status.set("离线模拟已开启（不联网、不识别图像）" if self.demo else "离线模拟已关闭")
    def pet_hover(self,e):
        if self.drag_origin or self.busy or self.mic or self.speaking or (not self.resting and time.monotonic()<self.action_until):
            self.head_pat.reset()
            return
        if self.head_pat.move(e.x*100/self.pet_percent,e.y*100/self.pet_percent,time.monotonic()):
            self.end_rest()
            self.companion.engage(time.monotonic())
            self.companion.feel("亲近",time.monotonic())
            self.animate("pat",True)

    def pet_down(self,e):
        self.end_rest()
        self.head_pat.reset()
        self.drag_origin=(e.x_root,e.y_root,self.root.winfo_x(),self.root.winfo_y())
        self.press_time=time.monotonic()
        self.drag_distance=0

    def hold_mode(self):
        if not self.drag_origin:return ""
        if self.drag_distance>=75:return "wiggle"
        if self.drag_distance>=7 or time.monotonic()-self.press_time>=0.32:return "lift"
        return ""

    def pet_drag(self,e):
        if not self.drag_origin:return
        x,y,a,b=self.drag_origin
        dx,dy=e.x_root-x,e.y_root-y
        self.drag_distance=max(self.drag_distance,abs(dx)+abs(dy))
        if self.drag_distance>=7:
            self.root.geometry(f"+{max(0,a+dx)}+{max(0,b+dy)}")

    def pet_up(self,e):
        if not self.drag_origin:return
        self.pet_drag(e)
        held=self.hold_mode()
        self.drag_origin=None
        if held:
            if not (self.mic or self.speaking or self.busy):
                self.animate("land",True,duration=1.6)
            elif self.stage_hold:self.stage.react()
            self.stage_hold=""
        elif self.panel.state()=="withdrawn":self.open_panel()
        else:self.panel.withdraw()

    def apply_capture_protection(self):
        enabled=self.protect_capture.get()
        a=win.exclude_from_capture(self.root.winfo_id(),enabled and not self.obs_pet_capture.get())
        b=win.exclude_from_capture(self.panel.winfo_id(),enabled)
        c=win.exclude_from_capture(self.quick_popup.winfo_id(),enabled) if self.quick_open else True
        d=win.exclude_from_capture(self.voice_panel.winfo_id(),enabled) if self.voice_panel is not None else True
        e=win.exclude_from_capture(self.key_panel.winfo_id(),enabled) if self.key_panel is not None else True
        return a and b and c and d and e
    def toggle_capture_protection(self):
        if not self.protect_capture.get():
            self.suspend_private_output()
            self.stop_watch()
            if self.job_kind=="capture":
                self.job_id+=1;self.finish_job()
        ok=self.apply_capture_protection()
        if not ok and win.WINDOWS:
            self.status.set("Windows 未确认切换截图保护。请检查系统版本。");return
        self.status.set(("控制台保护已开启；桌宠仍允许 OBS 采集。" if self.obs_pet_capture.get() else "防截图保护已开启。") if self.protect_capture.get() else "防截图保护已关闭，可截图；陪看已暂停。截图前请遮住 API Key。")
    def toggle_obs_capture_main(self):
        if not self.obs_pet_capture.get():self.obs_capture_compat.set(False)
        self.toggle_obs_capture()
    def toggle_obs_capture(self):
        if self.obs_capture_compat.get():self.obs_pet_capture.set(True)
        enabled=self.obs_pet_capture.get()
        if enabled:
            self.suspend_private_output();self.protect_capture.set(True)
        if win.WINDOWS:
            try:
                self.root.attributes("-transparentcolor","" if enabled and self.obs_capture_compat.get() else TRANS)
                self.root.update_idletasks()
                self.obs_original_style=win.mark_capture_window(self.root.winfo_id(),enabled,self.obs_original_style)
            except tk.TclError:
                self.status.set("Windows 未能切换桌宠背景；请尝试浏览器舞台。");return
            ok=self.apply_capture_protection()
            if not ok:
                self.status.set("Windows 未确认截图保护状态；请先验证 OBS 预览。");return
        self.status.set("OBS 请选择 Windows 图形捕获。控制台保持防截图，桌宠气泡可能公开。" if enabled else "已恢复桌宠截图保护。")
        if enabled and self.obs_capture_compat.get():
            self.status.set("兼容背景 #FF00FF；在 OBS 窗口源添加颜色键滤镜。")
    def copy_status(self):
        self.root.clipboard_clear();self.root.clipboard_append(self.status.get())
    def open_panel(self):
        self.panel.state("normal");self.panel.deiconify();self.panel.lift()
        win.exclude_from_capture(self.panel.winfo_id(),self.protect_capture.get())
    def animate(self,mode,share=False,caption=None,duration=3.2):
        self.companion.follow=None
        clip=self.sleep_clip(mode)
        duration=reactions.single_duration(mode) or duration
        self.actor_mode="";self.action_mode=mode
        self.action_until=time.monotonic()+duration
        self.next_idle=self.action_until+reactions.delay()
        if share:self.stage.react(clip,duration,caption)

    def rest_request(self,text,voice=False):
        command=reactions.rest_command(text)
        if not command:return False
        if command=="nap":
            self.stop_watch()
        if self.busy or self.mic:
            self.status.set("请等待当前任务结束再切换睡眠。")
            return False
        if self.speaking:
            self.speech_id+=1;self.speaking=False;self.public_speaking=False;self.stop_audio()
        self.pending_expression=None
        self.companion.engage(time.monotonic())
        self.companion.topic=""
        self.comments.pending=None
        self.add_log("你（语音）" if voice else "你",text,"you")
        if command=="nap":
            self.resting=self.manual_nap=True
            if self.action_mode!="nap" or self.action_until<=time.monotonic():
                self.animate("nap",True,duration=math.inf)
            else:
                self.action_until=self.next_idle=math.inf
                self.stage.react(reactions.doll_clip("nap",self.active_doll),math.inf)
            line="陪看关啦，我抱着玩偶睡了，醒来见～"
        else:
            if voice and self.mic_doll:
                self.active_doll=self.mic_doll
                self.action_mode="nap"
            self.resting=self.manual_nap=True
            self.animate("wake",True)
            line="醒啦醒啦！我在这儿～"
        self.add_log("暖汐",line,"pet")
        self.bubble_say(line)
        self.status.set("正在休息，叫我起床即可唤醒。" if command=="nap" else "汐汐醒啦。")
        return True

    def end_rest(self):
        if self.resting:
            self.resting=self.manual_nap=False
            self.companion.next_nap=time.monotonic()+random.uniform(45,65)*60
            self.companion.engage(time.monotonic())
            self.action_until=0
            self.stage.react()
            self.next_idle=time.monotonic()+reactions.delay()

    def idle_tick(self,now):
        c=self.companion
        self.comments.expire(now)
        hour=time.localtime().tm_hour
        reason=c.nudge(self,now,hour)
        mood=c.current(now) if self.memory_private() else "公开陪伴"
        self.companion_state.set(f"心情 · {mood}     主动聊天 · {reason}")
        if c.follow and (not self.idle_actions.get() or self.busy or self.speaking
                         or self.quick_open or self.mic or self.drag_origin):
            c.follow=None
        if c.follow and now>=self.action_until:
            self.previous_idle=c.follow
            self.animate(c.follow,True,duration=6.4)
            return
        if self.resting:
            if ((not self.manual_nap and (not self.idle_actions.get() or not c.options["naps"])) or self.busy or self.speaking or self.mic
                    or self.drag_origin):
                self.end_rest()
            elif now>=self.action_until:
                if self.action_mode=="yawn":
                    self.animate("nap",True,duration=random.uniform(180,300))
                elif self.action_mode=="nap":
                    self.animate("wake",True)
                else:
                    self.end_rest()
            return
        if now<self.next_idle:return
        self.next_idle=now+reactions.delay()
        if (not self.idle_actions.get() or self.busy or self.speaking or self.mic
                or self.quick_open or now<self.action_until or self.drag_origin):return
        if self.watching or self.live_active or self.after_once or self.text.get().strip() or now<self.bubble_until:
            c.next_nap=max(c.next_nap,now+60)
        self.previous_idle,follow=c.action(self.previous_idle,now,hour,self.memory_private())
        self.animate(self.previous_idle,True,duration=3.2 if self.previous_idle=="yawn" else random.choice((6.4,9.6)))
        c.follow=follow
        self.resting=self.previous_idle=="yawn"

    def pet_mode(self):
        if self.mic:return "listen"
        if self.speaking:return "talk" if self.local_speech_cancel.active() else "idle"
        if self.busy:return "peek" if self.job_kind=="capture" and self.auto_actions.get() else "think"
        if held:=self.hold_mode():return held
        return reactions.doll_clip(self.action_mode,self.active_doll) if time.monotonic()<self.action_until else "idle"

    def draw_pet(self):
        if self.closed:return
        self.frame+=1; c=self.cv; c.delete("art")
        mode=self.pet_mode()
        if self.drag_origin and mode in ("lift","wiggle"):
            if mode!=self.stage_hold or time.monotonic()>=self.refresh_hold:
                self.stage_hold=mode;self.refresh_hold=time.monotonic()+0.45
                self.stage.react(mode,1.2)
        elif self.stage_hold:
            self.stage_hold="";self.stage.react()
        if self.q_character and self.actor_frames:
            if mode!=self.actor_mode:
                self.load_action(mode)
                self.actor_mode=mode;self.action_frame_start=time.monotonic()
                if self.hd_image:self.hd_image.close()
                self.hd_image=None;self.hd_name=None;self.hd_photo=None
            frames=self.actor_frames.get(mode) or self.actor_frames["idle"]
            from bisect import bisect_right
            ends=self.actor_timing.get(mode) or self.actor_timing["idle"]
            elapsed=time.monotonic()-self.action_frame_start
            position=elapsed if reactions.single_duration(mode) else elapsed%ends[-1]
            idx=min(len(ends)-1,bisect_right(ends,position))
            if self.pet_percent==100:
                photo=frames[idx];cy=133
                if self.hd_image:self.hd_image.close()
                self.hd_image=None;self.hd_name=None;self.hd_photo=None
            else:
                photo=self.scaled_frame(mode,idx,time.monotonic()-self.action_frame_start)
                cy=130
            c.create_image(self.scaled(135),self.scaled(cy),image=photo,tags="art")
            self.draw_bubble()
            self.root.after(55,self.draw_pet);return
        # Always use the approved character even if animation decoding fails.
        try:
            if not getattr(self,"fallback_photo",None):
                with Image.open(Path(__file__).parent/"assets"/"idle-static.png") as im:
                    self.fallback_photo=ImageTk.PhotoImage(desktop_frame(im.resize((self.scaled(264),self.scaled(168))),color_key=win.WINDOWS))
            c.create_image(self.scaled(135),self.scaled(133),image=self.fallback_photo,tags="art")
        except Exception:
            c.create_text(self.scaled(135),self.scaled(130),text="暖汐 · 素材缺失",fill=INK,tags="art")
        self.draw_bubble()
        self.root.after(100,self.draw_pet)

    def draw_bubble(self):
        if not self.bubble:return
        page=self.bubble_pages.at(time.monotonic()-self.bubble_start)
        self.cv.create_rectangle(*(self.scaled(v) for v in (13,5,257,58)),fill=BG,outline="#5F9CB5",width=self.scaled(2),tags="art")
        self.cv.create_text(self.scaled(135),self.scaled(31),text=page,justify="center",fill=INK,font=self.bubble_font,tags="art")

    def bubble_say(self,text,public=False):
        self.bubble=reactions.clean_caption(text);self.bubble_public=public
        self.bubble_pages=reactions.Pages(self.bubble,self.line_width)
        self.bubble_start=time.monotonic()
        self.bubble_until=self.bubble_start+max(16,self.bubble_pages.duration)
    def add_log(self,who,text,tag):
        self.logbox.configure(state="normal")
        self.logbox.insert("end",who+"  "+time.strftime("%H:%M")+"\n",tag)
        self.logbox.insert("end",text+"\n\n")
        self.logbox.configure(state="disabled");self.logbox.see("end")
    def clear_chat(self):
        if self.busy: return
        self.comments.reset()
        self.companion.topic=self.companion.last=""
        self.companion.until=0
        self.companion.engage(time.monotonic())
        self.history.clear();self.speech_ui.last=""
        self.logbox.configure(state="normal");self.logbox.delete("1.0","end");self.logbox.configure(state="disabled")
    def refresh_windows(self):
        old=self.target
        self.targets=win.window_list()
        self.combo["values"]=[f"{t.title}  [PID {t.pid}]" for t in self.targets]
        if old in self.targets: self.combo.current(self.targets.index(old))
        else:
            self.target=None;self.targetlabel.set("")
            if self.watching:self.stop_watch()
    def target_changed(self,_=None):
        self.stop_watch(); i=self.combo.current()
        self.target=self.targets[i] if 0<=i<len(self.targets) else None
    def capture_config(self):
        if not self.protect_capture.get():self.status.set("请先恢复防截图保护，再开启游戏陪看。");return False
        if not self.target: self.status.set("请先在游戏陪看页选择游戏窗口。");return False
        if self.demo:self.status.set("离线体验不会获取或分析游戏画面。");return False
        try: c=self.snapshot_config()
        except ValueError as e:self.status.set(str(e));return False
        return c
    def consent(self,hotkey=False):
        c=self.capture_config()
        if not c:return False
        note="本次运行中，每次按「看一眼」快捷键会发送一张该窗口的画面。停止陪看或紧急停止可撤销。\n" if hotkey else ""
        if not messagebox.askyesno("开启画面权限",note+f"仅在以下窗口处于前台时，截取其可见客户区并发往：\n{self.target.title}\n{c.endpoint}\n\n图像仅驻留内存，不保存本地。接口方仍可能保留请求并计费。确认开启？",parent=self.panel): return None
        return c
    def toggle_watch(self):
        if self.watching:self.stop_watch();return
        if self.after_once is not None:
            self.status.set("请等待单次查看完成，或先取消待截图。");return
        try:bounds=self.watch_bounds()
        except ValueError as e:self.status.set(str(e));return
        approved=self.capture_config()
        if not approved:return
        self.end_rest()
        self.approved_capture=approved
        self.director.start()
        self.watching=True;self.watch_epoch+=1;self.watch_count=0;self.last_thumb=None
        self.watch_range=bounds;self.schedule_scan()
        self.watchlabel.set("停止自动陪看");self.status.set("已启用；切回已选游戏才开始观察。");self.panel.withdraw()
    def game_command(self,text):
        command=game_buddy.command(text)
        if not command:return False
        if command=="stop":
            self.stop_watch()
            self.bubble_say("自动陪看已停止。")
            return True
        if command=="start":
            if not self.watching:self.toggle_watch()
            else:
                self.director.quiet_until=0
                self.status.set("自动陪看已开启。")
            self.bubble_say("自动陪看已开启。" if self.watching else self.status.get())
            return True
        if not self.watching:
            self.status.set("自动陪看未开启。选择游戏窗口后可说「开启陪看」。")
            return True
        if command=="pause":
            self.director.quiet_until=time.monotonic()+300
            if self.busy and self.job_id==self.auto_job:
                self.silenced_job=self.job_id
            self.status.set("已暂停自动截图五分钟。已发出的请求无法撤回，将忽略回复。")
        else:
            self.director.quiet_until=0
            self.schedule_scan()
            self.status.set("已恢复自动陪看，按随机间隔继续观察。")
        return True

    def interrupt_watch_job(self):
        # Don't let a pending automatic observation block a voice command.
        if self.job_kind=="capture":
            self.job_id+=1
            self.finish_job()
        if self.speaking and self.speech_id==self.watch_speech_id:
            self.speech_id+=1
            self.speaking=self.public_speaking=False
            self.stop_audio()
    def stop_watch(self):
        self.interrupt_watch_job()
        self.last_thumb=None
        self.look_permission=None
        self.watching=False;self.next_scan=0;self.approved_capture=None;self.watch_epoch+=1;self.watchlabel.set("开启自动陪看")
        if self.after_once is not None:
            self.root.after_cancel(self.after_once);self.after_once=None
        self.status.set("已停止画面采集；已提交的网络请求无法撤回。")
    def look_hotkey(self):
        if self.look_prompt or self.after_once is not None:return
        if self.busy or self.mic or self.speaking or self.quick_open:
            self.status.set("当前任务结束后再按「看一眼」。");return
        if self.demo or not self.protect_capture.get() or not self.target:
            self.open_panel();self.nb.select(1)
            self.status.set("请退出离线体验、开启防截图保护，并选择要看的游戏窗口。");return
        try:c=self.snapshot_config()
        except ValueError as e:
            self.open_panel();self.nb.select(2);self.status.set(str(e));return
        if self.watching or self.look_permission==(self.target,c):
            if not win.is_target_foreground(self.target):
                self.status.set("未截图，请先切回已选游戏窗口。");return
            self.approved_capture=c if not self.watching else self.approved_capture
            if self.watching:self.schedule_scan()
            self.begin_capture(False)
            return
        self.open_panel();self.nb.select(1)
        self.look_prompt=True
        epoch=self.watch_epoch
        try:approved=self.consent(hotkey=True)
        finally:self.look_prompt=False
        if not approved or epoch!=self.watch_epoch:return
        self.look_permission=(self.target,approved)
        self.approved_capture=approved
        self.status.set("3 秒后查看已选游戏，后续按键可直接查看。")
        self.panel.withdraw()
        self.after_once=self.root.after(3000,self.capture_once)

    def once(self):
        if self.busy or self.mic or self.speaking:return
        approved=self.consent()
        if not approved:return
        self.stop_watch();self.approved_capture=approved;self.status.set("3 秒后尝试截图；请立即切回游戏。"); self.panel.withdraw()
        self.after_once=self.root.after(3000,self.capture_once)
    def capture_once(self):
        self.after_once=None
        if self.busy or self.mic:return
        self.begin_capture(False)
    def begin_job(self,kind,seconds):
        self.reply_entry=None
        self.companion.follow=None
        self.end_rest()
        self.action_until=0;self.stage.react();self.pending_expression=None
        self.job_id+=1;self.job_kind=kind;self.job_deadline=time.monotonic()+seconds;self.busy=True
        return self.job_id
    def job_event(self,jid,kind,payload):
        self.events.put(("job",(jid,kind,payload)))
    def finish_job(self):
        if self.job_kind=="seven":self.seven.cancel()
        self.busy=False;self.job_kind="";self.job_deadline=0
    def cancel_current(self,detail="已取消等待、暂停陪看和公开弹幕回复。可重新打字或说话；已发送请求可能仍在处理。"):
        self.end_rest()
        self.drop_stream()
        self.drag_origin=None;self.head_pat.reset();self.stage_hold="";self.stage.react()
        old_kind=self.job_kind
        self.warm_cancel.set();self.warm_error=""
        self.local_runtime.close()
        self.job_id+=1;self.finish_job();self.public_pending=False
        if old_kind=="public":self.stage_update("idle")
        if self.mic:
            self.recorder.cancel();self.mic=False;self.miclabel.set("🎙 开始说话")
        if self.speaking:
            self.speech_id+=1;self.speaking=False;self.public_speaking=False;self.stop_audio()
        self.companion.topic=""
        self.companion.paused=True
        self.companion.follow=None
        # Suspend background tasks so they cannot immediately prevent a manual retry.
        self.stop_watch();self.stop_live()
        self.bubble="";self.bubble_until=0;self.action_until=0
        self.status.set(detail);self.add_log("系统",detail,"notice")
    def test_chat(self):
        if self.busy or self.mic:
            self.status.set("有任务正在等待。请先点“取消等待”。");return
        if self.demo:
            self.status.set("当前是离线模拟，请先关闭离线体验。");return
        self.ask("你好，请用一句话回复我，确认聊天接口正常。",test=True)
    def tick(self):
        if self.closed:return
        self.refresh_memory_notice()
        now=time.monotonic()
        self.idle_tick(now)
        if self.busy and self.job_deadline and now>=self.job_deadline:
            self.cancel_current("本次请求等待超时，已恢复可输入状态；请重试或检查接口。")
        if self.bubble_until and now>self.bubble_until:self.bubble="";self.bubble_until=0
        delay=self.director.wait(now)
        self.game_state.set(self.director.describe(now,self.watching))
        countdown=max(delay,math.ceil(self.next_scan-now))
        self.statusline.set((f"画面 ON {self.watch_count}/60 · {countdown} 秒" if self.watching else "画面 OFF")+"   |   "+("录音 ON" if self.mic else "麦克风 OFF")+("   |   离线模拟" if self.demo else ""))
        if self.mic and now-self.recorder.started>=30:self.toggle_mic()
        if self.watching and not self.resting and not self.busy and not self.mic and not self.speaking and not self.quick_open and now>=self.next_scan:
            if self.watch_count>=60:self.stop_watch();self.status.set("已达每次陪看 60 次请求上限。")
            elif not delay and not self.text.get().strip() and now>=self.bubble_until:
                self.schedule_scan()
                if win.is_target_foreground(self.target):self.begin_capture(True)
                else:self.status.set("已暂停：选中游戏不在前台。")
        self.live_tick()
        self.root.after(500,self.tick)

    def begin_capture(self,auto):
        if self.busy or self.mic or self.speaking or self.quick_open:return
        try:c=self.snapshot_config()
        except ValueError as e:self.stop_watch();self.status.set(str(e));return
        if c!=self.approved_capture:
            self.stop_watch();self.status.set("接口或凭据已改变，请重新确认陪看。");return
        if auto and (not self.watching or self.director.wait(time.monotonic()) or self.watch_count>=60):return
        target=self.target; old=self.last_thumb; epoch=self.watch_epoch
        publish=bool(auto and self.share_game.get() and self.stage.server); public_epoch=self.live_epoch
        # Never mix personal chat with screen commentary, even for manual captures.
        scope=(target,c.endpoint,c.model,self.memory_block(),publish)
        self.refresh_memory_notice()
        hint=self.comments.hint(scope,time.monotonic(),auto,rotate=not auto)
        hint+=self.director.prompt(self.comments.lines,auto)
        jid=self.begin_job("capture",60); self.status.set("检查游戏画面…")
        self.auto_job=jid if auto else None
        def work():
            try:
                if jid==self.silenced_job or epoch!=self.watch_epoch or self.closed or jid!=self.job_id:
                    self.job_event(jid,"capture_skip",(epoch,"已取消本次观察。"));return
                result=win.capture(target)
                if not result: self.job_event(jid,"capture_skip",(epoch,"未捕获：请切回游戏，或使用无边框窗口。"));return
                jpeg,thumb=result
                if auto and not changed(old,thumb):
                    self.job_event(jid,"capture_skip",(epoch,"画面变化不大，未发送。"));return
                # Stop before network submission if the user disabled the feature.
                if self.closed or jid!=self.job_id or jid==self.silenced_job or epoch!=self.watch_epoch or not win.is_target_foreground(target):
                    self.job_event(jid,"capture_skip",(epoch,"已取消发送。"));return
                prompt=("这是当前游戏的一张截图。只在画面有明确有意思或值得提醒的内容时说一句，否则输出 SILENCE。" if auto else "请用一句话描述这张游戏截图中最值得注意的内容，像陪玩的伙伴一样。")
                self.job_event(jid,"capture_sent",(epoch,thumb,auto))
                reply=Api(c).chat([],prompt+hint,jpeg=jpeg,proactive=auto,public=publish)
                self.job_event(jid,"got_reply",(reply,epoch,True,None,publish,public_epoch,auto,scope))
            except Exception as e:self.job_event(jid,"failed",(str(e),epoch))
        threading.Thread(target=work,daemon=True).start()
    def send_text(self):
        text=self.text.get().strip()
        if not text:return
        if self.game_command(text) or self.rest_request(text):
            self.text.delete(0,"end");return
        if self.busy or self.mic:
            self.status.set("正在处理其他任务；输入已保留。可点“取消等待”后重发。");return
        if self.speaking:
            self.speech_id+=1;self.speaking=False;self.public_speaking=False;self.stop_audio()
        if self.speech_ui.read_command(text):
            self.text.delete(0,"end");return
        try:
            if not self.demo:self.snapshot_config()
        except ValueError as e:
            self.status.set(str(e));self.nb.select(2);return
        self.text.delete(0,"end")
        self.ask(text,plan=self.speech_ui.plan_action())
    def memory_block(self):
        if self.live_active:return "直播互动中"
        if self.stage.server is not None:return "OBS 舞台已开启"
        if self.share_private.get():return "允许分享私聊回复"
        if self.obs_pet_capture.get():return "允许窗口采集"
        if not self.protect_capture.get():return "防截图保护已关闭"
        return ""

    def memory_private(self):
        return not self.memory_block()

    def memory_changed(self):
        self.memory_result=""
        self.reply_entry=None
        self.refresh_memory_notice()

    def refresh_memory_notice(self):
        d=self.memory.data
        reason=self.memory_block()
        if self.mic and reason:self.mic_private=False
        if self.memory_reason!=reason:
            self.companion.follow=None
            self.comments.reset()
            self.companion.topic=""
            self.memory_reason=reason
            self.memory_result=""
        if self.memory.load_error:
            note="记忆文件读取失败，已暂停读写并保留原文件"
        elif not d["enabled"]:
            note="长期记忆已关闭，可在「记忆/人格」开启"
        elif reason:
            local=d["archive"] and d["shared_archive"]
            note=reason+(" · 仅本地保存输入，不调用记忆" if local else " · 记忆读写暂停")
            if local and self.memory_result:note+=" · "+self.memory_result
        elif self.memory_result:
            note=self.memory_result
        else:
            mode="文字和语音转写归档已开启" if d["archive"] else ("只学习明确偏好" if d["auto"] else "仅手动添加")
            note=f"长期记忆 · {len(d['entries'])} 条 · {mode}"
        if self.memory_notice.get()!=note:self.memory_notice.set(note)

    def prepare_memory(self,text,source,private,*,recall=True,with_image=False,config=None):
        # Retrieve before recording so this very question cannot become its own answer.
        self.refresh_memory_notice()
        context=self.memory.context(text) if private and recall and not with_image else {}
        entry,note=self.memory.record(text,source,shared=not private)
        if entry:self.memory_panel.refresh()
        if entry and private and not with_image and self.memory.data["archive"] and self.memory.data["replies"]:
            self.reply_entry=(self.job_id,entry)
        self.memory_result=("语音转写" if source=="voice" else "文字")+" · "+note
        if context:
            self.memory_result+=f" · 本次附带 {len(context['memories'])} 条记忆"
        elif with_image:
            self.memory_result+=" · 带图提问不调用记忆"
        self.refresh_memory_notice()
        args={"memory":context} if context else {}
        if private:
            c=self.companion
            now=time.monotonic()
            c.listen(text,now)
            if c.options["emotion"] and not with_image:
                args["companion_mood"]=companion.MOODS[c.current(now)][0]
            if config and not with_image:
                line=c.topic or self.comments.followup(self.target,config,now)
                if line:args["previous_line"]=line
        return args

    def remember_reply(self,reply):
        pending=self.reply_entry
        self.reply_entry=None
        if not pending or pending[0]!=self.job_id or not self.memory_private():return
        note=self.memory.attach_reply(pending[1],reply)
        if note:
            self.memory_panel.refresh()
            self.memory_result+=" · "+note
            self.refresh_memory_notice()

    def ask(self,text,plan=False,test=False):
        if self.busy:return
        if self.demo:
            self.prepare_memory(text,"text",self.memory_private(),recall=False)
            self.reply_entry=None
            self.add_log("你",text,"you");self.show_reply("（离线模拟）好呀！让我陪你玩一会儿～")
            return
        try:c=self.snapshot_config()
        except ValueError as e:self.status.set(str(e));self.nb.select(2);return
        self.add_log("你",text,"you"); jid=self.begin_job("chat",60);self.test_job=jid if test else None;self.status.set("正在请求聊天模型…");self.private_stage("think")
        self.plan_job=jid if plan else None
        private=self.memory_private();self.private_job_id=jid if private else None
        history=self.history[-10:] if private and not test else []
        memargs={} if test else self.prepare_memory(text,"text",private,config=c)
        if test:
            self.memory_result="测试聊天接口 · 不保存或调用记忆"
            self.refresh_memory_notice()
        # When the user presses the hotkey in a watched game, they may ask about it. Text
        # typing in the panel is never screenshot automatically; use "看一眼" to ask visually.
        def work():
            try:self.job_event(jid,"got_reply",(Api(c).chat(history,text,**memargs),None,False,text))
            except Exception as e:self.job_event(jid,"failed",(str(e),None))
        threading.Thread(target=work,daemon=True).start()
    def drop_stream(self):
        session,self.asr_session=self.asr_session,None
        self.asr_context=None
        if session:session.cancel()

    def abort_asr(self):
        self.drop_stream()
        if self.mic:
            self.recorder.cancel();self.mic=False;self.miclabel.set("🎙 开始说话")
        if self.job_kind=="asr":
            self.job_id+=1;self.finish_job()
        self.bubble="";self.bubble_until=0

    def stream_result(self,session,event,value):
        if session is not self.asr_session:return
        if event=="preview":
            if self.mic_private and self.memory_private():
                self.status.set("百炼转写中 · "+value[-65:])
            return
        if event=="error" or self.mic or self.job_kind!="asr":
            self.abort_asr()
            self.status.set(value if event=="error" else "百炼识别提前结束，已取消。")
            return
        context=self.asr_context
        self.asr_session=self.asr_context=None
        self.recognized(self.job_id,(value,*context))

    def toggle_mic(self):
        streaming=self.asr_backend.get()==ba.ROUTE
        if self.asr_backend.get() not in ("cloud",ba.ROUTE):
            if self.mic:
                self.recorder.cancel();self.mic=False;self.miclabel.set("🎙 开始说话")
            self.status.set("麦克风识别已关闭。需要时请在「语音设置」开启云端识别。")
            self.open_panel();self.nb.select(4);return
        if self.quick_open and not self.mic:
            self.quick_status.set("请先发送或关闭快捷聊天框，再开始录音。");return
        if self.mic:
            self.mic=False;self.miclabel.set("🎙 开始说话")
            try: wav=self.recorder.stop()
            except Exception:
                self.drop_stream();self.status.set("录音设备错误，请检查麦克风。");return
            if self.asr_session:
                session=self.asr_session
                try:c=self.snapshot_config()
                except ValueError as e:
                    self.drop_stream();self.status.set(str(e));return
                jid=self.begin_job("asr",30)
                self.private_job_id=jid if self.mic_private and self.memory_private() else None
                self.asr_context=(c,self.target,self.watch_epoch,self.watching and c==self.approved_capture)
                self.status.set("正在等待百炼最终转写…")
                session.finish()
                return
            if not wav:self.status.set("录音太短，未发送。");return
            if self.demo:self.status.set("离线模式不会上传语音。");return
            try:
                c=self.snapshot_config()
            except ValueError as e:self.status.set(str(e));return
            jid=self.begin_job("asr",105);self.status.set("正在云端识别语音…")
            private=self.mic_private and self.memory_private()
            self.private_job_id=jid if private else None
            target=self.target;epoch=self.watch_epoch;watch=self.watching and c==self.approved_capture
            def work():
                try:
                    text=Api(c).transcribe(wav)
                    if self.closed or jid!=self.job_id:return
                    if not text:
                        self.job_event(jid,"failed",("没听清，试试再说一次。",None));return
                    self.job_event(jid,"recognized",(text,c,target,epoch,watch))
                except Exception as e:self.job_event(jid,"failed",(str(e),None))
            threading.Thread(target=work,daemon=True).start()
            return
        if self.watching:self.interrupt_watch_job()
        if self.busy or self.speaking:
            self.status.set("请等当前回复结束，或点静音。");return
        try:
            if not self.demo:
                self.snapshot_config()
            if streaming and not self.demo:
                try:params=self.speech_ui.asr_config()
                except ValueError as e:
                    self.status.set(str(e));self.open_panel();self.nb.select(4);return
                self.asr_session=ba.Session(*params,self.asr_words.hotwords,
                    lambda *event:self.events.put(("asr_stream",event)))
                self.recorder.start(self.asr_session.feed)
                self.asr_session.start(self.recorder.rate)
            else:self.recorder.start()
        except ValueError as e:
            self.drop_stream();self.recorder.cancel()
            self.status.set(str(e));self.open_panel();self.nb.select(2);return
        except Exception:
            self.drop_stream();self.recorder.cancel()
            self.status.set("无法打开麦克风，请检查设备和 Windows 麦克风权限。");return
        self.mic_doll=self.active_doll if self.resting and self.action_mode=="nap" else None
        self.action_until=0
        self.end_rest()
        self.mic_private=self.memory_private()
        self.mic=True;self.miclabel.set("● 停止并发送");self.status.set("正在录音（最多 30 秒）；再次按快捷键停止。")
        if self.asr_session:self.status.set("百炼实时识别中，音频正在上传。再次按说话键结束。")
        self.bubble_say("我在听……")
    def recognized(self,jid,payload):
        text,c,target,epoch,watch=payload
        private=self.private_job_id==jid
        if private and not self.memory_private():
            self.finish_job()
            self.status.set("分享权限已改变，已取消本次语音提问。")
            return
        text,changes=self.asr_words.correct_count(text)
        self.speech_ui.mic_status.set(f"上次语音 · 本地纠正 {changes} 处")
        if len(text)>1000:
            self.finish_job()
            self.status.set("纠错后文字超过 1000 字，未发送，请缩短语音或检查词典。")
            return
        if game_buddy.command(text):
            self.finish_job();self.game_command(text);return
        if reactions.rest_command(text):
            self.finish_job()
            self.rest_request(text,voice=True)
            return
        self.add_log("你（语音）"+(f" · 已纠正 {changes} 处" if changes else ""),text,"you")
        self.job_kind="chat";self.job_deadline=time.monotonic()+60
        self.status.set("语音识别成功，正在请求聊天模型…");self.private_stage("think")
        capture=bool(watch and epoch==self.watch_epoch and win.is_target_foreground(target))
        # Archive immediately on the UI thread, even when chat subsequently fails.
        memargs=self.prepare_memory(text,"voice",private,with_image=capture,config=c)
        history=self.history[-10:] if private and not capture else []
        def work():
            try:
                jpeg=None
                if capture and not self.closed and jid==self.job_id and epoch==self.watch_epoch and win.is_target_foreground(target):
                    result=win.capture(target)
                    if result and epoch==self.watch_epoch:jpeg=result[0]
                if self.closed or jid!=self.job_id:return
                reply=Api(c).chat(history,text,jpeg=jpeg,**memargs)
                self.job_event(jid,"got_reply",(reply,None,False,text))
            except Exception as e:self.job_event(jid,"failed",(str(e),None))
        threading.Thread(target=work,daemon=True).start()

    def stop_audio(self):
        self.pending_expression=None
        self.local_speech_cancel.set()
        if self.speech_ui.status.get().startswith("正在"):
            self.speech_ui.status.set("已停止本机朗读。")
        if self.local_speech_active:
            self.local_runtime.close();self.local_speech_active=False
        self.speaker.stop()
    def mute(self):
        self.voice.set(False);self.speech_id+=1;self.speaking=False;self.public_speaking=False;self.stop_audio()
    def show_reply(self,reply,public=False,interactive=False,explicit=False):
        if not reply:return
        self.end_rest()
        self.add_log("暖汐",reply,"pet"); self.bubble_say(reply,public); self.last_spoke=time.monotonic()
        self.action_mode="talk";self.action_until=time.monotonic()+max(1.5,min(6,len(reply)/8))
        if interactive and not public:self.speech_ui.last=reply
        self.next_idle=self.action_until+reactions.delay()
        mood=reactions.choose(reply) if self.auto_actions.get() else ""
        shared=public or (interactive and self.private_stage_active and self.share_private.get())
        sid=self.speech_id
        self.maybe_read(reply,public,interactive,explicit)
        if mood:
            if self.speech_id!=sid:self.pending_expression=(mood,shared,reply)
            elif not self.speaking:self.animate(mood,shared,reply)

    def maybe_read(self,reply,public,interactive,explicit):
        if self.skip_speech_job==self.job_id:return
        if not self.voice.get() or not win.WINDOWS:return
        if not public and self.stage.server is not None and not self.stage_private_voice.get():return
        mode=self.tts_backend.get()
        if mode==bt.PLAN and not explicit:return
        if mode==bt.FLASH and not interactive and not self.speech_ui.vars["flash_background"].get():return
        if mode in bt.MODELS and self.demo:return
        self.start_speech(reply,explicit=explicit,public=public)
    def start_speech(self,reply,force_local=None,preview=False,explicit=False,public=False):
        if self.speaking:return
        mode=self.tts_backend.get()
        cloud=None
        try:
            if not force_local and mode in bt.MODELS:
                if self.demo or (mode==bt.PLAN and (not explicit or public)):return
                cloud=self.speech_ui.options()
                self.speech_ui.status.set("正在请求百炼语音…")
            cfg=force_local or (self.snapshot_voice_config() if mode=="omni" else None)
        except ValueError as e:
            self.speech_ui.status.set(str(e))
            self.status.set(str(e));self.add_log("语音",str(e),"notice");return
        self.pending_expression=None
        self.end_rest()
        self.public_speaking=public
        self.speaking=True;self.speech_id+=1;sid=self.speech_id
        cancel=Playback();self.local_speech_cancel=cancel;self.local_speech_active=bool(cfg)
        self.action_until=0
        if not preview:self.stage.bind_voice(reply,cancel)
        def work():
            try:
                if cloud:
                    delay=bt.speak(cloud,reply,cancel)
                    if delay is not None and not cancel.is_set():
                        msg=("试听完成" if preview else "朗读完成")+f" · 首段音频 {delay:.2f} 秒"
                        self.events.put(("speech_status",(sid,msg)))
                elif cfg:
                    wav=self.local_runtime.synthesize(cfg,reply,cancel)
                    if not cancel.is_set():self.speaker.play_wave(wav,cancel)
                else:
                    cancel.until=float("inf")
                    if not cancel.is_set():self.speaker.speak(reply)
                if preview and not cloud and not cancel.is_set():
                    self.events.put(("speech_status",(sid,"试听完成。")))
            except Exception as e:
                if not cancel.is_set():
                    if cloud:msg=str(e) if isinstance(e,bt.SpeechError) else "百炼朗读失败，请检查音频输出设备。"
                    else:msg="本地克隆语音失败："+str(e)[:450] if cfg else "朗读失败，请检查 Windows 中文语音包。"
                    self.events.put(("voice_error",(sid,msg,preview)))
            finally:
                cancel.until=0
                self.events.put(("spoken",sid))
        threading.Thread(target=work,daemon=True).start()
    def read_events(self):
        if self.closed:return
        try:self.process_events()
        except Exception as e:
            self.job_id+=1;self.finish_job();self.public_pending=False
            self.status.set("界面处理异常："+type(e).__name__+"。已恢复输入，可复制状态发给开发者。")
        finally:
            if not self.closed:self.root.after(100,self.read_events)
    def process_events(self):
        while True:
            try:kind,payload=self.events.get_nowait()
            except queue.Empty:break
            if kind=="job":
                jid,kind,payload=payload
                if jid!=self.job_id:continue
            if kind.startswith("seven_"):self.seven.handle(kind,payload)
            elif kind=="text_hotkey":self.toggle_quick()
            elif kind=="asr_stream":self.stream_result(*payload)
            elif kind=="mic_hotkey":self.toggle_mic()
            elif kind=="look_hotkey":self.look_hotkey()
            elif kind=="stop_hotkey":
                self.close_quick();self.cancel_current();self.mute()
            elif kind=="keys_applied":self.keys_applied(*payload)
            elif kind=="warm_failed":
                token,error=payload
                if token is self.warm_cancel and not token.is_set():
                    self.warm_error="语音预热失败"
                    self.status.set("语音预热失败。"+error)
                    if self.voice_panel:self.direct_status.set(self.status.get())
            elif kind=="notice":self.status.set(payload)
            elif kind=="speech_status":
                sid,msg=payload
                if sid==self.speech_id:
                    self.speech_ui.status.set(msg)
                    if self.voice_panel and self.local_speech_active:self.direct_status.set(msg)
            elif kind=="voice_probe":
                if self.voice_panel:self.direct_status.set(payload)
            elif kind=="voice_error":
                sid,msg,preview=payload
                if sid==self.speech_id:
                    self.speech_ui.status.set(msg)
                    self.status.set(msg);self.add_log("语音",msg,"notice")
                    if preview and self.voice_panel:self.direct_status.set(msg)
            elif kind=="spoken":
                if payload!=self.speech_id:continue
                self.speaking=False;self.local_speech_active=False
                pending=self.pending_expression;self.pending_expression=None
                if pending and self.auto_actions.get() and not self.busy:self.animate(*pending)
                if self.public_speaking:self.public_speaking=False
            elif kind=="bili_status":
                src,msg=payload
                if src==self.live_epoch:
                    self.live_status.set(msg)
                    if msg.startswith("B站弹幕已停止"):self.live_active=False;self.public.reset();self.live_epoch+=1;self.stage_update("idle")
            elif kind=="danmaku":
                src,item=payload
                if src==self.live_epoch and self.live_active:self.enqueue_public(item)
            elif kind=="public_reply":
                src,item,reply,error=payload
                self.finish_job();self.public_pending=False
                if src!=self.live_epoch or not self.live_active:continue
                if error:
                    self.live_status.set(error);self.stage_update("idle");continue
                if reply:
                    self.live_status.set("已生成公开回复")
                    self.stage_update("talk",reply,item.name,seconds=15)
                    self.show_reply(reply,public=True)
                else:self.stage_update("idle")
            elif kind=="recognized":
                self.recognized(jid,payload)
            elif kind=="capture_skip":
                epoch,detail=payload;self.finish_job()
                if epoch==self.watch_epoch:
                    if detail=="画面变化不大，未发送。":self.director.skipped+=1
                    self.status.set(detail)
            elif kind=="capture_sent":
                epoch,thumb,auto=payload
                if epoch==self.watch_epoch:
                    self.last_thumb=thumb
                    if auto:
                        self.watch_count+=1
                        self.director.turn+=1
                    self.status.set("已提交当前截图；等待模型回复。")
            elif kind=="failed":
                if jid==self.silenced_job:
                    self.finish_job();continue
                if self.job_kind=="asr":
                    self.memory_result="未获得语音转写，本次未保存"
                    self.refresh_memory_notice()
                detail,epoch=payload;self.finish_job()
                if self.private_stage_active:self.stage_update("idle")
                if epoch is None or epoch==self.watch_epoch:
                    if epoch is not None and self.watching:self.stop_watch()
                    self.status.set(detail[:280]);self.add_log("系统",detail[:280],"notice");self.bubble_say("连接遇到点问题，看看控制台。")
            elif kind=="got_reply":
                reply,epoch,visual,usertext=payload[:4];self.finish_job()
                private_game=not (len(payload)>=6 and payload[4] and payload[5]==self.live_epoch)
                if epoch is not None and epoch!=self.watch_epoch:continue
                if usertext and getattr(self,"private_job_id",None)==self.job_id and not self.memory_private():
                    self.status.set("已取消私聊回复：输出分享权限发生变化。请重新提问。");continue
                if usertext and not reply and getattr(reply,"mood",""):
                    if self.private_stage_active:self.stage_update("idle")
                    if self.auto_actions.get():self.animate(reply.mood,self.share_private.get())
                    self.status.set("收到表情动作，无朗读文字。")
                    continue
                if visual and not self.watching:self.approved_capture=None
                if visual and len(payload)==8:
                    auto,scope=payload[6:]
                    if auto and (jid==self.silenced_job or self.director.quiet_until>time.monotonic()
                                 or self.quick_open or self.text.get().strip() or not win.is_target_foreground(self.target)):
                        self.status.set("已暂停、正在输入或游戏不在前台，跳过本次评论。")
                        continue
                    if (self.comments.scope!=scope or scope[3]!=self.memory_block()
                            or (payload[4] and private_game)):
                        self.status.set("分享状态已改变，已丢弃本次画面评论。")
                        continue
                    if not reply and getattr(reply,"mood",""):
                        if self.auto_actions.get():
                            share=bool(payload[4] and self.watching and self.share_game.get() and self.stage.server)
                            self.animate(reply.mood,share)
                            self.status.set("已播放表情动作。")
                        continue
                    if reply:
                        self.comments.expire(time.monotonic())
                        if auto and self.comments.repeated(reply):
                            self.director.repeats+=1
                            self.status.set("刚说过类似的话，这次安静陪看。")
                            continue
                        reason=self.director.filter_reason(reply,self.comments.lines, bool(self.comments.pending)) if auto else ""
                        if reason:
                            self.director.filtered+=1
                            self.status.set(reason)
                            continue
                        reply=self.comments.accept(reply,time.monotonic(),auto,checked=auto)
                        if not reply:continue
                        self.companion.topic=""
                        reply=self.director.delivered(reply,time.monotonic(),auto)
                self.status.set("已完成" if reply else "没什么需要提醒的，继续安静陪玩。")
                if reply and usertext and self.voice.get() and self.stage.server is not None and not self.stage_private_voice.get():
                    self.status.set("已收到聊天回复；OBS 舞台开启，私聊朗读已暂停。可在对话页勾选恢复。")
                if reply:
                    if usertext and self.private_job_id==self.job_id and getattr(self,"test_job",None)!=self.job_id:
                        self.comments.pending=None
                        self.companion.topic=""
                        self.remember_reply(reply)
                        self.history.extend([{"role":"user","content":usertext},{"role":"assistant","content":reply}])
                        self.history=self.history[-10:]
                    publish=bool(visual and not private_game and self.watching and self.share_game.get() and self.stage.server)
                    if publish:self.stage_update("talk",reply,"游戏观察",seconds=15)
                    elif usertext:self.private_stage("talk",reply)
                    self.show_reply(reply,public=publish,interactive=bool(usertext),
                                    explicit=bool(usertext and self.plan_job==self.job_id and self.speech_ui.plan_action()))
                    if visual and self.speaking:self.watch_speech_id=self.speech_id
    def close(self):
        if self.zoom_pending:
            self.root.after_cancel(self.zoom_pending);self.save_size()
        if self.hd_image:self.hd_image.close()
        self.seven.close()
        self.warm_cancel.set();self.meter.close()
        self.drop_stream()
        self.closed=True;self.stop_watch();self.hotkeys.stop();self.recorder.cancel();self.stop_audio();self.local_runtime.close()
        for key in self.speech_ui.keys.values():key.set("")
        self.stop_live();self.stage.close();self.key.set("");self.root.destroy()

def main():
    win.dpi_aware()
    event=None
    if win.WINDOWS:
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        kernel.CreateEventW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.BOOL,wintypes.LPCWSTR]
        kernel.CreateEventW.restype=wintypes.HANDLE
        event=kernel.CreateEventW(None,False,False,r"Local\Nuanxi.Panel.040")
        exists=ctypes.get_last_error()==183
        if event:
            event=wintypes.HANDLE(event)
            if exists:
                kernel.SetEvent(event)
                kernel.CloseHandle(event)
                return
    try:
        root=tk.Tk()
        app=App(root,demo="--demo" in sys.argv)
        if event:
            def check_panel():
                if kernel.WaitForSingleObject(event,0)==0:
                    app.open_panel()
                    app.panel.focus_force()
                root.after(250,check_panel)
            check_panel()
        root.mainloop()
    finally:
        if event:kernel.CloseHandle(event)
if __name__=="__main__":main()
