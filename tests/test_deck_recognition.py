import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from backend import deck_recognition as module


class DeckTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.mode = self.data / "deck-mode"
        self.mode.write_text("auto")
        self.process = Mock()
        self.process.poll.return_value = None
        self.deck = {"brand": "Example", "model": "X-100", "source": "vision"}
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "fixture-key"}, clear=True))
        self.capture = self.enterContext(patch.object(module, "capture", side_effect=[b"a", b"b"] * 4))
        self.identify = self.enterContext(patch.object(module, "identify", return_value=(self.deck, {"input_tokens": 1000, "output_tokens": 100})))
        self.sleep = self.enterContext(patch.object(module.time, "sleep"))
        self.clock = self.enterContext(patch.object(module.time, "time", return_value=1000000))
        self.restart()

    def restart(self):
        self.rec = module.DeckRecognition(self.data)
        self.addCleanup(self.rec.worker.shutdown)

    def scan(self, key="a"):
        self.rec.next_check = {}
        self.rec.lookup(key, self.process, "playlist")
        jobs = list(self.rec.pending.values())
        if jobs:
            jobs[-1].result(timeout=3)
        return self.rec.lookup(key, self.process, "playlist")

    def test_permanent_match_offline_and_manual(self):
        self.assertEqual(self.scan(), self.deck)
        self.mode.write_text("off")
        self.clock.return_value += 9999999
        self.restart()
        self.assertEqual(self.scan(), self.deck)
        self.rec.overrides["a"] = self.deck
        self.assertEqual(self.scan()["source"], "manual")
        self.rec.overrides["a"] = None
        self.assertIsNone(self.scan())
        self.assertIsNone(self.scan("b"))
        self.assertEqual(self.identify.call_count, 1)

    def test_global_and_failure_cooldown_across_restart(self):
        self.identify.side_effect = [(None, {}), (self.deck, {}), (self.deck, {})]
        self.assertIsNone(self.scan())
        self.restart()
        self.clock.return_value += 1799
        self.scan("b")
        self.assertEqual(self.identify.call_count, 1)
        self.clock.return_value += 1
        self.scan("b")
        self.assertEqual(self.identify.call_count, 2)
        self.clock.return_value = 1000000 + 604799
        self.assertIsNone(self.scan())
        self.clock.return_value += 1
        self.assertEqual(self.scan(), self.deck)

    def test_trial(self):
        self.mode.write_text("once")
        self.assertEqual(self.scan(), self.deck)
        self.assertEqual(self.mode.read_text().strip(), "off")
        self.clock.return_value += 1801
        self.scan("b")
        self.assertEqual(self.identify.call_count, 1)

    def test_handoff(self):
        def switch(_):
            self.process.poll.return_value = 1
            self.rec.lookup("b", self.process, "new")
        self.sleep.side_effect = switch
        self.assertIsNone(self.scan())
        self.identify.assert_not_called()

    def test_station_poll_does_not_cancel_selected_browser_relay(self):
        self.capture.side_effect = [b"manual-a", b"manual-b", b"station-a", b"station-b"]
        selected = Mock()
        selected.poll.return_value = None
        station = Mock()
        station.poll.return_value = None
        self.rec.lookup("selected", selected, "manual-playlist")
        selected_future = self.rec.pending[("selected", "manual-playlist")]
        self.rec.lookup("station", station, "station-playlist")
        selected_future.result(timeout=3)
        remaining = self.rec.pending.get(("station", "station-playlist"))
        if remaining:
            remaining.result(timeout=3)
        self.assertEqual(self.identify.call_args_list[0].args[0], (b"manual-a", b"manual-b"))

    def test_clicked_dj_adds_headphones_to_legacy_controller_record(self):
        saved = {"brand": "Denon DJ", "model": "SC LIVE 4", "source": "vision", "category": "controller"}
        db = module.sqlite3.connect(self.data / "deck.sqlite")
        try:
            db.execute("CREATE TABLE scans (dj TEXT PRIMARY KEY, started REAL, result TEXT)")
            db.execute("INSERT INTO scans VALUES (?,?,?)", ("a", 1000000, json.dumps(saved)))
            db.commit()
        finally:
            db.close()
        self.clock.return_value = 10000000
        self.identify.return_value = ({"brand": "Sony", "model": "MDR-7506", "source": "vision", "category": "headphones"},
                                      {"input_tokens": 800, "output_tokens": 120})
        manual_playlist = "/tmp/radiorouter-manual/tiktok-a/index.m3u8"
        self.rec.lookup("a", self.process, manual_playlist)
        self.rec.pending[("a", manual_playlist)].result(timeout=3)
        result = self.rec.lookup("a", self.process, manual_playlist)
        self.assertEqual(result["model"], "SC LIVE 4")
        self.assertEqual(result["headphones"]["model"], "MDR-7506")
        self.assertTrue(result["headphones_checked"])

    def test_station_relay_supplements_legacy_record_without_hiding_controller(self):
        saved = {"brand": "Denon DJ", "model": "SC LIVE 4", "source": "vision"}
        db = module.sqlite3.connect(self.data / "deck.sqlite")
        try:
            db.execute("CREATE TABLE scans (dj TEXT PRIMARY KEY, started REAL, result TEXT)")
            db.execute("INSERT INTO scans VALUES (?,?,?)", ("a", 1000000, json.dumps(saved)))
            db.commit()
        finally:
            db.close()
        self.clock.return_value = 10000000
        self.identify.return_value = (None, {"input_tokens": 800, "output_tokens": 120})
        self.rec.lookup("a", self.process, "station-playlist")
        self.rec.pending[("a", "station-playlist")].result(timeout=3)
        result = self.rec.lookup("a", self.process, "station-playlist")
        self.assertEqual(result["model"], "SC LIVE 4")
        self.assertTrue(result["headphones_checked"])
        self.assertEqual(self.identify.call_count, 1)

    def test_disagreement(self):
        self.identify.side_effect = [self.deck, dict(self.deck, model="X-200")]
        self.assertIsNone(self.scan())
        self.assertEqual(self.identify.call_count, 1)

    def test_duplicate_frames(self):
        self.capture.side_effect = [b"a", b"a"]
        self.assertIsNone(self.scan())
        self.identify.assert_not_called()

    def test_unconfigured(self):
        self.mode.write_text("off")
        self.scan()
        self.capture.assert_not_called()


