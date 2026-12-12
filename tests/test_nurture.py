from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import nurture as queue

BEFORE = "2026-01-08T11:59:59.999Z"
DUE = "2026-01-08T14:00:00+02:00"


class TestNurture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(subprocess.check_output(
            ["node", "scripts/run-demo-path.mjs", "--cold-json"], cwd=ROOT))
        cls.email = cls.payload["lead"]["email"]

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "queue.sqlite"

    def call(self, fn, *args):
        with queue.transaction(self.path) as db:
            return fn(db, *args)

    def test_restart_and_concurrent_replay(self):
        def intake(_):
            return self.call(queue.enqueue, self.payload)["created"]

        def worker(_):
            return self.call(queue.tick, DUE)["simulated"]

        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(intake, range(8))), 1)
            self.assertEqual(self.call(queue.tick, BEFORE)["simulated"], 0)
            self.assertEqual(sum(pool.map(worker, range(8))), 1)
        self.assertFalse(intake(None))
        state = self.call(queue.snapshot)
        self.assertEqual(state["jobs"][0]["status"], "simulated")
        self.assertEqual([r["recipient"] for r in state["inbox"]], [queue.INBOX])
        self.assertNotIn(self.email, json.dumps(state))

    def test_cancel_and_out_of_order_unsubscribe(self):
        self.call(queue.enqueue, self.payload)
        self.assertEqual(self.call(queue.stop, self.email.upper(), "reply", BEFORE)["cancelled"], 1)
        self.call(queue.stop, self.email, "unsubscribe", BEFORE)
        self.call(queue.stop, self.email, "reply", BEFORE)
        self.assertEqual(self.call(queue.enqueue, self.payload)["status"], "suppressed")
        other = deepcopy(self.payload)
        other["lead"]["email"] = "later@company.example"
        self.call(queue.stop, other["lead"]["email"], "unsubscribe", BEFORE)
        self.assertEqual(self.call(queue.enqueue, other)["status"], "suppressed")
        self.assertEqual(self.call(queue.tick, DUE)["simulated"], 0)
        state = self.call(queue.snapshot)
        self.assertEqual([r["status"] for r in state["jobs"]], ["cancelled"])
        self.assertEqual([r["reason"] for r in state["stops"]], ["unsubscribe"] * 2)

    def test_reject_real_contacts_live_mode_and_bad_time(self):
        for obj, key, value in [
            ("lead", "email", "someone@example.org"),
            ("delivery", "mode", "live"),
            ("delivery", "consent", False),
            ("delivery", "suggested_follow_up_at", BEFORE),
            ("delivery", "received_at", "2026-01-01T12:00:00"),
        ]:
            data = deepcopy(self.payload)
            data[obj][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.call(queue.enqueue, data)
        self.assertEqual(self.call(queue.snapshot)["jobs"], [])

    def test_crash_after_inbox_insert_rolls_back_for_retry(self):
        self.call(queue.enqueue, self.payload)
        with queue.transaction(self.path) as db:
            db.execute("""CREATE TRIGGER fail BEFORE UPDATE ON jobs
                BEGIN SELECT RAISE(ABORT, 'crash'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.call(queue.tick, DUE)
        state = self.call(queue.snapshot)
        self.assertEqual(state["inbox"], [])
        self.assertEqual(state["jobs"][0]["status"], "queued")
        with queue.transaction(self.path) as db:
            db.execute("DROP TRIGGER fail")
        self.assertEqual(self.call(queue.tick, DUE)["simulated"], 1)
