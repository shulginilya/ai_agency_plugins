#!/usr/bin/env python3
"""Save, find, read, change, confirm, archive, share, forget, export and import memories, and list what changed.

    memory.py [--dir DIR] status
    memory.py [--dir DIR] index
    memory.py [--dir DIR] recall [QUERY] [--limit N] [--agent A] [--archived]
    memory.py [--dir DIR] get ID [--agent A]
    memory.py [--dir DIR] remember --title T --body B|- [--type TYPE] [--tag T]... [--agent A] [--session S]
    memory.py [--dir DIR] update ID --version N [--title T] [--body B|-] [--type TYPE] [--tag T... | --no-tags]
    memory.py [--dir DIR] confirm ID --version N
    memory.py [--dir DIR] clean [--agent A]
    memory.py [--dir DIR] archive ID --version N [--by ID]
    memory.py [--dir DIR] restore ID --version N
    memory.py [--dir DIR] purge ID --version N
    memory.py [--dir DIR] share ID --version N --to project|crew
    memory.py [--dir DIR] forget ID
    memory.py [--dir DIR] history [ID] [--limit N] [--agent A]
    memory.py [--dir DIR] export FILE [--agent A]
    memory.py [--dir DIR] import FILE [--approved CODE [--approved-crew]] [--agent A] [--session S]

import writes nothing without --approved and the code its preview printed, so only
the listed file is written, and no crew memory without --approved-crew too: give
each only after the user saw the list and approved it.
clean only lists what could be deleted or archived. purge deletes for good, and
only what clean lists for deletion. update, confirm, archive, restore, purge,
share and forget also take --agent, --session and --approved. DIR picks the
project (default: CLAUDE_PROJECT_DIR, else the current directory). Run remember,
update, confirm, archive, restore, purge, share and forget only when the user
explicitly asks, and give --approved only after the user approved a change to a
crew memory.

Exit status: 0 done, 1 memory is unavailable or there is no such memory, 2 bad input.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import memconfig  # noqa: E402
import meaning  # noqa: E402
import memexport  # noqa: E402
import memimport  # noqa: E402
import memnotes  # noqa: E402
import memproject  # noqa: E402
import records  # noqa: E402
import store as store_module  # noqa: E402

ID_RE = re.compile(r"^[0-9a-f]{16}$")
SKILL_DIR = Path(__file__).resolve().parent.parent
INDEX_FETCH = 300  # more than the list can hold of the shortest entries
COMINGS_AND_GOINGS = ("remember", "import", "shelve", "restore", "forget")  # what puts a memory in or out of use
RECALL_MAX = 50


class NotFound(Exception):
    def __init__(self) -> None:
        super().__init__("no memory with that id in this project")


class NotApproved(records.RecordError):
    def __init__(self, what: str) -> None:
        super().__init__("%s a crew memory needs the user's approval: ask, then say they approved" % what)


class Archived(records.RecordError):
    def __init__(self) -> None:
        super().__init__("that memory is archived: restore it to use it again")


class StaleVersion(records.RecordError):
    def __init__(self, version: int) -> None:
        super().__init__("that memory is at version %d now: read it again before changing it" % version)


class Memory:
    def __init__(self, store: Any, project: str, commit: Optional[str] = None, root: Optional[Path] = None,
                 by_meaning: Optional[meaning.Settings] = None, embedder: Any = meaning.embed):
        self.root = root
        self.by_meaning = by_meaning  # None: off, and nothing is sent anywhere
        self._embedder = embedder
        self._looked: Dict[str, bool] = {}  # which cited paths are gone, asked once
        self.store = store
        self.project = project
        self.commit = commit
        self.warning: Optional[str] = None

    def _log(self, action: str, doc: Dict[str, Any], role: Optional[str], session: Optional[str],
             from_scope: Optional[str] = None) -> None:
        """Written after the change. A failure does not undo it, and "warning" says what happened."""
        try:
            self.store.log(records.event(action, doc, self.project, role, session, from_scope))
        except store_module.Unavailable as exc:
            self.warning = "the change was made, but it could not be written to the audit log: %s" % exc

    def _visible(self, agent: Any) -> List[Dict[str, str]]:
        return records.visible(self.project, records.role(agent))

    def remember(self, title: Any = None, body: Any = None, type: Any = None, tags: Any = None,
                 agent: Any = None, session: Any = None) -> Dict[str, Any]:
        role = records.role(agent)
        # as narrow as possible: a role's memory is its own until it is shared
        doc = records.build(self.project, title, body, type=type or "fact", tags=tags, owner=role or records.USER,
                            source={"agent": role, "session": session, "commit": self.commit},
                            scope="agent" if role else "project")
        self.store.insert(doc)
        self._log("remember", doc, role, doc["source"]["session"])
        return doc

    def clean(self, agent: Any = None) -> List[Dict[str, Any]]:
        """What a cleanup would delete, archive, merge or put up for review. Nothing is written."""
        role = records.role(agent)
        docs = self.store.everything(records.visible(self.project, role))
        shelved = {doc["_id"]: self._shelved(role, doc) for doc in docs}
        missing = {doc["_id"]: gone for doc, gone in ((d, self._missing(d)) for d in docs
                                                      if d["status"] == records.ACTIVE) if gone}
        return records.candidates(docs, shelved, missing=missing)

    def _missing(self, doc: Dict[str, Any]) -> Optional[str]:
        """The first file a memory cites that is no longer in the project, when that can be told.

        Only paths inside the project's folder are looked at, and a crew memory only where it came from.
        """
        if self.root is None or (doc["scope"] == "crew" and doc.get("origin") != self.project):
            return None
        for cited in records.cited_files(doc):
            if self._is_gone(cited):
                return cited
        return None

    def _is_gone(self, cited: str) -> bool:
        """Whether a path the project names is no longer there; False when it cannot be told.

        The written path is judged first, and one that is absolute or leaves the project is never looked at.
        """
        if cited not in self._looked:
            inside = os.path.normpath(cited)
            gone = False
            if not (cited.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", cited) or os.path.isabs(inside)
                    or inside == os.pardir or inside.startswith(os.pardir + os.sep)):
                try:
                    os.stat(os.path.join(str(self.root), inside))
                except (FileNotFoundError, NotADirectoryError):
                    gone = True
                except (OSError, ValueError):  # unreadable, or a name the system will not take: not told
                    pass
            self._looked[cited] = gone
        return self._looked[cited]

    def _noted(self, docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """These memories, each marked with the file it cites that is gone."""
        for doc in docs:
            gone = self._missing(doc)
            if gone:
                doc["missingFile"] = gone
        return docs

    def _shelved(self, role: Optional[str], doc: Dict[str, Any]) -> Optional[dt.datetime]:
        """When an archived memory was archived, if that is the last the log says of its coming and going."""
        if doc["status"] != records.ARCHIVED:
            return None
        events = self.store.events(records.visible_events(self.project, role), doc["_id"], RECALL_MAX)
        last = next((event for event in events if event["action"] in COMINGS_AND_GOINGS), None)
        return last["at"] if last and last["action"] == "shelve" else None

    def purge(self, memory_id: Any, version: Any, agent: Any = None, approved: Any = False,
              session: Any = None) -> None:
        """Delete for good a memory a cleanup lists for deletion, still at the version it listed."""
        role, session = records.role(agent), records.session(session)
        visible = records.visible(self.project, role)
        version = self._version(version)
        doc = self._find(visible, memory_id)
        if doc["scope"] == "crew" and approved is not True:
            raise NotApproved("deleting")
        if doc["version"] != version:
            raise StaleVersion(doc["version"])
        if not (records.secret_in(doc) or records.deletion_reason(doc, self._shelved(role, doc))):
            raise records.RecordError("that memory is not due for deletion: a cleanup deletes only one archived for "
                                      "%d days or holding a likely secret; forget deletes any other"
                                      % records.PURGE_AFTER.days)
        if self.store.delete(visible, memory_id, version) is None:
            raise self._lost(visible, memory_id)
        self._log("forget", doc, role, session)

    @staticmethod
    def _with_status(visible: List[Dict[str, str]], status: str) -> List[Dict[str, str]]:
        """The same reach, narrowed to the memories of one status."""
        return [dict(clause, status=status) for clause in visible]

    def archive(self, memory_id: Any, version: Any, agent: Any = None, approved: Any = False,
                session: Any = None, by: Any = None) -> Dict[str, Any]:
        """Put a memory away: it leaves the list and search until it is restored. "by" names the memory that
        replaces it."""
        # logged as "shelve", not "archive": see store.EVENT_ORDER
        return self._set_status(records.ARCHIVED, "shelve", "archiving", memory_id, version, agent, approved, session,
                                by)

    def restore(self, memory_id: Any, version: Any, agent: Any = None, approved: Any = False,
                session: Any = None) -> Dict[str, Any]:
        """Bring an archived memory back as it was."""
        return self._set_status(records.ACTIVE, "restore", "restoring", memory_id, version, agent, approved, session)

    def _set_status(self, status: str, action: str, doing: str, memory_id: Any, version: Any, agent: Any,
                    approved: Any, session: Any, by: Any = None) -> Dict[str, Any]:
        role, session = records.role(agent), records.session(session)
        visible = records.visible(self.project, role)
        version = self._version(version)
        doc = self._find(visible, memory_id)
        if doc["status"] == status:
            raise records.RecordError("that memory is %s" % ("already archived" if status == records.ARCHIVED
                                                             else "not archived"))
        if doc["scope"] == "crew" and approved is not True:
            raise NotApproved(doing)
        pointer = None
        if by is not None:
            target = self._in_use(visible, by)
            if target["_id"] == doc["_id"] or (target["scope"], target["owner"]) != (doc["scope"], doc["owner"]):
                raise records.RecordError("a memory can only point to another active one of the same scope and owner")
            pointer = target["_id"]
        if doc["version"] != version:
            raise StaleVersion(doc["version"])
        archiving = status == records.ARCHIVED
        due = dt.datetime.now(dt.timezone.utc) + records.PURGE_AFTER if archiving else None
        changed = self._change(visible, memory_id, version, {"status": status, "purgeAt": due, "supersededBy": pointer})
        self._log(action, changed, role, session)
        return changed

    def recall(self, query: Any = None, limit: Any = 10, agent: Any = None,
               archived: Any = False) -> List[Dict[str, Any]]:
        if query is not None and not isinstance(query, str):
            raise records.RecordError("the query must be text")
        limit = self._limit(limit)
        if not isinstance(archived, bool):
            raise records.RecordError("archived must be true or false")
        visible = self._with_status(self._visible(agent), records.ARCHIVED if archived else records.ACTIVE)
        if not query or not query.strip():
            return self._noted(self.store.recent(visible, limit))
        found = self.store.search(visible, query, limit)
        if self.by_meaning and len(found) < limit:
            found += self._by_meaning(visible, query, limit - len(found), {doc["_id"] for doc in found})
        return self._noted(found)

    def _by_meaning(self, visible: List[Dict[str, str]], query: str, room: int, taken: set) -> List[Dict[str, Any]]:
        """The memories close in meaning that the words did not find; the word matches stand when this cannot run."""
        try:
            close = meaning.find(self.store, visible, query, self.by_meaning, self._embedder)
        except (meaning.Unavailable, store_module.Unavailable) as exc:
            self.warning = "search by meaning is on but could not be used (%s): these are word matches only" % exc
            return []
        return [doc for doc in close if doc["_id"] not in taken][:room]

    @staticmethod
    def _limit(limit: Any) -> int:
        if not isinstance(limit, int) or isinstance(limit, bool):
            raise records.RecordError("the limit must be a whole number")
        return max(1, min(limit, RECALL_MAX))

    def _id(self, memory_id: Any) -> str:
        if not isinstance(memory_id, str) or not ID_RE.match(memory_id):
            raise NotFound()
        return memory_id

    def _find(self, visible: List[Dict[str, str]], memory_id: Any) -> Dict[str, Any]:
        doc = self.store.get(visible, self._id(memory_id))
        if doc is None:
            raise NotFound()
        return doc

    def _in_use(self, visible: List[Dict[str, str]], memory_id: Any) -> Dict[str, Any]:
        """A memory that may be read or changed: an archived one has to be restored first."""
        doc = self._find(visible, memory_id)
        if doc["status"] == records.ARCHIVED:
            raise Archived()
        return doc

    def get(self, memory_id: Any, agent: Any = None) -> Dict[str, Any]:
        visible = self._visible(agent)
        doc = self._in_use(visible, memory_id)
        if not records.stale(doc):  # a read keeps a memory in use; it never makes a stale one fresh
            self.store.mark_used(visible, memory_id, dt.datetime.now(dt.timezone.utc))
        return self._noted([doc])[0]

    @staticmethod
    def _version(version: Any) -> int:
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise records.RecordError("give the version you read, a whole number from 1")
        return version

    def _lost(self, visible: List[Dict[str, str]], memory_id: str) -> Exception:
        """Why a change found nothing to change: someone else changed or removed it first."""
        return StaleVersion(self._find(visible, memory_id)["version"])

    def _change(self, visible: List[Dict[str, str]], memory_id: str, version: int,
                changes: Dict[str, Any]) -> Dict[str, Any]:
        # the store changes it only while it is still at this version, so no change overwrites another
        changed = self.store.change(visible, memory_id, version, changes)
        if changed is None:
            raise self._lost(visible, memory_id)
        return changed

    def history(self, memory_id: Any = None, agent: Any = None, limit: Any = RECALL_MAX) -> List[Dict[str, Any]]:
        """The audit log, newest first: the whole project's, or one memory's."""
        limit = self._limit(limit)
        if memory_id is not None:
            self._id(memory_id)
        return self.store.events(records.visible_events(self.project, records.role(agent)), memory_id, limit)

    def export(self, agent: Any = None) -> List[Dict[str, Any]]:
        """Every memory this caller can see, however many."""
        return self.store.everything(self._visible(agent))

    def plan_import(self, docs: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        """What an import of these documents would do with each. Nothing is written."""
        plan: Dict[str, List[Dict[str, Any]]] = {"add": [], "crew": [], "existing": [], "elsewhere": []}
        taken = self.store.existing([doc["_id"] for doc in docs])
        for doc in docs:
            # a crew memory belongs to every project; any other only to the one it was filed under
            if doc["scope"] != "crew" and doc["project"] != self.project:
                kind = "elsewhere"
            elif doc["_id"] in taken:
                kind = "existing"
            else:
                kind = "crew" if doc["scope"] == "crew" else "add"
            plan[kind].append(doc)
        return plan

    def import_memories(self, docs: List[Dict[str, Any]], approved_crew: Any = False, agent: Any = None,
                        session: Any = None) -> Dict[str, List[Dict[str, Any]]]:
        """Add the memories whose ids are free, and log each. The plan returned says what was done."""
        role, session = records.role(agent), records.session(session)
        plan = self.plan_import(docs)
        wanted, plan["add"] = plan["add"], []
        if approved_crew is True:
            wanted, plan["crew"] = wanted + plan["crew"], []
        unlogged: List[str] = []
        for doc in wanted:
            try:
                new = self.store.add(doc)
            except store_module.Unavailable as exc:
                message = ("%s, after %d of %d memories were imported: run the import again to add the rest"
                           % (exc, len(plan["add"]), len(wanted)))
                if unlogged:
                    message += ". " + self.warning
                raise store_module.Unavailable(message)
            if not new:  # saved by someone else since the plan was made
                plan["existing"].append(doc)
                continue
            plan["add"].append(doc)
            self.warning = None
            self._log("import", doc, role, session)
            if self.warning:
                unlogged.append(doc["_id"])
            if unlogged:
                self.warning = ("%d imported memories could not be written to the audit log: %s"
                                % (len(unlogged), ", ".join(unlogged)))
        return plan

    def update(self, memory_id: Any, version: Any, title: Any = None, body: Any = None, type: Any = None,
               tags: Any = None, agent: Any = None, approved: Any = False,
               session: Any = None) -> Dict[str, Any]:
        role, session = records.role(agent), records.session(session)
        visible = records.visible(self.project, role)
        version = self._version(version)
        changes = records.changes(title=title, body=body, type=type, tags=tags)
        doc = self._in_use(visible, memory_id)
        if doc["scope"] == "crew" and approved is not True:
            raise NotApproved("changing")
        if doc["version"] != version:
            raise StaleVersion(doc["version"])
        changes["confirmedAt"] = dt.datetime.now(dt.timezone.utc)
        changed = self._change(visible, memory_id, version, changes)
        self._log("update", changed, role, session)
        return changed

    def confirm(self, memory_id: Any, version: Any, agent: Any = None, approved: Any = False,
                session: Any = None) -> Dict[str, Any]:
        """Say a memory is still true: it counts as confirmed from now, at its next version."""
        role, session = records.role(agent), records.session(session)
        visible = records.visible(self.project, role)
        version = self._version(version)
        doc = self._in_use(visible, memory_id)
        if doc["scope"] == "crew" and approved is not True:
            raise NotApproved("confirming")
        if doc["version"] != version:
            raise StaleVersion(doc["version"])
        changed = self._change(visible, memory_id, version, {"confirmedAt": dt.datetime.now(dt.timezone.utc)})
        self._log("reconfirm", changed, role, session)  # not "confirm": see store.EVENT_ORDER
        return changed

    def share(self, memory_id: Any, version: Any, scope: Any, agent: Any = None,
              approved: Any = False, session: Any = None) -> Dict[str, Any]:
        """Widen who sees a memory: agent, then project, then crew."""
        role, session = records.role(agent), records.session(session)
        visible = records.visible(self.project, role)
        version = self._version(version)
        if scope not in records.SCOPES:
            raise records.RecordError("the scope must be one of %s" % ", ".join(records.SCOPES))
        doc = self._in_use(visible, memory_id)
        if records.SCOPES.index(scope) <= records.SCOPES.index(doc["scope"]):
            raise records.RecordError("that memory has %s scope: share only widens it" % doc["scope"])
        if scope == "crew" and approved is not True:
            raise NotApproved("making")
        if doc["version"] != version:
            raise StaleVersion(doc["version"])
        changes: Dict[str, Any] = {"scope": scope}
        if scope == "crew":
            changes.update(project=records.CREW_PROJECT, origin=doc["project"])
        changed = self._change(visible, memory_id, version, changes)
        self._log("share", changed, role, session, from_scope=doc["scope"])
        return changed

    def forget(self, memory_id: Any, agent: Any = None, approved: Any = False, session: Any = None) -> None:
        role, session = records.role(agent), records.session(session)
        visible = records.visible(self.project, role)
        doc = self._find(visible, memory_id)
        if doc["scope"] == "crew" and approved is not True:
            raise NotApproved("forgetting")
        if self.store.delete(visible, memory_id, doc["version"]) is None:
            raise self._lost(visible, memory_id)
        self._log("forget", doc, role, session)

    def close(self) -> None:
        self.store.close()

    def count(self) -> int:
        """The memories a caller without a role sees, which are those the index lists."""
        return self.store.count(self._with_status(self._visible(None), records.ACTIVE))

    def index(self) -> str:
        # project and crew memories are fetched apart, so newer ones of one never hide the other's
        docs = self._noted([doc for clause in self._with_status(self._visible(None), records.ACTIVE)
                            for doc in self.store.recent([clause], INDEX_FETCH)])
        return records.index_text(self.project, docs, self.count())


def open_memory(directory: Path, env: Mapping[str, str] = os.environ) -> Memory:
    try:
        uri = memconfig.uri(env)
    except memconfig.ConfigError as exc:
        raise store_module.Unavailable(str(exc))
    if not uri:
        raise store_module.Unavailable("setup has not run: run /memory:setup")
    memconfig.add_driver_path(env)
    store = store_module.MongoStore(uri)
    if memconfig.paused(env):
        try:
            store.check()  # started by hand, it is used as usual
        except store_module.AuthFailed:
            pass
        except store_module.Unavailable:
            store.close()
            raise store_module.Unavailable("memory is paused: run /memory:resume")
    try:
        by_meaning = meaning.from_config(memconfig.load(env))
    except memconfig.ConfigError:
        by_meaning = None
    return Memory(store, memproject.identify(directory), commit=memproject.head_commit(directory),
                  root=memproject.root(directory), by_meaning=by_meaning)


def _run(service: Memory, args: argparse.Namespace) -> None:
    command = args.command
    if command == "recall":
        found = service.recall(args.query, limit=args.limit, agent=args.agent, archived=args.archived)
        print(records.result_json(memories=[records.summary(d) for d in found]))
    elif command == "get":
        print(records.result_json(memory=records.read_view(service.get(args.id, args.agent))))
    elif command == "export":
        memexport.refuse_folder(args.file)  # before Path drops a trailing separator
        target = Path(os.path.expanduser(args.file)).absolute()
        memexport.refuse_existing(target)
        docs = service.export(args.agent)
        service.warning = memexport.write_new(target, records.export_json(service.project, docs))
        print("exported %d %s to %s" % (len(docs), "memory" if len(docs) == 1 else "memories", target))
    elif command == "import":
        if args.approved_crew and args.approved is None:
            raise records.RecordError("--approved-crew only works with --approved")
        source = Path(os.path.expanduser(args.file)).absolute()
        docs, code = memimport.read(source)  # all of it is checked before the database is asked
        if args.approved is None:
            print(records.import_preview(source, service.plan_import(docs), code))
        elif args.approved != code:
            raise memimport.ImportRefused(source, "it is not the file that was listed: preview it again")
        else:
            plan = service.import_memories(docs, approved_crew=args.approved_crew, agent=args.agent,
                                           session=args.session)
            print(records.import_done(source, plan))
    elif command == "import-notes":
        folder = Path(os.path.expanduser(args.folder)).absolute() if args.folder else \
            memnotes.default_folder(Path(args.dir).absolute())
        docs, skipped, code = memnotes.read(folder, service.project)
        if args.approved is None:
            print(records.notes_preview(folder, service.project, service.plan_import(docs), skipped, code))
        elif args.approved != code:
            raise memimport.ImportRefused(folder, "it is not what was listed: preview it again")
        else:
            print(records.import_done(folder, service.import_memories(docs, agent=args.agent, session=args.session)))
    elif command == "history":
        events = service.history(args.id, agent=args.agent, limit=args.limit)
        print(records.result_json(events=[records.event_view(e) for e in events]))
    elif command == "clean":
        print(records.result_json(candidates=service.clean(args.agent)))
    elif command == "purge":
        service.purge(args.id, args.version, agent=args.agent, approved=args.approved, session=args.session)
        print("deleted: %s" % args.id)
    elif command == "forget":
        service.forget(args.id, agent=args.agent, approved=args.approved, session=args.session)
        print("forgotten: %s" % args.id)
    else:
        if command == "share":
            doc = service.share(args.id, args.version, args.to, agent=args.agent, approved=args.approved,
                                session=args.session)
        elif command in ("confirm", "archive", "restore"):
            more = {"by": args.by} if command == "archive" else {}
            doc = getattr(service, command)(args.id, args.version, agent=args.agent, approved=args.approved,
                                            session=args.session, **more)
        else:
            body = sys.stdin.read() if args.body == "-" else args.body
            if command == "remember":
                doc = service.remember(title=args.title, body=body, type=args.type, tags=args.tag,
                                       agent=args.agent, session=args.session)
            else:
                doc = service.update(args.id, args.version, title=args.title, body=body, type=args.type,
                                     tags=[] if args.no_tags else args.tag, agent=args.agent,
                                     approved=args.approved, session=args.session)
        print(records.result_json(saved=records.summary(doc)))


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", default=os.environ.get("CLAUDE_PROJECT_DIR"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    commands.add_parser("index")
    recall = commands.add_parser("recall")
    recall.add_argument("query", nargs="?")
    recall.add_argument("--limit", type=int, default=10)
    recall.add_argument("--archived", action="store_true", help="the archived memories instead")
    clean = commands.add_parser("clean")
    get = commands.add_parser("get")
    history = commands.add_parser("history")
    history.add_argument("id", nargs="?")
    history.add_argument("--limit", type=int, default=RECALL_MAX)
    export = commands.add_parser("export")
    export.add_argument("file", help="a new file; an existing one is never overwritten")
    importing = commands.add_parser("import")
    importing.add_argument("file", help="a file export wrote")
    importing.add_argument("--approved", metavar="CODE",
                           help="the code the preview printed, once the user approved its list")
    importing.add_argument("--approved-crew", action="store_true", help="the user also approved its crew memories")
    notes = commands.add_parser("import-notes")
    notes.add_argument("folder", nargs="?", help="markdown files; without it, Claude Code's memory folder for the project")
    notes.add_argument("--approved", metavar="CODE", help="the code the preview printed, once the user approved its list")
    remember = commands.add_parser("remember")
    update = commands.add_parser("update")
    confirm = commands.add_parser("confirm")
    archive = commands.add_parser("archive")
    restore = commands.add_parser("restore")
    purge = commands.add_parser("purge")
    share = commands.add_parser("share")
    forget = commands.add_parser("forget")
    for command in (get, update, confirm, archive, restore, purge, share, forget):
        command.add_argument("id")
    for command in (remember, update):
        new = command is remember
        command.add_argument("--title", required=new)
        command.add_argument("--body", required=new, help="the text, or - to read it from standard input")
        command.add_argument("--type", choices=records.TYPES)
    remember.add_argument("--tag", action="append")
    tags = update.add_mutually_exclusive_group()
    tags.add_argument("--tag", action="append", help="repeat; replaces every tag")
    tags.add_argument("--no-tags", action="store_true")
    for command in (update, confirm, archive, restore, purge, share):
        command.add_argument("--version", type=int, required=True, help="the version you read")
    archive.add_argument("--by", help="the id of the memory that replaces it")
    share.add_argument("--to", required=True, choices=records.SCOPES[1:])
    for command in (recall, get, history, export, importing, notes, clean, remember, update, confirm, archive, restore,
                    purge, share, forget):
        command.add_argument("--agent", help="your role")
    for command in (importing, notes, remember, update, confirm, archive, restore, purge, share, forget):
        command.add_argument("--session")
    for command in (update, confirm, archive, restore, purge, share, forget):
        command.add_argument("--approved", action="store_true", help="the user approved this crew change")
    args = parser.parse_args(argv)
    args.dir = args.dir or os.getcwd()
    # checked however it was chosen: the documented --dir "$PWD" is the skill's own directory after a cd into it
    chosen = Path(args.dir).resolve()
    if SKILL_DIR in (chosen, *chosen.parents):
        print("memory: that directory is inside the memory skill, which is not your project: run from the "
              "project and pass its directory with --dir", file=sys.stderr)
        return 2
    try:
        service = open_memory(Path(args.dir))
        if args.command == "status":
            count = service.count()
            source = memconfig.ENV_URI if os.environ.get(memconfig.ENV_URI) else memconfig.config_path()
            print("database: answers\nproject: %s\nmemories: %d\nconnection string: from %s"
                  % (service.project, count, source))
        elif args.command == "index":
            print(service.index())
        else:
            _run(service, args)
            if service.warning:
                print("memory: warning: %s" % service.warning, file=sys.stderr)
    except records.RecordError as exc:
        print("memory: %s" % exc, file=sys.stderr)
        return 2
    except (store_module.Unavailable, NotFound) as exc:
        prefix = "memory is unavailable: " if isinstance(exc, store_module.Unavailable) else ""
        print("memory: %s%s" % (prefix, exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
