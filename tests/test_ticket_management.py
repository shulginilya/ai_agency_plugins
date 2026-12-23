#!/usr/bin/env python3
"""The shared ticket-management skill: built into developer and scrum-master only, scripts that refuse safely."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _helpers  # noqa: F401
from tools.apkit.build import build
from tools.apkit.model import SourceError, load_plugin
from tools.apkit.targets import load_targets

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins" / "_shared" / "skills" / "ticket-management"
SCRIPTS = SKILL / "scripts"
CREW = ("developer", "scrum-master", "qa", "code-reviewer")  # the crew plugins that carry ticket-management
NO_TICKETS = ("designer",)

sys.path.insert(0, str(SCRIPTS))
import board  # noqa: E402
import tickets  # noqa: E402


def run(*args, **kwargs):
    return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True,
                          check=False, **kwargs)


def write_plugin(root: Path, name: str, manifest_extra: dict, local_skill: str = "") -> Path:
    plugin = root / "plugins" / name
    plugin.mkdir(parents=True)
    manifest = {"name": name, "version": "0.1.0", "license": "MIT",
                "description": "Demo. Use when testing shared skills."}
    manifest.update(manifest_extra)
    (plugin / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    if local_skill:
        skill = plugin / "skills" / local_skill
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: %s\ndescription: x\n---\nBody.\n" % local_skill)
    return plugin


def write_shared(root: Path, name: str) -> None:
    skill = root / "plugins" / "_shared" / "skills" / name
    (skill / "scripts").mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: %s\ndescription: Shared.\n---\nShared body.\n" % name)
    (skill / "scripts" / "tool.py").write_text("print('hi')\n")


class SharedSkillLoadingTest(unittest.TestCase):
    def test_listed_shared_skill_is_loaded_from_the_shared_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_shared(root, "common")
            plugin = load_plugin(write_plugin(root, "demo", {"shared_skills": ["common"]}, "own"))
            self.assertEqual([s.name for s in plugin.skills], ["own", "common"])
            self.assertEqual(plugin.skills[1].path, (root / "plugins" / "_shared" / "skills" / "common").resolve())

    def test_unknown_shared_skill_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(SourceError, "not found"):
                load_plugin(write_plugin(root, "demo", {"shared_skills": ["missing"]}, "own"))

    def test_shared_skill_may_not_shadow_a_local_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_shared(root, "own")
            with self.assertRaisesRegex(SourceError, "clashes"):
                load_plugin(write_plugin(root, "demo", {"shared_skills": ["own"]}, "own"))

    def test_shared_skills_must_be_a_list_of_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(SourceError, "list of skill names"):
                load_plugin(write_plugin(Path(tmp), "demo", {"shared_skills": "common"}, "own"))


class CrewBundlesTest(unittest.TestCase):
    def test_every_crew_plugin_ships_ticket_management_with_its_scripts(self):
        target = {t.id: t for t in load_targets(ROOT / "targets")}["claude-code"]
        with tempfile.TemporaryDirectory() as tmp:
            for name in CREW:
                plugin = load_plugin(ROOT / "plugins" / name)
                self.assertIn("ticket-management", [s.name for s in plugin.skills], name)
                build(plugin, target, Path(tmp))
                bundle = Path(tmp) / "claude-code" / name / "skills" / "ticket-management"
                for script in ("tickets.py", "board.py"):
                    self.assertTrue((bundle / "scripts" / script).is_file(), "%s lacks %s" % (name, script))
                manifest = json.loads((Path(tmp) / "claude-code" / name / ".claude-plugin" / "plugin.json").read_text())
                self.assertNotIn("shared_skills", manifest, "source-only key must not reach the harness")

    def test_other_crew_plugins_do_not_manage_tickets(self):
        for name in NO_TICKETS:
            plugin = load_plugin(ROOT / "plugins" / name)
            self.assertNotIn("ticket-management", [s.name for s in plugin.skills], name)

    def test_only_crew_ships_board_setup_and_it_runs_from_the_bundle(self):
        target = {t.id: t for t in load_targets(ROOT / "targets")}["claude-code"]
        self.assertFalse((ROOT / "plugins" / "crew" / "skills" / "board-setup").exists(),
                         "board-setup lives in plugins/_shared/skills only")
        for name in sorted(p.name for p in (ROOT / "plugins").iterdir() if (p / "plugin.json").is_file()):
            skills = [s.name for s in load_plugin(ROOT / "plugins" / name).skills]
            self.assertEqual("board-setup" in skills, name == "crew", name)
        with tempfile.TemporaryDirectory() as tmp:
            build(load_plugin(ROOT / "plugins" / "crew"), target, Path(tmp))
            script = Path(tmp) / "claude-code" / "crew" / "skills" / "board-setup" / "scripts" / "create_board.py"
            result = run(script, "--title", "Demo", "--dry-run", env={**os.environ, "GH_REPO": "me/app"})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["title"], "Demo")

    def test_developer_has_no_board_script_of_its_own(self):
        scripts = ROOT / "plugins" / "_shared" / "skills" / "ship-change" / "scripts"
        self.assertTrue((scripts / "ship_check.py").is_file())
        self.assertFalse((scripts / "board.py").exists())


class PlanTest(unittest.TestCase):
    PLAN = {"issues": [
        {"key": "epic", "title": "Session timeline view", "body": "x", "labels": ["epic"]},
        {"key": "turns", "title": "Timeline of conversation turns", "parent": "epic"},
    ]}

    def test_valid_plan_keeps_order_and_parents(self):
        items = tickets.load_plan(self.PLAN)
        self.assertEqual([i["key"] for i in items], ["epic", "turns"])
        self.assertEqual(items[1]["parent"], "epic")

    def test_parent_must_come_first(self):
        plan = {"issues": list(reversed(self.PLAN["issues"]))}
        with self.assertRaisesRegex(tickets.InputError, "earlier issue"):
            tickets.load_plan(plan)

    def test_duplicate_keys_titles_and_unknown_fields_are_refused(self):
        for bad, pattern in (
            ({"issues": [{"key": "a", "title": "A"}, {"key": "a", "title": "B"}]}, "reuses key"),
            ({"issues": [{"key": "a", "title": "A"}, {"key": "b", "title": "A"}]}, "repeats the title"),
            ({"issues": [{"key": "a", "title": "A", "assignee": "me"}]}, "unknown keys"),
            ({"issues": []}, "at least one"),
        ):
            with self.assertRaisesRegex(tickets.InputError, pattern):
                tickets.load_plan(bad)

    def test_assignees_are_a_list_of_logins(self):
        items = tickets.load_plan({"issues": [{"key": "a", "title": "A", "assignees": ["@me"]}]})
        self.assertEqual(items[0]["assignees"], ["@me"])
        with self.assertRaisesRegex(tickets.InputError, "assignees"):
            tickets.load_plan({"issues": [{"key": "a", "title": "A", "assignees": "@me"}]})

    def test_create_passes_each_assignee_to_gh(self):
        with mock.patch.object(tickets, "gh", return_value="https://github.com/me/app/issues/9\n") as gh:
            made = tickets.create_issue("T", "B", ["bug"], ["@me", "pal"])
        self.assertEqual(made["number"], 9)
        args = gh.call_args[0]
        self.assertEqual([args[i + 1] for i, a in enumerate(args) if a == "--assignee"], ["@me", "pal"])

    def test_the_user_is_the_assignee_unless_someone_else_is_named(self):
        self.assertEqual(tickets.resolve_assignees(None), ["@me"])
        self.assertEqual(tickets.resolve_assignees([]), ["@me"])
        self.assertEqual(tickets.resolve_assignees(["pal"]), ["pal"])
        self.assertEqual(tickets.resolve_assignees(["none"]), [])
        self.assertEqual(tickets.resolve_assignees(None, "pal"), ["pal"])
        self.assertEqual(tickets.resolve_assignees(None, "None"), [])

    def test_create_assigns_the_user_by_default(self):
        for flags, expected in (([], ["@me"]), (["--assignee", "pal"], ["pal"]), (["--assignee", "none"], [])):
            with mock.patch.object(tickets, "gh", return_value="https://github.com/me/app/issues/9\n") as gh:
                self.assertEqual(tickets.main(["create", "--title", "T", "--body", "B", *flags]), 0)
            args = gh.call_args[0]
            self.assertEqual([args[i + 1] for i, a in enumerate(args) if a == "--assignee"], expected, flags)

    def test_batch_assigns_the_user_to_items_that_name_no_one(self):
        plan = {"issues": [{"key": "a", "title": "A"}, {"key": "b", "title": "B", "assignees": ["pal"]},
                           {"key": "c", "title": "C", "assignees": ["none"]}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            path.write_text(json.dumps(plan), encoding="utf-8")
            with mock.patch.object(tickets, "existing_titles", return_value={}), \
                 mock.patch.object(tickets, "create_issue", return_value={"number": 1}) as create:
                self.assertEqual(tickets.main(["batch", "--plan", str(path)]), 0)
        self.assertEqual([c[0][3] for c in create.call_args_list], [["@me"], ["pal"], []])

    def test_rerun_skips_titles_that_already_exist(self):
        actions = tickets.plan_actions(tickets.load_plan(self.PLAN), {"Session timeline view": 12})
        self.assertEqual([(a["action"], a["number"]) for a in actions], [("exists", 12), ("create", None)])


class MoveHoldTest(unittest.TestCase):
    """#301: move re-reads the card and sets its column again when a board workflow moves it away, but never
    pulls a card out of Done once its issue is closed (the 'Item closed' workflow)."""

    OPTIONS = [{"id": "o1", "name": "In progress"}, {"id": "o2", "name": "In review"},
               {"id": "o3", "name": "In approval"}, {"id": "o4", "name": "Done"}]

    def run_move(self, reads, status="In approval", attempts=3):
        """`reads`: the (column, issue state) each read of the card after the first lookup returns, in order."""
        proj = {"id": "P", "title": "AI projects board", "field": {"id": "F", "options": self.OPTIONS}}
        queue = list(reads)
        last = {"value": ("In review", "OPEN")}

        def node(repo, number):
            if queue:
                last["value"] = queue.pop(0)
            column, state = last["value"]
            return {"id": "I", "title": "t", "state": state, "projectItems": {"nodes": [
                {"id": "IT", "project": {"id": "P", "number": 1, "title": "AI projects board"},
                 "fieldValueByName": {"name": column}}]}}

        sets = []
        with mock.patch.object(board, "current_repo", return_value={"owner": "me", "name": "app"}), \
                mock.patch.object(board, "project", return_value=proj), \
                mock.patch.object(board, "issue_node", side_effect=node), \
                mock.patch.object(board, "graphql", side_effect=lambda q, **kw: sets.append(kw["o"]) or {}), \
                mock.patch.object(board.time, "sleep"):
            result = board.cmd_move(board.args_for("move", project=1, issue=294, status=status, attempts=attempts))
        return result, sets

    def test_a_card_moved_to_done_because_its_issue_closed_stays_in_done(self):
        # The #294 timeline: set In approval, the Captain merges, "Item closed" moves the card to Done.
        result, sets = self.run_move([("In review", "OPEN"), ("In approval", "OPEN"), ("Done", "CLOSED")])
        self.assertEqual(sets, ["o3"])  # no second update: it never pulls the card out of Done
        self.assertEqual(result["status"], "Done")
        self.assertTrue(result["closed_meanwhile"])

    def test_a_closed_issue_is_never_moved_back_even_before_its_card_reaches_done(self):
        result, sets = self.run_move([("In review", "OPEN"), ("In approval", "CLOSED"), ("In approval", "CLOSED"),
                                      ("In approval", "CLOSED")])
        self.assertEqual(sets, ["o3"])
        self.assertTrue(result.get("closed_meanwhile"))

    def test_an_issue_closing_between_attempts_gets_no_second_update(self):
        # #302 review: the PR-linked drag ends attempt 1, then the merge closes the issue before attempt 2.
        result, sets = self.run_move([("In review", "OPEN"), ("In progress", "OPEN"), ("Done", "CLOSED")],
                                     status="In review")
        self.assertEqual(sets, ["o2"])
        self.assertEqual((result["status"], result["closed_meanwhile"]), ("Done", True))

    def test_an_issue_already_closed_gets_no_update(self):
        for column in ("Done", "In review"):
            result, sets = self.run_move([(column, "CLOSED")])
            self.assertEqual(sets, [], column)
            self.assertEqual((result["status"], result["closed_meanwhile"]), (column, True))

    def test_a_column_created_before_the_issue_closed_is_still_reported(self):
        proj = {"id": "P", "title": "B", "field": {"id": "F", "options": self.OPTIONS}}
        grown = {"id": "P", "title": "B", "field": {"id": "F", "options": self.OPTIONS + [
            {"id": "o5", "name": "Ready for Merge"}]}}
        node = {"id": "I", "title": "t", "state": "CLOSED", "projectItems": {"nodes": [
            {"id": "IT", "project": {"id": "P", "number": 1, "title": "B"}, "fieldValueByName": {"name": "Done"}}]}}
        with mock.patch.object(board, "current_repo", return_value={"owner": "me", "name": "app"}), \
                mock.patch.object(board, "project", return_value=proj), \
                mock.patch.object(board, "add_column", return_value=grown), \
                mock.patch.object(board, "issue_node", return_value=node), \
                mock.patch.object(board, "graphql", return_value={}), mock.patch.object(board.time, "sleep"):
            result = board.cmd_move(board.parser_for().parse_args(
                ["move", "--project", "1", "--issue", "7", "--status", "Ready for Merge", "--create-column"]))
        self.assertTrue(result["closed_meanwhile"])
        self.assertTrue(result["column_created"])

    def test_a_card_moved_to_done_by_hand_while_its_issue_is_open_stays_in_done(self):
        result, sets = self.run_move([("In review", "OPEN"), ("In approval", "OPEN"), ("Done", "OPEN")])
        self.assertEqual(sets, ["o3"])
        self.assertEqual(result["status"], "Done")

    def test_a_card_a_workflow_drags_to_in_progress_is_set_back(self):
        # "Pull request linked to issue" drags the card to In progress: set it again, as before.
        result, sets = self.run_move([("In review", "OPEN"), ("In progress", "OPEN"),
                                      ("In review", "OPEN"), ("In review", "OPEN"), ("In review", "OPEN"),
                                      ("In review", "OPEN")], status="In review")
        self.assertEqual(sets, ["o2", "o2"])
        self.assertEqual((result["status"], result["attempts"]), ("In review", 2))
        self.assertFalse(result.get("closed_meanwhile"))

    def test_a_column_that_never_holds_still_fails(self):
        with self.assertRaises(board.BoardError) as failed:
            self.run_move([("In review", "OPEN")] + [("In progress", "OPEN")] * 20, status="In review")
        self.assertIn("did not hold", str(failed.exception))

    def test_moving_to_done_on_purpose_is_unchanged(self):
        result, sets = self.run_move([("In review", "OPEN"), ("Done", "CLOSED"), ("Done", "CLOSED"),
                                      ("Done", "CLOSED")], status="Done")
        self.assertEqual((sets, result["status"]), (["o4"], "Done"))
        self.assertFalse(result.get("closed_meanwhile"))

    def test_the_issue_lookup_reads_its_state(self):
        sent = {}

        def graphql(query, **kw):
            sent["q"] = query
            return {"repository": {"issue": {"id": "I", "state": "OPEN", "title": "t",
                                             "projectItems": {"nodes": []}}}}

        with mock.patch.object(board, "graphql", side_effect=graphql):
            board.issue_node({"owner": "me", "name": "app"}, 7)
        self.assertIn(" state ", " %s " % " ".join(sent["q"].split()))


class DeleteGuardTest(unittest.TestCase):
    def test_delete_needs_the_number_repeated(self):
        with self.assertRaises(tickets.InputError):
            tickets.check_delete(12, None)
        with self.assertRaises(tickets.InputError):
            tickets.check_delete(12, 13)
        tickets.check_delete(12, 12)

    def test_cli_refuses_before_touching_github(self):
        # With PATH emptied, any gh call would fail with exit 1; the guard must answer first.
        result = run(SCRIPTS / "tickets.py", "delete", "--issue", "5", env={**os.environ, "PATH": ""})
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("cannot be undone", result.stderr)

    def test_status_without_project_is_bad_input(self):
        result = run(SCRIPTS / "tickets.py", "create", "--title", "x", "--status", "Backlog")
        self.assertEqual(result.returncode, 2)


class LabelTest(unittest.TestCase):
    def test_missing_labels_are_created_and_existing_ones_left_alone(self):
        calls = []

        def fake_gh(*args):
            calls.append(args)
            if args[:1] == ("api",) and len(args) == 2 and args[1].endswith("/labels/QA%20testing"):
                raise board.BoardError("gh: Not Found (HTTP 404)")
            return "{}"

        with mock.patch.dict(os.environ, {"GH_REPO": "me/app"}), mock.patch.object(tickets, "gh", fake_gh):
            created = tickets.ensure_labels(["bug", "QA testing"])
        self.assertEqual(created, ["QA testing"])
        posts = [c for c in calls if "-X" in c]
        self.assertEqual(len(posts), 1)
        self.assertIn("name=QA testing", posts[0])
        self.assertTrue(any(c[1].endswith("/labels/bug") for c in calls if len(c) == 2))

    def test_other_errors_are_not_mistaken_for_a_missing_label(self):
        with mock.patch.dict(os.environ, {"GH_REPO": "me/app"}), \
             mock.patch.object(tickets, "gh", side_effect=board.BoardError("HTTP 401: Bad credentials")):
            with self.assertRaises(board.BoardError):
                tickets.ensure_labels(["QA testing"])


class BoardTest(unittest.TestCase):
    OPTIONS = [{"id": "1", "name": "Backlog"}, {"id": "2", "name": "In progress"},
               {"id": "3", "name": "In review"}, {"id": "4", "name": "Done"}]

    def test_where_lists_each_board_the_issue_is_on_with_its_column(self):
        node = {"title": "fix: login", "projectItems": {"nodes": [
            {"project": {"id": "P1", "number": 1, "title": "Crew"}, "fieldValueByName": {"name": "In progress"}},
            {"project": {"id": "P2", "number": 4, "title": "Roadmap"}, "fieldValueByName": None},
        ]}}
        with mock.patch.object(board, "current_repo", return_value={"owner": "me", "name": "app"}), \
             mock.patch.object(board, "issue_node", return_value=node) as fetched:
            result = board.cmd_where(board.args_for("where", issue=42))
        fetched.assert_called_once_with({"owner": "me", "name": "app"}, 42)
        self.assertEqual(result, {"issue": 42, "title": "fix: login", "boards": [
            {"number": 1, "title": "Crew", "status": "In progress"},
            {"number": 4, "title": "Roadmap", "status": None},
        ]})

    def test_branch_name_from_a_conventional_title(self):
        self.assertEqual(board.branch_name(21, "feat(crew): install every plugin, keep the crew"),
                         "21-feat-crew-install-every-plugin")

    def test_branch_name_without_a_type_prefix(self):
        self.assertEqual(board.branch_name(7, "Login button is Broken!"), "7-login-button-is-broken")

    def test_status_matches_case_insensitively_then_by_substring(self):
        self.assertEqual(board.match_option(self.OPTIONS, "in REVIEW")["id"], "3")
        self.assertEqual(board.match_option(self.OPTIONS, "review")["id"], "3")

    def test_unknown_or_ambiguous_status_is_an_input_error(self):
        with self.assertRaises(board.InputError):
            board.match_option(self.OPTIONS, "qa")
        with self.assertRaises(board.InputError):
            board.match_option(self.OPTIONS, "o")  # Backlog, In progress, Done

    def test_branch_with_explicit_title_needs_no_network(self):
        result = run(SCRIPTS / "board.py", "branch", "--issue", "3", "--title", "fix: flaky login test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["branch"], "3-fix-flaky-login-test")

    def test_gh_repo_names_the_repo_without_asking_gh(self):
        with mock.patch.dict(os.environ, {"GH_REPO": "me/notes-target"}), \
             mock.patch.object(board, "gh", side_effect=AssertionError("gh must not be called")):
            self.assertEqual(board.current_repo(), {"owner": "me", "name": "notes-target"})
        with mock.patch.dict(os.environ, {"GH_REPO": "github.com/me/x"}):
            self.assertEqual(board.current_repo(), {"owner": "me", "name": "x"})
        with mock.patch.dict(os.environ, {"GH_REPO": "nonsense"}):
            with self.assertRaises(board.InputError):
                board.current_repo()

    def test_a_new_column_goes_after_the_named_one_else_before_done_else_last(self):
        names = lambda opts: [o["name"] for o in opts]  # noqa: E731
        self.assertEqual(names(board.with_column(self.OPTIONS, "Ready for Merge", "In review")),
                         ["Backlog", "In progress", "In review", "Ready for Merge", "Done"])
        self.assertEqual(names(board.with_column(self.OPTIONS, "Ready for Merge", "QA")),
                         ["Backlog", "In progress", "In review", "Ready for Merge", "Done"])
        self.assertEqual(names(board.with_column(self.OPTIONS[:2], "Ready for Merge", "In review")),
                         ["Backlog", "In progress", "Ready for Merge"])

    def test_existing_columns_are_sent_back_with_their_ids(self):
        literal = board.options_literal(board.with_column(self.OPTIONS[:1], "Ready for Merge"))
        self.assertEqual(literal, '{id:"1",name:"Backlog",color:GRAY,description:""},'
                                  '{name:"Ready for Merge",color:GREEN,description:""}')

    def test_create_with_a_status_runs_the_real_move(self):
        proj = {"id": "P", "title": "Board", "field": {"id": "F", "options": self.OPTIONS}}
        with mock.patch.object(board, "current_repo", return_value={"owner": "me", "name": "app"}), \
             mock.patch.object(board, "project", return_value=proj), \
             mock.patch.object(board, "cmd_add", return_value={"board": "Board", "added": True}), \
             mock.patch.object(board, "issue_node", return_value={}), \
             mock.patch.object(board, "item_on", return_value={"id": "I", "fieldValueByName": {"name": "In review"}}), \
             mock.patch.object(board, "graphql", return_value={}), \
             mock.patch.object(board.time, "sleep"):
            placed = tickets.place_on_board(1, "In review", 9)
        self.assertEqual(placed["status"], "In review")

    def test_callers_get_every_move_option_with_its_default(self):
        args = board.args_for("move", project=1, issue=9, status="Done")
        self.assertEqual((args.project, args.issue, args.status), (1, 9, "Done"))
        self.assertFalse(args.create_column)
        self.assertEqual(args.after, "In review")

    def test_adding_a_column_fails_loudly_if_any_card_changed_column(self):
        before = [o for o in self.OPTIONS]
        after = before[:3] + [{"id": "9", "name": "Ready for Merge"}] + before[3:]
        projects = iter([{"id": "P", "title": "Board", "field": {"id": "F", "options": before}},
                         {"id": "P", "title": "Board", "field": {"id": "F", "options": after}}])
        cards = iter([{"a": "In review", "b": "Done"}, {"a": None, "b": "Done"}])
        with mock.patch.object(board, "project", lambda o, n: next(projects)), \
             mock.patch.object(board, "card_columns", lambda p: next(cards)), \
             mock.patch.object(board, "graphql", return_value={}) as gql:
            with self.assertRaises(board.BoardError) as caught:
                board.add_column("me", 1, "Ready for Merge", "In review")
        self.assertIn("1 card(s) changed column", str(caught.exception))
        self.assertIn('id:"3",name:"In review"', gql.call_args[0][0])

    def test_missing_gh_is_a_clean_failure(self):
        result = run(SCRIPTS / "board.py", "boards", env={**os.environ, "PATH": ""})
        self.assertEqual(result.returncode, 1)
        self.assertIn("gh is not installed", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
