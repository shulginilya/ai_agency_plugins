#!/usr/bin/env python3
"""Smoke tests for the scripts the code-reviewer plugin ships."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN.parent / "_shared" / "skills" / "pr-review" / "scripts"
ROUNDS = PLUGIN.parent / "_shared" / "skills" / "review-rounds" / "scripts"
REPORT = SCRIPTS / "review_report.py"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROUNDS))
import pr_scope  # noqa: E402
import review_report  # noqa: E402


def finding(severity, failure="empty list -> IndexError", **extra):
    return dict({"severity": severity, "file": "src/a.py", "line": 12, "claim": "drops the error",
                 "why": "the caller assumes a value", "failure": failure, "fix": "guard the empty case"}, **extra)


def findings(*items, passes=("correctness", "tests")):
    return {"pr": 43, "ticket": "#42", "commit": "abc1234", "passes": list(passes), "findings": list(items)}


def run_report(data, *args):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "findings.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return subprocess.run([sys.executable, str(REPORT), str(path), *args], capture_output=True, text=True,
                              check=False)


class VerdictTest(unittest.TestCase):
    def test_any_blocker_or_major_requests_changes(self):
        for severity in ("blocker", "major"):
            result = review_report.judge(review_report.load(findings(finding("minor"), finding(severity))))
            self.assertEqual(result["verdict"], "request-changes", severity)
            self.assertEqual(result["move_to"], "In progress")
            self.assertEqual(result["findings"][0]["severity"], severity, "most severe first")

    def test_no_move_names_no_card_move_except_on_a_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "findings.json"
            for found, more, code in ((finding("minor"), (), 0), (finding("major"), (), 1),
                                      (finding("minor"), ("--round", "4"), 3)):
                with self.subTest(code=code):
                    path.write_text(json.dumps(findings(found)), encoding="utf-8")
                    result = subprocess.run([sys.executable, str(REPORT), str(path), "--no-move", *more],
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
                    text = result.stdout.decode("utf-8")
                    self.assertEqual(result.returncode, code)
                    self.assertEqual("Moving the ticket" in text, code == 3)
                    self.assertEqual("once both verdicts are in" in text, code != 3)
                    self.assertIn("code-review:verdict", text)

    def test_minor_and_nit_approve_into_qa(self):
        result = review_report.judge(review_report.load(findings(finding("minor"), finding("nit", failure=""))))
        self.assertEqual(result["verdict"], "approve")
        self.assertEqual(result["move_to"], "QA")
        text = review_report.render(result)
        self.assertIn("Moving the ticket to **QA**", text)
        self.assertNotIn("In approval", text)

    def test_no_label_changes_where_a_verdict_moves_the_ticket(self):
        """#323: In approval and the skip_approval label are gone; an approve always goes to QA."""
        self.assertEqual(review_report.move_to("approve"), "QA")
        self.assertEqual(review_report.move_to("request-changes"), "In progress")
        self.assertEqual(review_report.move_to("stop"), "Ready")
        self.assertEqual(json.loads(run_report(findings(), "--json").stdout)["move_to"], "QA")
        refused = run_report(findings(), "--skip-approval")
        self.assertNotEqual(refused.returncode, 0)

    def test_no_findings_is_an_approve(self):
        self.assertEqual(review_report.judge(review_report.load(findings()))["verdict"], "approve")

    def test_a_finding_without_a_failure_scenario_is_refused(self):
        with self.assertRaisesRegex(review_report.ReportError, "hunch"):
            review_report.load(findings(finding("major", failure="  ")))

    def test_correctness_and_tests_passes_are_required(self):
        with self.assertRaisesRegex(review_report.ReportError, "tests"):
            review_report.load(findings(passes=("correctness", "security")))
        with self.assertRaisesRegex(review_report.ReportError, "unknown pass"):
            review_report.load(findings(passes=("correctness", "tests", "vibes")))

    def test_body_ends_with_the_marker_for_the_reviewed_commit(self):
        result = run_report(findings(finding("blocker")), "--commit", "def5678")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("REQUEST CHANGES", result.stdout)
        self.assertIn("Failure: empty list -> IndexError", result.stdout)
        marker = review_report.verdict_of(result.stdout)
        self.assertEqual(marker, {"verdict": "request-changes", "pr": "43", "commit": "def5678", "round": "1"})

    def test_exit_codes(self):
        self.assertEqual(run_report(findings()).returncode, 0)
        self.assertEqual(run_report({"findings": []}).returncode, 2)
        self.assertEqual(run_report(findings(finding("minor")), "--round", "4").returncode, 3)
        self.assertEqual(run_report(findings(), "--round", "0").returncode, 2)


