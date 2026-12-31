"""Offline hotkey and animation checks. No desktop capture or audio device."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from audio import Playback
from hotkeys import DEFAULT_KEYS, parse_keys, register_keys, upgrade_keys
from livestream import Stage


class LookAndSpeechTests(unittest.TestCase):
    def test_preserve_legacy_binding_even_if_f10_used(self):
        old = dict(DEFAULT_KEYS)
        old.pop("look_hotkey")
        old["mic_hotkey"] = "Ctrl+Shift+F10"
        new = upgrade_keys(old)
        self.assertEqual(new["mic_hotkey"],old["mic_hotkey"])
        self.assertEqual(len(parse_keys(new)),4)

    def test_replace_all_four_without_dropping_old_keys_first(self):
        active = {}
        user = Mock()
        user.RegisterHotKey.return_value = True
        register_keys(user,active,DEFAULT_KEYS)
        keys = {name:"Alt+F"+str(i+1) for i,name in enumerate(DEFAULT_KEYS)}
        registered,missing = register_keys(user,active,keys)
        self.assertFalse(missing)
        self.assertEqual(set(registered.values()),set(DEFAULT_KEYS))

    def test_duplicate_rejected(self):
        with self.assertRaises(ValueError):
            parse_keys(dict(DEFAULT_KEYS,look_hotkey=DEFAULT_KEYS["stop_hotkey"]))

    def test_silence_and_stop_keep_caption(self):
        stage = Stage()
        token = Playback()
        stage.set("talk","字幕",seconds=15)
        stage.bind_voice("字幕",token)
        self.assertEqual(stage.snapshot()["mode"],"idle")
        token.pulse(b"\x00\x10"*200)
        self.assertEqual(stage.snapshot()["mode"],"talk")
        with patch("time.monotonic",return_value=token.until+.1):
            token.pulse(bytes(400))
            self.assertEqual(stage.snapshot()["mode"],"idle")
        token.pulse(b"\x00\x10"*200)
        token.set()
        self.assertEqual(stage.snapshot()["mode"],"idle")
        self.assertEqual(stage.snapshot()["caption"],"字幕")

    def test_preview_and_next_action_are_independent(self):
        stage = Stage()
        stage.set("talk",seconds=6)
        self.assertEqual(stage.snapshot()["mode"],"talk")
        stage.set("talk","回答")
        token = Playback()
        stage.bind_voice("回答",token)
        stage.set("happy")
        token.set()
        self.assertEqual(stage.snapshot()["mode"],"happy")


if __name__=="__main__":
    unittest.main()
