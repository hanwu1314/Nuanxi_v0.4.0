"""Offline speech protocol and privacy checks. No microphone, models or remote requests."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bailian_tts as bt
import secret_store
import standalone_voice
import voice_worker

FLASH = bt.Options(bt.FLASH, "offline-only", bt.VOICES[bt.FLASH], 1.1, "test-space")
PLAN = bt.Options(bt.PLAN, "sk-sp-" + "offline", bt.VOICES[bt.PLAN])


class Playback:
    def __init__(self):
        self.active = self.closed = False
        self.audio = bytearray()
        self.started = threading.Event()

    def start(self):
        self.active = True
        self.started.set()

    def stop(self):
        self.active = False

    abort = stop

    def close(self):
        self.closed = True

    def write(self, data):
        if not self.active or len(data) % 2:
            raise AssertionError("invalid PCM boundary")
        self.audio.extend(data)


class Socket:
    def __init__(self, frames):
        self.frames = iter(frames)
        self.sent = []
        self.closed = False

    def send(self, message):
        self.sent.append(json.loads(message))

    def recv(self):
        item = next(self.frames)
        if isinstance(item, bytes):
            return item
        task = self.sent[0]["header"]["task_id"]
        return json.dumps({"header": dict(task_id=task, **item)})

    def close(self, **kwargs):
        self.closed = True


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        self.out = Playback()
        for name, result in (("sounddevice.RawOutputStream", self.out),
                             ("websocket.create_connection", None),
                             ("urllib.request.build_opener", Mock())):
            p = patch(name, return_value=result)
            self.addCleanup(p.stop)
            setattr(self, name.split(".")[-1], p.start())

    def test_windows_system_proxy(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch("urllib.request.getproxies",return_value={"https":"http://127.0.0.1:8123"}), \
                patch("urllib.request.proxy_bypass",return_value=False) as bypass:
            bt._connect_flash(FLASH)
            kwargs=self.create_connection.call_args.kwargs
            self.assertEqual((kwargs["http_proxy_host"],kwargs["http_proxy_port"]),("127.0.0.1",8123))
            bypass.return_value=True
            self.assertEqual(bt._system_proxy("example.test"),{})
            bypass.return_value=False
            os.environ["HTTPS_PROXY"]="http://localhost:9001"
            self.assertEqual(bt._system_proxy("example.test"),{})
            self.create_connection.assert_called_once()

    def test_timeout_phase_and_redaction(self):
        self.create_connection.side_effect=TimeoutError(FLASH.key)
        with self.assertRaisesRegex(bt.SpeechError,"实时连接超时") as err:
            bt.speak(FLASH,"测试",self.cancel)
        self.assertNotIn(FLASH.key,str(err.exception))
        self.create_connection.assert_called_once()
        self.assertIn("音频读取超时",str(bt._transport_error(TimeoutError(),"音频读取")))

    def test_flash_playback_starts_before_final_event(self):
        def frames():
            yield {"event":"task-started"}
            yield b"\x02\x01\x03"
            if not self.out.started.wait(2):
                raise AssertionError("playback did not start before final event")
            yield b"\x04" * 2001
            yield {"event":"task-finished"}

        ws = self.create_connection.return_value = Socket(frames())
        delay = bt.speak(FLASH, "测试", self.cancel)
        self.assertGreaterEqual(delay, 0)
        self.assertTrue(self.out.closed and ws.closed)
        self.assertEqual(self.out.audio, b"\x02\x01\x03" + b"\x04" * 2001)
        self.assertEqual(self.create_connection.call_args.args[0],
                         "wss://test-space.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference")
        self.assertEqual(self.create_connection.call_args.kwargs["redirect_limit"], 0)
        self.assertEqual([m["header"]["action"] for m in ws.sent],
                         ["run-task","continue-task","finish-task"])
        self.assertEqual(len({m["header"]["task_id"] for m in ws.sent}), 1)
        self.assertEqual(ws.sent[0]["payload"]["model"], "qwen-audio-3.1-tts-flash")
        self.assertEqual(ws.sent[0]["payload"]["parameters"]["rate"], 1.1)
        self.assertEqual(ws.sent[1]["payload"]["input"]["text"], "测试")
        self.build_opener.assert_not_called()

    def test_free_quota_failure_does_not_retry_or_switch(self):
        self.create_connection.return_value = Socket([
            {"event":"task-failed", "error_code":"AllocationQuota.FreeTierOnly",
             "error_message":FLASH.key}])
        with self.assertRaisesRegex(bt.SpeechError, "免费额度") as caught:
            bt.speak(FLASH, "测试", self.cancel)
        self.assertNotIn(FLASH.key, str(caught.exception))
        self.assertFalse(self.out.started.is_set())
        self.create_connection.assert_called_once()
        self.build_opener.assert_not_called()

    def test_incomplete_pcm(self):
        self.create_connection.return_value = Socket([
            {"event":"task-started"}, b"\xff", {"event":"task-finished"}])
        with self.assertRaises(bt.SpeechError):
            bt.speak(FLASH, "测试", self.cancel)
        self.assertTrue(self.out.closed)

    def test_stop_before_and_during_receive(self):
        self.cancel.set()
        self.assertIsNone(bt.speak(FLASH, "测试", self.cancel))
        self.create_connection.assert_not_called()
        self.cancel.clear()
        def frames():
            yield {"event":"task-started"}
            self.cancel.set()
            yield b"\0\0"
        self.create_connection.return_value = Socket(frames())
        self.assertIsNone(bt.speak(FLASH, "测试", self.cancel))
        self.assertTrue(self.out.closed and not self.out.audio)

    def test_plan_request_and_download_are_separate(self):
        url = "https://mock.oss-cn-beijing.aliyuncs.com/audio.pcm?signature=placeholder"
        result = json.dumps({"output":{"audio":{"url":url}}}).encode()
        opener = self.build_opener.return_value
        opener.open.side_effect = [io.BytesIO(result), io.BytesIO(b"\x01\x10" * 10240)]
        bt.speak(PLAN, "你好", self.cancel)
        create, download = [call.args[0] for call in opener.open.call_args_list]
        self.assertEqual(create.full_url, bt.PLAN_URL)
        self.assertEqual(json.loads(create.data), {"model":"qwen-audio-3.0-tts-plus",
                          "input":{"text":"你好", **PLAN.parameters()}})
        self.assertTrue(create.has_header("Authorization"))
        self.assertEqual(download.full_url, url)
        self.assertFalse(download.has_header("Authorization"))
        self.assertEqual(len(self.out.audio), 20480)
        self.create_connection.assert_not_called()

    def test_reject_untrusted_audio_host(self):
        for url in ("http://mock.aliyuncs.com/a", "https://aliyuncs.com.example.com/a",
                    "https://example.com@mock.aliyuncs.com/a", "https://127.0.0.1:8443/a"):
            result = json.dumps({"output":{"audio":{"url":url}}}).encode()
            opener = self.build_opener.return_value
            opener.open.reset_mock()
            opener.open.return_value = io.BytesIO(result)
            with self.assertRaises(bt.SpeechError):
                bt.speak(PLAN, "测试", self.cancel)
            opener.open.assert_called_once()

    def test_reject_mixed_credentials_and_bad_settings(self):
        from dataclasses import replace
        for cfg in (replace(FLASH, key=PLAN.key), replace(PLAN, key=FLASH.key),
                    replace(FLASH, workspace="other.example/"), replace(FLASH, voice=PLAN.voice),
                    replace(PLAN, rate=float("nan")), replace(PLAN, key=PLAN.key+"\n")):
            with self.assertRaises(ValueError):
                cfg.checked()
        self.assertNotIn(FLASH.key, repr(FLASH))
        self.assertNotIn(PLAN.key, repr(PLAN))

    def test_old_recognition_calls_cannot_launch_a_worker(self):
        local = standalone_voice.StandaloneVoice()
        with self.assertRaises(ValueError):
            local.request(standalone_voice.VoiceConfig(), "asr")
        self.assertFalse(local.snapshot()[0])
        with self.assertRaises(ValueError):
            voice_worker.Runtime().dispatch({"op":"asr"})
        with self.assertRaises(ValueError):
            voice_worker.Runtime().dispatch({"op":"warmup","family":"obsolete"})

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_encrypted_keys_separate_from_each_other_and_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.json"
            with patch.object(secret_store, "KEY_PATH", path):
                endpoint = "https://example.com"
                secret_store.save_key(endpoint, "mock-chat-value")
                for cfg in (FLASH, PLAN):
                    secret_store.set_speech_key(cfg.route, cfg.key)
                for cfg in (FLASH, PLAN):
                    self.assertNotIn(cfg.key, path.read_text("utf-8"))
                    self.assertEqual(cfg.key, secret_store.load_speech_key(cfg.route))
                secret_store.set_speech_key(bt.FLASH, "")
                self.assertFalse(secret_store.load_speech_key(bt.FLASH))
                self.assertEqual(PLAN.key, secret_store.load_speech_key(bt.PLAN))
                self.assertEqual("mock-chat-value", secret_store.load_key(endpoint))


if __name__ == "__main__":
    unittest.main()
