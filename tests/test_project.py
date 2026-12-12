import io
import json
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import orderdesk as bot  # noqa: E402


class OrderDeskTests(unittest.TestCase):
    def setUp(self):
        self.menu = bot.menu_from(ROOT / "menu.json")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        bot.initialize(self.db)
        self.events = [
            json.loads(s)
            for s in (ROOT / "conversation.jsonl").read_text().splitlines()
        ]

    def test_replay_checkout_and_retry_delivery(self):
        for update in self.events:
            bot.process(self.db, update, self.menu, 900)
        self.assertEqual(
            self.db.execute("SELECT chat,cents FROM orders").fetchall(), [(42, 1180)]
        )
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM cart").fetchone()[0], 0)

        def fail(chat, text):
            raise ConnectionError()

        with self.assertRaises(ConnectionError):
            bot.deliver(self.db, fail)
        messages = []
        bot.deliver(self.db, lambda chat, text: messages.append((chat, text)))
        self.assertEqual(len(messages), 6)
        self.assertEqual(messages[-1][1], messages[-2][1])
        self.assertEqual(messages[-2][0], 900)
        bot.deliver(self.db, fail)

    def test_chat_isolation(self):
        bot.command(self.db, 1, "/add OAT 99", self.menu, None)
        self.assertIn("Limit", bot.command(self.db, 1, "/add OAT", self.menu, None))
        self.assertIn("empty", bot.command(self.db, 2, "/checkout", self.menu, None))
        self.assertIn("99 x", bot.command(self.db, 1, "/cart", self.menu, None))

    def test_polling_offsets_and_dispatch(self):
        class Finished(Exception):
            pass

        sent = []

        def transport(req, timeout):
            data = json.loads(req.data)
            if req.full_url.endswith("/getUpdates"):
                if data["offset"]:
                    self.assertEqual(data["offset"], 106)
                    raise Finished()
                result = self.events
            else:
                self.assertTrue(req.full_url.endswith("/sendMessage"))
                sent.append(data)
                result = {}
            return io.BytesIO(json.dumps({"ok": True, "result": result}).encode())

        with (
            patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "offline-test"}),
            patch.object(bot, "urlopen", transport),
            self.assertRaises(Finished),
        ):
            bot.run(self.db, self.menu, SimpleNamespace(replay=None, notify=None))
        self.assertEqual(len(sent), 5)
        self.assertIn("EUR 11.80", sent[-1]["text"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