class StopTest(unittest.TestCase):
    def judge(self, *items, rnd, **extra):
        return review_report.judge(review_report.load(dict(findings(*items), round=rnd, **extra)))

    def test_rounds_one_to_three_keep_the_usual_verdicts(self):
        for rnd in (1, 2, 3):
            self.assertEqual(self.judge(finding("major"), rnd=rnd)["verdict"], "request-changes")
            self.assertEqual(self.judge(finding("minor"), rnd=rnd)["verdict"], "approve")

    def test_round_four_with_any_blocker_major_or_minor_left_stops_into_ready(self):
        self.assertEqual(review_report.MAX_ROUNDS, 4)
        for severity in ("blocker", "major", "minor"):
            for rnd in (4, 5):
                result = self.judge(finding(severity), rnd=rnd, captain="octocat")
                self.assertEqual(result["verdict"], "stop", (severity, rnd))
                self.assertEqual(result["move_to"], "Ready")

    def test_round_four_with_only_nits_or_nothing_still_approves(self):
        self.assertEqual(self.judge(rnd=4)["verdict"], "approve")
        self.assertEqual(self.judge(finding("nit", failure=""), rnd=4)["verdict"], "approve")

    def test_a_stop_moves_to_ready(self):
        self.assertEqual(self.judge(finding("minor"), rnd=4)["move_to"], "Ready")

    def test_stop_body_opens_with_the_captain_mention_and_a_summary(self):
        done = run_report(findings(finding("major"), finding("minor"), finding("nit", failure="")),
                          "--round", "4", "--captain", "@octocat", "--commit", "def5678")
        self.assertEqual(done.returncode, 3, done.stderr)
        self.assertTrue(done.stdout.startswith("@octocat **Review stopped after 4 rounds**: 1 major, 1 minor "
                                               "still open"), done.stdout)
        self.assertIn("Code review: **STOP**", done.stdout)
        self.assertIn("**Ready**", done.stdout)
        self.assertEqual(review_report.verdict_of(done.stdout),
                         {"verdict": "stop", "pr": "43", "commit": "def5678", "round": "4"})

    def test_bad_round_or_captain_is_refused(self):
        for bad in (0, "3", True):
            with self.assertRaisesRegex(review_report.ReportError, "round"):
                review_report.load(dict(findings(), round=bad))
        with self.assertRaisesRegex(review_report.ReportError, "login"):
            review_report.load(dict(findings(), captain="a b"))


