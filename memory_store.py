"""User-controlled local memory. Only user text is eligible for future prompts."""
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import uuid

SECRET = re.compile(r'(?i)(?:api[ _-]?key|access[ _-]?key|password|bearer\s|密码|密钥|令牌|身份码|sk-[a-z0-9_-]{8,}|ghp_[A-Za-z0-9]+|github_pat_)')
KINDS = ("事实/喜好", "人格培养", "聊天记录")
DEFAULT_PERSONA = "暖汐：活泼软萌的电竞搭档，喜欢游戏、自然吐槽，懂得适时安静。"
LIMIT = 3000
MAX_TEXT = 1000
SOURCE = {"voice":"语音", "text":"打字", "manual":"手动"}
INDICATORS = (
    ("计划", ("打算","计划","准备","目标","下次","接下来","约好")),
    ("进度", ("进度","玩到","打到","建好","通关","完成","第几天","基地")),
    ("称呼", ("名字", "我叫", "叫我", "称呼", "昵称", "外号", "我是谁", "喊我")),
    ("喜好", ("喜欢", "爱好", "偏好", "最爱", "爱玩", "常玩", "讨厌", "不爱")),
    ("说话方式", ("说话", "语气", "回答", "回复", "风格")),
)


def classify(text):
    """Only learn an explicit statement. ASR may omit punctuation in questions."""
    phrase = re.sub(r"[\s，,：:。！!、]+", "", text)
    phrase = re.sub(r"^(?:嗯+|呃+|那个|暖汐|汐汐|小汐|暖熙|西西)+", "", phrase)
    if (re.search(r"[?？]|(?:吗|么|谁|啥|呢|哪[个款些]|什么|怎样|怎么|多少|是不是|有没有)", phrase)
            or re.match(r"^(?:不要|不用|别|请别|忘掉)", phrase)):
        return None
    phrase = re.sub(r"^(?:请你|麻烦你|帮我|请|你)?(?:帮我)?(?:要)?(?:记住|记一下|记下|记得|记好|记着|牢牢记住|以后记得)", "记住", phrase)
    if re.match(r"^(?:记住)?(?:以后你|以后叫我|以后喊我|以后说话|我希望你|你以后|从现在开始|以后请|叫我|称呼我|以后回答|以后回复)", phrase):
        return KINDS[1]
    if re.match(r"^(?:记住.+|我(?:最|很|比较|特别|平时|一般|经常|非常|不)?(?:喜欢|爱玩|常玩|习惯|讨厌|爱好|叫|的名字(?:是|叫)|的昵称|最爱|一般玩|平时玩|常用))", phrase):
        return KINDS[0]
    if re.match(r"^(?:我|我们)(?:今天|明天|下次|已经|刚刚|刚|现在)?(?:计划|打算|准备|的目标是|玩到|打到|建好|通关|完成了).+", phrase):
        return KINDS[0]
    return None


def _day(query):
    match = re.search(r"前天|昨天|今天",query)
    if match:
        return (date.today()-timedelta(days={"今天":0,"昨天":1,"前天":2}[match[0]])).isoformat()


def _terms(text):
    text = text.casefold()
    terms = set(re.findall(r"[a-z0-9]{2,}", text))
    for word in re.findall(r"[\u4e00-\u9fff]+", text):
        terms.update(word[i:i+2] for i in range(len(word)-1))
    return terms - {"记得","记住","知道","还记","请问","一下","告诉","什么","么吗","我的","你还","你知"}


def _topics(text):
    return {label for label, keywords in INDICATORS if any(w in text for w in keywords)}


