"""Your code review in the console: the branch's diff, draft comments, and submitting a review.

    uv run python -m unittest tests/test_code_review.py
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from hive import store
from hive.agents import AgentManager
from hive.main import TOKEN, create_app
from tests.fakes.claude import FakeClient
from tests.fakes.openai import fake_openai_transport

import lead_review  # noqa: E402  (the team's tools, on the path via the server)
import tasklib  # noqa: E402

HEADERS = {"x-token": TOKEN}


class CodeReviewTest(unittest.TestCase):

    def test_the_review_shows_the_branchs_diff_against_its_base(self):
        client = self._a_console()
        self._a_task_with_code("ready-for-review")

        review = client.get("/api/tasks/TASK-001/review", headers=HEADERS).json()

        self.assertEqual([(f["path"], f["additions"], f["deletions"]) for f in review["files"]], [("app.py", 1, 1)])
        self.assertEqual(review["range"], "main...feature-total")

    def test_hide_whitespace_drops_indentation_only_changes(self):
        client = self._a_console()
        self._a_task_with_code("ready-for-review")
        project = self._root / "shop"
        (project / "app.py").write_text("def total():\n        return 2\n")    # re-indented only
        (project / "notes.txt").write_text("a  b\n")
        _git(project, "add", ".")
        _git(project, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "TASK-001: indent")

        plain = client.get("/api/tasks/TASK-001/review", headers=HEADERS).json()
        hidden = client.get("/api/tasks/TASK-001/review?ws=true", headers=HEADERS).json()

        self.assertEqual(sorted(f["path"] for f in plain["files"]), ["app.py", "notes.txt"])
        self.assertEqual([(f["path"], f["additions"]) for f in hidden["files"]], [("app.py", 1), ("notes.txt", 1)])
        self.assertTrue(hidden["whitespace"])

    def test_commit_by_commit(self):
        client = self._a_console()
        self._a_task_with_code("ready-for-review")
        project = self._root / "shop"
        (project / "tax.py").write_text("RATE = 14\n")
        _git(project, "add", ".")
        _git(project, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "TASK-001: add the tax rate")

        review = client.get("/api/tasks/TASK-001/review", headers=HEADERS).json()
        self.assertEqual([c["subject"] for c in review["commits"]], ["TASK-001: change the total", "TASK-001: add the tax rate"])
        second = review["commits"][1]
        one = client.get(f"/api/tasks/TASK-001/review?mode=commit&commit={second['short']}", headers=HEADERS).json()

        self.assertEqual(one["mode"], "commit")
        self.assertEqual([f["path"] for f in one["files"]], ["tax.py"])
        self.assertEqual(one["rev"], second["sha"])
        self.assertIn("add the tax rate", one["describes"])
        self.assertEqual(client.get("/api/tasks/TASK-001/review?mode=commit&commit=deadbee", headers=HEADERS).status_code, 409)

    def test_a_comment_on_several_lines_and_resolving_it(self):
        client = self._a_console()
        task = self._a_task_with_code("ready-for-review")
        client.post("/api/tasks/TASK-001/review/comments", json={
            "body": "Use the helper:\n```suggestion\n    return helper()\n```", "file": "app.py", "start_line": 1, "line": 2,
            "code": "def total():\n    return 2"}, headers=HEADERS)
        client.post("/api/tasks/TASK-001/review/submit", json={"verdict": "changes"}, headers=HEADERS)

        self.assertIn("1. `app.py:1-2`", task.read_text())
        self.assertIn("```suggestion", task.read_text())
        got = client.post("/api/tasks/TASK-001/review/resolve", json={"task": "TASK-001", "round": 1, "number": 1}, headers=HEADERS)
        self.assertEqual(got.status_code, 200, got.text)
        comment = client.get("/api/tasks/TASK-001/review", headers=HEADERS).json()["rounds"][0]["comments"][0]
        self.assertEqual((comment["start_line"], comment["line"], comment["resolved"]), (1, 2, True))
        client.post("/api/tasks/TASK-001/review/resolve", json={"task": "TASK-001", "round": 1, "number": 1, "resolved": False}, headers=HEADERS)
        self.assertFalse(client.get("/api/tasks/TASK-001/review", headers=HEADERS).json()["rounds"][0]["comments"][0]["resolved"])
        self.assertEqual(client.post("/api/tasks/TASK-001/review/resolve", json={"task": "TASK-001", "round": 9, "number": 1},
                                     headers=HEADERS).status_code, 409)

    def test_a_comment_stays_a_draft_until_the_review_is_submitted(self):
        client = self._a_console()
        self._a_task_with_code("ready-for-review")

        client.post("/api/tasks/TASK-001/review/comments", json={"body": "Name it total.", "file": "app.py", "line": 2}, headers=HEADERS)

        review = client.get("/api/tasks/TASK-001/review", headers=HEADERS).json()
        self.assertEqual(([c["body"] for c in review["pending"]], review["rounds"]), (["Name it total."], []))

    def test_approving_records_a_round_and_leaves_the_task_with_the_reviewer(self):
        client = self._a_console()
        task = self._a_task_with_code("ready-for-review")

        response = client.post("/api/tasks/TASK-001/review/submit", json={"verdict": "approve"}, headers=HEADERS)

        self.assertEqual(response.json()["verdict"], "approve")
        self.assertIn("status: ready-for-review", task.read_text())

    def test_changes_cannot_be_requested_while_the_reviewer_is_reviewing(self):
        client = self._a_console()
        self._a_task_with_code("in-review")
        client.post("/api/tasks/TASK-001/review/comments", json={"body": "Name it total."}, headers=HEADERS)

        response = client.post("/api/tasks/TASK-001/review/submit", json={"verdict": "changes"}, headers=HEADERS)

        self.assertEqual(response.status_code, 409)
        self.assertIn("the reviewer is reviewing it", response.json()["detail"])

    # ---- helpers ----------------------------------------------------------------------

    def _a_console(self) -> TestClient:
        self._root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self._root)
        tasks = self._root / "tasks"
        (tasks / ".inbox").mkdir(parents=True)
        for module, name, value in ((tasklib, "TASKS", tasks), (lead_review, "REVIEWS", tasks / "reviews"),
                                    (store, "SETTINGS", self._root / "settings.json")):
            self.addCleanup(setattr, module, name, getattr(module, name))
            setattr(module, name, value)
        client = TestClient(create_app(AgentManager(claude_client_factory=FakeClient, http_transport=fake_openai_transport([]))),
                            base_url="http://127.0.0.1:8420")
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def _a_task_with_code(self, status: str) -> Path:
        project = self._root / "shop"
        project.mkdir()
        _git(project, "init", "-q", "-b", "main")
        (project / "app.py").write_text("def total():\n    return 1\n")
        _git(project, "add", ".")
        _git(project, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "init")
        _git(project, "checkout", "-q", "-b", "feature-total")
        (project / "app.py").write_text("def total():\n    return 2\n")
        _git(project, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qam", "TASK-001: change the total")
        task = tasklib.TASKS / "TASK-001-total.md"
        task.write_text(f"---\nid: TASK-001\ntitle: Total\nstatus: {status}\nproject: {project}\nbase: main\n"
                        f"branch: feature-total\nfrom_commit: abc\ndev: dev-2\nreviewer: reviewer\n---\n\n## Dev Log\n")
        return task


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True).stdout


if __name__ == "__main__":
    unittest.main()
