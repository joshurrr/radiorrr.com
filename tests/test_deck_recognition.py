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
            result = {"first": {"brand": "Denon DJ", "model": "SC LIVE 4", "category": "controller", "clear": True, "evidence": "chassis"},
                      "second": {"brand": "DENON", "model": "SC-Live4", "category": "controller", "clear": True, "evidence": "layout"}}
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
            "first": {"brand": "Example", "model": "X-100", "clear": True},
            "second": {"brand": "Example", "model": "X-200", "clear": True}})}]}]}
        with patch.object(module, "urlopen") as post:
            post.return_value.__enter__.return_value.read.return_value = json.dumps(response)
            self.assertIsNone(module.identify([b"one", b"two"], "fixture-key")[0])

    def test_headphones_category_and_mixed_category_disagree(self):
        def response(second_category):
            return {"status": "completed", "output": [{"content": [{"type": "output_text", "text": json.dumps({
                "first": {"brand": "Sony", "model": "MDR-7506", "category": "headphones", "clear": True},
                "second": {"brand": "Sony", "model": "MDR-7506", "category": second_category, "clear": True}})}]}]}
        with patch.object(module, "urlopen") as post:
            post.return_value.__enter__.return_value.read.return_value = json.dumps(response("headphones"))
            deck, _ = module.identify([b"one", b"two"], "fixture-key")
            self.assertEqual(deck["category"], "headphones")
            post.return_value.__enter__.return_value.read.return_value = json.dumps(response("controller"))
            self.assertIsNone(module.identify([b"one", b"two"], "fixture-key")[0])
