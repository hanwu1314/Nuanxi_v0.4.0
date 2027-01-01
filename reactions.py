"""Bounded, local animation selection. Only the reply text is serialized."""
import random
import re

ACTIONS = {"待机":"idle", "聊天":"talk", "庆祝":"happy", "受惊":"surprise",
           "思考":"think", "打瞌睡":"sleep", "喝奶茶":"boba", "整理头发":"hair",
           "害羞":"shy", "生气":"angry", "大笑":"laugh", "无语":"deadpan",
           "探头偷看":"peek", "吃爆米花":"popcorn",
           "挥手问好":"wave", "双手比心":"heart", "伸懒腰":"stretch", "翻书":"read",
           "玩掌机":"console", "拍照":"photo", "彩球应援":"cheer", "唱歌":"sing",
           "认真倾听":"listen", "点头":"nod", "摇头":"shake", "歪头疑惑":"puzzled",
           "摸头":"pat", "被抓起":"lift", "拖动挣扎":"wiggle", "松手落地":"land",
           "委屈":"hurt", "哭泣":"cry", "发呆":"dream", "打哈欠":"yawn",
           "睡觉":"nap", "醒来":"wake"}
DOLLS = {"DeepSeek娘":"deepseek", "Grok娘":"grok", "Kimi娘":"kimi", "豆包娘":"doubao",
         "MiniMax娘":"minimax", "GLM娘":"glm", "Claude娘":"claude", "ChatGPT娘":"chatgpt",
         "Gemini娘":"gemini", "千问娘":"qianwen"}
DOLL_OPTIONS = (*DOLLS, "随机轮换")
DOLL_CLIPS = {mode+"_"+key for key in DOLLS.values() if key!="deepseek" for mode in ("nap","wake")}


def pick_doll(label, previous=None):
    if label=="随机轮换":
        return random.choice([key for key in DOLLS.values() if key!=previous])
    return DOLLS.get(label,"deepseek")


def doll_clip(mode, key):
    variant = f"{mode}_{key}"
    return variant if variant in DOLL_CLIPS else mode


# Match the native duration of the non-looping desktop and stage clips.
SINGLE = {"happy":2.0, "surprise":2.0, "land":1.6, "wake":3.2, "yawn":3.2, "stretch":3.2}


def single_duration(mode):
    return SINGLE.get(mode.split("_",1)[0])


def rest_command(text):
    """Only direct commands, never a question, negation or personal sleep report."""
    if re.search(r"[?？]", text):
        return ""
    phrase = re.sub(r"[\s，,。.!！、~～：:]+", "", text)
    phrase = re.sub(r"^(?:汐汐|暖汐|西西|小汐|溪溪|熙熙|希希|暖熙)?(?:请你|请|你)?(?:快点|快|该)?", "", phrase)
    if re.fullmatch(r"(?:去)?(?:睡觉|睡一会儿?|睡一觉|睡吧|休息一下|休息一会儿?|休息|睡个觉)(?:了|啦|吧|呀|啊|哦|喽|咯|嘛)*", phrase):
        return "nap"
    if re.fullmatch(r"(?:起床|醒醒|醒来|起来|睡醒|别睡了|不要睡了)(?:了|啦|吧|呀|啊|哦|喽|咯|嘛)*", phrase):
        return "wake"
    return ""


MOUSE_ACTIONS = {"pat", "lift", "wiggle", "land"}
EXPRESSIONS = set(ACTIONS.values()) - {"idle", "talk", "listen"} - MOUSE_ACTIONS
PROMPT = ("回答末尾可附加一个符合语气的动作标记，例如 [[mood:shy]]。"
          "平常回答或 SILENCE 不加。可选动作 " +
          "、".join(k+"="+v for k,v in ACTIONS.items() if v in EXPRESSIONS))
