import json
import unittest
from unittest.mock import patch
import reactions
from core import Api, Config
from livestream import Stage


class ReactionTests(unittest.TestCase):
    def reply(self, text, **kwargs):
        api = Api(Config("http://localhost", "", "test", "", auto_actions=True))
        with patch.object(api, "request", return_value={"choices":[{"message":{"content":text}}]}) as request:
            reply = api.chat([], "hi", **kwargs)
            self.assertIn("[[mood:", request.call_args.args[1]["messages"][0]["content"])
            return reply

    def test_tag_not_serialized(self):
        reply = self.reply("哈哈 [[mood:shy]]")
        self.assertEqual(reactions.choose(reply), "shy")
        self.assertEqual(json.loads(json.dumps(reply)), "哈哈")
        self.assertEqual(self.reply("SILENCE [[mood:shy]]", public=True), "")

    def test_game_tags(self):
        line="补给箱就在脚边，这草长得比箱子还气派。"
        reply=self.reply("[[laugh]]"+line+" [[laugh]]",jpeg=b"demo",proactive=True)
        self.assertEqual(reply,line)
        self.assertEqual(reply.mood,"laugh")
        self.assertEqual(self.reply("【【受惊】】好险！").mood,"surprise")
        self.assertEqual(self.reply("看，[[mood:happy]]赢了！"),"看，赢了！")
        only=self.reply("[[surprise]]",jpeg=b"demo",proactive=True,public=True)
        self.assertFalse(only)
        self.assertEqual(only.mood,"surprise")
        self.assertFalse(self.reply("SILENCE [[laugh]]",proactive=True))
        self.assertEqual(reactions.parse("[[bad_action]]测试"),("测试",""))

    def test_fallback_and_validation(self):
        self.assertEqual(reactions.choose(self.reply("哈哈 [[mood:unknown]]")), "laugh")
        self.assertEqual(reactions.choose(self.reply("你好 [[mood:talk]]")), "")
        self.assertEqual(reactions.choose(self.reply("好呀")), "")

    def test_interactions(self):
        samples = {"早上好":"wave", "给你比个心":"heart", "伸个懒腰":"stretch",
                   "翻书":"read", "开一局":"console", "合影":"photo",
                   "加油":"cheer", "唱首歌":"sing"}
        for text,mode in samples.items():
            self.assertEqual(reactions.choose(text), mode)
            self.assertEqual(reactions.choose(self.reply("好呀 [[mood:"+mode+"]]")), mode)

    def test_conversation_gestures(self):
        for text, mode in (("你说得对！","nod"),("我不同意","shake"),("咦？","puzzled")):
            self.assertEqual(reactions.choose(text), mode)
            self.assertEqual(reactions.choose(self.reply("好 [[mood:"+mode+"]]")), mode)
        self.assertNotIn("listen", reactions.EXPRESSIONS)
        self.assertEqual(reactions.choose(self.reply("好 [[mood:listen]]")), "")

    def test_mouse_gestures(self):
        self.assertTrue(reactions.MOUSE_ACTIONS.isdisjoint(reactions.EXPRESSIONS))
        pat = reactions.HeadPat()
        for x in (105, 120, 131, 129):
            self.assertFalse(pat.move(x, 95, 0.1))
        self.assertTrue(pat.move(109, 95, 0.5))
        for x,y,t in [(140,96,1),(108,96,1.1),(145,96,3),(111,96,3.2),(114,151,3.3),(141,96,3.4)]:
            self.assertFalse(pat.move(x,y,t))

    def test_rest_actions(self):
        for text, mode in (("我好委屈","hurt"), ("呜呜呜","cry"), ("我在发呆","dream"),
                           ("打个哈欠","yawn"), ("我睡啦","nap"), ("我醒啦","wake")):
            self.assertEqual(reactions.choose(text),mode)
            self.assertEqual(reactions.choose(self.reply("嗯 [[mood:"+mode+"]]")),mode)
        self.assertEqual(reactions.choose("别哭啦，你受委屈了"), "")

    def test_sleep_dolls(self):
        self.assertEqual(len(reactions.DOLLS),10)
        self.assertEqual(len(reactions.DOLL_CLIPS),18)
        for label,key in reactions.DOLLS.items():
            self.assertEqual(reactions.pick_doll(label),key)
            self.assertNotEqual(reactions.pick_doll("随机轮换",key),key)
            for mode in ("nap","wake"):
                clip=reactions.doll_clip(mode,key)
                stage=Stage()
                stage.set(clip)
                self.assertEqual(stage.snapshot()["mode"],clip)
        self.assertEqual(reactions.doll_clip("nap","../bad"),"nap")

    def test_pages(self):
        text="第一句。<br />第二句。&lt;br&gt;"+"一二三四五六七八九十。"*28+"最后一句。"
        pages=reactions.Pages(text)
        self.assertTrue(all(len(p.splitlines())<=2 for p in pages.pages))
        self.assertEqual("".join(pages.pages).replace("\n",""),reactions.clean_caption(text).replace("\n",""))
        self.assertTrue(pages.at(pages.duration).endswith("最后一句。"))
        stage=Stage()
        stage.set("talk",text,seconds=15)
        with patch("livestream.time.monotonic",return_value=stage._started+stage._pages.duration-0.1):
            self.assertTrue(stage.snapshot()["page"].endswith("最后一句。"))

    def test_sleep_commands(self):
        for line in ("汐汐，睡觉！","暖汐去睡吧","西西，快去睡一会儿","睡觉","汐汐，休息一下","汐汐，你先去睡觉吧，等我找到好东西再叫你。","暖汐你先抱着玩偶睡一会儿觉吧","你去睡觉吧，别看了"):
            self.assertEqual(reactions.rest_command(line),"nap",line)
        for line in ("汐汐起床啦","醒醒","西西，快醒来！","起来啦"):
            self.assertEqual(reactions.rest_command(line),"wake",line)
        for line in ("我去睡觉了","你想睡觉吗","我刚起床","不要去睡觉","醒醒？","睡觉的动画叫什么","晚安"):
            self.assertFalse(reactions.rest_command(line),line)

    def test_single_cycle(self):
        from pathlib import Path
        from PIL import Image, ImageSequence
        assets=Path(reactions.__file__).parent/"assets"/"desktop"
        for mode in (*reactions.SINGLE,"wake_grok"):
            with Image.open(assets/(mode+".png")) as im:
                duration=sum(f.info["duration"] for f in ImageSequence.Iterator(im))/1000
            self.assertAlmostEqual(reactions.single_duration(mode),duration,delta=.02)
        for mode in ("idle","nap_grok","nap","talk"):
            self.assertIsNone(reactions.single_duration(mode))

    def test_ambient(self):
        previous = None
        for _ in range(100):
            mode = reactions.ambient(previous)
            self.assertNotEqual(mode, previous)
            self.assertNotIn(mode, ("nap","yawn","sleep"))
            self.assertTrue(8 <= reactions.delay() <= 20)
            previous = mode

    def test_stage(self):
        stage = Stage()
        caption = "测试" * 30
        stage.set("talk", caption, seconds=15)
        stage.react("shy", 3.2, caption)
        self.assertEqual(stage.snapshot()["mode"], "shy")
        import time
        with patch("livestream.time.monotonic", return_value=time.monotonic()+4):
            self.assertEqual(stage.snapshot()["mode"], "idle")
            self.assertEqual(stage.snapshot()["caption"], caption)
        stage.set("happy")
        stage.react("shy", 3.2, caption)
        self.assertEqual(stage.snapshot()["mode"], "happy")
