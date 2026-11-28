"""The MongoDB side: the only module that imports the driver."""

from __future__ import annotations

import contextlib
from typing import Any, Dict, Iterator, List, Optional

import memconfig

Clauses = List[Dict[str, str]]

DATABASE = "agent_memory"
COLLECTION = "memories"
EVENTS = "memory_events"  # the audit log: added to and read, never changed or deleted here
AUTH_CODES = (13, 18)  # Unauthorized, AuthenticationFailed


class Unavailable(Exception):
    """Memory cannot be used right now. The message is safe to show."""


class AuthFailed(Unavailable):
    pass


class MongoStore:
    def __init__(self, uri: str, database: Optional[str] = None):
        try:
            import pymongo
        except ImportError:
            raise Unavailable("the MongoDB driver is not installed: run /memory:setup")
        self._pymongo = pymongo
        self._uri = uri
        with self._errors():
            self._client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=2000, connectTimeoutMS=2000,
                                               socketTimeoutMS=5000, tz_aware=True)
            db = self._client[database] if database else self._client.get_default_database(default=DATABASE)
            self.database = db
            self._memories = db[COLLECTION]
            self._events = db[EVENTS]

    @contextlib.contextmanager
    def _errors(self) -> Iterator[None]:
        errors = self._pymongo.errors
        try:
            yield
        except errors.ServerSelectionTimeoutError:
            raise Unavailable("the database does not answer")
        except errors.OperationFailure as exc:
            if exc.code in AUTH_CODES:
                raise AuthFailed("the database refused the login")
            raise Unavailable("the database returned error %s" % exc.code)
        except errors.ConnectionFailure:
            raise Unavailable("the database does not answer")
        except (errors.PyMongoError, ValueError) as exc:
            raise Unavailable("the database cannot be used: %s"
                              % memconfig.redact(str(exc), self._uri)[:200])

    def close(self) -> None:
        self._client.close()

    def check(self) -> None:
        """Raise unless the database answers and this login may read the memories."""
        with self._errors():
            self._memories.find_one({}, {"_id": 1})

    def ensure_indexes(self) -> bool:
        """Create the indexes; True when one was missing."""
        def present() -> set:
            return {(c.name, index) for c in (self._memories, self._events) for index in c.index_information()}

        with self._errors():
            before = present()
            # project comes first in both, so a query is always inside one project
            self._memories.create_index(
                [("project", 1), ("title", "text"), ("body", "text"), ("tags", "text")],
                name="project_text", weights={"title": 10, "tags": 5, "body": 1})
            self._memories.create_index([("project", 1), ("pinned", -1), ("confirmedAt", -1)], name="project_recent")
            self._events.create_index([("project", 1), ("at", -1)], name="project_events")
            self._events.create_index([("scope", 1), ("at", -1)], name="scope_events")
            self._events.create_index([("memory", 1), ("at", -1)], name="memory_events")
            return present() != before

    def insert(self, doc: Dict[str, Any]) -> None:
        with self._errors():
            self._memories.insert_one(dict(doc))

    # "visible" is records.visible(): a document counts when it matches one of its clauses
    def get(self, visible: Clauses, memory_id: str) -> Optional[Dict[str, Any]]:
        with self._errors():
            return self._memories.find_one({"_id": memory_id, "$or": visible})

    def recent(self, visible: Clauses, limit: int) -> List[Dict[str, Any]]:
        with self._errors():
            return list(self._memories.find({"$or": visible})
                        .sort([("pinned", -1), ("confirmedAt", -1)]).limit(limit))

    def search(self, visible: Clauses, query: str, limit: int) -> List[Dict[str, Any]]:
        # plain words only: quotes and a leading minus are search operators to $text
        words = [word.lstrip("-") for word in query.replace('"', " ").split()]
        words = [word for word in words if word]
        if not words:
            return []
        score = {"$meta": "textScore"}
        found: List[Dict[str, Any]] = []
        with self._errors():
            # the text index starts with the project, so each project is searched with its own query
            for project in sorted({clause["project"] for clause in visible}):
                mine = [clause for clause in visible if clause["project"] == project]
                found += self._memories.find({"project": project, "$or": mine, "$text": {"$search": " ".join(words)}},
                                             {"score": score}).sort([("score", score)]).limit(limit)
        found.sort(key=lambda doc: doc["score"], reverse=True)
        return [{key: value for key, value in doc.items() if key != "score"} for doc in found[:limit]]

    def count(self, visible: Clauses) -> int:
        with self._errors():
            return self._memories.count_documents({"$or": visible})

    def change(self, visible: Clauses, memory_id: str, version: int,
               changes: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The changed document at its next version, or None when it is gone or no longer at this one."""
        with self._errors():
            return self._memories.find_one_and_update(
                {"_id": memory_id, "version": version, "$or": visible}, {"$set": changes, "$inc": {"version": 1}},
                return_document=self._pymongo.ReturnDocument.AFTER)

    def delete(self, visible: Clauses, memory_id: str, version: int) -> Optional[Dict[str, Any]]:
        """The deleted document, or None when it is gone or no longer at that version."""
        with self._errors():
            return self._memories.find_one_and_delete({"_id": memory_id, "version": version, "$or": visible})

    def log(self, event: Dict[str, Any]) -> None:
        with self._errors():
            self._events.insert_one(dict(event))

    def events(self, visible: Clauses, memory_id: Optional[str], limit: int) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {"$or": visible}
        if memory_id is not None:
            query["memory"] = memory_id
        with self._errors():
            return list(self._events.find(query).sort([("at", -1), ("version", -1)]).limit(limit))

    def mark_used(self, visible: Clauses, memory_id: str, when: Any) -> None:
        with self._errors():
            self._memories.update_one({"_id": memory_id, "$or": visible}, {"$set": {"usedAt": when}})
