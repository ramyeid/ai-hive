"""What keeps the console fast over a real network: compressed answers, a long chat sent from its end, quick lookups.

    uv run python -m unittest tests/test_speed.py
"""
import gzip
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from hive import store
from hive.agents import AgentManager
from hive.main import TOKEN, create_app
from tests.fakes.claude import FakeClient
from tests.fakes.openai import fake_openai_transport

HEADERS = {"x-token": TOKEN}
sys.path.insert(0, str(store.KIT / "team" / "tools"))
import tasklib  # noqa: E402


class SpeedTest(unittest.TestCase):

    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        for target, attr, value in ((store, "SESSIONS", tmp / "sessions"), (store, "INDEX", tmp / "sessions" / "index.json"),
                                    (tasklib, "TASKS", tmp / "tasks")):
            original = getattr(target, attr)
            setattr(target, attr, value)
            self.addCleanup(setattr, target, attr, original)
        (tmp / "tasks").mkdir()
        self.tmp = tmp
        app = create_app(AgentManager(claude_client_factory=FakeClient, http_transport=fake_openai_transport()))
        self.client = TestClient(app, base_url="http://127.0.0.1:8420")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def long_chat(self, n: int) -> str:
        sid = store.new_session("dev")
        for i in range(n):
            store.append_event(sid, {"kind": "text", "ts": "2026-12-14T10:00:00", "text": f"message {i}"})
        return sid

    def test_answers_are_compressed_but_live_events_are_not(self):
        sid = self.long_chat(200)
        got = self.client.get(f"/api/sessions/{sid}", headers={**HEADERS, "accept-encoding": "gzip"})
        self.assertEqual(got.headers.get("content-encoding"), "gzip")
        self.assertEqual(len(got.json()["events"]), 200)          # the client unzips it as a browser does
        small = self.client.get("/api/activity?limit=1", headers={**HEADERS, "accept-encoding": "gzip"})
        self.assertNotIn("content-encoding", small.headers)       # too small to be worth it
        page = self.client.get("/static/app.js", headers={"accept-encoding": "gzip"})
        self.assertEqual(page.headers.get("content-encoding"), "gzip")
        from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES
        self.assertIn("text/event-stream", DEFAULT_EXCLUDED_CONTENT_TYPES)   # the live feed streams as it comes

    def test_a_long_chat_can_be_fetched_from_its_end(self):
        sid = self.long_chat(50)
        got = self.client.get(f"/api/sessions/{sid}?tail=10", headers=HEADERS).json()
        self.assertEqual([e["text"] for e in got["events"]], [f"message {i}" for i in range(40, 50)])
        self.assertEqual((got["offset"], got["count"]), (40, 50))
        whole = self.client.get(f"/api/sessions/{sid}", headers=HEADERS).json()
        self.assertEqual((len(whole["events"]), whole["offset"], whole["count"]), (50, 0, 50))
        more = self.client.get(f"/api/sessions/{sid}?tail=500", headers=HEADERS).json()
        self.assertEqual((len(more["events"]), more["offset"]), (50, 0))

    def test_finance_is_sent_as_plain_json(self):
        got = self.client.get("/api/finance", headers=HEADERS)
        self.assertEqual(got.headers["content-type"], "application/json")
        self.assertEqual(got.json(), {"lines": []})

    def test_a_task_is_found_by_its_id_alone(self):
        for name in ("TASK-1-a.md", "TASK-10-b.md", "TASK-100-c.md"):
            (tasklib.TASKS / name).write_text("---\nid: x\n---\n")
        self.assertEqual(tasklib.find_task("TASK-1").name, "TASK-1-a.md")
        self.assertEqual(tasklib.find_task("TASK-10").name, "TASK-10-b.md")
        self.assertIsNone(tasklib.find_task("TASK-2"))
        self.assertIsNone(tasklib.find_task("TASK-1*"))           # not a pattern
        self.assertEqual([p.name for p in tasklib.task_files()], ["TASK-1-a.md", "TASK-10-b.md", "TASK-100-c.md"])


if __name__ == "__main__":
    unittest.main()
