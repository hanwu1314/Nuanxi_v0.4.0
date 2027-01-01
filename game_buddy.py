"""Game commentary policy. Only accepted game lines inform future banter."""
import math
import re
import time
import tkinter as tk
from tkinter import ttk

import reactions

STYLES = {
    "自然陪玩": "像坐在旁边的朋友，随口接一句。有时替玩家松口气，有时和玩家一起乐。",
    "活跃吐槽": "做一个嘴快心软的损友。抓画面中一个反差，用具体的细节抖个包袱。吐槽游戏和处境，不贬低玩家。别每次都用反问。",
    "战术搭档": "优先说一个有画面依据的风险或机会，给一个简短可选建议。没有新线索别指挥。",
    "只报风险": "自动陪看只提醒当前画面中明确且紧迫的游戏风险。有风险时以“小心”开头，没看到就保持安静。",
}
FOCUS = {
    "通用": "先看清游戏类型，再选合适的话题，不假设特定游戏规则。",
    "七日杀": "关注尸群、据点缺口、搜刮取舍和撤退路线。只有界面能确认时才说天数、血月、伤势和弹药。不要套用原版或特定模组的数值。",
    "生存建造": "留意营地设计、物资分配和背包取舍，可以从建筑师或囤货玩家的视角接话。",
    "动作射击": "交火时用短句，不打断操作。脱险后再调侃走位、掩体或装备。",
    "剧情探索": "留意环境细节和角色选择，不剧透，不替玩家决定。",
}
TOPICS = (
    ("险情", r"小心|危险|当心|快躲|快跑|血量|残血|包围|尸潮|尸群|快撤|见底|告急|逼近|靠近|着火|流血|中毒|没子弹|偷袭|快补|警报|倒计时|破防|来袭|要爆|快闪|别站|快离开", "surprise"),
    ("高光", r"漂亮|赢了|拿下|极限|反杀|通关|太帅|神操作|胜利", "cheer"),
    ("失误", r"翻车|阵亡|倒地|寄了|复活|摔死|失败", "hurt"),
    ("搜刮", r"背包|捡|宝箱|箱子|搜刮|囤|物资|战利品", "peek"),
    ("建造", r"基地|防线|城墙|围墙|据点|房子|地基|堡垒", "think"),
    ("战斗", r"弹药|开枪|换弹|掩体|敌人|僵尸|走位|射击", "peek"),
)
BEATS = ("找一个可见的反差，接一句短吐槽", "像队友一样指出一个容易漏掉的小细节",
         "用一句合适的自嘲、鼓劲或感叹回应", "有具体选择时问玩家一个二选一的问题，没有就别硬问")


def topic(text):
    for name, pattern, action in TOPICS:
        if re.search(pattern, text):
            return name, action
    return "", ""


def command(text):
    phrase = re.sub(r"[\s，。,.！!～~]", "", text)
    phrase = re.sub(r"^(?:汐汐|暖汐|西西|溪溪|希希|夕夕|暖夕)?(?:请你|请|你)?(?:帮我)?", "", phrase)
    if re.fullmatch(r"(?:开启|打开|开始|启动|恢复|继续)(?:自动)?(?:游戏)?陪看(?:吧|啦)?",phrase):
        return "start"
    if re.fullmatch(r"(?:停止|关闭|关掉|结束|取消|暂停)(?:自动)?(?:游戏)?陪看(?:吧|了)?|(?:别|不用)(?:再)?陪看了",phrase):
        return "stop"
    if phrase in ("暂停吐槽", "安静五分钟", "安静5分钟", "暂停陪看五分钟"):
        return "pause"
    if phrase in ("继续吐槽", "恢复吐槽"):
        return "resume"
    return ""


