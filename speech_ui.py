"""Speech settings, with distinct credentials for the two Alibaba services."""
import tkinter as tk
from tkinter import ttk

import bailian_tts as bt
import secret_store
import asr_words
import bailian_asr as ba

DEFAULTS = {"asr_workspace":"", "asr_region":"北京", "flash_voice":bt.VOICES[bt.FLASH], "plan_voice":bt.VOICES[bt.PLAN],
            "flash_workspace":"", "flash_region":"北京", "flash_rate":"1.0",
            "plan_rate":"1.0","flash_background":False}

PRESETS = {
    bt.FLASH: {"龙安欢":"longanhuan_v3.1", "龙安灵心":"longanlingxin_v3.1",
               "龙安风悦":"longanfengyue_v3.1", "于小云":"yuxiaoyun_v3.1",
               "乔小娇":"qiaoxiaojiao_v3.1", "夏小晨":"xiaxiaochen_v3.1",
               "温怀清":"wenhuaiqing_v3.1", "许南川":"xunanchuan_v3.1"},
    bt.PLAN: {"龙安灵心":"longanlingxin", "龙安鲁风":"longanlufeng"},
}

class SpeechSettings:
    def __init__(self, app, tab):
        self.app = app
        self.vars = {
            name:(tk.BooleanVar if isinstance(value,bool) else tk.StringVar)(value=app.settings[name])
            for name,value in DEFAULTS.items()}
        self.keys = {route:tk.StringVar(value=secret_store.load_speech_key(route)) for route in bt.MODELS}
        self.keys[ba.ROUTE] = tk.StringVar(value=secret_store.load_speech_key(ba.ROUTE))
        self.mic_status = tk.StringVar()
        self.status = tk.StringVar()
        self.send_label = tk.StringVar()
        self.hint = tk.StringVar()
        self.last = ""
        self.mode = app.tts_backend
        self._tab(tab)
        for var in (app.voice,self.mode,app.stage_private_voice):
            var.trace_add("write", self.update_send)
        self.mode.trace_add("write",self.select)
        app.asr_backend.trace_add("write",self.mic_changed)
        self.select()
        self.update_send()

    def _tab(self, tab):
        ttk.Label(tab,text="回复朗读",style="Heading.TLabel").pack(anchor="w")
        routes=ttk.Frame(tab)
        routes.pack(fill="x",pady=(4,7))
        for i,(mode,label) in enumerate(((bt.FLASH,"百炼 3.1 Flash · 实时"),(bt.PLAN,"百炼 3.0 Plus · Token Plan"),
                                          ("omni","本地 OmniVoice"),("system","Windows 系统朗读"))):
            ttk.Radiobutton(routes,text=label,variable=self.mode,value=mode).grid(
                row=i//2,column=i%2,padx=(0,22),pady=4,sticky="w")
        self.details=ttk.Frame(tab)
        self.details.pack(fill="x")
        ttk.Label(tab,textvariable=self.hint,style="Muted.TLabel",wraplength=510).pack(anchor="w",pady=(2,6))
        buttons=ttk.Frame(tab)
        buttons.pack(fill="x",pady=(3,2))
        ttk.Button(buttons,text="保存语音设置",style="Accent.TButton",command=self.save).pack(side="left",fill="x",expand=True)
        ttk.Button(buttons,text="试听当前音色",command=self.preview).pack(side="left",padx=5)
        ttk.Button(buttons,text="停止朗读",command=self.stop).pack(side="left")
        ttk.Label(tab,textvariable=self.status,wraplength=510,style="Muted.TLabel").pack(anchor="w",pady=(5,10))
        ttk.Separator(tab).pack(fill="x",pady=5)
        ttk.Label(tab,text="麦克风识别",style="Heading.TLabel").pack(anchor="w",pady=3)
        row=ttk.Frame(tab);row.pack(fill="x",pady=3)
        for value,name in (("off","关闭"),("cloud","DeepSeek / 聊天接口"),(ba.ROUTE,"百炼 3.1 Flash 流式")):
            ttk.Radiobutton(row,text=name,variable=self.app.asr_backend,value=value).pack(side="left",padx=(0,12))
        ttk.Label(tab,text="DeepSeek 选项沿用聊天接口的转写服务，停止录音后上传。百炼选项使用独立识别配置。",wraplength=510,style="Muted.TLabel").pack(anchor="w")
        self.asr_details=f=ttk.Frame(tab)
        row=ttk.Frame(f);row.pack(fill="x",pady=3)
        ttk.Label(row,text="地域 ").pack(side="left")
        ttk.Combobox(row,state="readonly",width=9,values=list(bt.REGIONS),textvariable=self.vars["asr_region"]).pack(side="left")
        ttk.Label(row,text="  业务空间 ID ").pack(side="left")
        ttk.Entry(row,textvariable=self.vars["asr_workspace"]).pack(side="left",fill="x",expand=True)
        row=ttk.Frame(f);row.pack(fill="x",pady=3)
        ttk.Label(row,text="识别 Key ").pack(side="left")
        ttk.Entry(row,textvariable=self.keys[ba.ROUTE],width=16,show="●").pack(side="left",expand=True,fill="x")
        ttk.Button(row,text="加密记住",command=lambda:self.store_asr(True)).pack(side="left",padx=4)
        ttk.Button(row,text="清除",command=lambda:self.store_asr(False)).pack(side="left")
        ttk.Button(f,text="从百炼 Flash 朗读复制地域、空间和密钥",command=self.copy_flash).pack(fill="x")
        ttk.Label(f,text="开麦即上传，可能计费。停止后只发送最终转写。取消无法撤回已发音频。",style="Muted.TLabel",wraplength=510).pack(anchor="w",pady=4)
        self.mic_buttons=row=ttk.Frame(tab)
        row.pack(fill="x",pady=4)
        ttk.Button(row,text="保存识别设置",command=self.save_mic).pack(side="left")
        ttk.Label(row,textvariable=self.mic_status,wraplength=360).pack(side="left",padx=5)
        self.editors=asr_words.setup(self.app,tab)
        self.mic_changed()

    def copy_flash(self):
        for k in ("region","workspace"):
            self.vars["asr_"+k].set(self.vars["flash_"+k].get())
        self.keys[ba.ROUTE].set(self.keys[bt.FLASH].get())
        self.mic_status.set("已复制到识别栏，需单独加密记住和保存。" if self.keys[ba.ROUTE].get() else "朗读栏没有 Flash 密钥，请手动填写。")

    def store_asr(self,remember):
        key=self.keys[ba.ROUTE].get().strip() if remember else ""
        try:
            if remember:self.asr_config()
            secret_store.set_speech_key(ba.ROUTE,key)
        except ValueError as e:
            self.mic_status.set(str(e));return
        except OSError:
            self.mic_status.set("加密存储失败，请检查 Windows 账户。");return
        if not remember:self.keys[ba.ROUTE].set("")
        self.mic_status.set("识别密钥已加密记住。" if remember else "已清除识别密钥。")

    def asr_config(self):
        params=(self.vars["asr_workspace"].get().strip(),self.vars["asr_region"].get(),self.keys[ba.ROUTE].get().strip())
        ba.validate(*params)
        return params

    def save_mic(self):
        a=self.app
        try:
            if a.asr_backend.get()==ba.ROUTE:self.asr_config()
            values=self.settings()
        except ValueError as e:
            self.mic_status.set(str(e));return
        a.settings.update(asr_backend=a.asr_backend.get(),asr_backend_version=2,
                          asr_workspace=values["asr_workspace"],asr_region=values["asr_region"])
        self.mic_status.set("识别设置已保存，密钥需单独记住。" if a.write_settings() else "识别设置写入失败。")

    def mic_changed(self,*_):
        a=self.app
        if a.asr_backend.get()==ba.ROUTE:
            self.asr_details.pack(fill="x",before=self.mic_buttons)
        else:self.asr_details.pack_forget()
        self.mic_status.set("")
        if a.mic or a.job_kind=="asr":
            a.abort_asr()
            a.status.set("识别方式已切换，已取消当前录音和待处理结果。")

    def select(self,*_):
        if self.app.speaking:self.stop()
        if self.app.busy:self.app.skip_speech_job=self.app.job_id
        f=self.details
        for widget in f.winfo_children():widget.destroy()
        mode=self.mode.get()
        self.status.set("")
        if mode!="omni" and self.app.local_runtime.snapshot()[0]:
            self.app.release_voice()
        if mode=="system":
            self.hint.set("由 Windows 中文语音包在本机朗读。")
            return
        if mode=="omni":
            ttk.Button(f,text="设置参考音频、语速和显存模式",command=self.app.open_voice_panel).pack(fill="x",pady=4)
            self.app.voice_controls(f)
            self.hint.set("OmniVoice 本地合成，不上传参考音频。")
            return
        flash=mode==bt.FLASH
        title="百炼普通 API Key" if flash else "Token Plan 专用 API Key"
        ttk.Label(f,text=bt.MODELS[mode]+"   ·   "+("WebSocket" if flash else "北京 · 交互指令")).pack(anchor="w",pady=2)
        ttk.Label(f,text=title+"（与聊天密钥分开保存）").pack(anchor="w",pady=(4,1))
        key=ttk.Frame(f);key.pack(fill="x")
        ttk.Entry(key,textvariable=self.keys[mode],show="●").pack(side="left",fill="x",expand=True,ipady=3)
        ttk.Button(key,text="加密记住",command=self.remember).pack(side="left",padx=4)
        ttk.Button(key,text="清除",command=self.forget).pack(side="left")
        if flash:
            row=ttk.Frame(f);row.pack(fill="x",pady=(6,1))
            ttk.Label(row,text="地域 ").pack(side="left")
            ttk.Combobox(row,state="readonly",width=10,values=list(bt.REGIONS),textvariable=self.vars["flash_region"]).pack(side="left")
            ttk.Label(row,text="  业务空间 ID  ").pack(side="left")
            ttk.Entry(row,textvariable=self.vars["flash_workspace"]).pack(side="left",fill="x",expand=True,ipady=3)
        row=ttk.Frame(f);row.pack(fill="x",pady=7)
        prefix="flash" if flash else "plan"
        voice=self.vars[prefix+"_voice"]
        ttk.Label(row,text="音色 ID  ").pack(side="left")
        ttk.Entry(row,textvariable=voice).pack(side="left",fill="x",expand=True,ipady=3)
        menu=ttk.Menubutton(row,text="选音色")
        choices=tk.Menu(menu,tearoff=False)
        for name,code in PRESETS[mode].items():
            choices.add_command(label=name,command=lambda v=code:voice.set(v))
        menu.configure(menu=choices)
        menu.pack(side="left",padx=4)
        ttk.Label(row,text=" 语速 ").pack(side="left")
        ttk.Entry(row,width=6,textvariable=self.vars[prefix+"_rate"]).pack(side="left",ipady=3)
        if flash:
            ttk.Checkbutton(f,text="也朗读自动陪看和公开回复（会发送文字并消耗额度）",
                            variable=self.vars["flash_background"]).pack(anchor="w",pady=3)
            self.hint.set("只把要读的文字发送给百炼。请在百炼控制台核对额度，建议先开启“免费额度用完即停”。额度外可能收费。")
        else:
            self.hint.set("套餐按次交互。用「发送并朗读」提问，或输入 /朗读 读上一条。试听也消耗额度。不会自动朗读弹幕或陪看。")
        self.status.set("密钥已填入。" if self.keys[mode].get() else "填写后点「加密记住」可在本机保存密钥。")

    def update_send(self,*_):
        self.send_label.set("发送并朗读" if self.plan_action() else "发送")

    def plan_action(self):
        a=self.app
        return (self.mode.get()==bt.PLAN and a.voice.get() and not a.demo and
                (a.stage.server is None or a.stage_private_voice.get()))

    def options(self):
        mode=self.mode.get()
        flash=mode==bt.FLASH
        prefix="flash" if flash else "plan"
        try:rate=float(self.vars[prefix+"_rate"].get())
        except ValueError:raise ValueError("请填写 0.5 到 2.0 之间的语速。") from None
        return bt.Options(mode,self.keys[mode].get().strip(),self.vars[prefix+"_voice"].get().strip(),
                          rate,self.vars["flash_workspace"].get().strip(),self.vars["flash_region"].get()).checked()

    def settings(self):
        values={k:v.get() for k,v in self.vars.items()}
        for k,value in values.items():
            if isinstance(value,str) and ("sk-" in value.lower() or any(
                    v.get().strip() and v.get().strip() in value for v in self.keys.values())):
                raise ValueError("请只将密钥填入专用密钥框。")
        return values

    def remember(self):
        mode=self.mode.get()
        value=self.keys[mode].get().strip()
        try:
            if not value or not value.isascii() or any(c.isspace() for c in value):
                raise ValueError("请填写有效的密钥。")
            if value.startswith("sk-sp-") != (mode==bt.PLAN):
                raise ValueError("密钥类型不匹配，请核对套餐。")
            secret_store.set_speech_key(mode,value)
        except (ValueError,OSError):
            self.status.set("无法记住密钥，请检查密钥类型和 Windows 加密存储。")
            return
        self.status.set("已用当前 Windows 账户加密保存该服务的密钥。请另存语音设置。")

    def forget(self):
        mode=self.mode.get()
        self.keys[mode].set("")
        try:secret_store.set_speech_key(mode,"")
        except (ValueError,OSError):self.status.set("本次已清空，请检查本机加密存储。");return
        self.status.set("已清除该服务的密钥。")

    def save(self):
        if self.app.save_settings():
            self.status.set("语音设置已保存。API Key 需单独点「加密记住」。")
        else:self.status.set(self.app.status.get())

    def stop(self):
        a=self.app
        if a.speaking:
            a.speech_id+=1
            a.speaking=False
            a.public_speaking=False
            a.stop_audio()
        self.status.set("已停止本机播放。已提交的请求可能计费。")

    def preview(self):
        a=self.app
        if a.busy or a.mic or a.speaking:
            self.status.set("当前有任务进行中，请稍候。");return
        if self.mode.get() in bt.MODELS and (a.demo or (a.stage.server and not a.stage_private_voice.get())):
            self.status.set("离线体验或 OBS 私聊静音期间不进行云端试听。");return
        self.status.set("正在试听…")
        a.start_speech("你好呀，我是暖汐。今天想一起去哪里探险？",preview=True,explicit=True)

    def read_command(self,text):
        # An explicit, foreground agent command. No incoming message can run it.
        if text!="/朗读" and not text.startswith(("/朗读 ","/朗读　")):return False
        a=self.app
        content=text[3:].strip() or self.last
        if not content:a.status.set("还没有可朗读的对话回复。")
        elif a.demo:a.status.set("离线体验期间不执行朗读命令。")
        elif a.stage.server and not a.stage_private_voice.get():a.status.set("OBS 舞台开启，私聊朗读已暂停。")
        elif a.busy or a.speaking or a.mic:a.status.set("请等待当前任务结束。")
        else:a.start_speech(content,explicit=True)
        return True