class ScopeTest(unittest.TestCase):
    def test_an_approve_moves_every_ticket_to_qa_whatever_its_labels(self):
        """#323: no In approval column and no skip_approval label."""
        for labels in ([], ["bug"], ["skip_approval"]):
            self.assertEqual(pr_scope.move_to("approve", labels), "QA", labels)
        self.assertEqual(pr_scope.move_to("request-changes"), "In progress")
        self.assertEqual(pr_scope.move_to("stop"), "Ready")
        self.assertNotIn("In approval", pr_scope.__doc__)

    MARK = "Code review: **APPROVE**\n<!-- code-review:verdict verdict=%s pr=43 commit=%s -->"

    def review(self, verdict, commit, at):
        return {"body": self.MARK % (verdict, commit), "submitted_at": at, "url": "u"}

    def test_no_verdict_yet_means_review(self):
        plain = {"body": "LGTM", "submitted_at": "2026-10-01T00:00:00Z"}
        self.assertEqual(pr_scope.decide("abc1234ffff", [plain])["action"], "review")

    def test_same_head_is_up_to_date_and_a_new_head_is_a_re_review(self):
        reviews = [self.review("request-changes", "1111111", "2026-10-01T00:00:00Z"),
                   self.review("approve", "abc1234", "2026-10-02T00:00:00Z")]
        self.assertEqual(pr_scope.decide("abc1234ffff", reviews)["action"], "up-to-date")
        decided = pr_scope.decide("9999999aaaa", reviews)
        self.assertEqual(decided["action"], "re-review")
        self.assertEqual(decided["last"]["verdict"], "approve", "the newest verdict counts")

    def test_the_round_counts_verdicts_since_the_last_stop(self):
        self.assertEqual(pr_scope.decide("abc", [])["round"], 1)
        reviews = [self.review("request-changes", "1111111", "2026-10-01T00:00:00Z"),
                   self.review("request-changes", "2222222", "2026-10-02T00:00:00Z")]
        self.assertEqual(pr_scope.decide("3333333", reviews)["round"], 3)
        reviews.append(self.review("stop", "3333333", "2026-10-03T00:00:00Z"))
        self.assertEqual(pr_scope.decide("4444444", reviews)["round"], 1, "a stop starts the count again")
        reviews.append(self.review("request-changes", "4444444", "2026-10-04T00:00:00Z"))
        self.assertEqual(pr_scope.decide("5555555", list(reversed(reviews)))["round"], 2, "order of input")
        self.assertIsNone(pr_scope.decide("4444444ff", reviews)["round"], "up-to-date has no round")

    def test_an_approve_ends_the_loop_so_a_review_after_a_qa_reject_is_round_one(self):
        reviews = [self.review("request-changes", "1111111", "2026-10-01T00:00:00Z"),
                   self.review("approve", "2222222", "2026-10-02T00:00:00Z")]
        self.assertEqual(pr_scope.decide("3333333", reviews)["round"], 1)
        reviews.append(self.review("request-changes", "3333333", "2026-10-03T00:00:00Z"))
        self.assertEqual(pr_scope.decide("4444444", reviews)["round"], 2)

    def test_each_reviewer_counts_only_its_own_verdicts(self):
        ts = {"body": "<!-- typescript-review:verdict verdict=request-changes commit=1111111 round=1 -->",
              "submitted_at": "2026-10-01T00:00:00Z", "url": "t"}
        general = self.review("request-changes", "2222222", "2026-10-02T00:00:00Z")
        self.assertEqual(pr_scope.decide("2222222", [ts, general])["action"], "up-to-date")
        self.assertEqual(pr_scope.decide("3333333", [ts, general])["round"], 2, "the TypeScript verdict is not counted")
        mine = pr_scope.decide("2222222", [ts, general], marker="typescript-review")
        self.assertEqual((mine["action"], mine["round"]), ("re-review", 2))
        self.assertEqual(pr_scope.decide("1111111ff", [ts], marker="typescript-review")["action"], "up-to-date")
        self.assertEqual(pr_scope.decide("abc", [general], marker="typescript-review")["action"], "review")

    def test_the_marker_option_reaches_the_decision(self):
        ts = {"body": "<!-- typescript-review:verdict verdict=approve commit=1111111 round=1 -->",
              "submitted_at": "2026-10-01T00:00:00Z", "url": "t"}
        pr = {"url": "u", "title": "t", "state": "open", "head": "1111111aaaa", "head_ref": "1-x", "base": "main",
              "files": [], "reviews": [ts], "tickets": [], "captain": "cap"}
        with mock.patch.object(pr_scope, "current_repo", return_value="acme/app"), \
                mock.patch.object(pr_scope, "fetch", return_value=pr), \
                mock.patch.object(pr_scope, "default_branch", return_value="main"):
            for args, action in ((["--marker", "typescript-review"], "up-to-date"), ([], "review")):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(pr_scope.main(["--pr", "1", "--json"] + args), 0)
                self.assertEqual(json.loads(out.getvalue())["action"], action, args)

    def test_an_unknown_marker_is_refused(self):
        with self.assertRaises(SystemExit) as caught, redirect_stderr(io.StringIO()):
            pr_scope.main(["--pr", "1", "--marker", "other"])
        self.assertEqual(caught.exception.code, 2)

    def test_the_review_command_runs_the_shared_scope(self):
        body = (PLUGIN / "commands" / "review.md").read_text(encoding="utf-8")
        self.assertIn("{{PLUGIN_ROOT}}/skills/review-rounds/scripts/pr_scope.py --pr", body)
        self.assertNotIn("skills/pr-review/scripts/pr_scope.py", body)
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertIn("review-rounds", manifest["shared_skills"])

    def test_the_captain_is_the_first_assignee_else_the_owner(self):
        self.assertEqual(pr_scope.captain_of(["alice", "bob"], "acme/app"), "alice")
        self.assertEqual(pr_scope.captain_of([], "acme/app"), "acme")

    def test_closed_pr_has_nothing_to_review(self):
        self.assertEqual(pr_scope.decide("abc", [], state="merged")["action"], "closed")

    def test_pages_are_decoded_even_when_a_patch_holds_brackets(self):
        out = '[{"patch": "a][b"}]\n[{"patch": "c"}]'
        self.assertEqual([p["patch"] for p in pr_scope.concat_pages(out)], ["a][b", "c"])
        self.assertEqual(pr_scope.concat_pages(""), [])


