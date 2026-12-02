#!/usr/bin/env python3
"""Search by meaning: what it returns, who may see it, when it is off or cannot run, and that it stays on this machine."""

from __future__ import annotations

import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeStore, isolated_env
import memconfig
import meaning
import memory
import setup_db

MINE = "github.com/o/mine"
OTHER = "github.com/o/other"
SETTINGS = meaning.Settings(meaning.DEFAULT_URL, meaning.DEFAULT_MODEL)
CONCEPTS = (("car", "automobile", "vehicle", "engine"), ("cat", "feline", "kitten"), ("tax", "invoice", "billing"))


class Embedder:
    """Words that mean the same share a dimension, like a model's vectors do."""

    def __init__(self):
        self.calls = []

    def __call__(self, settings, texts):
        self.calls.append(list(texts))
        return [[float(sum(word in group for word in text.lower().split())) for group in CONCEPTS] or [0.0]
                for text in texts]

    def texts_sent(self):
        return [text for call in self.calls for text in call]


def broken(settings, texts):
    raise meaning.Unavailable("the Ollama server at http://127.0.0.1:11434 does not answer")


class Base(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.embed = Embedder()

    def service(self, project=MINE, on=True, embedder=None):
        return memory.Memory(self.store, project, by_meaning=SETTINGS if on else None,
                             embedder=embedder or self.embed)

    def save(self, service=None, title="Automobile upkeep", body="Change the oil.", **kw):
        return (service or self.service()).remember(title=title, body=body, **kw)


class FindingTests(Base):
    def test_a_query_with_none_of_the_words_finds_it_by_meaning(self):
        saved = self.save()
        self.assertEqual([d["_id"] for d in self.service().recall("car")], [saved["_id"]])

    def test_something_unrelated_is_not_returned(self):
        self.save()
        self.assertEqual(self.service().recall("kitten"), [])

    def test_word_matches_come_first(self):
        by_words = self.save(title="Car wash", body="Weekly.")
        by_meaning = self.save(title="Automobile upkeep")
        found = self.service().recall("car")
        self.assertEqual([d["_id"] for d in found], [by_words["_id"], by_meaning["_id"]])

    def test_a_memory_found_by_words_is_not_listed_twice(self):
        self.save(title="Car engine", body="Check it.")
        self.assertEqual(len(self.service().recall("car")), 1)

    def test_the_limit_holds(self):
        for n in range(3):
            self.save(title="Automobile %d" % n)
        self.assertEqual(len(self.service().recall("car", limit=2)), 2)


class VisibilityTests(Base):
    def test_another_projects_memory_is_never_returned(self):
        self.save(service=self.service(OTHER))
        self.assertEqual(self.service().recall("car"), [])

    def test_a_roles_private_memory_is_returned_to_that_role_only(self):
        saved = self.save(agent="qa")
        self.assertEqual(self.service().recall("car"), [])
        self.assertEqual(self.service().recall("car", agent="developer"), [])
        self.assertEqual([d["_id"] for d in self.service().recall("car", agent="qa")], [saved["_id"]])

    def test_an_archived_memory_only_when_archived_ones_are_asked_for(self):
        saved = self.save()
        service = self.service()
        service.archive(saved["_id"], 1)
        self.assertEqual(service.recall("car"), [])
        self.assertEqual([d["_id"] for d in service.recall("car", archived=True)], [saved["_id"]])

    def test_text_the_caller_may_not_see_is_never_sent_to_the_server(self):
        self.save(service=self.service(OTHER), title="Automobile secret plan")
        self.service().recall("car")
        self.assertFalse([t for t in self.embed.texts_sent() if "secret" in t])


class OffAndUnavailableTests(Base):
    def test_off_nothing_is_sent_and_word_search_is_unchanged(self):
        self.save()
        service = self.service(on=False)
        self.assertEqual(service.recall("car"), [])
        self.assertEqual(self.embed.calls, [])
        self.assertEqual(len(service.recall("automobile")), 1)

    def test_when_it_cannot_run_the_word_matches_stand_and_it_says_why(self):
        self.save(title="Car wash", body="Weekly.")
        self.save()
        service = self.service(embedder=broken)
        self.assertEqual([d["title"] for d in service.recall("car")], ["Car wash"])
        self.assertIn("does not answer", service.warning)
        self.assertIn("word matches only", service.warning)

    def test_no_query_lists_recent_memories_without_the_server(self):
        self.save()
        self.assertEqual(len(self.service().recall()), 1)
        self.assertEqual(self.embed.calls, [])


class KeptVectorTests(Base):
    def test_a_vector_is_made_once(self):
        self.save()
        service = self.service()
        service.recall("car")
        service.recall("vehicle")
        memory_texts = [t for t in self.embed.texts_sent() if t.startswith("Automobile")]
        self.assertEqual(len(memory_texts), 1)

    def test_a_changed_memory_gets_a_new_vector(self):
        saved = self.save()
        service = self.service()
        service.recall("car")
        service.update(saved["_id"], 1, body="Rotate the kitten.")
        self.embed.calls.clear()
        service.recall("car")
        self.assertEqual(len([t for t in self.embed.texts_sent() if t.startswith("Automobile")]), 1)

    def test_a_deleted_memory_takes_its_vector_with_it(self):
        saved = self.save()
        service = self.service()
        service.recall("car")
        self.assertIn(saved["_id"], self.store.kept)
        service.forget(saved["_id"])
        self.assertNotIn(saved["_id"], self.store.kept)

    def test_the_vector_is_not_in_the_memory(self):
        self.save()
        service = self.service()
        (found,) = service.recall("car")
        self.assertNotIn("vector", found)
        self.assertFalse([d for d in self.store.docs.values() if "vector" in d])


class AddressTests(unittest.TestCase):
    def test_only_a_server_on_this_machine_is_accepted(self):
        for good in ("http://127.0.0.1:11434", "http://localhost:11434/", "http://[::1]:11434"):
            with self.subTest(good=good):
                meaning.check_address(good)
        for bad in ("http://example.com:11434", "http://192.168.1.5:11434", "https://127.0.0.1", "ftp://localhost",
                    "http://127.0.0.1.evil.com", "http://localhost@evil.com", "nonsense", None, "http://localhost:99999"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    meaning.check_address(bad)

    def test_a_remote_address_in_the_config_sends_nothing(self):
        with mock.patch("urllib.request.build_opener") as opener:
            with self.assertRaises(meaning.Unavailable):
                meaning.embed(meaning.Settings("http://example.com", "m"), ["secret text"])
        opener.assert_not_called()


class Ollama(http.server.BaseHTTPRequestHandler):
    seen = []
    status = 200

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Ollama.seen.append((self.path, body))
        self.send_response(Ollama.status)
        self.end_headers()
        self.wfile.write(json.dumps({"embeddings": [[1.0, 0.0] for _ in body["input"]]}).encode())

    def log_message(self, *args):
        pass


class ServerTests(unittest.TestCase):
    def setUp(self):
        Ollama.seen, Ollama.status = [], 200
        self.server = http.server.HTTPServer(("127.0.0.1", 0), Ollama)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.settings = meaning.Settings("http://127.0.0.1:%d" % self.server.server_port, "nomic-embed-text")

    def test_the_texts_and_the_model_go_to_the_local_server(self):
        self.assertEqual(meaning.embed(self.settings, ["a", "b"]), [[1.0, 0.0], [1.0, 0.0]])
        self.assertEqual(Ollama.seen, [("/api/embed", {"model": "nomic-embed-text", "input": ["a", "b"]})])

    def test_a_missing_model_says_to_pull_it_and_shows_no_text(self):
        Ollama.status = 404
        with self.assertRaises(meaning.Unavailable) as caught:
            meaning.embed(self.settings, ["private words"])
        self.assertIn("pulled", str(caught.exception))
        self.assertNotIn("private", str(caught.exception))

    def test_a_server_that_is_down(self):
        self.server.shutdown()
        self.server.server_close()
        with self.assertRaises(meaning.Unavailable) as caught:
            meaning.embed(self.settings, ["x"])
        self.assertIn("does not answer", str(caught.exception))

    def test_a_proxy_in_the_environment_is_not_used(self):
        with mock.patch.dict("os.environ", {"HTTP_PROXY": "http://127.0.0.1:1", "http_proxy": "http://127.0.0.1:1"}):
            self.assertEqual(len(meaning.embed(self.settings, ["a"])), 1)


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = isolated_env(Path(tmp.name))
        self.lines = []
        self.tool = setup_db.Setup(self.env, log=self.lines.append)

    def config(self):
        return memconfig.load(self.env)

    def test_on_is_saved_when_the_local_server_makes_a_vector(self):
        self.assertTrue(self.tool.meaning(True, embedder=Embedder()))
        self.assertEqual(self.config()["meaning"], {"on": True, "url": meaning.DEFAULT_URL,
                                                    "model": meaning.DEFAULT_MODEL})
        self.assertEqual(meaning.from_config(self.config()), SETTINGS)

    def test_an_address_off_this_machine_is_refused_and_not_saved(self):
        embedder = mock.Mock()
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool.meaning(True, url="http://example.com:11434", embedder=embedder)
        self.assertIn("on this machine", str(caught.exception))
        embedder.assert_not_called()
        self.assertEqual(self.config(), {})

    def test_a_server_that_does_not_answer_is_not_saved(self):
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool.meaning(True, embedder=broken)
        self.assertIn("ollama pull", str(caught.exception))
        self.assertEqual(self.config(), {})

    def test_off_removes_only_that_setting(self):
        memconfig.save({"uri": "mongodb://u:p@127.0.0.1:1/db", "port": 1}, self.env)
        self.tool.meaning(True, embedder=Embedder())
        self.assertTrue(self.tool.meaning(False))
        self.assertEqual(self.config(), {"uri": "mongodb://u:p@127.0.0.1:1/db", "port": 1})
        self.assertFalse(self.tool.meaning(False))

    def test_off_is_the_default(self):
        self.assertIsNone(meaning.from_config({}))
        self.assertIsNone(meaning.from_config({"meaning": {"on": "yes"}}))

    def test_running_setup_again_keeps_the_setting(self):
        from test_setup import Machine
        machine = Machine()
        memconfig.save({"meaning": {"on": True, "url": meaning.DEFAULT_URL, "model": "m"}}, self.env)
        setup_db.Setup(self.env, run=machine.run, check=machine.check, ensure_indexes=machine.ensure_indexes,
                       port_free=lambda p: True, sleep=lambda s: None, log=lambda m: None).run()
        self.assertEqual(self.config()["meaning"]["model"], "m")
        self.assertIn("uri", self.config())


if __name__ == "__main__":
    unittest.main(verbosity=2)