class RequestTests(unittest.TestCase):
    def test_responses_payload_and_structured_validation(self):
        with patch.object(module, "urlopen") as post:
            result = {"first": {"controller": {"brand": "Denon DJ", "model": "SC LIVE 4", "clear": True, "evidence": "chassis"}, "headphones": {"brand": "", "model": "", "clear": False, "evidence": "not visible"}},
                      "second": {"controller": {"brand": "DENON", "model": "SC-Live4", "clear": True, "evidence": "layout"}, "headphones": {"brand": "", "model": "", "clear": False, "evidence": "not visible"}}}
            post.return_value.__enter__.return_value.read.return_value = json.dumps({
                "status": "completed", "output": [{"content": [{"type": "output_text", "text": json.dumps(result)}]}],
                "usage": {"input_tokens": 1000, "output_tokens": 100}})
            deck, usage = module.identify([b"one", b"two"], "fixture-key")
            self.assertEqual(deck["model"], "SC LIVE 4")
            self.assertEqual(usage["input_tokens"], 1000)
            data = json.loads(post.call_args.args[0].data)
            self.assertEqual(data["model"], "gpt-5.4-mini")
            self.assertFalse(data["store"])
            self.assertEqual(sum(p["type"] == "input_image" for p in data["input"][0]["content"]), 2)
            self.assertTrue(post.call_args.args[0].full_url.endswith("/v1/responses"))
            self.assertEqual(post.call_args.args[0].get_header("Authorization"), "Bearer fixture-key")

    def test_different_models_disagree(self):
        response = {"status": "completed", "output": [{"content": [{"type": "output_text", "text": json.dumps({
            "first": {"controller": {"brand": "Example", "model": "X-100", "clear": True}, "headphones": {"brand": "", "model": "", "clear": False}},
            "second": {"controller": {"brand": "Example", "model": "X-200", "clear": True}, "headphones": {"brand": "", "model": "", "clear": False}}})}]}]}
        with patch.object(module, "urlopen") as post:
            post.return_value.__enter__.return_value.read.return_value = json.dumps(response)
            self.assertIsNone(module.identify([b"one", b"two"], "fixture-key")[0])

    def test_headphones_category_and_mixed_category_disagree(self):
        def response(second_category):
            return {"status": "completed", "output": [{"content": [{"type": "output_text", "text": json.dumps({
                "first": {"controller": {"brand": "", "model": "", "clear": False}, "headphones": {"brand": "Sony", "model": "MDR-7506", "clear": True}},
                "second": {"controller": {"brand": "", "model": "", "clear": False}, "headphones": {"brand": "Sony", "model": "MDR-7506", "clear": True}}})}]}]}
        with patch.object(module, "urlopen") as post:
            post.return_value.__enter__.return_value.read.return_value = json.dumps(response("headphones"))
            deck, _ = module.identify([b"one", b"two"], "fixture-key")
            self.assertEqual(deck["category"], "headphones")
            mixed = response("headphones")
            result = json.loads(mixed["output"][0]["content"][0]["text"])
            result["second"]["headphones"]["model"] = "MDR-7506A"
            mixed["output"][0]["content"][0]["text"] = json.dumps(result)
            post.return_value.__enter__.return_value.read.return_value = json.dumps(mixed)
            self.assertIsNone(module.identify([b"one", b"two"], "fixture-key")[0])

    def test_controller_and_headphones_both_preserved(self):
        item = lambda brand, model, clear=True: {"brand": brand, "model": model, "clear": clear, "evidence": "visible details"}
        result = {"first": {"controller": item("Denon DJ", "SC LIVE 4"), "headphones": item("Sony", "MDR-7506")},
                  "second": {"controller": item("Denon", "SC-Live4"), "headphones": item("Sony", "MDR 7506")}}
        with patch.object(module, "urlopen") as post:
            post.return_value.__enter__.return_value.read.return_value = json.dumps({
                "status": "completed", "output": [{"content": [{"type": "output_text", "text": json.dumps(result)}]}]})
            deck, _ = module.identify([b"one", b"two"], "fixture-key")
            self.assertEqual(deck["model"], "SC LIVE 4")
            self.assertEqual(deck["headphones"]["model"], "MDR-7506")
