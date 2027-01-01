"""Synthetic game observations only. No desktop or service access."""
import unittest
from unittest.mock import Mock, patch

from app import App
from game_buddy import Director, command
from reactions import Reply


class DirectorTests(unittest.TestCase):
    def test_preferences(self):
        d = Director({"style":"活跃吐槽", "focus":"七日杀", "gap":45})
        self.assertEqual(Director(d.settings()).settings(), d.settings())
        self.assertIn("血月", d.prompt([], True))
        self.assertIn("损友", d.prompt([], True))
        self.assertEqual(Director({"style":[], "focus":False, "gap":True}).settings(), Director(None).settings())

    def test_continuity(self):
        d = Director({})
        lines = [(1,"你又在捡什么？"), (2,"背包又满啦。")]
        prompt = d.prompt(lines, True)
        self.assertIn("搜刮", prompt)
        self.assertIn("换话题", prompt)
        self.assertIn("先别追问", prompt)
        self.assertTrue(d.filter_reason("开箱子喽", lines))
        self.assertFalse(d.filter_reason("小心背包旁的僵尸", lines))
        self.assertTrue(d.filter_reason("要走了吗？", lines[:1]))
        self.assertFalse(d.filter_reason("要走了吗？", lines[:1], False))

    def test_risk_only(self):
        d = Director({"style":"只报风险"})
        self.assertTrue(d.filter_reason("又在盖房子！", []))
        self.assertFalse(d.filter_reason("小心，左边有危险！", []))
        self.assertNotIn("SILENCE", d.prompt([],False))

    def test_expression(self):
        d = Director({})
        self.assertEqual(d.delivered("这下反杀漂亮！", 1, True).mood, "cheer")
        self.assertEqual(d.delivered(Reply("这下反杀漂亮！","shy"), 2, True).mood, "shy")
        self.assertEqual(d.delivered("阵亡了，没事再来。", 3, True).mood, "hurt")
        d.delivered("手动观察", 4, False)
        self.assertEqual(d.spoken, 3)

    def test_interval(self):
        d = Director({"gap":20})
        d.delivered("模拟", 100, True)
        self.assertEqual(d.wait(110),10)
        self.assertEqual(d.wait(120),0)
        d.quiet_until=401
        self.assertEqual(d.wait(120),281)
        self.assertEqual(d.wait(401),0)
        d.start()
        self.assertEqual(d.spoken,0)

    def test_watch_commands(self):
        for text in ("开启陪看","汐汐，打开自动陪看。","暖汐请开始游戏陪看","恢复陪看"):
            self.assertEqual(command(text),"start")
        for text in ("停止陪看","汐汐，关闭自动陪看","别再陪看了"):
            self.assertEqual(command(text),"stop")
        for text in ("不要开启陪看","开启陪看吗？","怎么打开自动陪看","她说开启陪看"):
            self.assertFalse(command(text))

    def test_control(self):
        self.assertEqual(command("汐汐，安静五分钟！"),"pause")
        self.assertEqual(command("暖汐，继续吐槽。"),"resume")
        for line in ("要暂停吐槽吗", "今天继续吐槽什么", "请不要暂停吐槽"):
            self.assertFalse(command(line))
        app = App.__new__(App)
        app.status=Mock()
        app.watching=False
        app.game_command("继续吐槽")
        self.assertFalse(app.watching)
        app.director=Director({})
        app.watching=app.busy=True
        app.auto_job=app.job_id=40
        app.schedule_scan=Mock()
        with patch("app.time.monotonic",return_value=10):
            app.game_command("安静五分钟")
            self.assertEqual(app.director.quiet_until,310)
            app.game_command("恢复吐槽")
            self.assertEqual(app.silenced_job,40)
            self.assertFalse(app.director.quiet_until)
            app.schedule_scan.assert_called_once()
