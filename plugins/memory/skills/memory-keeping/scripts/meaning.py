"""Search by meaning: vectors from an Ollama server on this machine, compared here.

Only a memory's title and body, and the query, are sent, and only to a server whose address is on this
machine. Nothing is sent unless the setting is on. A memory's vector is made the first time a search needs it
and kept in its own collection until the text changes.
"""

from __future__ import annotations

import hashlib
import json
import math
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, NamedTuple, Optional

DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "nomic-embed-text"
LOOPBACK = ("127.0.0.1", "localhost", "::1")
MIN_SCORE = 0.6  # cosine: below this a memory is not close enough in meaning to be returned
BATCH = 32
MAX_NEW = 200  # vectors made by one search; the rest wait for the next
TIMEOUT = 30


class Unavailable(Exception):
    """Search by meaning cannot be used now. The message never holds a memory's text."""


class Settings(NamedTuple):
    url: str
    model: str


def check_address(url: Any) -> str:
    """The address, when it is an http server on this machine; ValueError otherwise."""
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018 - raises on a bad port
    except (ValueError, AttributeError):
        raise ValueError("that is not a web address")
    if parts.scheme != "http" or host not in LOOPBACK:
        raise ValueError("the address must be http on this machine (127.0.0.1, localhost or ::1), "
                         "so no memory text leaves it")
    return url.rstrip("/")


def from_config(config: Dict[str, Any]) -> Optional[Settings]:
    """The settings when search by meaning is on, None when it is off."""
    found = config.get("meaning")
    if not isinstance(found, dict) or found.get("on") is not True:
        return None
    url, model = found.get("url", DEFAULT_URL), found.get("model", DEFAULT_MODEL)
    return Settings(url if isinstance(url, str) else "", model if isinstance(model, str) and model else DEFAULT_MODEL)


def embed(settings: Settings, texts: List[str]) -> List[List[float]]:
    """One vector per text, from the local Ollama server."""
    try:
        address = check_address(settings.url)
    except ValueError as exc:
        raise Unavailable(str(exc))
    body = json.dumps({"model": settings.model, "input": texts}).encode("utf-8")
    request = urllib.request.Request(address + "/api/embed", data=body, headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # no proxy: it is this machine or nothing
    try:
        with opener.open(request, timeout=TIMEOUT) as reply:
            data = json.loads(reply.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise Unavailable("the Ollama server answered %d: is the model %s pulled?" % (exc.code, settings.model))
    except (OSError, ValueError):
        raise Unavailable("the Ollama server at %s does not answer" % address)
    vectors = data.get("embeddings") if isinstance(data, dict) else None
    if (not isinstance(vectors, list) or len(vectors) != len(texts)
            or not all(isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v) for v in vectors)):
        raise Unavailable("the Ollama server gave an answer that is not vectors")
    return [[float(x) for x in v] for v in vectors]


def cosine(a: List[float], b: List[float]) -> float:
    if len(a) != len(b):
        return 0.0
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b)) / norm if norm else 0.0


def digest(settings: Settings, doc: Dict[str, Any]) -> str:
    """Names the text and the model a vector was made from, so a changed memory gets a new one."""
    return hashlib.sha256("\0".join((settings.model, doc["title"], doc["body"])).encode("utf-8")).hexdigest()[:16]


def find(store: Any, visible: List[Dict[str, str]], query: str, settings: Settings,
         embedder: Callable = embed) -> List[Dict[str, Any]]:
    """The visible memories close in meaning to the query, closest first. Visibility is the caller's."""
    docs = store.everything(visible)
    if not docs:
        return []
    known = store.vectors([doc["_id"] for doc in docs])
    marks = {doc["_id"]: digest(settings, doc) for doc in docs}
    vectors = {key: vector for key, (mark, vector) in known.items() if marks.get(key) == mark}
    missing = [doc for doc in docs if doc["_id"] not in vectors][:MAX_NEW]
    made = []
    for start in range(0, len(missing), BATCH):
        part = missing[start:start + BATCH]
        for doc, vector in zip(part, embedder(settings, ["%s\n%s" % (doc["title"], doc["body"]) for doc in part])):
            vectors[doc["_id"]] = vector
            made.append((doc["_id"], marks[doc["_id"]], vector))
    if made:
        store.save_vectors(made)
    wanted = embedder(settings, [query])[0]
    scored = [(cosine(wanted, vectors[doc["_id"]]), doc) for doc in docs if doc["_id"] in vectors]
    scored = [(score, doc) for score, doc in scored if score >= MIN_SCORE]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [doc for _, doc in scored]
