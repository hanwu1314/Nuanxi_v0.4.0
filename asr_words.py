"""Local vocabulary and one-pass corrections for final microphone transcripts."""
import json
import os
from pathlib import Path
import re
import tempfile
import tkinter as tk
from tkinter import ttk
from urllib.parse import urlsplit


DEFAULT_WORDS = ("汐汐", "暖汐", "寒舞", "七日杀")
WEIGHTS = (1, 2, 3, 4, 5, 50)


def normalize_entry(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 100:
        raise ValueError("词条须为 1–100 个字符。")
    if any(not c.isprintable() for c in value):
        raise ValueError("请使用单行文字。")
    return value.strip()


def hot_pattern(word):
    # Allow ASR segmentation within names, without joining arbitrary sentences.
    parts = re.split(r" +", word)
    pattern = r"[ \t]+".join(r"[ \t]*".join(map(re.escape, part)) for part in parts)
    if word[0].isascii() and word[0].isalnum():
        pattern = r"(?<![A-Za-z0-9])" + pattern
    if word[-1].isascii() and word[-1].isalnum():
        pattern += r"(?![A-Za-z0-9])"
    return re.compile(pattern, re.I)


class Lexicon:
    def __init__(self, path):
        self.path = Path(path)
        self.error = ""
        try:
            data = json.loads(self.path.read_text("utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError()
            self._install(self._validate(data["hotwords"], data["corrections"]))
        except FileNotFoundError:
            self._install(self._validate(dict.fromkeys(DEFAULT_WORDS, 4), {}))
        except (OSError, ValueError, KeyError, TypeError):
            self.error = "词典读取失败，已保留原文件并暂停词典读写。"
            self._install(({}, {}))

    @staticmethod
    def _validate(hot, fixes):
        if not isinstance(hot, dict) or not isinstance(fixes, dict):
            raise ValueError("词典格式错误。")
        for word, weight in hot.items():
            normalize_entry(word)
            if type(weight) is not int or weight not in WEIGHTS:
                raise ValueError("热词权重请选择 1–5 或 50。")
        if list(hot.values()).count(50) > 50:
            raise ValueError("权重 50 的热词最多 50 个。")
        for word, target in fixes.items():
            if normalize_entry(word) == normalize_entry(target):
                raise ValueError("错误词和正确词不能相同。")
        return hot, fixes

    def _install(self, data):
        self.hotwords, self.corrections = data
        self.patterns = [(hot_pattern(k), k) for k in self.hotwords]
        keys = sorted(self.corrections, key=len, reverse=True)
        self.errors = re.compile("|".join(map(re.escape, keys))) if keys else None
        self.spaced = [(hot_pattern(k),self.corrections[k]) for k in keys
                       if len(k)>1 and re.fullmatch(r"[\u4e00-\u9fff]+",k)]

    def update(self, kind, old=None, word=None, value=None):
        """Create, rename or delete exactly one entry. Commit before updating UI."""
        if self.error:
            raise ValueError(self.error)
        data = {"hotwords": self.hotwords.copy(), "corrections": self.corrections.copy()}
        table = data[kind]
        if old is not None:
            if old not in table:
                raise ValueError("请重新选择词条。")
            del table[old]
        if word is not None:
            word = normalize_entry(word)
            if word in table or (kind=="hotwords" and any(k.casefold()==word.casefold() for k in table)):
                raise ValueError("词条已存在，请选中后编辑。")
            table[word] = normalize_entry(value) if kind=="corrections" else value
        entries = self._validate(data["hotwords"], data["corrections"])
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=self.path.parent,
                                             delete=False, suffix=".tmp") as f:
                tmp = Path(f.name)
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        self._install(entries)

    def correct(self, text):
        return self.correct_count(text)[0]

    def correct_count(self, text):
        # At each position prefer the longest match. Explicit rules win ties.
        # Emit replacements directly so they cannot trigger another replacement.
        if not self.patterns and not self.errors:
            return text, 0
        changes = 0
        output = []
        pos = 0
        while pos < len(text):
            match = self.errors.match(text, pos) if self.errors else None
            end = match.end() if match else pos
            value = self.corrections[match[0]] if match else ""
            for pattern, word in self.spaced:
                hit = pattern.match(text, pos)
                if hit and hit.end() > end:
                    end, value = hit.end(), word
            for pattern, word in self.patterns:
                hit = pattern.match(text, pos)
                if hit and hit.end() > end:
                    end, value = hit.end(), word
            if end == pos:
                end, value = pos+1, text[pos]
            if value != text[pos:end]:changes += 1
            output.append(value)
            pos = end
        return "".join(output), changes


class Editor:
    def __init__(self, page, store, kind, status):
        self.store, self.kind, self.status = store, kind, status
        hot = kind == "hotwords"
        self.hot = hot
        self.word = tk.StringVar()
        self.value = tk.StringVar(value="4" if hot else "")
        labels = ("热词", "权重") if hot else ("错误词", "正确词")
        box = ttk.Frame(page)
        box.pack(fill="x")
        self.tree = tree = ttk.Treeview(box, columns=("word","value"), show="headings",
                                         selectmode="browse", height=4)
        for col, label in zip(tree["columns"], labels):
            tree.heading(col, text=label)
            tree.column(col, width=100, minwidth=55, anchor="w")
        bar = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(fill="x", expand=True)
        tree.bind("<<TreeviewSelect>>", self.select)
        row = ttk.Frame(page)
        row.pack(fill="x", pady=5)
        ttk.Label(row,text=labels[0]).pack(side="left")
        ttk.Entry(row,textvariable=self.word,width=14).pack(side="left",fill="x",expand=True,padx=4)
        ttk.Label(row,text=labels[1]).pack(side="left")
        if hot:
            ttk.Combobox(row,values=WEIGHTS,textvariable=self.value,state="readonly",width=5).pack(side="left")
        else:
            ttk.Entry(row,textvariable=self.value,width=14).pack(side="left",fill="x",expand=True,padx=4)
        row = ttk.Frame(page)
        row.pack(fill="x")
        for label, action in (("添加","add"),("保存编辑","edit"),("删除","delete"),("清空输入","reset")):
            ttk.Button(row,text=label,command=lambda a=action:self.apply(a)).pack(side="left",expand=True,fill="x")
        self.refresh()

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        self.entries = list(getattr(self.store,self.kind).items())
        for i, pair in enumerate(self.entries):
            self.tree.insert("", "end", iid=str(i), values=pair)
        self.word.set("")
        self.value.set("4" if self.hot else "")

    def select(self, event=None):
        ids = self.tree.selection()
        if ids:
            key, value = self.entries[int(ids[0])]
            self.word.set(key)
            self.value.set(str(value))

    def apply(self, action):
        if action == "reset":
            self.refresh()
            return
        ids = self.tree.selection()
        if action != "add" and not ids:
            self.status.set("请先选中要编辑或删除的词条。")
            return
        old = self.entries[int(ids[0])][0] if action != "add" else None
        try:
            if action == "delete":
                self.store.update(self.kind, old)
            else:
                value = int(self.value.get()) if self.hot else self.value.get()
                self.store.update(self.kind, old, self.word.get(), value)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        except OSError:
            self.status.set("本地保存失败，原词典未更改。")
            return
        self.refresh()
        self.status.set("已保存到本机。下一次语音转写即生效。")


def setup(app, parent):
    store = app.asr_words
    model = tk.StringVar()
    status = tk.StringVar(value=store.error or "选中一行可编辑。添加、编辑和删除会立即保存。")
    def update(*_):
        try:
            deepseek = urlsplit(app.endpoint.get().strip()).hostname == "api.deepseek.com"
        except ValueError:
            deepseek = False
        if app.asr_backend.get()=="bailian_asr":
            model.set("Qwen-Audio 3.1 ASR Flash Streaming · 开麦即向百炼发送音频和热词权重。纠错词典仅在本机处理最终结果。")
            return
        name = "DeepSeek ASR（自动）" if deepseek else app.stt_model.get().strip() or "未指定模型"
        prefix = "当前识别" if app.asr_backend.get()=="cloud" else "录音已关闭，已配置"
        model.set(f"{prefix} · {name}\n热词在本地统一词内空格和英文大小写。当前接口不传权重，谐音请使用纠错词典。")
    for var in (app.endpoint, app.stt_model, app.asr_backend):
        var.trace_add("write", update)
    update()
    ttk.Label(parent, textvariable=model, style="Muted.TLabel", wraplength=510).pack(anchor="w", pady=5)
    nb = ttk.Notebook(parent)
    nb.pack(fill="x", pady=4)
    editors = {}
    for name, kind in (("自定义热词","hotwords"),("纠错词典","corrections")):
        page = ttk.Frame(nb, padding=6)
        nb.add(page,text=name)
        editors[kind] = Editor(page, store, kind, status)
    ttk.Label(parent,textvariable=status,wraplength=510,style="Muted.TLabel").pack(anchor="w",pady=4)
    row = ttk.Frame(parent)
    row.pack(fill="x",pady=4)
    sample = ttk.Entry(row)
    sample.pack(side="left",expand=True,fill="x")
    ttk.Button(row,text="本地试纠错",command=lambda:status.set("预览 · "+store.correct(sample.get()[:1000])[:300])).pack(side="left",padx=4)
    return editors