TAG = re.compile(r"\[\[mood\s*[:：]\s*([^\]]*)\]\]", re.I)
RULES = (("cry", "呜呜呜|我都哭了|我忍不住哭|我好想哭"),
         ("hurt", "我好委屈|我有点委屈|汐汐委屈|我委屈巴巴"),
         ("dream", "我在发呆|发会儿呆|我走神了"), ("yawn", "打个?哈欠|哈欠～"),
         ("nap", "我先睡|我去睡|我眯一会|我睡啦"), ("wake", "我醒啦|我睡醒了|刚睡醒"),
         ("puzzled", "没听懂|没听清|什么意思[呀呢啊？?]|你是说[？?]|^咦[，？?]"),
         ("shake", "我不同意|不赞成|不建议|不是这样|不可以|不太对|^不行"),
         ("nod", "我同意|说得对|没错|^嗯嗯|^好的[呀啊，。！～]|^对呀"),
         ("heart","比心|比个心|爱你哟|爱你呀"), ("cheer","加油|冲鸭|冲呀|为你打气"),
         ("wave","你好呀|嗨[！～，]|早上好|拜拜|明天见|欢迎回来"),
         ("stretch","伸个?懒腰|活动一下筋骨"), ("read","翻书|看书|读书|翻一页"),
         ("console","掌机|开一局|一起开黑"), ("photo","合影|拍张照|拍照留念"),
         ("sing","唱首歌|唱歌|哼一曲"),
         ("laugh","哈哈|笑死|笑不活"), ("shy","害羞|脸红|不好意思啦"),
         ("angry","气死我|气鼓鼓|哼！"), ("deadpan","无语|离谱|服了你"),
         ("boba","奶茶"), ("hair","理理头发|整理头发"), ("popcorn","爆米花|吃瓜"),
         ("peek","偷看|探头|让我瞅瞅"), ("happy","太棒了|赢啦|恭喜"),
         ("surprise","吓死我|吓一跳|天哪"), ("sleep","晚安|困了"), ("think","让我想想"))


class Reply(str):
    def __new__(cls, text, mood=""):
        obj = super().__new__(cls, text)
        obj.mood = mood if mood in EXPRESSIONS else ""
        return obj


def clean_caption(text):
    return re.sub(r"(?i)(?:<|&lt;)\s*br\s*/?\s*(?:>|&gt;)", "\n", str(text)).replace("\r\n","\n").strip()


class Pages:
    """Bounded lines, preferring sentence breaks. All timings are monotonic."""
    def __init__(self,text,measure=None):
        self.pages=[]
        self.ends=[]
        self.duration=0
        if measure is None:
            measure=lambda line:sum(8 if ch.isascii() else 15 for ch in line)
        lines=[]
        for paragraph in clean_caption(text).splitlines():
            rest=paragraph.strip()
            while rest:
                n=1
                while n<len(rest) and measure(rest[:n+1])<=222:n+=1
                if n<len(rest):
                    n=next((j for j in range(n,n//2,-1) if rest[j-1] in "。！？；，、,.!?;： "),n)
                lines.append(rest[:n].strip())
                rest=rest[n:].lstrip()
        for i in range(0,len(lines),2):
            page="\n".join(lines[i:i+2])
            self.pages.append(page)
            self.duration+=max(2.4,min(6.5,len(page)/6))
            self.ends.append(self.duration)

    def at(self,seconds):
        from bisect import bisect_right
        if not self.pages:return ""
        return self.pages[min(len(self.pages)-1,bisect_right(self.ends,seconds))]


def parse(text):
    text=clean_caption(text)
    suffix = TAG.search(text)
    mood = suffix[1].strip().lower() if suffix else ""
    return TAG.sub("", text).split("[[mood:")[0].strip(), mood


def choose(reply):
    mood = getattr(reply, "mood", "")
    if mood in EXPRESSIONS:
        return mood
    return next((mode for mode, pattern in RULES if re.search(pattern, reply)), "")


def ambient(previous):
    return random.choice([m for m in ("hair", "boba", "peek", "popcorn", "stretch", "read", "console", "dream") if m != previous])


def delay():
    return random.uniform(8, 20)

class HeadPat:
    """Detect a horizontal stroke and reversal in the local canvas head area."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.start = self.extreme = None
        self.direction = 0

    def move(self, x, y, now):
        if not (100 <= x <= 161 and 79 <= y <= 119):
            self.reset()
            return False
        if self.start is None or now - self.start > 1.2:
            self.start, self.extreme, self.direction = now, x, 0
        delta = x - self.extreme
        if not self.direction and abs(delta) >= 13:
            self.direction = 1 if delta > 0 else -1
        if delta * self.direction > 0:
            self.extreme = x
        elif delta * self.direction <= -13:
            self.reset()
            return True
        return False
