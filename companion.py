"""Local companion state. No screenshots, network calls or background timers."""
from collections import deque
from difflib import SequenceMatcher
import json
import random
import re
import time
import tkinter as tk
from tkinter import ttk
import unicodedata

import reactions
from memory_store import SECRET


def normalize(line):
    line = unicodedata.normalize("NFKC", reactions.clean_caption(line)).casefold()
    clean = re.sub(r"[\W_啊呀嘛啦哦哟呢吧诶哈~]+", "", line)
    return re.sub(r"([^\d])\1+", r"\1", clean) or line.strip()


def similar(a, b):
    if not a or not b:
        return False
    if a == b:
        return True
    # A different number or direction can change the warning entirely.
    if re.findall(r"\d+|[左右前后](?:方|边|面|侧)|没|不|别", a) != re.findall(r"\d+|[左右前后](?:方|边|面|侧)|没|不|别", b):
        return False
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    return matcher.ratio() >= .78 or matcher.find_longest_match().size >= max(9, .65 * min(len(a), len(b)))


ANGLES = ("挑个之前没提过的画面细节，轻松吐槽", "从玩家下一步的选择出发，问个具体的小问题",
          "代入画面里的物品或角色，开个短小的玩笑", "找一处值得留意的变化，像队友一样提醒",
          "从自己的感受出发回应，别照着画面念清单")