if __name__ == "__main__":
    unittest.main()


class BaseBranchTest(unittest.TestCase):
    """A PR that does not target the default branch is never reviewed (a merge would land in a dead branch)."""

    def test_a_base_that_is_not_the_default_is_a_problem_naming_both(self):
        problem = pr_scope.base_problem("feat/33-code-style", "main")
        self.assertIn("base is not main", problem)
        self.assertIn("feat/33-code-style", problem)

    def test_the_default_base_is_fine(self):
        self.assertIsNone(pr_scope.base_problem("main", "main"))

    def run_main(self, base, *args):
        import contextlib
        import io
        from unittest import mock
        pr = {"url": "u", "title": "t", "state": "open", "head": "abc1234", "head_ref": "134-x", "base": base,
              "files": [], "reviews": [], "tickets": [], "captain": "me"}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(pr_scope, "current_repo", return_value="acme/app"), \
                mock.patch.object(pr_scope, "default_branch", return_value="main"), \
                mock.patch.object(pr_scope, "fetch", return_value=pr), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pr_scope.main(["--pr", "38", *args])
        return code, out.getvalue(), err.getvalue()

    def test_main_exits_non_zero_and_prints_no_action_for_a_stacked_pr(self):
        for extra in ([], ["--json"]):
            code, out, err = self.run_main("feat/33-code-style", *extra)
            self.assertEqual(code, 3)
            self.assertIn("base is not main", err)
            self.assertEqual(out, "", "nothing on stdout that reads as a go-ahead")

    def test_main_still_scopes_a_pr_into_the_default_branch(self):
        code, out, _ = self.run_main("main")
        self.assertEqual(code, 0)
        self.assertIn("review", out)

    def test_the_review_command_and_skill_stop_on_exit_3_without_posting_or_moving_a_card(self):
        command = (PLUGIN / "commands" / "review.md").read_text(encoding="utf-8")
        skill = (PLUGIN.parent / "_shared" / "skills" / "pr-review" / "SKILL.md").read_text(encoding="utf-8")
        for text in (command, skill):
            self.assertIn("base is not <default>", text)
        self.assertIn("Exit 3", command)
        self.assertIn("post no review and move no card", command)
        self.assertIn("exits 3", skill)
        self.assertIn("leave every card where it is", skill)