class MemoryStore:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.data = {"enabled":False, "auto":True, "archive":False, "replies":False,
                     "shared_archive":False, "persona":DEFAULT_PERSONA, "entries":[]}
        self.load_error = False
        try:
            d = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if not isinstance(d,dict) or not isinstance(d.get("entries",[]),list):
                raise ValueError()
            for k in ("enabled","auto","archive","replies","shared_archive"):
                if isinstance(d.get(k),bool):
                    self.data[k] = d[k]
            if isinstance(d.get("persona"),str):
                self.data["persona"] = d["persona"][:1000]
            seen = set()
            for e in d.get("entries",[]):
                if (not isinstance(e,dict) or not all(isinstance(e.get(k),str) for k in ("id","text","date"))
                        or e.get("kind") not in KINDS or not e["id"] or e["id"] in seen):
                    raise ValueError()
                seen.add(e["id"])
                self.data["entries"].append(e)
        except FileNotFoundError:
            pass
        except (OSError,ValueError,TypeError):
            self.load_error = True
            self.data["enabled"] = False

    def _commit(self, **changes):
        # Publish state only after the atomic replace succeeds. Keep unreadable files intact.
        if self.load_error:
            raise ValueError("记忆文件读取失败，已暂停写入以保留原文件。")
        data = dict(self.data, **changes)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        fd, name = tempfile.mkstemp(prefix="memory-",suffix=".tmp",dir=self.path.parent)
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as file:
                json.dump(data,file,ensure_ascii=False,indent=2)
            os.replace(name,self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        self.data = data

    def configure(self,enabled,auto,archive,persona,*,replies=None,shared_archive=None):
        persona = persona.strip()[:1000]
        if SECRET.search(persona):
            raise ValueError("人格设置中不要包含密钥、密码等敏感内容。")
        with self.lock:
            options = {name:bool(value) for name,value in
                       (("replies",replies),("shared_archive",shared_archive)) if value is not None}
            self._commit(enabled=bool(enabled),auto=bool(auto),archive=bool(archive),persona=persona,**options)

    def add(self,text,kind="事实/喜好",entry_id=None,*,source="manual",local_only=False):
        text = text.strip()
        if not text or kind not in KINDS:
            raise ValueError("请填写有效记忆。")
        if len(text)>MAX_TEXT:
            raise ValueError("一条记忆最多 1000 字。")
        if SECRET.search(text):
            raise ValueError("不能把密钥、密码等敏感内容写进记忆。")
        with self.lock:
            entries = list(self.data["entries"])
            item = {}
            if entry_id:
                item = next((dict(e) for e in entries if e["id"]==entry_id),None)
                if not item:
                    raise ValueError("找不到要修改的记忆。")
                entries = [e for e in entries if e["id"]!=entry_id]
            else:
                if kind!=KINDS[2]:
                    for e in entries:
                        if e["text"]==text and e["kind"]==kind and not e.get("local_only"):
                            return e["id"]
                if len(entries)>=LIMIT:
                    raise ValueError("记忆库已满 3000 条，请先清理。")
                item["source"] = source
                if local_only:
                    item["local_only"] = True
            item.update(id=entry_id or str(uuid.uuid4()),kind=kind,text=text,date=time.strftime("%Y-%m-%d %H:%M"))
            entries.insert(0,item)
            self._commit(entries=entries)
            return item["id"]

    def delete(self,entry_id):
        with self.lock:
            self._commit(entries=[e for e in self.data["entries"] if e["id"]!=entry_id])

    def clear(self):
        with self.lock:
            self._commit(entries=[])

    def search(self,query=""):
        with self.lock:
            q = query.strip().casefold()
            q = _day(q) if q in ("昨天","今天","前天") else q
            return [dict(e) for e in self.data["entries"] if not q or q in " ".join((
                e["text"],e["kind"],e["date"],SOURCE.get(e.get("source"),""),
                e.get("reply",""),"仅本地" if e.get("local_only") else "")).casefold()]

    def record(self,text,source="text",*,shared=False):
        """Return the new entry id and an explanation safe to show in the panel."""
        text = text.strip()
        with self.lock:
            d = self.data
            if self.load_error:
                return None,"记忆文件读取失败，已保护原文件"
            if not d["enabled"]:
                return None,"长期记忆未开启"
            if shared and not (d["archive"] and d["shared_archive"]):
                return None,"分享期间已暂停保存"
            if not text:
                return None,"未收到文字"
            if SECRET.search(text):
                return None,"检测到敏感内容，未保存"
            if len(text)>MAX_TEXT:
                return None,"超过 1000 字，未保存"
            kind = classify(text) if d["auto"] and not shared else None
            if kind and any(e["kind"]==kind and e["text"]==text and not e.get("local_only") for e in d["entries"]):
                if not d["archive"]:
                    return None,"这条记忆已存在"
                kind = None
            if not kind:
                if not d["archive"]:
                    return None,"未开启普通聊天归档"
                kind = KINDS[2]
            try:
                entry = self.add(text,kind,source=source,local_only=shared)
            except OSError:
                return None,"保存失败，请检查文件权限和磁盘空间"
            except ValueError as err:
                return None,str(err)
            return entry, "已保存在本机" if shared else "已保存到"+kind

    def learn(self,text):
        return bool(self.record(text)[0])

    def attach_reply(self,entry_id,reply):
        """Replies are local display data only, never learned or included in context."""
        with self.lock:
            d = self.data
            if not entry_id or not reply or not all(d[k] for k in ("enabled","archive","replies")):
                return ""
            entries = list(d["entries"])
            for i,e in enumerate(entries):
                if e["id"]!=entry_id or e.get("local_only"):
                    continue
                if SECRET.search(reply):
                    return "回复含敏感内容，未保存回复"
                entries[i] = dict(e,reply=reply[:1000])
                try:
                    self._commit(entries=entries)
                except (OSError,ValueError):
                    return "回复保存失败"
                return "已存回复"
            return ""

    def context(self,query):
        with self.lock:
            if not self.data["enabled"] or self.load_error:
                return {}
            q = query.strip().casefold()
            words, topics = _terms(q), _topics(q)
            recent = bool(re.search(r"(?:上次|之前|刚才|最近|上一句|刚刚).{0,8}(?:聊|说|提|谈|问)|聊过什么|说过什么",q))
            scored = []
            when = _day(q) if recent or re.search("聊|进度|说过|玩到|做了|打到|记录",q) else None
            named = False
            for idx,e in enumerate(self.data["entries"]):
                if e.get("local_only") or SECRET.search(e["text"]):
                    continue
                if when and not e["date"].startswith(when):
                    continue
                t = e["text"].casefold()
                if e["kind"]!=KINDS[2] and re.search(r"^(?:汐汐|暖汐|请|你|记住|以后|改成|，|。|\s)*(?:喊我|叫我|称呼我|我的昵称是)", t):
                    if named:
                        continue
                    named = True
                if e["kind"]==KINDS[2] and not recent and re.search(r"[?？]|(?:吗|呢|什么|怎么)[。！]?$",t):
                    continue
                if e["kind"]==KINDS[2] and not recent and t==q:
                    continue
                score = 2*len(words & _terms(t)) + 5*len(topics & _topics(t))
                if e["kind"]==KINDS[1]:
                    score += 3
                elif e["kind"]==KINDS[0]:
                    score += 1
                elif recent:
                    score += 4
                if when or recent:
                    score += max(0, 12-idx) + 1
                if score:
                    scored.append((score,-idx,e))
            scored.sort(key=lambda x:(x[0],x[1]),reverse=True)
            facts = [{"date":e["date"],"kind":e["kind"],"text":e["text"][:300]} for _,_,e in scored[:6]]
            return {"persona":self.data["persona"],"memories":facts}
