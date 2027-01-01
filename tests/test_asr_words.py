"""Only temporary dictionaries and synthetic audio are used."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from asr_words import Lexicon
from core import Api, Config, wav_from_bytes


class ASRWordsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"asr_words.json"
        self.words = Lexicon(self.path)

    def test_defaults_edit_and_empty_stays_empty(self):
        w = self.words
        self.assertEqual(w.hotwords, {"汐汐":4,"暖汐":4,"寒舞":4,"七日杀":4})
        self.assertEqual(w.correct("暖 汐，寒 舞玩七 日 杀。"),"暖汐，寒舞玩七日杀。")
        w.update("hotwords",word="DeepSeek",value=2)
        self.assertEqual(w.correct("deep seek, mydeepseek"), "DeepSeek, mydeepseek")
        w.update("hotwords","DeepSeek","OBS",5)
        self.assertEqual(Lexicon(self.path).hotwords["OBS"],5)
        for key in list(w.hotwords):
            w.update("hotwords",key)
        self.assertEqual(Lexicon(self.path).hotwords,{})

    def test_fixes_edit_delete_and_priority(self):
        w = self.words
        for k,v in (("西","汐"),("西西","汐汐"),("汐汐","暖汐"),("a.b","c++")):
            w.update("corrections",word=k,value=v)
        self.assertEqual(w.correct("西西，西！汐汐 a.b axb"), "汐汐，汐！暖汐 c++ axb")
        w.update("corrections","西","七日沙","七日杀")
        self.assertEqual(Lexicon(self.path).correct("西七日沙"),"西七日杀")
        w.update("corrections","七日沙")
        self.assertEqual(Lexicon(self.path).correct("七日沙"),"七日沙")

    def test_game_names_in_final_transcript(self):
        for wrong,right in [("夕夕","汐汐"),("暖夕","暖汐"),("昔日杀","七日杀")]:
            self.words.update("corrections", word=wrong, value=right)
        for words in ("夕夕寒舞暖夕昔日杀","夕 夕寒舞暖 夕昔 日杀"):
            self.assertEqual(self.words.correct_count("我测试一下纠错词典是否正确啊，"+words+"。"),
                             ("我测试一下纠错词典是否正确啊，汐汐寒舞暖汐七日杀。",3))
        self.assertEqual(self.words.correct_count("夕阳，除夕。"),("夕阳，除夕。",0))

    def test_validation(self):
        for word, value in (("",4),("七日杀",4),("违规",0),("空",6),("新词",True)):
            with self.assertRaises(ValueError):
                self.words.update("hotwords",word=word,value=value)
        with self.assertRaises(ValueError):
            self.words.update("corrections",word="西西",value=" ")
        self.assertFalse(self.path.exists())

    def test_write_failure(self):
        w = self.words
        w.update("corrections",word="西西",value="汐汐")
        original = self.path.read_bytes()
        with patch("asr_words.os.replace",side_effect=PermissionError()):
            with self.assertRaises(OSError):
                w.update("corrections","西西")
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(w.correct("西西"),"汐汐")

    def test_corrupt_file(self):
        self.path.write_bytes(b"bad")
        w = Lexicon(self.path)
        self.assertTrue(w.error)
        self.assertEqual(w.correct("七 日 杀"),"七 日 杀")
        with self.assertRaises(ValueError):
            w.update("hotwords",word="汐汐",value=4)
        self.assertEqual(self.path.read_bytes(),b"bad")

    def test_deepseek_contract(self):
        api = Api(Config("https://api.deepseek.com","dummy","sample","DeepSeek ASR（自动）"))
        with patch.object(api,"request",return_value={"text":"寒 舞"}) as send:
            self.assertEqual(self.words.correct(api.transcribe(wav_from_bytes(bytes(32000),16000))),"寒舞")
            send.assert_called_once()
            path,body = send.call_args.args[:2]
            self.assertEqual(path,"/v1/tools/asr")
            self.assertNotIn(b"vocabulary",body)
            self.assertNotIn(b'name="model"',body)
            self.assertNotIn("寒舞".encode(),body)
