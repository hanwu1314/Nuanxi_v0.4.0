"""Offline memory regressions. Synthetic text and temporary user data only."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import Api, Config
from memory_store import MemoryStore, KINDS, classify


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "memory.json"
        self.m = MemoryStore(self.path)
        self.m.configure(True,True,True,"请用短句。")

    def test_old_file_import_does_not_rewrite_it(self):
        legacy = dict(enabled=True,auto=True,archive=True,persona="测试人格",
                      entries=[dict(text="我叫南瓜。",kind=KINDS[0],date="2026-01-02",id="one")])
        self.path.write_text(json.dumps(legacy),encoding="utf8")
        before = self.path.read_bytes()
        m = MemoryStore(self.path)
        self.assertEqual(len(m.search()),1)
        self.assertFalse(m.data["shared_archive"] or m.data["replies"])
        self.assertEqual(m.context("我叫什么？")["memories"][0]["text"],"我叫南瓜。")
        self.assertEqual(self.path.read_bytes(),before)

    def test_repeated_voice_utterances_and_long_transcript(self):
        for text in ("下午出发。","下午出发。","长"*1000):
            self.assertTrue(self.m.record(text,"voice")[0])
        self.assertEqual(len(MemoryStore(self.path).search("语音")),3)
        self.assertFalse(self.m.record("长"*1001,"voice")[0])
        self.assertEqual(len(self.m.search()[0]["text"]),1000)

    def test_explicit_memory_without_archive(self):
        self.m.configure(True,True,False,"")
        self.assertTrue(self.m.learn("汐汐，请记住，我喜欢建造。"))
        self.assertFalse(self.m.learn("汐汐，请记住，我喜欢建造。"))
        self.assertTrue(self.m.learn("嗯，暖汐，以后叫我奶茶。"))
        self.assertFalse(self.m.learn("今天打游戏吧。"))
        self.assertEqual([e["kind"] for e in self.m.search()], [KINDS[1],KINDS[0]])

    def test_do_not_learn_questions_as_facts(self):
        for text in ("我叫什么名字","我喜欢什么？","汐汐，我喜欢玩游戏吗。","你以后要怎么叫我","请不要记住这些"):
            self.assertIsNone(classify(text),text)

    def test_private_recall_after_restart_and_newer_chatter(self):
        self.m.record("我叫南瓜。","voice")
        for i in range(12):
            self.m.record(f"喜欢测试第{i}个方块。")
        saved = MemoryStore(self.path)
        ctx = saved.context("你知道我的名字吗？")
        self.assertIn("我叫南瓜。",[e["text"] for e in ctx["memories"]])
        self.assertLessEqual(len(ctx["memories"]),6)
        self.assertEqual(ctx["persona"],"请用短句。")

    def test_recall_recent_chat_and_skip_own_question(self):
        self.m.record("明天在月亮湖边碰面。","voice")
        self.assertIn("月亮湖",str(self.m.context("上次聊了什么？")))
        self.m.record("你还记得我的名字吗？","voice")
        self.assertNotIn("记得我的名字",str(self.m.context("你还记得我的名字吗？")))

    def test_shared_default_is_disabled(self):
        self.assertFalse(self.m.record("记住蓝莓茶。","voice",shared=True)[0])
        self.assertFalse(MemoryStore(self.path).search())

    def test_shared_archive_is_never_learned_or_recalled(self):
        self.m.configure(True,True,True,"",shared_archive=True,replies=True)
        entry,_ = self.m.record("记住蓝莓茶。","voice",shared=True)
        self.assertTrue(entry)
        self.assertFalse(self.m.attach_reply(entry,"模拟回复"))
        restored = MemoryStore(self.path)
        self.assertEqual(restored.search("仅本地")[0]["source"],"voice")
        restored.add("我喜欢蓝莓茶。",KINDS[0],entry)
        self.assertFalse(restored.context("我喜欢蓝莓茶吗？")["memories"])
        self.assertNotIn("模拟回复",str(restored.search()))
        restored.configure(False,True,True,"")
        self.assertFalse(restored.record("明天见。","text",shared=True)[0])

    def test_optional_reply_searchable_but_not_a_fact(self):
        entry,_ = self.m.record("我的名字是什么？","voice")
        self.assertFalse(self.m.attach_reply(entry,"虚构称呼"))
        self.m.configure(True,True,True,"",replies=True)
        self.assertTrue(self.m.attach_reply(entry,"虚构称呼"))
        m = MemoryStore(self.path)
        self.assertEqual(m.search("虚构称呼")[0]["id"],entry)
        self.assertNotIn("虚构称呼",str(m.context("上次说了什么？")))
        m.delete(entry)
        self.assertFalse(m.attach_reply(entry,"迟到的消息"))
        self.assertFalse(MemoryStore(self.path).search())

    def test_sensitive_or_disabled_content(self):
        self.m.configure(True,True,True,"",replies=True,shared_archive=True)
        for shared in (True,False):
            self.assertFalse(self.m.record("这是我的密码","voice",shared=shared)[0])
        entry,_ = self.m.record("今天喝什么？")
        self.m.attach_reply(entry,"这是令牌")
        self.assertNotIn("令牌",self.path.read_text("utf8"))
        self.m.configure(False,True,True,"")
        self.assertFalse(self.m.learn("我叫南瓜。"))
        self.assertFalse(self.m.context("今天喝什么？"))

    def test_failed_write_does_not_create_a_phantom_entry(self):
        before = self.path.read_bytes()
        with patch("memory_store.os.replace",side_effect=PermissionError):
            entry,reason = self.m.record("下午出发。","voice")
        self.assertFalse(entry)
        self.assertIn("失败",reason)
        self.assertFalse(self.m.search())
        self.assertEqual(before,self.path.read_bytes())

    def test_invalid_json_is_preserved(self):
        self.path.write_bytes(b"broken")
        m = MemoryStore(self.path)
        self.assertFalse(m.record("新消息")[0])
        with self.assertRaises(ValueError):
            m.configure(True,True,True,"")
        self.assertEqual(self.path.read_bytes(),b"broken")

    def test_prompt_excludes_private_context_for_public_game_and_images(self):
        api = Api(Config("http://127.0.0.1:1","","stub","stub"))
        response = {"choices":[{"message":{"content":"测试回复"}}]}
        with patch.object(api,"request",return_value=response) as request:
            for args in ({},{"public":True},{"game":True},{"proactive":True},{"jpeg":b"test"}):
                api.chat([],"测试",memory={"persona":"私有发言偏好"},**args)
                prompt = request.call_args.args[1]["messages"][0]["content"]
                self.assertEqual("私有发言偏好" in prompt,not args)


if __name__=="__main__":
    unittest.main()
