#!/usr/bin/env python3
"""The crew's review rules, kept by the TypeScript reviewer itself: rounds and the round-4 stop,
the move each verdict names, the shared scope with its own verdicts, and the review command's crew steps."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN.parent / "_shared" / "skills" / "typescript-review" / "scripts"
ROUNDS = PLUGIN.parent / "_shared" / "skills" / "review-rounds" / "scripts"
COMMAND = PLUGIN / "commands" / "review.md"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROUNDS))
import pr_scope  # noqa: E402
import review_report  # noqa: E402


def finding(severity, **extra):
    f = {"severity": severity, "pass": "correctness", "file": "src/a.ts", "line": 3, "claim": "c",
         "failure": "" if severity == "nit" else "input x gives y"}
    f.update(extra)
    return f


def data(*findings, **extra):
    d = {"target": "PR #7", "commit": "abc1234", "passes": ["types", "correctness", "tests"], "findings": list(findings)}
    d.update(extra)
    return d


def judged(*findings, **extra):
    return review_report.judge(review_report.load(data(*findings, **extra)))


class RoundTest(unittest.TestCase):
    def test_round_four_with_anything_but_nits_left_stops(self):
        for severity in ("blocker", "major", "minor"):
            self.assertEqual(judged(finding(severity), round=4)["verdict"], "stop", severity)
        self.assertEqual(judged(finding("minor"), round=5)["verdict"], "stop")

    def test_before_round_four_the_usual_rules_hold(self):
        self.assertEqual(judged(finding("major"), round=3)["verdict"], "request-changes")
        self.assertEqual(judged(finding("minor"), round=3)["verdict"], "approve")
        self.assertEqual(judged(finding("major"))["verdict"], "request-changes", "no round is round 1")

    def test_round_four_with_only_nits_approves(self):
        self.assertEqual(judged(finding("nit"), round=4)["verdict"], "approve")
        self.assertEqual(judged(round=4)["verdict"], "approve")

    def test_a_bad_round_or_captain_is_refused(self):
        for bad in (0, -1, "2", True, 1.5):
            with self.assertRaises(review_report.ReportError, msg=repr(bad)):
                review_report.load(data(round=bad))
        with self.assertRaises(review_report.ReportError):
            review_report.load(data(captain="a b"))

    def test_a_stop_opens_with_the_captain_and_what_is_open(self):
        body = review_report.render(judged(finding("major"), finding("minor"), finding("nit"), round=4, captain="cap"))
        self.assertTrue(body.startswith("@cap **Review stopped after 4 rounds**: 1 major, 1 minor still open"), body)
        self.assertIn("**STOP**", body)
        self.assertIn("Moving the ticket to **Ready**", body)


class MoveTest(unittest.TestCase):
    def test_each_verdict_names_its_column(self):
        self.assertIn("Moving the ticket to **QA**", review_report.render(judged(round=1)))
        self.assertNotIn("In approval", review_report.render(judged(round=1)))
        self.assertIn("Moving the ticket to **In progress**", review_report.render(judged(finding("major"), round=1)))
        self.assertIn("Moving the ticket to **Ready**", review_report.render(judged(finding("minor"), round=4)))

    def test_the_verdicts_move_to_qa_in_progress_and_ready(self):
        """#323: In approval and the skip_approval label are gone."""
        self.assertEqual(judged(round=1)["move_to"], "QA")
        self.assertEqual(judged(finding("major"))["move_to"], "In progress")
        self.assertEqual(judged(finding("minor"), round=4)["move_to"], "Ready")

    def test_no_move_names_no_move_except_a_stop(self):
        for result in (judged(round=1), judged(finding("major"), round=2)):
            body = review_report.render(dict(result, no_move=True))
            self.assertNotIn("Moving the ticket", body)
            self.assertIn("the stricter one counts", body)
        stop = review_report.render(dict(judged(finding("minor"), round=4), no_move=True))
        self.assertIn("Moving the ticket to **Ready**", stop)

    def test_a_local_review_names_no_move(self):
        result = review_report.judge(review_report.load(data()))
        self.assertTrue(result["local"])
        self.assertNotIn("Moving the ticket", review_report.render(result))


