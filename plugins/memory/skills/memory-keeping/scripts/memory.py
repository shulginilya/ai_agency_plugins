#!/usr/bin/env python3
"""Save, find, read, change, confirm, share, forget, export and import memories, and list what changed.

    memory.py [--dir DIR] status
    memory.py [--dir DIR] index
    memory.py [--dir DIR] recall [QUERY] [--limit N] [--agent A]
    memory.py [--dir DIR] get ID [--agent A]
    memory.py [--dir DIR] remember --title T --body B|- [--type TYPE] [--tag T]... [--agent A] [--session S]
    memory.py [--dir DIR] update ID --version N [--title T] [--body B|-] [--type TYPE] [--tag T... | --no-tags]
    memory.py [--dir DIR] confirm ID --version N
    memory.py [--dir DIR] share ID --version N --to project|crew
    memory.py [--dir DIR] forget ID
    memory.py [--dir DIR] history [ID] [--limit N] [--agent A]
    memory.py [--dir DIR] export FILE [--agent A]
    memory.py [--dir DIR] import FILE [--approved CODE [--approved-crew]] [--agent A] [--session S]

import writes nothing without --approved and the code its preview printed, so only
the listed file is written, and no crew memory without --approved-crew too: give
each only after the user saw the list and approved it.
update, confirm, share and forget also take --agent, --session and --approved.
DIR picks the project (default: CLAUDE_PROJECT_DIR, else the current
directory). Run remember, update, confirm, share and forget only when the user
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
import memexport  # noqa: E402
import memimport  # noqa: E402
import memproject  # noqa: E402
import records  # noqa: E402
import store as store_module  # noqa: E402

ID_RE = re.compile(r"^[0-9a-f]{16}$")
SKILL_DIR = Path(__file__).resolve().parent.parent
INDEX_FETCH = 300  # more than the list can hold of the shortest entries
RECALL_MAX = 50


class NotFound(Exception):
    def __init__(self) -> None:
        super().__init__("no memory with that id in this project")


class NotApproved(records.RecordError):
    def __init__(self, what: str) -> None:
        super().__init__("%s a crew memory needs the user's approval: ask, then say they approved" % what)


class StaleVersion(records.RecordError):
    def __init__(self, version: int) -> None:
        super().__init__("that memory is at version %d now: read it again before changing it" % version)


class Memory:
    def __init__(self, store: Any, project: str, commit: Optional[str] = None):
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

    def recall(self, query: Any = None, limit: Any = 10, agent: Any = None) -> List[Dict[str, Any]]:
        if query is not None and not isinstance(query, str):
            raise records.RecordError("the query must be text")
        limit = self._limit(limit)
        visible = self._visible(agent)
        if not query or not query.strip():
            return self.store.recent(visible, limit)
        return self.store.search(visible, query, limit)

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

    def get(self, memory_id: Any, agent: Any = None) -> Dict[str, Any]:
        visible = self._visible(agent)
        doc = self._find(visible, memory_id)
        if not records.stale(doc):  # a read keeps a memory in use; it never makes a stale one fresh
            self.store.mark_used(visible, memory_id, dt.datetime.now(dt.timezone.utc))
        return doc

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
        doc = self._find(visible, memory_id)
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
        doc = self._find(visible, memory_id)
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
        doc = self._find(visible, memory_id)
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
        return self.store.count(self._visible(None))

    def index(self) -> str:
        # project and crew memories are fetched apart, so newer ones of one never hide the other's
        docs = [doc for clause in self._visible(None) for doc in self.store.recent([clause], INDEX_FETCH)]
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
    return Memory(store, memproject.identify(directory), commit=memproject.head_commit(directory))


def _run(service: Memory, args: argparse.Namespace) -> None:
    command = args.command
    if command == "recall":
        found = service.recall(args.query, limit=args.limit, agent=args.agent)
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
    elif command == "history":
        events = service.history(args.id, agent=args.agent, limit=args.limit)
        print(records.result_json(events=[records.event_view(e) for e in events]))
    elif command == "forget":
        service.forget(args.id, agent=args.agent, approved=args.approved, session=args.session)
        print("forgotten: %s" % args.id)
    else:
        if command == "share":
            doc = service.share(args.id, args.version, args.to, agent=args.agent, approved=args.approved,
                                session=args.session)
        elif command == "confirm":
            doc = service.confirm(args.id, args.version, agent=args.agent, approved=args.approved,
                                  session=args.session)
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
    remember = commands.add_parser("remember")
    update = commands.add_parser("update")
    confirm = commands.add_parser("confirm")
    share = commands.add_parser("share")
    forget = commands.add_parser("forget")
    for command in (get, update, confirm, share, forget):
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
    for command in (update, confirm, share):
        command.add_argument("--version", type=int, required=True, help="the version you read")
    share.add_argument("--to", required=True, choices=records.SCOPES[1:])
    for command in (recall, get, history, export, importing, remember, update, confirm, share, forget):
        command.add_argument("--agent", help="your role")
    for command in (importing, remember, update, confirm, share, forget):
        command.add_argument("--session")
    for command in (update, confirm, share, forget):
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
