"""Tests for the nightly flow: what one bad candidate costs, and CI hand-off."""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from streakkeeper import __main__ as flow  # noqa: E402
from streakkeeper import rank, review  # noqa: E402
from streakkeeper.github import Repo, rotated_repos  # noqa: E402
from streakkeeper.scan import Candidate  # noqa: E402

REPO = Repo("me/demo", "https://github.com/me/demo.git")
SOURCE = "def add(x):\n    return x + 1\n\n\ndef sub(x):\n    return x - 1\n"
ADD = Candidate("m.py", 1, 2, "function", "add", "missing", None)
SUB = Candidate("m.py", 5, 6, "function", "sub", "missing", None)


class DocumentTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workdir = pathlib.Path(self._tmp.name)
        (self.workdir / "m.py").write_bytes(SOURCE.encode("utf-8"))
        patcher = mock.patch.object(flow.github, "commit_and_push")
        self.push = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)

    def _run(self, drafts, verdicts=None, dry_run=False) -> bool:
        verdicts = verdicts or [(True, "accurate")] * len(drafts)
        with mock.patch.object(flow.write, "draft", side_effect=drafts), mock.patch.object(
            flow.review, "check", side_effect=verdicts
        ), mock.patch("builtins.print"):
            return flow._document(REPO, self.workdir, [ADD, SUB], dry_run)

    def test_a_failed_draft_moves_on_to_the_next_place(self) -> None:
        done = self._run([RuntimeError("no JSON"), "Return x minus one."])

        self.assertTrue(done)
        self.push.assert_called_once()
        self.assertIn('"""Return x minus one."""', (self.workdir / "m.py").read_text())

    def test_a_rejected_draft_moves_on(self) -> None:
        done = self._run(["Probably adds.", "Return x minus one."], [(False, "hedged"), (True, "ok")])

        self.assertTrue(done)
        self.assertNotIn("Probably", (self.workdir / "m.py").read_text())

    def test_an_edit_that_changes_code_is_skipped_not_fatal(self) -> None:
        real_apply = flow.verify.apply
        calls = iter([lambda *_: SOURCE.replace("+ 1", "+ 2"), real_apply])

        with mock.patch.object(flow.verify, "apply", side_effect=lambda *a: next(calls)(*a)):
            done = self._run(["Return x plus one.", "Return x minus one."])

        self.assertTrue(done)
        self.assertIn("return x + 1", (self.workdir / "m.py").read_text())

    def test_nothing_usable_returns_false_and_commits_nothing(self) -> None:
        done = self._run([RuntimeError("a"), RuntimeError("b")])

        self.assertFalse(done)
        self.push.assert_not_called()
        self.assertEqual((self.workdir / "m.py").read_text(), SOURCE)

    def test_an_unreachable_reviewer_stops_the_night(self) -> None:
        with self.assertRaises(review.ReviewUnavailable):
            self._run(["Return x plus one."], [review.ReviewUnavailable("down")])
        self.push.assert_not_called()

    def test_windows_line_endings_are_kept(self) -> None:
        (self.workdir / "m.py").write_bytes(SOURCE.replace("\n", "\r\n").encode("utf-8"))

        self._run(["Return x plus one."])

        raw = (self.workdir / "m.py").read_bytes()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertIn(b'    """Return x plus one."""\r\n', raw)

    def test_dry_run_writes_nothing(self) -> None:
        done = self._run(["Return x plus one."], dry_run=True)

        self.assertTrue(done)
        self.push.assert_not_called()
        self.assertEqual((self.workdir / "m.py").read_text(), SOURCE)


class CiHandOffTest(unittest.TestCase):
    def _check(self, contributions: int, force: bool = False) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "out"
            with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(out)}), mock.patch.object(
                flow.github, "contributions_today", return_value=contributions
            ), mock.patch("builtins.print"):
                self.assertEqual(flow.check(force=force), 0)
            return out.read_text()

    def test_check_says_needed_when_the_day_is_empty(self) -> None:
        self.assertEqual(self._check(0), "needed=true\n")

    def test_check_says_not_needed_after_a_contribution(self) -> None:
        self.assertEqual(self._check(3), "needed=false\n")

    def test_force_is_always_needed(self) -> None:
        self.assertEqual(self._check(3, force=True), "needed=true\n")

    def test_a_bad_max_repos_is_a_clear_error(self) -> None:
        for raw in ("eight", "0"):
            with self.subTest(raw=raw), mock.patch.dict(os.environ, {"MAX_REPOS": raw}):
                with self.assertRaisesRegex(RuntimeError, "MAX_REPOS"):
                    flow._positive_int("MAX_REPOS", 8)


class RotationTest(unittest.TestCase):
    def test_rotation_ignores_the_order_github_returns(self) -> None:
        repos = [Repo(f"me/r{i}", "") for i in range(5)]
        day = date(2026, 12, 22)

        self.assertEqual(rotated_repos(repos, day), rotated_repos(list(reversed(repos)), day))


class RankPoolTest(unittest.TestCase):
    def test_only_the_front_of_the_list_reaches_the_model(self) -> None:
        many = [Candidate("m.py", i, i, "function", f"f{i}", "missing", None) for i in range(1, 200)]
        seen = {}

        def fake_chat(prompt: str) -> str:
            seen["prompt"] = prompt
            return '{"order": [3, 1]}'

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rank.ollama, "chat", fake_chat):
            (pathlib.Path(tmp) / "m.py").write_text("x = 1\n")
            result = rank.top_candidates(many, pathlib.Path(tmp), limit=5)

        self.assertEqual([c.name for c in result[:2]], ["f4", "f2"])
        self.assertIn(f"[{rank.MAX_RANKED - 1}]", seen["prompt"])
        self.assertNotIn(f"[{rank.MAX_RANKED}]", seen["prompt"])


if __name__ == "__main__":
    unittest.main()
