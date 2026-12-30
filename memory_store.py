"""Local, user-controlled memory; never stores image/audio or API keys."""
import json, re, threading, time
from pathlib import Path
SECRET = re.compile(r'(?i)(?:api[ _-]?key|access[ _-]?key|password|bearer\s|密码|密钥|令牌|身份码|sk-[a-z0-9_-]{8,}|ghp_[A-Za-z0-9]+)')
KINDS=("事实/喜好","人格培养","聊天记录")
DEFAULT_PERSONA="暖汐：活泼软萌的电竞搭档，喜欢游戏、自然吐槽，懂得适时安静。"
class MemoryStore:
    def __init__(self,path):
        self.path=Path(path); self.lock=threading.RLock()
        self.data={"enabled":False,"auto":True,"archive":False,"persona":DEFAULT_PERSONA,"entries":[]}
        try:
            d=json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d,dict):
                for k in ("enabled","auto","archive"):
                    if isinstance(d.get(k),bool): self.data[k]=d[k]
                if isinstance(d.get("persona"),str): self.data["persona"]=d["persona"][:1000]
                self.data["entries"]=[e for e in d.get("entries",[]) if isinstance(e,dict) and isinstance(e.get("id"),str) and isinstance(e.get("text"),str) and e.get("kind") in KINDS and isinstance(e.get("date"),str)][:3000]
        except (OSError,ValueError,TypeError):pass
    def _save(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=self.path.with_suffix(".tmp");temp.write_text(json.dumps(self.data,ensure_ascii=False,indent=2),encoding="utf-8");temp.replace(self.path)
    def configure(self,enabled,auto,archive,persona):
        persona=persona.strip()[:1000]
        if SECRET.search(persona):raise ValueError("人格设置中不要包含密钥、密码等敏感内容。")
        with self.lock:
            self.data.update(enabled=bool(enabled),auto=bool(auto),archive=bool(archive),persona=persona);self._save()
    def add(self,text,kind="事实/喜好",entry_id=None):
        import uuid
        text=text.strip()[:600]
        if not text or kind not in KINDS:raise ValueError("请填写有效记忆。")
        if SECRET.search(text):raise ValueError("不能把密钥、密码等敏感内容写进记忆。")
        with self.lock:
            entries=self.data["entries"]
            if not entry_id:
                for e in entries:
                    if e["text"]==text and e["kind"]==kind:return e["id"]
                if len(entries)>=3000:raise ValueError("记忆库已达 3000 条，请先清理。")
            else:entries[:]=[e for e in entries if e["id"]!=entry_id]
            item={"id":entry_id or str(uuid.uuid4()),"kind":kind,"text":text,"date":time.strftime("%Y-%m-%d %H:%M")}
            entries.insert(0,item);self._save();return item["id"]
    def delete(self,entry_id):
        with self.lock:
            self.data["entries"]=[e for e in self.data["entries"] if e["id"]!=entry_id];self._save()
    def clear(self):
        with self.lock:self.data["entries"]=[];self._save()
    def search(self,query=""):
        with self.lock:
            q=query.strip().casefold()
            return [dict(e) for e in self.data["entries"] if not q or q in (e["text"]+" "+e["kind"]+" "+e["date"]).casefold()]
    def learn(self,text):
        """Only learn user-authored, explicit preferences, never the model's guesses."""
        text=text.strip()
        with self.lock:
            if not self.data["enabled"] or not text or len(text)>600 or SECRET.search(text):return False
            kind=None
            if self.data["auto"]:
                phrase=re.sub(r"^(?:暖汐|汐汐)[，,：:。！! ]*","",text)
                if re.match(r"^(?:记住|请记住|以后记得)",phrase):kind="事实/喜好"
                elif re.match(r"^(?:以后你|以后叫我|以后说话|我希望你|你以后)",phrase):kind="人格培养"
                elif re.match(r"^(?:我(?:最)?(?:喜欢|不喜欢|爱玩|常玩|习惯|叫|的名字是)|我一般玩)",phrase):kind="事实/喜好"
            if not kind and self.data["archive"]:kind="聊天记录"
            if not kind:return False
            try:self.add(text,kind);return True
            except (OSError,ValueError):return False
    def context(self,query):
        with self.lock:
            if not self.data["enabled"]:return {}
            q=query.casefold()
            # Chinese bigrams and Latin words; bounded context to avoid large prompts.
            words=set(re.findall(r"[a-z0-9]{2,}",q))
            chinese=re.findall(r"[\u4e00-\u9fff]+",q)
            words.update(s[i:i+2] for s in chinese for i in range(len(s)-1))
            scored=[]
            for idx,e in enumerate(self.data["entries"]):
                t=e["text"].casefold()
                score=sum(1 for w in words if w in t)
                if e["kind"]=="人格培养":score+=3
                elif e["kind"]=="事实/喜好":score+=1
                if score:scored.append((score,-idx,e))
            scored.sort(key=lambda x:(x[0],x[1]),reverse=True)
            facts=[{"kind":e["kind"],"text":e["text"][:300]} for _,_,e in scored[:6]]
            return {"persona":self.data["persona"],"memories":facts}
