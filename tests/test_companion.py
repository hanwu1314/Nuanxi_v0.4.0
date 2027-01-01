"""Offline tests with synthetic dialogue and no credentials."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from companion import Commentary, Companion, ANGLES
from core import Api, Config
from memory_store import MemoryStore


class CommentaryTests(unittest.TestCase):
    def setUp(self):
        self.c = Commentary()
        self.cfg = Config("http://127.0.0.1:1", "", "stub", "stub")
        self.scope = (1, self.cfg.endpoint, "stub", "", False)
        self.first = self.c.hint(self.scope, 0, True)
        self.line = "这座基地的大门是给僵尸留的吗？"
        self.assertEqual(self.c.accept(self.line, 1, True), self.line)

    def test_angle_and_similarity(self):
        second = self.c.hint(self.scope, 2, True)
        self.assertIn(ANGLES[0], self.first)
        self.assertIn(ANGLES[1], second)
        self.assertIn(self.line, second)
        for text in (self.line, self.line[:-1]+"呀！", "这座基地的大门是给僵尸留的么？"):
            self.assertFalse(self.c.accept(text, 3, True))
        self.assertTrue(self.c.accept("屋顶那条路能撤退吗？", 4, True))

    def test_new_warning(self):
        for text in ("快看左边那条路上有1个敌人", "快看右边那条路上有1个敌人",
                     "快看右边那条路上有11个敌人"):
            self.assertEqual(self.c.accept(text, 5, True), text)

    def test_manual_interaction_and_followup(self):
        response = self.c.accept(self.line, 11, False)
        self.assertNotEqual(response, self.line)
        self.assertTrue(response.endswith("？"))
        self.assertEqual(self.c.followup(1, self.cfg, 12), response)
        self.assertFalse(self.c.followup(2, self.cfg, 12))
        self.assertFalse(self.c.followup(1, self.cfg, 731))
        self.assertTrue(self.c.accept(self.line, 731, True))

    def test_manual_questions_rotate_even_after_all_have_been_used(self):
        replies = [self.c.accept(self.line, i, False) for i in range(2, 9)]
        for i in range(4):
            self.assertEqual(len(set(replies[i:i+4])), 4)

    def test_privacy_boundary(self):
        for i, value in enumerate((2, "other", "new", "OBS", True)):
            self.c.hint(self.scope, 5, True)
            self.c.accept(self.line, 5, True)
            scope = list(self.scope)
            scope[i] = value
            self.assertNotIn(self.line, self.c.hint(tuple(scope), 6, True))
            self.assertFalse(self.c.pending)
        self.c.accept("密码不需要告诉我", 6, True)
        self.assertFalse(self.c.lines)

    def test_bounded_prompt(self):
        for i in range(10):
            self.c.accept(f"第{i}个地点", i+2, True)
        self.assertEqual(len(self.c.lines), 8)
        hint = self.c.hint(self.scope, 12, True)
        self.assertNotIn("第4个地点", hint)
        self.assertIn("第5个地点", hint)
        self.c.reset()
        self.assertFalse(self.c.lines or self.c.pending)

    def test_private_only(self):
        api = Api(self.cfg)
        with patch.object(api, "request", return_value={"choices":[{"message":{"content":"收到"}}]}) as req:
            for flags in ({}, {"public":True}, {"proactive":True}, {"jpeg":b"demo"}, {"game":True}):
                api.chat([], "你好", previous_line=self.line, companion_mood="测试语气", **flags)
                prompt = req.call_args.args[1]["messages"][0]["content"]
                self.assertEqual(self.line in prompt, not flags)
                self.assertEqual("测试语气" in prompt, not flags)


class CompanionTests(unittest.TestCase):
    def test_mood_and_routine(self):
        c = Companion({})
        c.listen("今天我不开心", 1)
        self.assertEqual(c.current(2), "关心")
        c.listen("赢了！", 3)
        with patch("companion.random.random", return_value=0):
            self.assertEqual(c.action(None, 5, 12, True), ("console", "cheer"))
            self.assertNotEqual(c.action(None, 5, 12, False), ("console", "cheer"))
        self.assertEqual(c.current(1204), "平静")
        c.options["emotion"] = False
        c.listen("谢谢", 1205)
        self.assertEqual(c.current(1206), "平静")

    def test_nap_schedule(self):
        c = Companion({})
        c.next_nap = 3000
        for i in range(100):
            self.assertNotEqual(c.action(None, i, 23, True)[0], "yawn")
        self.assertEqual(c.action(None, 3000, 23, True), ("yawn", None))
        c.options["naps"] = False
        self.assertNotEqual(c.action(None, 4000, 23, True)[0], "yawn")

    def test_schedule(self):
        c = Companion({"minutes":2})
        c.engage(0)
        self.assertTrue(120 <= c.next_at <= 180)
        self.assertTrue(c.reason(200, 23))
        self.assertFalse(c.reason(200, 12))
        c.sent.extend([1, 201, 401])
        self.assertTrue(c.reason(602, 12))
        self.assertFalse(c.reason(3601, 12))
        c.paused = True
        self.assertTrue(c.reason(3601, 12))

    def test_do_not_interrupt(self):
        c = Companion({})
        c.next_at = 0
        app = SimpleNamespace(memory_block=lambda:"", text=Mock(), idle_actions=Mock(), comments=Commentary(),
                              bubble_until=0, action_until=0, add_log=Mock(), bubble_say=Mock(), animate=Mock())
        flags = "watching after_once look_prompt busy mic speaking quick_open drag_origin resting".split()
        for k in flags:
            setattr(app, k, False)
        app.text.get.return_value = ""
        for k in flags:
            setattr(app, k, True)
            c.next_at = 0
            c.nudge(app, 1, 12)
            setattr(app, k, False)
        app.bubble_say.assert_not_called()
        c.nudge(app, 200, 12)
        c.nudge(app, 3800, 12)
        app.bubble_say.assert_called_once()

    def test_recall(self):
        with TemporaryDirectory() as d:
            path = Path(d)/"memory.json"
            m = MemoryStore(path)
            m.configure(True, True, False, "")
            for line in ("我打算修一座塔", "我们已经建好基地", "以后叫我旧名", "以后叫我新名"):
                self.assertTrue(m.record(line, "voice")[0])
            self.assertFalse(m.record("我打算做什么？")[0])
            m = MemoryStore(path)
            self.assertIn("新名", str(m.context("怎么称呼我")))
            self.assertNotIn("旧名", str(m.context("怎么称呼我")))
            self.assertIn("修一座塔", m.context("我的计划")["memories"][0]["text"])
            self.assertEqual(len(m.search("今天")), 4)
            m.data["entries"][2]["date"] = (date.today()-timedelta(days=1)).isoformat()
            self.assertEqual(len(m.search("昨天")), 1)
            self.assertEqual(m.context("昨天的进度")["memories"][0]["text"], "我们已经建好基地")
