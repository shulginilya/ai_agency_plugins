#!/usr/bin/env python3
"""The same promises against a real, throwaway Postgres (#231).

Runs when AI_AGENCY_MEMORY_TEST_URI names a Postgres server and a login that may
create databases, and psycopg is importable; otherwise every test is reported as
skipped. Each test gets a database of its own, dropped afterwards. With
AI_AGENCY_MEMORY_TEST_REQUIRED set, as in the CI database job, a skip is a failure.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit, urlunsplit

from helpers import PLUGIN, FakeStore, isolated_env
from test_audit import Frozen
import memconfig
import memimport
import memory
import records
import setup_db
import store as store_module

SERVER_URI = os.environ.get("AI_AGENCY_MEMORY_TEST_URI")
REQUIRED = bool(os.environ.get("AI_AGENCY_MEMORY_TEST_REQUIRED"))
EVERY = [{}]  # one empty clause: every memory, whoever may see it


def why_not():
    if not SERVER_URI:
        return "AI_AGENCY_MEMORY_TEST_URI is not set"
    try:
        import psycopg  # noqa: F401
    except ImportError:
        return "psycopg is not installed"
    return None


REASON = why_not()


class PreconditionTests(unittest.TestCase):
    def test_the_database_tests_are_not_silently_skipped_where_required(self):
        if REQUIRED:
            self.assertIsNone(REASON)


@contextlib.contextmanager
def silent_hosts(count):
    """Listeners that take a connection and never say a word, as a firewall that drops packets looks."""
    import socket
    sockets = []
    for _ in range(count):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        sockets.append(listener)
    try:
        yield ",".join("127.0.0.1:%d" % s.getsockname()[1] for s in sockets)
    finally:
        for listener in sockets:
            listener.close()


def _with_database(uri, name):
    parts = urlsplit(uri)
    return urlunsplit((parts.scheme, parts.netloc, "/" + name, parts.query, ""))


@unittest.skipIf(REASON is not None, "database tests skipped: %s" % REASON)
class PostgresTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.name = "agent_memory_test_" + secrets.token_hex(4)
        self.admin = psycopg.connect(SERVER_URI, autocommit=True)
        self.addCleanup(self.admin.close)
        self.admin.execute("CREATE DATABASE %s" % self.name)
        self.addCleanup(lambda: self.admin.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % self.name))
        self.uri = _with_database(SERVER_URI, self.name)
        self.store = store_module.PostgresStore(self.uri)
        self.addCleanup(self.store.close)
        self.assertTrue(self.store.ensure_indexes())
        self.raw = psycopg.connect(self.uri, autocommit=True)
        self.addCleanup(self.raw.close)
        self.mine = memory.Memory(self.store, "github.com/o/mine")
        self.other = memory.Memory(self.store, "github.com/o/other")

    def sql(self, statement, *params):
        self.raw.execute(statement, params)

    def row(self, memory_id):
        return self.store.get(EVERY, memory_id)

    def rows(self):
        return sorted(self.store.everything(EVERY), key=lambda d: d["_id"])

    def test_the_tables_and_indexes_are_created_once(self):
        self.assertFalse(self.store.ensure_indexes())
        self.store.check()

    def test_a_partly_made_schema_is_completed(self):
        self.sql("DROP INDEX memories_search")
        self.sql("DROP TABLE memory_events")
        self.assertTrue(self.store.ensure_indexes())
        self.assertFalse(self.store.ensure_indexes())

    def test_save_search_read_delete(self):
        a = self.mine.remember(title="Deploy window", body="Fridays are frozen.", tags=["release"])
        b = self.mine.remember(title="Other", body="The deploy script needs VPN.")
        self.assertEqual([d["_id"] for d in self.mine.recall("deploy")], [a["_id"], b["_id"]])  # title ranks first
        self.assertEqual([d["_id"] for d in self.mine.recall("release")], [a["_id"]])
        self.assertEqual([d["_id"] for d in self.mine.recall("frozen")], [a["_id"]])
        self.assertEqual(self.mine.recall("zebra"), [])
        for odd in ('"', "-deploy", "--", '-"x"', "$ne", "{}", "a & b", "x | y", "!z", "(", "':*", "\\", "the"):
            with self.subTest(query=odd):
                self.mine.recall(odd)  # operators and braces are plain words, never an error
        self.assertEqual({d["_id"] for d in self.mine.recall("-deploy")}, {a["_id"], b["_id"]})
        self.assertEqual({d["_id"] for d in self.mine.recall("zebra deploy")}, {a["_id"], b["_id"]})  # any word
        self.assertEqual({d["_id"] for d in self.mine.recall("deploys")}, {a["_id"], b["_id"]})  # stemmed
        self.assertNotIn("score", self.mine.recall("deploy")[0])
        got = self.mine.get(a["_id"])
        self.assertEqual(got["body"], "Fridays are frozen.")
        records.result_json(memory=records.full(got))  # dates read back serialise
        self.assertIsNotNone(self.store.get(records.visible("github.com/o/mine", None), a["_id"])["usedAt"])
        self.assertEqual(self.mine.count(), 2)
        self.assertIn(a["_id"], self.mine.index())
        self.mine.forget(a["_id"])
        self.assertEqual(self.mine.count(), 1)
        with self.assertRaises(memory.NotFound):
            self.mine.get(a["_id"])

    def test_search_ranks_title_then_tags_then_body(self):
        body = self.mine.remember(title="One", body="kestrel")
        tags = self.mine.remember(title="Two", body="x", tags=["kestrel"])
        title = self.mine.remember(title="Kestrel", body="x")
        self.assertEqual([d["_id"] for d in self.mine.recall("kestrel")], [title["_id"], tags["_id"], body["_id"]])

    def test_a_memory_reads_back_as_it_was_saved(self):
        saved = self.mine.remember(title="Ünïcode 漢字", body="line one\nline two", tags=["a", "b"],
                                   agent="developer", session="s1")
        self.assertEqual(self.row(saved["_id"]), dict(saved))
        self.assertEqual(self.row(saved["_id"])["confirmedAt"].utcoffset(), dt.timedelta(0))

    def test_the_newest_and_the_pinned_come_first(self):
        first = self.mine.remember(title="first", body="x")
        second = self.mine.remember(title="second", body="x")
        # two saves can land in the same millisecond, the precision kept, so the older one is dated back
        self.sql("UPDATE memories SET confirmed_at = %s WHERE id = %s",
                 second["confirmedAt"] - dt.timedelta(minutes=1), first["_id"])
        self.assertEqual([d["_id"] for d in self.mine.recall("")], [second["_id"], first["_id"]])
        self.sql("UPDATE memories SET pinned = true WHERE id = %s", first["_id"])
        self.assertEqual(self.mine.recall("")[0]["_id"], first["_id"])

    def test_an_export_imports_back_exactly_and_never_over_an_existing_id(self):
        own = self.mine.remember(title="Own", body="ünïcode 漢字", tags=["t"], agent="developer", session="s1")
        wide = self.other.remember(title="Crew", body="x")
        self.other.share(wide["_id"], 1, "crew", approved=True)
        self.mine.get(own["_id"], agent="developer")  # sets usedAt
        before = self.rows()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "m.json"
            target.write_text(records.export_json("github.com/o/mine", self.mine.export("developer")),
                              encoding="utf-8")
            docs, _ = memimport.read(target)
        self.sql("DELETE FROM memories")
        done = self.mine.import_memories(docs, approved_crew=True)
        self.assertEqual(len(done["add"]), 2)
        self.assertEqual(self.rows(), before)
        self.assertIsNone(self.mine.warning)
        self.assertEqual(self.store.existing([own["_id"], "0" * 16]), {own["_id"]})
        self.assertEqual(self.store.existing([]), set())
        self.assertFalse(self.store.add(dict(own, title="changed")))
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.mine.history(own["_id"], agent="developer")[0]["action"], "import")

    def test_projects_do_not_see_each_other(self):
        doc = self.mine.remember(title="Private fact", body="only here")
        self.assertEqual(self.other.recall("private"), [])
        self.assertEqual(self.other.recall(""), [])
        self.assertEqual(self.other.count(), 0)
        self.assertNotIn(doc["_id"], self.other.index())
        for action in (self.other.get, self.other.forget):
            with self.assertRaises(memory.NotFound):
                action(doc["_id"])
        self.assertEqual(self.mine.count(), 1)

    def test_a_role_sees_its_own_memories_and_search_covers_project_and_crew(self):
        own = self.mine.remember(title="Deploy notes", body="deploy deploy", agent="developer")
        shared = self.mine.remember(title="Window", body="The deploy window is Monday.")
        wide = self.other.remember(title="Deploy rule", body="Never deploy on Friday.")
        self.other.share(wide["_id"], 1, "crew", approved=True)
        everything = {own["_id"], shared["_id"], wide["_id"]}
        for query in ("deploy", ""):
            with self.subTest(query=query):
                self.assertEqual({d["_id"] for d in self.mine.recall(query, agent="developer")}, everything)
                for agent in ("qa", None):
                    self.assertEqual({d["_id"] for d in self.mine.recall(query, agent=agent)},
                                     everything - {own["_id"]})
                self.assertEqual([d["_id"] for d in self.other.recall(query, agent="developer")], [wide["_id"]])
                self.assertEqual(len(self.mine.recall(query, agent="developer", limit=2)), 2)
        self.assertNotIn("score", self.mine.recall("deploy")[0])
        self.assertEqual((self.mine.count(), self.other.count()), (2, 1))
        for action in (self.mine.get, self.mine.forget):
            with self.assertRaises(memory.NotFound):
                action(own["_id"], agent="qa")
        self.assertEqual(self.other.get(wide["_id"])["origin"], "github.com/o/other")

    def test_a_memory_is_updated_shared_and_forgotten_with_its_history(self):
        unrelated = self.mine.remember(title="Unrelated", body="stays out of the other one's history")
        doc = self.mine.remember(title="Seed", body="42", agent="developer", session="s1")
        changed = self.mine.update(doc["_id"], 1, body="43", agent="developer")
        self.assertEqual((changed["body"], changed["version"]), ("43", 2))
        with self.assertRaises(memory.StaleVersion):
            self.mine.update(doc["_id"], 1, body="44", agent="developer")
        shared = self.mine.share(doc["_id"], 2, "crew", agent="developer", approved=True)
        self.assertEqual((shared["scope"], shared["origin"], shared["version"]), ("crew", "github.com/o/mine", 3))
        records.result_json(memory=records.full(self.other.get(doc["_id"])))
        self.other.forget(doc["_id"], approved=True)
        with self.assertRaises(memory.NotFound):
            self.mine.get(doc["_id"])
        self.assertEqual([e["action"] for e in self.mine.history(doc["_id"], agent="developer")],
                         ["forget", "share", "update", "remember"])
        self.assertEqual([e["action"] for e in self.mine.history(doc["_id"])], ["forget", "share"])
        self.assertEqual([e["action"] for e in self.other.history()], ["forget", "share"])
        shared_event = self.mine.history(doc["_id"])[1]
        self.assertEqual(shared_event["fromScope"], "agent")
        self.assertNotIn("fromScope", self.mine.history(doc["_id"])[0])
        records.result_json(events=[records.event_view(e) for e in self.mine.history()])
        self.assertEqual([e["memory"] for e in self.mine.history(unrelated["_id"])], [unrelated["_id"]])
        self.assertEqual(len(self.mine.history(limit=1)), 1)

    def test_of_many_updates_from_one_version_exactly_one_succeeds(self):
        doc = self.mine.remember(title="Seed", body="0")
        start = threading.Barrier(8)
        outcomes = []

        def write(number):
            with contextlib.closing(store_module.PostgresStore(self.uri)) as store:
                service = memory.Memory(store, "github.com/o/mine")
                start.wait(timeout=30)
                try:
                    service.update(doc["_id"], 1, body=str(number))
                    outcomes.append("won")
                except memory.StaleVersion as exc:
                    outcomes.append("stale at 2" if "at version 2 now" in str(exc) else str(exc))

        writers = [threading.Thread(target=write, args=(n,)) for n in range(1, 9)]
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join(timeout=60)
        self.assertEqual(sorted(outcomes), ["stale at 2"] * 7 + ["won"])
        self.assertEqual(self.mine.get(doc["_id"])["version"], 2)
        self.assertEqual([e["action"] for e in self.mine.history()], ["update", "remember"])

    def test_an_export_reads_every_visible_memory_and_no_other(self):
        own = {self.mine.remember(title="Own %d" % n, body="x")["_id"] for n in range(60)}
        role = self.mine.remember(title="Developer", body="x", agent="developer")["_id"]
        wide = self.other.remember(title="Crew", body="x")
        self.other.share(wide["_id"], 1, "crew", approved=True)
        self.other.remember(title="Elsewhere", body="x")
        self.assertEqual({d["_id"] for d in self.mine.export()}, own | {wide["_id"]})
        self.assertEqual({d["_id"] for d in self.mine.export("developer")}, own | {wide["_id"], role})
        records.result_json(memories=[records.full(d) for d in self.mine.export()])

    def test_search_puts_the_better_match_first_whichever_group_it_is_in(self):
        weak = self.other.remember(title="Notes", body="one passing word about the kestrel among many others here")
        self.other.share(weak["_id"], 1, "crew", approved=True)
        strong = self.mine.remember(title="Kestrel", body="kestrel kestrel", tags=["kestrel"])
        self.assertEqual([d["_id"] for d in self.mine.recall("kestrel")], [strong["_id"], weak["_id"]])
        self.assertEqual([d["_id"] for d in self.mine.recall("kestrel", limit=1)], [strong["_id"]])

    def test_search_cuts_the_surplus_matches_by_score(self):
        strong = set()
        for n in range(33):
            if n in (15, 16, 17):
                strong.add(self.mine.remember(title="Kestrel %d" % n, body="kestrel kestrel", tags=["kestrel"])["_id"])
            else:
                self.mine.remember(title="Notes %d" % n, body="one passing word about the kestrel among many others here")
        self.assertEqual({d["_id"] for d in self.mine.recall("kestrel", limit=3)}, strong)

    def test_forget_leaves_a_memory_that_moved_on_since_it_was_read(self):
        doc = self.mine.remember(title="Seed", body="1")
        read = self.store.get

        def raced(visible, memory_id):
            found = read(visible, memory_id)
            self.store.get = read
            self.sql("UPDATE memories SET version = version + 3 WHERE id = %s", memory_id)
            return found

        self.store.get = raced
        with self.assertRaises(memory.StaleVersion) as caught:
            self.mine.forget(doc["_id"])
        self.assertIn("at version 4 now", str(caught.exception))
        self.assertEqual(self.mine.get(doc["_id"])["version"], 4)
        self.assertEqual([e["action"] for e in self.mine.history()], ["remember"])

    def test_a_stale_memory_stays_marked_through_reads_until_it_is_confirmed(self):
        doc = self.mine.remember(title="Sprint goal", body="Ship it.", type="status")
        kept = self.mine.remember(title="Port", body="Use 8080.")
        ago = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=91)
        self.sql("UPDATE memories SET confirmed_at = %s WHERE id = %s", ago, doc["_id"])
        self.sql("UPDATE memories SET confirmed_at = %s, used_at = %s WHERE id = %s",
                 ago, ago + dt.timedelta(days=2), kept["_id"])
        for _ in range(2):
            self.assertTrue(records.read_view(self.mine.get(doc["_id"]))["unverified"])
        self.assertIsNone(self.row(doc["_id"])["usedAt"])
        self.assertIn("(status, unverified) Sprint goal", self.mine.index())
        self.assertTrue(records.summary(self.mine.recall("sprint")[0])["unverified"])
        # a fact read 89 days ago is still in use, and this read renews that
        self.assertNotIn("unverified", records.read_view(self.mine.get(kept["_id"])))
        self.assertGreater(self.row(kept["_id"])["usedAt"], ago + dt.timedelta(days=90))
        with self.assertRaises(memory.StaleVersion):
            self.mine.confirm(doc["_id"], 2)
        self.assertNotIn("unverified", records.summary(self.mine.confirm(doc["_id"], 1)))
        self.assertNotIn("unverified", records.read_view(self.mine.get(doc["_id"])))
        self.assertEqual(self.mine.history(doc["_id"])[0]["action"], "reconfirm")

    def test_an_archived_memory_is_hidden_until_it_is_restored(self):
        doc = self.mine.remember(title="Kestrel goal", body="kestrel", type="status", tags=["kestrel"])
        live = self.mine.remember(title="Kestrel port", body="kestrel")
        ago = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=61)
        self.sql("UPDATE memories SET confirmed_at = %s WHERE id = %s", ago, doc["_id"])
        self.assertEqual([c["id"] for c in self.mine.clean()], [doc["_id"]])
        before = self.row(doc["_id"])
        self.mine.archive(doc["_id"], 1)
        for query in ("kestrel", ""):
            with self.subTest(query=query):
                self.assertEqual([d["_id"] for d in self.mine.recall(query)], [live["_id"]])
                self.assertEqual([d["_id"] for d in self.mine.recall(query, archived=True)], [doc["_id"]])
        self.assertEqual((self.mine.count(), self.mine.clean()), (1, []))
        self.assertNotIn(doc["_id"], self.mine.index())
        with self.assertRaises(memory.Archived):
            self.mine.get(doc["_id"])
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "m.json"
            target.write_text(records.export_json("github.com/o/mine", self.mine.export()), encoding="utf-8")
            docs, _ = memimport.read(target)
        away = self.row(doc["_id"])
        self.sql("DELETE FROM memories")
        self.mine.import_memories(docs)
        self.assertEqual(self.row(doc["_id"]), away)
        self.mine.restore(doc["_id"], 2)
        self.assertEqual(self.row(doc["_id"]), dict(before, version=3))
        self.assertEqual(self.mine.count(), 2)

    def test_a_cleanup_points_out_repeated_and_out_of_date_memories(self):
        with tempfile.TemporaryDirectory() as root:
            service = memory.Memory(self.store, "github.com/o/mine", root=Path(root))
            body = " ".join("word%d" % n for n in range(20))
            older = service.remember(title="Seed rule", body=body + " extra")["_id"]
            newer = service.remember(title="Seed rule", body=body)["_id"]
            moved = service.remember(title="Where", body="It lives in `src/gone.py`.")["_id"]
            self.sql("UPDATE memories SET confirmed_at = %s WHERE id = %s",
                     dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1), older)
            found = {c["id"]: c for c in service.clean()}
            self.assertEqual({k: v["suggestion"] for k, v in found.items()}, {older: "merge", moved: "review"})
            self.assertEqual((found[older]["by"], found[moved]["reason"]),
                             (newer, "cites `src/gone.py`, which no longer exists"))
            self.assertEqual(service.recall("lives")[0]["missingFile"], "src/gone.py")
            self.assertIn("`src/gone.py` is gone", service.index())
            done = service.archive(older, 1, by=newer)
            self.assertEqual(done["supersededBy"], newer)
            self.assertEqual(self.row(older)["supersededBy"], newer)
            self.assertEqual([c["id"] for c in service.clean()], [moved])
            service.restore(older, 2)
            self.assertIsNone(self.row(older)["supersededBy"])

    def test_a_cleanup_deletes_what_is_due_or_leaked_and_nothing_else(self):
        due, young, legacy, live = (self.mine.remember(title="Kestrel %d" % n, body="x")["_id"] for n in range(4))
        for memory_id in (due, young, legacy):
            self.mine.archive(memory_id, 1)
        now = dt.datetime.now(dt.timezone.utc)
        self.sql("UPDATE memories SET purge_at = %s WHERE id = %s", now - dt.timedelta(seconds=5), due)
        self.sql("UPDATE memory_events SET at = %s WHERE memory = %s", now - dt.timedelta(days=90, seconds=5), due)
        self.sql("UPDATE memories SET purge_at = NULL WHERE id = %s", legacy)  # as 0.7.0 archived it
        self.assertEqual([c["id"] for c in self.mine.clean()], [due])
        self.sql("UPDATE memory_events SET at = %s WHERE memory = %s", now - dt.timedelta(days=95), legacy)
        self.assertEqual([c["id"] for c in self.mine.clean()], [legacy, due])
        value = "hunter2" + "pass"  # made up
        self.sql("UPDATE memories SET body = %s WHERE id = %s", "password=" + value, live)
        listed = self.mine.clean()
        self.assertEqual([c["id"] for c in listed], [live, legacy, due])
        self.assertNotIn(value, records.result_json(candidates=listed))
        with self.assertRaises(records.RecordError):
            self.mine.purge(young, 2)
        with self.assertRaises(memory.StaleVersion):
            self.mine.purge(due, 1)
        for memory_id, version in ((live, 1), (legacy, 2), (due, 2)):
            self.mine.purge(memory_id, version)
        self.assertEqual([d["_id"] for d in self.rows()], [young])
        self.assertEqual(self.mine.history(live)[0]["action"], "forget")
        logged = self.raw.execute("SELECT * FROM memory_events").fetchall()
        self.assertNotIn(value, repr(logged))

    def test_events_of_the_same_instant_are_still_newest_first(self):
        with mock.patch.object(records, "dt", Frozen):
            doc = self.mine.remember(title="Seed", body="1")
            self.mine.update(doc["_id"], 1, body="2")
            self.mine.share(doc["_id"], 2, "crew", approved=True)
            self.mine.confirm(doc["_id"], 3, approved=True)
            self.mine.archive(doc["_id"], 4, approved=True)
            self.mine.restore(doc["_id"], 5, approved=True)
            self.mine.forget(doc["_id"], approved=True)
        newest_first = ["forget", "restore", "shelve", "reconfirm", "share", "update", "remember"]
        self.assertEqual([e["action"] for e in self.mine.history()], newest_first)
        self.assertEqual([e["action"] for e in self.mine.history(doc["_id"])], newest_first)
        self.assertEqual([e["action"] for e in self.mine.history(limit=2)], newest_first[:2])

    def test_history_is_newest_first_across_every_visible_scope(self):
        start = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
        events = []
        for n in range(3000):
            scope = ("project", "agent", "crew")[n % 3]
            events.append({"_id": "%016x" % n, "action": "update", "memory": "m%d" % (n % 50), "scope": scope,
                           "project": "github.com/o/%s" % ("mine" if n % 2 else "other"),
                           "owner": ("developer", "qa")[n % 5 % 2], "actor": "user", "session": None,
                           "version": n % 7 + 1, "at": start + dt.timedelta(milliseconds=n // 4)})
        for event in events:
            self.store.log(event)
        for role in (None, "developer"):
            for memory_id in (None, "m7"):
                with self.subTest(role=role, memory=memory_id):
                    visible = records.visible_events("github.com/o/mine", role)
                    seen = [e for e in events if FakeStore.matches(e, visible)
                            and (memory_id is None or e["memory"] == memory_id)]
                    for key, direction in reversed(store_module.EVENT_ORDER):
                        seen.sort(key=lambda e, k=key: e[k], reverse=direction < 0)
                    found = self.store.events(visible, memory_id, 50)
                    self.assertEqual(found, seen[:50])

    def test_a_wrong_password_is_a_login_failure_and_never_shows_it(self):
        parts = urlsplit(self.uri)
        host = parts.netloc.rsplit("@", 1)[-1]
        bad = urlunsplit((parts.scheme, "nobody:wrong-pw-1@" + host, parts.path, parts.query, ""))
        with self.assertRaises(store_module.AuthFailed) as caught:
            with contextlib.closing(store_module.PostgresStore(bad)) as store:
                store.check()
        self.assertNotIn("wrong-pw-1", str(caught.exception))

    def test_a_database_error_never_shows_the_password(self):
        password = urlsplit(self.uri).password
        self.sql("DROP TABLE memories")
        with self.assertRaises(store_module.Unavailable) as caught:
            self.store.check()
        self.assertIn("error 42P01", str(caught.exception))
        if password:
            self.assertNotIn(password, str(caught.exception))

    def test_the_hook_gives_up_on_a_silent_database_well_inside_its_timeout(self):
        hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        allowed = hooks["hooks"]["SessionStart"][0]["hooks"][0]["timeout"]
        with tempfile.TemporaryDirectory() as tmp, silent_hosts(6) as hosts:  # a Neon host has 6 addresses
            env = isolated_env(Path(tmp), AI_AGENCY_MEMORY_URI="postgresql://u:p@%s/x" % hosts,
                               CLAUDE_PROJECT_DIR=tmp, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
            started = time.monotonic()
            done = subprocess.run([sys.executable, str(PLUGIN / "scripts" / "session_index.py")], env=env, cwd=tmp,
                                  input="{}", capture_output=True, text=True, encoding="utf-8", timeout=120)
            took = time.monotonic() - started
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("memory is unavailable (the database does not answer)", done.stdout)
        self.assertLess(took, allowed / 2)

    def test_connecting_gives_up_after_one_budget_however_many_addresses_there_are(self):
        with silent_hosts(4) as hosts:
            started = time.monotonic()
            with self.assertRaises(store_module.Unavailable) as caught:
                store_module.PostgresStore("postgresql://u:p@%s/x?sslmode=disable" % hosts)
            took = time.monotonic() - started
        self.assertIn("does not answer", str(caught.exception))
        self.assertLess(took, store_module.CONNECT_BUDGET + 1.5)
        self.assertGreaterEqual(took, store_module.CONNECT_BUDGET - 0.5)

    def test_a_wrong_database_name_says_so(self):
        parts = urlsplit(self.uri)
        missing = urlunsplit((parts.scheme, parts.netloc, "/no_such_db_" + secrets.token_hex(3), parts.query, ""))
        state = setup_db.check_database(missing)
        self.assertIn("does not exist", state)
        self.assertNotIn("does not answer", state)
        if parts.password:
            self.assertNotIn(parts.password, state)

    def test_a_server_without_channel_binding_says_to_name_an_sslmode(self):
        # this server speaks no TLS, as a server whose logins cannot be bound to a certificate looks to libpq
        parts = urlsplit(self.uri)
        query = (parts.query + "&" if parts.query else "") + "channel_binding=require"
        state = setup_db.check_database(urlunsplit((parts.scheme, parts.netloc, parts.path, query, "")))
        self.assertIn("channel binding", state)
        self.assertIn("sslmode", state)
        self.assertNotIn("does not answer", state)

    def test_setup_checks_the_login_and_makes_the_tables_for_real(self):
        self.sql("DROP TABLE memories, memory_events")
        with tempfile.TemporaryDirectory() as tmp:
            env = isolated_env(Path(tmp), AI_AGENCY_MEMORY_URI=self.uri)
            pinned = setup_db.pinned_driver()
            python = memconfig.python_in(memconfig.venv_dir(env))
            python.parent.mkdir(parents=True)
            python.write_text("", encoding="utf-8")
            lines = []
            tool = setup_db.Setup(env, run=lambda cmd, **_: (0, pinned), log=lines.append, directory=Path(tmp))
            self.assertTrue(tool.run(ask=lambda: self.fail("nothing is asked")))
            self.assertIn("Created the tables.", lines)
            lines.clear()
            self.assertFalse(tool.run(ask=lambda: self.fail("nothing is asked")))
            self.assertIn("Nothing changed. Memory is ready.", lines)
        parts = urlsplit(self.uri)
        host = parts.netloc.rsplit("@", 1)[-1]
        wrong = urlunsplit((parts.scheme, "nobody:wrong-pw-2@" + host, parts.path, parts.query, ""))
        self.assertEqual(setup_db.check_database(wrong), "auth")

    def test_the_options_in_the_string_are_kept(self):
        self.sql("CREATE SCHEMA kept")
        parts = urlsplit(self.uri)
        query = (parts.query + "&" if parts.query else "") + "options=-c%20search_path%3Dkept"
        with contextlib.closing(store_module.PostgresStore(urlunsplit(
                (parts.scheme, parts.netloc, parts.path, query, "")))) as store:
            self.assertTrue(store.ensure_indexes())
        self.assertIsNotNone(self.raw.execute("SELECT to_regclass('kept.memories')").fetchone()[0])

    def test_times_come_back_in_utc_whatever_the_server_zone(self):
        self.sql("ALTER DATABASE %s SET timezone TO 'Asia/Tokyo'" % self.name)
        saved = self.mine.remember(title="Zone", body="x")
        with contextlib.closing(store_module.PostgresStore(self.uri)) as store:
            read = store.get(EVERY, saved["_id"])
            event = store.events([{}], saved["_id"], 1)[0]
        self.assertEqual(read["confirmedAt"].utcoffset(), dt.timedelta(0))
        self.assertEqual(read["confirmedAt"], saved["confirmedAt"])
        self.assertEqual(event["at"].utcoffset(), dt.timedelta(0))
        self.assertEqual(str(read["confirmedAt"].tzinfo), "UTC")

    def test_a_nul_character_in_a_search_is_just_ignored(self):
        doc = self.mine.remember(title="Kestrel", body="x")
        self.assertEqual([d["_id"] for d in self.mine.recall("kes\x00trel kestrel")], [doc["_id"]])

    def test_the_last_comings_and_goings_of_many_memories_are_read_at_once(self):
        ids = [self.mine.remember(title="Kestrel %d" % n, body="x")["_id"] for n in range(3)]
        self.mine.archive(ids[0], 1)
        self.mine.archive(ids[1], 1)
        self.mine.restore(ids[1], 2)
        self.mine.update(ids[1], 3, body="y")
        visible = records.visible_events("github.com/o/mine", None)
        last = self.store.last_events(visible, ids + ["0" * 16], ("remember", "import", "shelve", "restore", "forget"))
        self.assertEqual({k: v["action"] for k, v in last.items()},
                         {ids[0]: "shelve", ids[1]: "restore", ids[2]: "remember"})
        self.assertEqual(self.store.last_events(visible, [], ("shelve",)), {})
        self.assertEqual(self.store.last_events(records.visible_events("github.com/o/other", None), ids,
                                                ("shelve",)), {})

    def test_a_database_that_is_down(self):
        with self.assertRaises(store_module.Unavailable) as caught:
            with contextlib.closing(store_module.PostgresStore("postgresql://u:p@127.0.0.1:1/x")) as store:
                store.check()
        self.assertIn("does not answer", str(caught.exception))

    def test_one_session_saves_and_the_next_one_lists_and_reads_it(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as elsewhere:
            # the processes start in another directory: only CLAUDE_PROJECT_DIR says which project this is
            env = isolated_env(Path(tmp), AI_AGENCY_MEMORY_URI=self.uri, CLAUDE_PROJECT_DIR=tmp,
                               PYTHONPATH=os.pathsep.join(p for p in sys.path if p))

            def server(name, **arguments):
                request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": arguments}}
                done = subprocess.run([sys.executable, str(PLUGIN / "mcp" / "server.py")], env=env, cwd=elsewhere,
                                      input=json.dumps(request) + "\n", capture_output=True, text=True,
                                      encoding="utf-8", timeout=60)
                result = json.loads(done.stdout)["result"]
                self.assertFalse(result["isError"], result)
                return result["content"][0]["text"]

            saved = json.loads(server("remember", title="Seed is 42", body="Set SEED=42."))["saved"]["id"]
            hook = subprocess.run([sys.executable, str(PLUGIN / "scripts" / "session_index.py")], env=env,
                                  cwd=elsewhere,
                                  input="{}", capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(hook.returncode, 0, hook.stderr)
            self.assertIn("[%s] (fact) Seed is 42" % saved, hook.stdout)
            self.assertEqual(json.loads(server("get", id=saved))["memory"]["body"], "Set SEED=42.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
