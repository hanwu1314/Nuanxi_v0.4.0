"""Offline chat profile regressions. Do not read any user settings or credentials."""
import os
from pathlib import Path
import sys
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app

COMPAT = "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
OFFICIAL = app.CHAT_DEFAULTS["openai"][0]
DEEPSEEK = app.CHAT_DEFAULTS["deepseek"][0]


def profile(address=COMPAT):
    return dict(endpoint=address, model="sample-chat", stt_model="sample-stt", openai_style=False)


class ChatProfiles(unittest.TestCase):
    def setUp(self):
        interp = tk.Tcl()
        a = self.a = app.App.__new__(app.App)
        a.busy = a.mic = a.speaking = False
        a.comments = app.companion.Commentary()
        a.companion = app.companion.Companion({})
        a.companion.topic = "private"
        a.history = ["private"]
        a.speech_ui = SimpleNamespace(last="private")
        a.stop_watch = Mock()
        a.stop_live = Mock()
        a.previous_endpoint = COMPAT
        for field, value in profile().items():
            var = tk.BooleanVar if isinstance(value, bool) else tk.StringVar
            setattr(a, field, var(interp, value=value))
        a.status = tk.StringVar(interp)
        a.key = tk.StringVar(interp, value="edited")
        a.profile_hint = tk.StringVar(interp)
        a.settings = {"chat_profiles":app.chat_profiles({}, profile())}
        a.endpoint.trace_add("write", a.endpoint_changed)
        a.endpoint.trace_add("write", a.update_profile_hint)
        a.model.trace_add("write", a.update_profile_hint)
        fake = {DEEPSEEK:"saved-deepseek", COMPAT:"saved-compatible"}
        keys = patch.object(app.secret_store, "load_key", side_effect=lambda url:fake.get(url, ""))
        self.load = keys.start()
        self.addCleanup(keys.stop)
        env = patch.dict(os.environ, {"OPENAI_API_KEY":"", "DEEPSEEK_API_KEY":""})
        env.start()
        self.addCleanup(env.stop)

    def test_repeated_click_preserves_edited_compatible_fields(self):
        a = self.a
        a.model.set("custom")
        a.openai_preset()
        a.openai_preset()
        self.assertEqual((a.endpoint.get(), a.model.get(), a.stt_model.get(), a.openai_style.get(), a.key.get()),
                         (COMPAT, "custom", "sample-stt", False, "edited"))
        self.assertTrue(a.history)
        self.load.assert_not_called()

    def test_empty_key_recovers_for_current_url_only(self):
        a = self.a
        a.key.set("")
        a.openai_preset()
        self.assertEqual(a.key.get(), "saved-compatible")
        self.load.assert_called_once_with(COMPAT)
        a.endpoint.set("https://other.example/v1")
        a.openai_preset()
        self.assertFalse(a.key.get())

    def test_provider_switch_and_return(self):
        a = self.a
        a.deepseek_preset()
        self.assertEqual(a.key.get(), "saved-deepseek")
        self.assertFalse(a.history or a.speech_ui.last or a.companion.topic)
        a.openai_preset()
        self.assertEqual((a.key.get(), a.model.get()), ("saved-compatible","sample-chat"))
        a.official_openai_preset()
        self.assertEqual((a.endpoint.get(), a.key.get()), (OFFICIAL,""))
        a.openai_preset()
        self.assertEqual((a.endpoint.get(), a.key.get()), (COMPAT,"saved-compatible"))

    def test_legacy_profile_conversion_and_field_whitelist(self):
        p = profile()
        p["api_key"] = "do-not-copy"
        profiles = app.chat_profiles(None, p)
        profiles = app.chat_profiles(profiles, profile(DEEPSEEK))
        self.assertEqual(profiles, {"compatible":profile(), "deepseek":profile(DEEPSEEK)})
        self.assertEqual(app.chat_profiles({"openai":p}, {}), {})
        self.assertEqual(app.chat_profiles({}, profile("https://invalid.example/v1?private=1")), {})

    def test_official_default_and_repeated_click(self):
        a = self.a
        a.settings["chat_profiles"] = {}
        a.deepseek_preset()
        a.openai_preset()
        self.assertEqual(a.endpoint.get(), OFFICIAL)
        a.key.set("temporary")
        a.model.set("manual")
        a.openai_preset()
        self.assertEqual((a.model.get(), a.key.get()), ("manual","temporary"))

    def test_environment_stays_on_official_endpoints(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY":"env-test"}):
            self.assertEqual(self.a.env_key(OFFICIAL), "env-test")
            for url in (COMPAT, "https://api.openai.com:8443/v1", OFFICIAL+"/other", "https://api.openai.com.example/v1"):
                self.assertFalse(self.a.env_key(url))

    def test_equivalent_url_and_busy_guard(self):
        a = self.a
        a.endpoint.set(COMPAT+"/")
        self.assertEqual(a.key.get(), "edited")
        a.busy = True
        a.official_openai_preset()
        self.assertEqual(a.endpoint.get(), COMPAT+"/")
        a.busy = False
        a.endpoint.set(COMPAT+"/different")
        self.assertFalse(a.key.get())


if __name__ == "__main__":
    unittest.main()
