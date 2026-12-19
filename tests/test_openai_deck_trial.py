import contextlib, io, json, os, sqlite3, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from backend import deck_recognition

script = (Path(__file__).parents[1]/"backend/openai-deck-trial.sh").read_text()
router, vision = [s.split("\nPY\n")[0] for s in script.split("<<'PY'\n")[1:]]


class Trial(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.router = router.replace("/data/", Path(tmp).as_posix()+"/").replace("file:"+Path(tmp).as_posix(),Path(tmp).as_uri())
        Path(tmp,"deck-mode").write_text("off")
        self.db = self.enterContext(contextlib.closing(sqlite3.connect(Path(tmp,"deck.sqlite"))))
        self.db.execute("CREATE TABLE scans(dj TEXT PRIMARY KEY, started REAL, result TEXT)")
        self.enterContext(patch.dict(sys.modules, deck_recognition=deck_recognition))
        self.enterContext(patch("time.sleep"))
        self.urlopen = self.enterContext(patch("urllib.request.urlopen"))
        self.dj = {"username":"example","platform":"TikTok"}
        def response(url,timeout):
            f=MagicMock()
            if not isinstance(url,str):
                data=json.loads(url.data)
                self.assertFalse(data["store"])
                self.assertEqual(len(data["input"][0]["content"]),3)
                deck={"brand":"Example","model":"SC 4","clear":True}
                result={"first":deck,"second":deck}
                content=[{"type":"output_text","text":json.dumps(result)}]
                value=json.dumps({"output":[{"content":content}],"status":"completed"}).encode()
            elif url.endswith("/live"):
                value=json.dumps({"relay":self.dj}).encode()
            elif url.endswith("/live-stream"):
                value=b"/api/live-stream/candidate_1.ts"
            else:
                value=b"fixture"
            f.__enter__.return_value.read.return_value=value
            return f
        self.urlopen.side_effect=response

    def stage(self, mode, raw=""):
        with patch.object(sys,"argv",["test",mode]), patch.object(sys,"stdin",io.StringIO(raw)), contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                exec(vision if mode=="vision" else self.router,{})
            except SystemExit as e:
                if e.code!=0:
                    raise
            return out.getvalue()

    def test_pipeline(self):
        with patch("subprocess.run",side_effect=[MagicMock(stdout=b"a"),MagicMock(stdout=b"b")]):
            frames=self.stage("capture")
        self.urlopen.reset_mock()
        with patch.dict(os.environ,OPENAI_API_KEY="fixture"):
            raw=self.stage("vision",frames)
        self.assertEqual(self.urlopen.call_count,1)
        self.stage("save",raw)
        self.assertIn("SC 4",self.db.execute("SELECT result FROM scans").fetchone()[0])
        with self.assertRaisesRegex(SystemExit,"already saved"):
            self.stage("capture")

    def test_disagreement_and_switch(self):
        deck={"brand":"Example","model":"SC 4","clear":True}
        for key, second in [("tiktok:other",deck),("tiktok:example",dict(deck,model="SC 2")),("tiktok:example",dict(deck,clear=False))]:
            with self.assertRaises(SystemExit):
                self.stage("save",json.dumps([key,[deck,second]]))
        self.assertFalse(self.db.execute("SELECT * FROM scans").fetchall())

    def test_format_variations(self):
        a={"brand":"Denon DJ","model":"SC LIVE 4","clear":True}
        b={"brand":"DENON","model":"SC-Live4","clear":True}
        self.stage("save",json.dumps(["tiktok:example",[a,b]]))
        self.assertIn("SC LIVE 4",self.db.execute("SELECT result FROM scans").fetchone()[0])

    def test_diagnostic_only(self):
        a={"brand":"Example","model":"SC 4","clear":False,"evidence":"Label obscured"}
        b=dict(a,clear=True,model="SC 4 MK2")
        with patch.object(sys,"argv",["test","save"]), patch.object(sys,"stdin",io.StringIO(
                json.dumps(["tiktok:example",[a,b]]))), contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaisesRegex(SystemExit,"Frame 1: exact model uncertain"):
                exec(self.router,{})
        self.assertIn("Label obscured",out.getvalue())
        self.assertIn("SC 4 MK2",out.getvalue())
        with self.assertRaisesRegex(SystemExit,"disagree"):
            self.stage("save",json.dumps(["tiktok:example",[dict(a,clear=True),b]]))
        self.assertFalse(self.db.execute("SELECT * FROM scans").fetchall())

    def test_local_timeout_retry_then_saved_even_if_feed_fails(self):
        deck={"brand":"Example","model":"SC 4","clear":True}
        live=self.urlopen.side_effect("http://fixture/live",15)
        self.urlopen.side_effect=[TimeoutError(),live,TimeoutError(),TimeoutError(),TimeoutError()]
        out=self.stage("save",json.dumps(["tiktok:example",[deck,deck]]))
        self.assertIn("Already saved",out)
        self.assertEqual(self.db.execute("SELECT count(*) FROM scans").fetchone()[0],1)

    def test_local_check_unavailable(self):
        deck={"brand":"Example","model":"SC 4","clear":True}
        self.urlopen.side_effect=TimeoutError()
        with self.assertRaisesRegex(SystemExit,"Nothing saved.*tiktok:example"):
            self.stage("save",json.dumps(["tiktok:example",[deck,deck]]))
        self.assertEqual(self.urlopen.call_count,3)
        self.assertFalse(self.db.execute("SELECT * FROM scans").fetchall())
