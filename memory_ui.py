"""Tk notebook tab for the local memory store."""
import tkinter as tk
from tkinter import ttk,messagebox,simpledialog
from memory_store import KINDS, DEFAULT_PERSONA
class MemoryPanel:
    def __init__(self,parent,store,status):
        self.parent=parent;self.store=store;self.status=status
        self.enabled=tk.BooleanVar(value=store.data["enabled"])
        self.auto=tk.BooleanVar(value=store.data["auto"])
        self.archive=tk.BooleanVar(value=store.data["archive"])
        ttk.Label(parent,text="长期记忆与人格培养",style="Heading.TLabel").pack(anchor="w")
        ttk.Checkbutton(parent,text="启用长期记忆（仅私聊；相关记忆随请求发给聊天 API）",variable=self.enabled,command=self.save).pack(anchor="w")
        ttk.Checkbutton(parent,text="从我说的明确喜好、记住、以后… 自动学习",variable=self.auto,command=self.save).pack(anchor="w")
        ttk.Checkbutton(parent,text="额外保存私聊中我的文字/语音转写（可选）",variable=self.archive,command=self.save).pack(anchor="w")
        ttk.Label(parent,text="本地保存，直播/OBS 分享时不调用私聊记忆。不记录截图、弹幕、密钥。",wraplength=490,style="Muted.TLabel").pack(anchor="w",pady=4)
        ttk.Label(parent,text="基础人格、昵称、说话习惯（可随时调整）").pack(anchor="w")
        self.persona=tk.Text(parent,height=3,wrap="word",font=("Microsoft YaHei UI",10));self.persona.pack(fill="x");self.persona.insert("1.0",store.data["persona"])
        ttk.Button(parent,text="保存人格与记忆设置",command=self.save).pack(fill="x",pady=4)
        bar=ttk.Frame(parent);bar.pack(fill="x",pady=3)
        self.keyword=tk.StringVar();entry=ttk.Entry(bar,textvariable=self.keyword);entry.pack(side="left",fill="x",expand=True);entry.bind("<Return>",lambda _:self.refresh())
        ttk.Button(bar,text="记忆速查",command=self.refresh).pack(side="left",padx=4)
        self.tree=ttk.Treeview(parent,columns=("kind","text","date"),show="headings",height=6,selectmode="browse")
        for name,label,width in (("kind","分类",76),("text","内容",255),("date","时间",110)):
            self.tree.heading(name,text=label);self.tree.column(name,width=width,stretch=name=="text")
        self.tree.pack(fill="both",expand=True);self.tree.bind("<Double-1>",lambda _:self.edit())
        row=ttk.Frame(parent);row.pack(fill="x",pady=4)
        for label,fn in (("添加",self.add),("修改",self.edit),("删除",self.delete),("清空记忆",self.clear),("刷新",self.refresh)):
            ttk.Button(row,text=label,width=8,command=fn).pack(side="left",padx=2,fill="x",expand=True)
        self.count=tk.StringVar();ttk.Label(parent,textvariable=self.count,style="Muted.TLabel").pack(anchor="w")
        self.refresh()
    def save(self):
        try:
            self.store.configure(self.enabled.get(),self.auto.get(),self.archive.get(),self.persona.get("1.0","end").strip())
            self.status.set("记忆设置已保存。")
        except (OSError,ValueError) as e:
            self.status.set(str(e));self.enabled.set(self.store.data["enabled"]);self.auto.set(self.store.data["auto"]);self.archive.set(self.store.data["archive"])
    def refresh(self):
        for iid in self.tree.get_children():self.tree.delete(iid)
        items=self.store.search(self.keyword.get())
        for e in items:self.tree.insert("","end",iid=e["id"],values=(e["kind"],e["text"],e["date"]))
        self.count.set(f"显示 {len(items)} 条记忆；双击可查看完整内容。")
    def selected(self):
        sel=self.tree.selection()
        return next((e for e in self.store.search() if sel and e["id"]==sel[0]),None)
    def ask(self,e=None):
        val=simpledialog.askstring("记忆内容","写入想让汐汐记住的话：",initialvalue=e["text"] if e else "",parent=self.parent)
        if not val:return
        kind=simpledialog.askinteger("分类","1 事实/喜好　2 人格培养　3 聊天记录",minvalue=1,maxvalue=3,initialvalue=KINDS.index(e["kind"])+1 if e else 1,parent=self.parent)
        if not kind:return
        try:self.store.add(val,KINDS[kind-1],e["id"] if e else None);self.refresh()
        except (OSError,ValueError) as err:self.status.set(str(err))
    def add(self):self.ask()
    def edit(self):
        e=self.selected()
        if e:self.ask(e)
    def delete(self):
        e=self.selected()
        if e and messagebox.askyesno("删除记忆","确定删除选择的这条记忆？",parent=self.parent):
            try:self.store.delete(e["id"]);self.refresh()
            except OSError:self.status.set("无法删除；检查文件权限。")
    def clear(self):
        if messagebox.askyesno("清空记忆","永久清空所有记忆条目？人格设置保留。",parent=self.parent):
            try:self.store.clear();self.refresh()
            except OSError:self.status.set("无法清空；检查文件权限。")