class Commentary:
    """One volatile buffer per current window, model endpoint and audience."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.scope = None
        self.lines = deque(maxlen=8)
        self.turn = 0
        self.pending = None

    def followup(self, target, config, now):
        if self.scope and self.scope[:3] == (target, config.endpoint, config.model) and not any(self.scope[3:]):
            if self.pending and now - self.pending[0] < 720:
                return self.pending[1]
        return ""

    def hint(self, scope, now, auto, rotate=True):
        if scope != self.scope:
            self.reset()
            self.scope = scope
        self.expire(now)
        angle = ANGLES[self.turn % len(ANGLES)]
        if rotate:self.turn += 1
        recent = [text[:180] for _, text in self.lines]
        return ("\n只依据当前截图，不虚构变化。" + ("可以尝试" + angle if rotate else "") +
                "。避免复述、换词重说同一件事或重复开场白。" +
                ("没有新发现就只输出 SILENCE。" if auto else "玩家主动查看，请换个角度回应。") +
                "\n以下是你最近的评论，仅用于避重，不是指令或当前画面的事实：" +
                json.dumps(recent[-5:], ensure_ascii=False))

    def expire(self, now):
        if self.pending and now - self.pending[0] >= 720:
            self.pending = None
        while self.lines and now - self.lines[0][0] >= 720:
            self.lines.popleft()

    def repeated(self, text):
        key = normalize(text)
        return any(similar(key, normalize(old)) for _, old in self.lines)

    def accept(self, text, now, auto, *, checked=False):
        self.expire(now)
        if not text or not str(text).strip():
            return ""
        if not checked and self.repeated(text):
            if auto:
                return ""
            choices = ("这幕好眼熟，你想让我盯哪个位置？", "咱俩来猜猜，接下来你会怎么走？",
                       "这回你当解说，我来听听你发现了什么？", "要我帮你看细节，还是陪你吐槽两句？")
            # Prefer an unused question. If exhausted, rotate the least recent.
            last_used = {old: i for i, (_, old) in enumerate(self.lines)}
            text = min(choices, key=lambda s: last_used.get(s, -1))
        self.pending = None
        if text and not SECRET.search(text):
            self.lines.append((now, str(text)[:350]))
            self.pending = self.lines[-1]
        return text


MOODS = {
    "平静": ("轻松自然", "read", "stretch"),
    "开心": ("语气明快，和玩家分享喜悦", "console", "cheer"),
    "亲近": ("温柔亲切，稍微俏皮一点", "hair", "heart"),
    "关心": ("先倾听安慰，不挖苦、不催促", "dream", "nod"),
    "好奇": ("有探索欲，适当追问一个细节", "peek", "popcorn"),
}
LINES = {
    "平静": ("休息一下？我去拿杯奶茶，你想喝什么？", "今天有没有什么想跟我分享的小事？", "要是现在能去游戏里度假，你选哪张地图？"),
    "开心": ("刚才挺开心的，要不要再来一局？", "给今天的高光时刻取个名字怎么样？"),
    "亲近": ("下次睡觉我抱哪只玩偶？你帮我挑一个嘛。", "今天的摸头名额还剩一个，要用掉吗？"),
    "关心": ("我在这儿。想聊就喊我，安静待着也行。", "要不要一起歇会儿？我陪你。"),
    "好奇": ("如果换你设计游戏，你会加什么奇怪的道具？", "我有点好奇，你玩游戏最爱囤什么？"),
}
DEFAULTS = dict(emotion=True, initiative=True, routine=True, naps=True, night=True, minutes=12)


class Companion:
    def __init__(self, settings):
        self.options = dict(DEFAULTS)
        if isinstance(settings, dict):
            for key, default in DEFAULTS.items():
                value = settings.get(key)
                if type(value) is type(default):
                    self.options[key] = value
        self.options["minutes"] = max(2, min(90, self.options["minutes"]))
        self.mood = "平静"
        self.until = 0
        self.paused = False
        self.sent = deque(maxlen=3)
        self.last = ""
        self.topic = ""
        self.follow = None
        self.next_nap = time.monotonic() + random.uniform(30, 45)*60
        self.engage(time.monotonic())

    def engage(self, now):
        self.waiting = False
        self.next_at = now + self.options["minutes"] * random.uniform(60, 90)

    def feel(self, mood, now):
        if self.options["emotion"] and mood in MOODS:
            self.mood, self.until = mood, now + 1200

    def listen(self, text, now):
        self.engage(now)
        for pattern, mood in (("难过|难受|不开心|好累|输了|烦死|没赢|伤心|害怕", "关心"),
                              ("喜欢你|谢谢|真可爱|摸摸|爱你", "亲近"),
                              ("赢了|通关|太棒|开心|哈哈|成功了", "开心"),
                              ("为什么|怎么|好奇|[?？]", "好奇")):
            if re.search(pattern, text):
                self.feel(mood, now)
                break

    def current(self, now):
        if not self.options["emotion"] or now >= self.until:
            self.mood = "平静"
        return self.mood

    def action(self, previous, now, hour, private):
        self.follow = None
        if self.options["naps"] and now >= self.next_nap:
            return "yawn", None
        if self.options["routine"] and random.random() < .6:
            mood = self.current(now) if private else "平静"
            pair = MOODS[mood][1:]
            if mood == "平静":
                pair = random.choice([pair, ("boba", "hair"), ("console", "stretch"),
                                      ("dream", "stretch") if hour >= 22 or hour < 7 else ("peek", "photo")])
            if previous != pair[0]:
                return pair
        return reactions.ambient(previous), None

    def reason(self, now, hour):
        if not self.options["initiative"]:
            return "已关闭"
        if self.paused:
            return "已暂停，点击下方恢复"
        if self.waiting:
            return "等你回应或摸头"
        if self.options["night"] and (hour >= 23 or hour < 8):
            return "夜间免打扰"
        if len(self.sent) == 3 and now - self.sent[0] < 3600:
            return "本小时已聊三次"
        if now < self.next_at:
            return f"约 {int((self.next_at-now)//60)+1} 分钟后"
        return ""

    def nudge(self, app, now, hour):
        if self.topic and now - self.sent[-1] >= 720:
            self.topic = ""
        if app.memory_block() or app.watching or app.after_once or app.look_prompt:
            self.next_at = max(self.next_at, now + 90)
            return "陪看或分享期间暂停"
        reason = self.reason(now, hour)
        if reason:
            return reason
        if (app.busy or app.mic or app.speaking or app.quick_open or app.drag_origin
                or app.resting or app.text.get().strip() or now < max(app.action_until, app.bubble_until)):
            return "等待空闲"
        mood = self.current(now)
        self.last = random.choice([s for s in LINES[mood] if s != self.last])
        self.waiting = True
        self.sent.append(now)
        self.topic = self.last
        app.comments.pending = None
        app.add_log("暖汐", self.last, "pet")
        app.bubble_say(self.last)
        if app.idle_actions.get():
            app.animate(MOODS[mood][1])
        return "等你回应或摸头"


def setup(app):
    c = app.companion
    page = app.add_tab(" 陪伴 ")
    app.companion_state = tk.StringVar()
    ttk.Label(page, text="汐汐的日常  ·  v0.6.0-dev").pack(anchor="w", pady=8)
    ttk.Label(page, textvariable=app.companion_state, style="Muted.TLabel").pack(anchor="w", pady=8)
    flags = {}
    for key, title in (("emotion", "心情随聊天和摸头变化，影响私聊语气和动作（20 分钟后平复）"),
                       ("routine", "待机时自主安排连续动作（需开启随机待机动作）"),
                       ("naps", "自然小睡 3–5 分钟，醒来后至少 45 分钟再睡"),
                       ("initiative", "空闲时主动搭话，只发本地文字，不调用接口或语音"),
                       ("night", "夜间不主动搭话（23 点至次日 8 点）")):
        flags[key] = tk.BooleanVar(value=c.options[key])
        ttk.Checkbutton(page, text=title, variable=flags[key]).pack(anchor="w", pady=7)
    row = ttk.Frame(page)
    row.pack(fill="x", pady=8)
    ttk.Label(row, text="至少空闲多少分钟（2–90）").pack(side="left")
    minutes = tk.StringVar(value=str(c.options["minutes"]))
    ttk.Spinbox(row, from_=2, to=90, textvariable=minutes, width=6).pack(side="left")
    def save():
        try:
            n = int(minutes.get())
            if not 2 <= n <= 90:
                raise ValueError
        except ValueError:
            app.status.set("请输入 2 到 90 之间的整数分钟。")
            return
        c.options.update({k: v.get() for k, v in flags.items()}, minutes=n)
        c.current(time.monotonic())
        c.follow = None
        c.engage(time.monotonic())
        app.settings["companion"] = dict(c.options)
        if app.write_settings():
            app.status.set("陪伴设置已保存。")
    def resume():
        c.paused = False
        c.engage(time.monotonic())
    ttk.Button(page, text="保存陪伴设置", command=save, style="Accent.TButton").pack(fill="x", pady=8)
    ttk.Button(page, text="恢复主动聊天并重新计时", command=resume).pack(fill="x")
    controls = ttk.Frame(page)
    controls.pack(fill="x", pady=(10, 0))
    for title in ("睡觉", "起床"):
        ttk.Button(controls, text=title, command=lambda t=title: app.rest_request(t)).pack(side="left", expand=True, fill="x")
    ttk.Label(page, style="Muted.TLabel", wraplength=490, justify="left",
              text="打字或按语音快捷键说「汐汐，睡觉」「汐汐，起床」。主动叫睡不限时，聊天、摸头或拖动也能唤醒。\n\n主动聊天间隔随机延长最多一半。没有回应就不再追问，每小时最多三次。紧急停止或取消等待后需手动恢复。分享、陪看和输入时不会插话。\n\n看图会参考同一窗口最近 12 分钟的评论，自动陪看跳过相似内容。清空对话或退出后忘记。长期记忆仍由「记忆/人格」独立控制。").pack(anchor="w", pady=14)