class MarkerTest(unittest.TestCase):
    def test_the_marker_carries_verdict_commit_and_round(self):
        body = review_report.render(judged(finding("major"), round=2))
        self.assertEqual(review_report.verdict_of(body),
                         {"verdict": "request-changes", "commit": "abc1234", "round": "2"})

    def test_the_shared_scope_reads_the_typescript_verdicts_back_as_rounds(self):
        reviews = [{"body": review_report.render(judged(finding("major"), round=r, commit=c)),
                    "submitted_at": "2026-10-0%dT00:00:00Z" % r} for r, c in ((1, "1111111"), (2, "2222222"))]
        decided = pr_scope.decide("3333333", reviews, marker="typescript-review")
        self.assertEqual((decided["action"], decided["round"]), ("re-review", 3))
        reviews.append({"body": review_report.render(judged(finding("minor"), round=3, commit="3333333")),
                        "submitted_at": "2026-10-03T00:00:00Z"})
        self.assertEqual(pr_scope.decide("4444444", reviews, marker="typescript-review")["round"], 1,
                         "an approve ends the loop")
        reviews.append({"body": review_report.render(judged(finding("minor"), round=4, commit="4444444")),
                        "submitted_at": "2026-10-04T00:00:00Z"})
        self.assertEqual(pr_scope.decide("5555555", reviews, marker="typescript-review")["round"], 1,
                         "a stop ends the loop")
        self.assertEqual(pr_scope.decide("5555555", reviews)["action"], "review", "the general reviewer's count is its own")


class CliTest(unittest.TestCase):
    def run_report(self, payload, *args):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "f.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            out, err = io.StringIO(), io.StringIO()
            env = dict(os.environ, TS_REVIEW_SAVE_DIR=os.path.join(tmp, "saved"))
            done = subprocess.run([sys.executable, str(SCRIPTS / "review_report.py"), path, *args],
                                  capture_output=True, text=True, env=env)
            saved = sorted(os.listdir(os.path.join(tmp, "saved"))) if os.path.isdir(os.path.join(tmp, "saved")) else []
            return done.returncode, done.stdout, done.stderr, saved

    def test_round_four_with_a_minor_exits_three_and_is_saved(self):
        code, out, err, saved = self.run_report(data(finding("minor")), "--round", "4", "--captain", "@cap")
        self.assertEqual(code, 3, err)
        self.assertTrue(out.startswith("@cap "), out)
        self.assertEqual(len(saved), 1, "a stop keeps its open findings like a request for changes")

    def test_the_flags_reach_the_verdict(self):
        code, out, _, _ = self.run_report(data(), "--round", "1")
        self.assertEqual(code, 0)
        self.assertIn("Moving the ticket to **QA**", out)
        self.assertEqual(self.run_report(data(), "--skip-approval")[0], 2, "the flag is gone")
        code, out, _, _ = self.run_report(data(finding("major")), "--no-move", "--round", "2")
        self.assertEqual(code, 1)
        self.assertNotIn("Moving the ticket", out)
        self.assertIn("round=2", out)

    def test_a_bad_flag_value_is_input_error(self):
        self.assertEqual(self.run_report(data(), "--round", "0")[0], 2)
        self.assertEqual(self.run_report(data(), "--captain", "not a login")[0], 2)


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.body = " ".join(COMMAND.read_text(encoding="utf-8").split())

    def test_a_posted_pr_review_is_scoped_by_the_shared_scope_first(self):
        scope = "python {{PLUGIN_ROOT}}/skills/review-rounds/scripts/pr_scope.py --pr <N> --marker typescript-review"
        self.assertIn(scope, self.body)
        self.assertLess(self.body.index(scope), self.body.index("gh pr checkout <N>"))
        self.assertIn("Exit 3", self.body)
        self.assertIn("up-to-date", self.body)

    def test_the_report_gets_the_round_and_captain_and_the_cards_move(self):
        self.assertIn("--round <R> --captain <LOGIN>", self.body)
        self.assertNotIn("--skip-approval", self.body)
        self.assertNotIn("In approval", self.body)
        for status in ('--status "Ready" --create-column --after "Backlog"', '--status "In progress"',
                       '--status "QA" --create-column --after "In review"'):
            self.assertIn("{{PLUGIN_ROOT}}/skills/ticket-management/scripts/board.py move --project <B> --issue <I> " + status,
                          self.body)
        self.assertIn("--no-move", self.body)
        self.assertNotIn("never move a board card", self.body)
        stop = self.body[self.body.index('--status "Ready"'):self.body.index("- request changes:")]
        self.assertIn("carry on with steps 7 and 8", stop, "a stop still checks the repository and returns to the branch")
        self.assertNotIn("Then stop", stop)

    def test_the_plugin_says_it_moves_cards_and_borrows_what_it_runs(self):
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["crew"]["moves_cards"])
        self.assertIn("--post", manifest["crew"]["steps"]["review"])
        self.assertTrue({"review-rounds", "ticket-management"} <= set(manifest["shared_skills"]))


if __name__ == "__main__":
    unittest.main()