class Director:
    def __init__(self, saved):
        data = saved if isinstance(saved, dict) else {}
        self.style = next((k for k in STYLES if k == data.get("style")), "自然陪玩")
        self.focus = next((k for k in FOCUS if k == data.get("focus")), "通用")
        gap = data.get("gap")
        self.gap = gap if type(gap) is int and 15 <= gap <= 300 else 35
        self.start()

    def settings(self):
        return dict(style=self.style, focus=self.focus, gap=self.gap)

    def start(self):
        self.quiet_until = 0
        self.last = None
        self.spoken = self.repeats = self.skipped = self.filtered = 0
        self.turn = 0

    def wait(self, now):
        deadline = self.quiet_until
        if self.last is not None:
            deadline = max(deadline, self.last + self.gap)
        return max(0, math.ceil(deadline - now))

    def describe(self, now, watching):
        state = "未开启自动陪看"
        if watching:
            if self.quiet_until > now:
                state = f"暂停自动截图，剩 {math.ceil(self.quiet_until-now)} 秒"
            elif self.wait(now):
                state = f"发言间隔还剩 {self.wait(now)} 秒"
            else:
                state = "等待观察"
        return f"{state}   ·   主动发言 {self.spoken}   避重 {self.repeats}   过滤 {self.filtered}   相似画面 {self.skipped}"

    def filter_reason(self, reply, lines, unanswered=True):
        name, _ = topic(reply)
        if self.style == "只报风险" and name != "险情":
            return "只报风险模式，略过普通评论。"
        if name == "险情":
            return ""
        recent = list(lines)[-2:]
        if len(recent) == 2 and name in ("建造", "搜刮", "战斗"):
            if all(topic(line)[0] == name for _, line in recent):
                return "刚聊过几次" + name + "，等有新话题再说。"
        if unanswered and recent and re.search("[?？]", reply) and re.search("[?？]", recent[-1][1]):
            return "刚问过问题，暂时不追问。"
        return ""

    def prompt(self, lines, auto):
        # The caller supplies only scope-checked, unexpired visual comments.
        focus = FOCUS[self.focus]
        if not auto:
            style = STYLES[self.style] if self.style != "只报风险" else "玩家主动询问，简短回答最值得注意的细节。"
            return "\n" + focus + style
        common = ("\n" + focus + STYLES[self.style] +
                  "只说一句适合直接朗读的短句，不加旁白和前缀。菜单、加载、相似场面无新内容时只输出 SILENCE。"
                  "看见紧迫风险优先提醒，战斗中不提问，失误先接住情绪，不嘲笑玩家。")
        if self.style == "只报风险":
            return common + "无风险时只输出 SILENCE。"
        recent = [text for _, text in list(lines)[-3:]]
        subjects = [topic(line)[0] for line in recent]
        if subjects and subjects[-1]:
            common += f"上句聊过{subjects[-1]}。仅当本图有明确后续才接梗，不推断两图之间发生过什么。"
            if subjects.count(subjects[-1]) >= 2:
                common += "这个话题已经聊过两次，除非有新危险，否则换话题或保持安静。"
        beat = BEATS[self.turn % len(BEATS)]
        if self.style == "战术搭档":
            beat = "优先找有依据的新机会，不用强行幽默"
        if any(re.search("[?？]", line) for line in recent):
            common += "最近已经问过玩家，先别追问。"
            if "问题" in beat:
                beat = BEATS[1]
        return common + "这次可以" + beat + "。"

    def delivered(self, reply, now, auto):
        self.last = now
        if not auto:
            return reply
        self.spoken += 1
        _, action = topic(reply)
        if action and not reactions.choose(reply):
            return reactions.Reply(str(reply), action)
        return reply


def setup(app, parent):
    d = app.director
    style = tk.StringVar(value=d.style)
    focus = tk.StringVar(value=d.focus)
    gap = tk.StringVar(value=str(d.gap))
    row = ttk.Frame(parent)
    row.pack(fill="x", pady=4)
    for label, var, choices in (("发言风格", style, STYLES), ("游戏偏好", focus, FOCUS)):
        ttk.Label(row, text=label).pack(side="left", padx=(0, 5))
        ttk.Combobox(row, state="readonly", textvariable=var, values=list(choices), width=12).pack(side="left", padx=(0, 12))
    description = tk.StringVar(value=STYLES[style.get()])
    style.trace_add("write", lambda *_: description.set(STYLES.get(style.get(), "")))
    ttk.Label(parent, textvariable=description, wraplength=510, style="Muted.TLabel").pack(anchor="w")
    row = ttk.Frame(parent)
    row.pack(fill="x", pady=4)
    ttk.Label(row, text="两次评论至少间隔").pack(side="left")
    ttk.Spinbox(row, from_=15, to=300, width=5, textvariable=gap).pack(side="left", padx=5)
    ttk.Label(row, text="秒（15–300）").pack(side="left")
    def save():
        try:
            seconds = int(gap.get())
            if not 15 <= seconds <= 300:
                raise ValueError
        except ValueError:
            app.status.set("评论间隔请填 15 到 300 之间的整数秒。")
            return
        if app.busy and app.job_kind=="capture":
            app.status.set("正在看图，等这次观察结束后再保存。")
            return
        d.style, d.focus, d.gap = style.get(), focus.get(), seconds
        app.settings["game_buddy"] = d.settings()
        if app.write_settings():
            app.status.set("陪玩偏好已保存，下一次看图生效。")
    ttk.Button(row, text="保存陪玩偏好", command=save).pack(side="left", padx=6)
    app.game_state = tk.StringVar()
    ttk.Label(parent, textvariable=app.game_state, style="Muted.TLabel", wraplength=510).pack(anchor="w", pady=4)
    row = ttk.Frame(parent)
    row.pack(fill="x")
    for title in ("安静五分钟", "继续吐槽"):
        ttk.Button(row, text=title, command=lambda t=title: app.game_command(t)).pack(side="left", expand=True, fill="x")
    ttk.Label(parent, style="Muted.TLabel", wraplength=510,
              text="打字或按语音键说「开启陪看」「停止陪看」「安静五分钟」「继续吐槽」。暂停期间不自动截图，手动看一眼仍可用。发言间隔不会加快随机观察。").pack(anchor="w", pady=4)
