"""Tk notebook tab for the local memory store."""
import tkinter as tk
from tkinter import ttk,messagebox,simpledialog
from memory_store import KINDS, SOURCE
class MemoryPanel:
    def __init__(self,parent,store,status,notice=None,changed=None):
        self.parent=parent;self.store=store;self.status=status
        self.changed=changed
        self.replies=tk.BooleanVar(value=store.data["replies"])
        self.shared_archive=tk.BooleanVar(value=store.data["shared_archive"])
        self.enabled=tk.BooleanVar(value=store.data["enabled"])
        self.auto=tk.BooleanVar(value=store.data["auto"])
        self.archive=tk.BooleanVar(value=store.data["archive"])
        ttk.Label(parent,text="长期记忆与人格培养",style="Heading.TLabel").pack(anchor="w")
        if notice is not None:
            ttk.Label(parent,textvariable=notice,style="Muted.TLabel",wraplength=520).pack(anchor="w",pady=3)
        ttk.Checkbutton(parent,text="启用长期记忆（私聊时将相关记忆发送到聊天接口）",variable=self.enabled,command=self.save).pack(anchor="w")
        ttk.Checkbutton(parent,text="学习明确的喜好、称呼、说话习惯、计划和游戏进度",variable=self.auto,command=self.save).pack(anchor="w")
        ttk.Checkbutton(parent,text="保存我的私聊文字和语音转写",variable=self.archive,command=self.save).pack(anchor="w")
        self.extra=[]
        for text,var in (("同时保存暖汐的私聊回复，仅供本地查看",self.replies),
                         ("分享或关闭防截图保护时，也在本地保存我的输入",self.shared_archive)):
            widget=ttk.Checkbutton(parent,text=text,variable=var,command=self.save)
            widget.pack(anchor="w",padx=18)
            self.extra.append(widget)
        self.toggle_extra()
        ttk.Label(parent,text="分享时不调用私人记忆。分享期间的记录仅本地可查，始终不参与回忆。不保存录音、截图和弹幕。",wraplength=510,style="Muted.TLabel").pack(anchor="w",pady=3)
        ttk.Label(parent,text="基础人格、昵称、说话习惯（可随时调整）").pack(anchor="w")
        self.persona=tk.Text(parent,width=1,height=3,wrap="word",font=("Microsoft YaHei UI",10));self.persona.pack(fill="x");self.persona.insert("1.0",store.data["persona"])
        ttk.Button(parent,text="保存人格与记忆设置",command=self.save).pack(fill="x",pady=4)
        bar=ttk.Frame(parent);bar.pack(fill="x",pady=3)
        self.keyword=tk.StringVar();entry=ttk.Entry(bar,textvariable=self.keyword);entry.pack(side="left",fill="x",expand=True);entry.bind("<Return>",lambda _:self.refresh())
        ttk.Button(bar,text="记忆速查",command=self.refresh).pack(side="left",padx=4)
        ttk.Button(bar,text="全部",command=self.reset_search).pack(side="left")
        self.tree=ttk.Treeview(parent,columns=("source","kind","text","date"),show="headings",height=6,selectmode="browse")
        for name,label,width in (("source","来源",56),("kind","分类",82),("text","内容",192),("date","时间",125)):
            self.tree.heading(name,text=label);self.tree.column(name,width=width,stretch=name=="text")
        self.tree.pack(fill="both",expand=True)
        self.tree.bind("<Double-1>",lambda _:self.edit())
        self.tree.bind("<<TreeviewSelect>>",self.preview)
        row=ttk.Frame(parent);row.pack(fill="x",pady=4)
        for label,fn in (("添加",self.add),("修改",self.edit),("删除",self.delete),("清空记忆",self.clear),("刷新",self.refresh)):
            ttk.Button(row,text=label,width=8,command=fn).pack(side="left",padx=2,fill="x",expand=True)
        self.count=tk.StringVar();ttk.Label(parent,textvariable=self.count,style="Muted.TLabel",wraplength=510).pack(anchor="w")
        self.detail=tk.Text(parent,width=1,height=4,wrap="word",font=("Microsoft YaHei UI",10),
                            state="disabled",relief="flat",padx=7,pady=5)
        self.detail.pack(fill="x",pady=3)
        self.refresh()

    def toggle_extra(self):
        for widget in self.extra:
            widget.state(["!disabled" if self.enabled.get() and self.archive.get() else "disabled"])

    def save(self):
        try:
            self.store.configure(self.enabled.get(),self.auto.get(),self.archive.get(),
                self.persona.get("1.0","end").strip(),replies=self.replies.get(),shared_archive=self.shared_archive.get())
            self.status.set("记忆设置已保存。")
            if self.changed:self.changed()
        except (OSError,ValueError) as e:
            self.status.set(str(e) if isinstance(e,ValueError) else "无法写入记忆设置，请检查文件权限。")
            for name in ("enabled","auto","archive","replies","shared_archive"):
                getattr(self,name).set(self.store.data[name])
        self.toggle_extra()

    def reset_search(self):
        self.keyword.set("")
        self.refresh()

    def refresh(self):
        sel=self.tree.selection()
        children=self.tree.get_children()
        if children:self.tree.delete(*children)
        items=self.store.search(self.keyword.get())
        self.items={e["id"]:e for e in items}
        for e in items:
            source=SOURCE.get(e.get("source"),"旧版")
            kind="仅本地" if e.get("local_only") else e["kind"]
            self.tree.insert("","end",iid=e["id"],values=(source,kind,e["text"][:120],e["date"]))
        if sel and sel[0] in self.items:self.tree.selection_set(sel[0])
        total=len(self.store.data["entries"])
        self.count.set(f"显示 {len(items)} / {total} 条。可搜“语音”、日期或内容，选中查看详情。")
        self.preview()

    def selected(self):
        sel=self.tree.selection()
        return self.items.get(sel[0]) if sel else None

    def preview(self,*_):
        e=self.selected()
        self.detail.configure(state="normal")
        self.detail.delete("1.0","end")
        if e:
            self.detail.insert("end",e["text"])
            if e.get("reply"):self.detail.insert("end","\n\n暖汐　"+e["reply"])
        self.detail.configure(state="disabled")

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
            except (ValueError,OSError):self.status.set("未能写入更改，请检查记忆文件和权限。")
    def clear(self):
        if messagebox.askyesno("清空记忆","永久清空所有记忆条目？人格设置保留。",parent=self.parent):
            try:self.store.clear();self.refresh()
            except (ValueError,OSError):self.status.set("未能清空，请检查记忆文件和权限。")
