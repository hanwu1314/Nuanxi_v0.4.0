"""Offline scheduler tests. No windows or capture devices are opened."""
import unittest
from unittest.mock import Mock, patch
from app import App
from game_buddy import Director


class WatchTests(unittest.TestCase):
    def test_pet_size(self):
        from app import fit_pet_size
        self.assertEqual(fit_pet_size(1,1920,1080),75)
        self.assertEqual(fit_pet_size(400,1920,1080),300)
        self.assertEqual(fit_pet_size(300,800,600),250)
        self.assertEqual(fit_pet_size(200,1920,1080),200)

    def test_bounds(self):
        a=Mock()
        for low,high in (("","20"),("15","15"),("16","15"),("14","16"),("30","301")):
            a.interval.get.return_value=low
            a.interval_max.get.return_value=high
            with self.assertRaises(ValueError):App.watch_bounds(a)
        a.interval.get.return_value="15"
        a.interval_max.get.return_value="300"
        self.assertEqual(App.watch_bounds(a),(15,300))

    def test_deadline(self):
        a=App.__new__(App)
        a.closed=a.mic=a.quick_open=a.speaking=a.busy=a.demo=False
        a.director=Director({})
        a.game_state=Mock()
        a.text=Mock()
        a.text.get.return_value=""
        a.watching=True
        a.resting=False
        a.watch_count=a.bubble_until=a.job_deadline=0
        a.watch_range=(30,60)
        for name in ("root","status","statusline","live_tick","idle_tick","refresh_memory_notice",
                     "begin_capture","target","stop_watch"):
            setattr(a,name,Mock())
        with patch("app.time.monotonic") as now, patch("app.random.randint",side_effect=[31,57,40]) as draw, \
             patch("app.win.is_target_foreground",side_effect=[True,False]):
            now.return_value=100
            a.schedule_scan()
            now.return_value=130
            a.tick()
            a.tick()
            self.assertEqual(draw.call_count,1)
            now.return_value=131
            a.speaking=True
            a.tick()
            a.begin_capture.assert_not_called()
            a.speaking=False
            a.tick()
            a.begin_capture.assert_called_once_with(True)
            self.assertEqual(a.next_scan,188)
            now.return_value=188
            a.tick()
            self.assertEqual(a.next_scan,228)
            a.begin_capture.assert_called_once_with(True)
            a.watch_count=60
            now.return_value=228
            a.tick()
            a.stop_watch.assert_called_once()
