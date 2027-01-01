"""Synthetic duplex protocol tests. Never use service credentials."""
import json
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import patch
import bailian_asr as ba
import secret_store


class FakeSocket:
    def __init__(self):
        self.frames = []
        self.replies = queue.Queue()
        self.started = threading.Event()
        self.first = threading.Event()
        self.closed = threading.Event()
        self.controls = []

    def send(self, data):
        msg = json.loads(data)
        self.controls.append(msg)
        self.task_id = msg["header"]["task_id"]
        if msg["header"]["action"] == "run-task":
            self.started.set()

    def send_binary(self, data):
        self.frames.append(data)
        self.first.set()

    def recv(self):
        return self.replies.get(timeout=3)

    def push(self, event, sentence=None, **kw):
        header = dict(task_id=self.task_id, event=event, **kw)
        self.replies.put(json.dumps(dict(header=header,payload={"output":{"sentence":sentence}})))

    def settimeout(self, seconds):
        pass

    def close(self, timeout=1):
        self.closed.set()

    def abort(self):
        self.replies.put("")


class StreamingTests(unittest.TestCase):
    def setUp(self):
        self.ws = FakeSocket()
        self.events = queue.Queue()
        self.patch = patch.object(ba,"connect",return_value=self.ws)
        self.connect = self.patch.start()
        self.addCleanup(self.patch.stop)
        self.words = {"汐汐":4,"七日杀":5,"暖汐":50,"寒舞":1}
        self.s = ba.Session("test","北京","dummy",self.words,
                            lambda _,event,value:self.events.put((event,value)))
        self.addCleanup(self.s.cancel)

    def start(self, rate=16000):
        self.s.start(rate)
        self.assertTrue(self.ws.started.wait(2))
        self.ws.push("task-started")

    def test_protocol_and_weights(self):
        self.words.clear()
        self.s.feed(bytes(3200))
        self.s.start(16000)
        self.assertTrue(self.ws.started.wait(2))
        msg = self.ws.controls[0]
        self.assertEqual(msg["payload"]["parameters"],dict(format="pcm",sample_rate=16000,
                         vocabulary={"汐汐":4,"七日杀":5,"暖汐":50,"寒舞":1}))
        self.assertEqual(msg["payload"]["model"], "qwen-audio-3.1-asr-flash-streaming")
        self.assertFalse(self.ws.frames)
        self.ws.push("task-started")
        self.assertTrue(self.ws.first.wait(1))
        self.ws.push("result-generated",dict(sentence_id=1,text="西",sentence_end=False))
        self.assertEqual(self.events.get(timeout=2),("preview","西"))
        self.ws.push("result-generated",dict(sentence_id=0,heartbeat=True))
        self.ws.push("result-generated",dict(sentence_id=1,text="汐汐，",sentence_end=True))
        self.ws.push("result-generated",dict(sentence_id=1,text="重复",sentence_end=True))
        self.assertEqual(self.events.get(timeout=2),("preview","汐汐，"))
        self.s.feed(bytes(542))
        self.s.finish()
        self.assertTrue(self.s.finishing.wait(1))
        self.ws.push("result-generated",dict(sentence_id=2,text="七日杀。",sentence_end=True))
        self.ws.push("task-finished")
        self.assertTrue(self.ws.closed.wait(2))
        self.assertEqual([len(f) for f in self.ws.frames],[3200,542])
        self.assertEqual(self.ws.controls[-1]["header"]["action"],"finish-task")
        self.assertEqual(self.events.get(timeout=1)[0],"preview")
        self.assertEqual(self.events.get(timeout=1),("final","汐汐，七日杀。"))
        self.assertTrue(self.events.empty())
        self.connect.assert_called_once()

    def test_cancel(self):
        self.start()
        self.s.cancel()
        self.assertTrue(self.ws.closed.wait(2))
        self.assertTrue(self.events.empty())

    def test_server_failure_not_forwarded(self):
        self.start()
        self.ws.push("task-failed", error_code="InvalidApiKey",error_message="private")
        event, msg = self.events.get(timeout=2)
        self.assertEqual(event,"error")
        self.assertNotIn("private",msg)
        self.assertIn("鉴权",msg)

    def test_native_rate_and_empty_vocabulary(self):
        self.assertNotIn("vocabulary",ba.task("demo",{}))
        self.start(48000)
        self.s.feed(bytes(9600))
        self.assertTrue(self.ws.first.wait(2))
        self.assertEqual(len(self.ws.frames[0]),3200)

    def test_never_promote_unstable_text(self):
        t=ba.Transcript()
        t.add(dict(sentence_id=1,text="临时",sentence_end=False))
        with self.assertRaises(ba.RecognitionError):
            t.result()

    def test_configuration(self):
        for args in (("a.invalid","北京","dummy"),("test","海外","dummy"),("abc","北京","bad\nheader")):
            with self.assertRaises(ValueError):
                ba.validate(*args)
        with patch("websocket.create_connection") as create, patch("bailian_asr._system_proxy",return_value={}):
            self.patch.stop()
            ba.connect("test","北京","dummy")
            self.assertEqual(create.call_args.args[0],"wss://test.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference")
            self.assertEqual(create.call_args.kwargs["redirect_limit"],0)

    def test_credential_separation(self):
        with tempfile.TemporaryDirectory() as d, patch.object(secret_store,"KEY_PATH",Path(d)/"test.json"):
            secret_store.set_speech_key("bailian_flash","mock-voice")
            secret_store.set_speech_key(ba.ROUTE,"mock-asr")
            self.assertEqual(secret_store.load_speech_key(ba.ROUTE),"mock-asr")
            secret_store.set_speech_key(ba.ROUTE,"")
            self.assertEqual(secret_store.load_speech_key("bailian_flash"),"mock-voice")
