"""Shared test setup: the import path, a store that lives in memory, and an environment that never touches HOME."""

from __future__ import annotations

import os
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN.parent / "_shared" / "skills" / "memory-keeping" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import store as store_module  # noqa: E402


def isolated_env(root: Path, **extra) -> dict:
    """A copy of the environment whose config and data directories are under root."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("AI_AGENCY_MEMORY") and k not in ("CLAUDE_PROJECT_DIR", "AI_AGENCY_PLUGINS_DIR")}
    env["XDG_CONFIG_HOME"] = str(root / "config")
    env["XDG_DATA_HOME"] = str(root / "data")
    env.update(extra)
    return env


class FakeStore:
    """The store's contract without a database: word matching instead of a text index."""

    def __init__(self):
        self.docs = {}
        self.inserts = 0
        self.closed = 0
        self.log_book = []

    def log(self, event):
        self.log_book.append(dict(event))

    def events(self, visible, memory_id, limit):
        found = [e for e in self.log_book
                 if self.matches(e, visible) and (memory_id is None or e["memory"] == memory_id)]
        for key, direction in reversed(store_module.EVENT_ORDER):
            found.sort(key=lambda e, k=key: e[k], reverse=direction < 0)
        return [dict(e) for e in found[:limit]]

    def last_events(self, visible, memory_ids, actions):
        self.last_event_reads = getattr(self, "last_event_reads", 0) + 1
        found = [e for e in self.log_book
                 if self.matches(e, visible) and e["memory"] in memory_ids and e["action"] in actions]
        for key, direction in reversed(store_module.EVENT_ORDER):
            found.sort(key=lambda e, k=key: e[k], reverse=direction < 0)
        out = {}
        for event in found:
            out.setdefault(event["memory"], dict(event))
        return out

    def close(self):
        self.closed += 1

    def insert(self, doc):
        self.inserts += 1
        self.docs[doc["_id"]] = dict(doc)

    def existing(self, ids):
        return set(ids) & set(self.docs)

    def add(self, doc):
        if doc["_id"] in self.docs:
            return False
        self.insert(doc)
        return True

    @staticmethod
    def matches(doc, visible):
        return any(all(doc.get(key) == value for key, value in clause.items()) for clause in visible)

    def get(self, visible, memory_id):
        doc = self.docs.get(memory_id)
        return dict(doc) if doc and self.matches(doc, visible) else None

    def recent(self, visible, limit):
        found = [d for d in self.docs.values() if self.matches(d, visible)]
        found.sort(key=lambda d: (d["pinned"], d["confirmedAt"]), reverse=True)
        return [dict(d) for d in found[:limit]]

    def everything(self, visible):
        return self.recent(visible, len(self.docs))

    def search(self, visible, query, limit):
        words = query.lower().split()
        found = []
        for doc in self.recent(visible, len(self.docs)):
            text = " ".join([doc["title"], doc["body"]] + doc["tags"]).lower()
            if any(w in text for w in words):
                found.append(doc)
        return found[:limit]

    def count(self, visible):
        return sum(1 for d in self.docs.values() if self.matches(d, visible))

    def change(self, visible, memory_id, version, changes):
        doc = self.get(visible, memory_id)
        if doc is None or doc["version"] != version:
            return None
        self.docs[memory_id].update(changes, version=version + 1)
        return dict(self.docs[memory_id])

    def delete(self, visible, memory_id, version):
        doc = self.get(visible, memory_id)
        if doc is None or doc["version"] != version:
            return None
        del self.docs[memory_id]
        return doc

    def mark_used(self, visible, memory_id, when):
        if self.get(visible, memory_id) is not None:
            self.docs[memory_id]["usedAt"] = when
