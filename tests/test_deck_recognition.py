import unittest
from unittest.mock import Mock, patch
from concurrent.futures import Future
from backend.deck_recognition import DeckRecognition, valid_deck


class DeckTests(unittest.TestCase):
    def setUp(self):
        self.rec = DeckRecognition()
        self.rec.host = self.rec.model = "fixture"
        self.rec.overrides = {}
        self.rec.worker = Mock()
        self.process = Mock()
        self.process.poll.return_value = None
        self.deck = {"brand": "Example", "model": "X-100", "source": "vision"}

    def poll(self, digest, key="a"):
        task = Future()
        task.set_result((digest, self.deck))
        self.rec.worker.submit.return_value = task
        self.rec.next_check = 0
        return self.rec.lookup(key, self.process, "playlist")

    def test_agreement_and_handoff(self):
        self.assertIsNone(self.poll(1))
        self.assertIsNone(self.poll(1))
        self.assertIsNone(self.poll(2))
        self.assertEqual(self.poll(3), self.deck)
        self.assertIsNone(self.poll(4, "b"))

    def test_pending_result_after_switch(self):
        self.assertIsNone(self.poll(1))
        self.assertIsNone(self.poll(2, "b"))
        self.assertIsNone(self.poll(3, "b"))

    def test_unreadable_and_manual(self):
        self.assertIsNone(valid_deck(self.deck, "vision"))
        self.rec.overrides["a"] = self.deck
        self.assertEqual(self.poll(1)["source"], "manual")
        self.rec.worker.submit.assert_not_called()

