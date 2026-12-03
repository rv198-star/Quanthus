"""Read-only HTTP transport for the scheduler ops view.

The server exposes exactly the four query entries fixed for v1 plus the
projection bootstrap and the static page. It implements GET/HEAD only:
every other method returns 405 and there is no write, trigger, cancel,
rerun, pause or tuning route anywhere in the module. State never mutates;
the projection file is reloaded from disk when its mtime changes so the
page can be refreshed without touching any execution authority.

Binding defaults to loopback. This is a local operator tool, not a service:
deploying it on a node or opening external ports is out of scope for v1.
"""

from __future__ import annotations

import json
import mimetypes
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer
from wsgiref.simple_server import make_server as _make

StartResponse = Callable[[str, list[tuple[str, str]]], object]


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    content_type: str = "application/json"


def _json(payload: Any, status: int = 200) -> HttpResponse:
    return HttpResponse(
        status=status,
        body=json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8"),
    )


def _error(status: int, message: str) -> HttpResponse:
    code = int(status)
    return _json({"error": message, "status": code}, status=code)


class ProjectionStore:
    """Lazy mtime-checked reload of the projection document."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._mtime_ns: int | None = None
        self._document: dict[str, Any] | None = None

    def current(self) -> dict[str, Any]:
        try:
            stat = self._path.stat()
        except OSError:
            raise ProjectionUnavailableError(
                "projection file is unreadable: " + str(self._path)
            ) from None
        if self._document is None or self._mtime_ns != stat.st_mtime_ns:
            try:
                payload = json.loads(self._path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ProjectionUnavailableError(
                    "projection file is not valid JSON: " + str(exc)
                ) from exc
            if not isinstance(payload, dict) or "tasks" not in payload:
                raise ProjectionUnavailableError("projection file does not look like a projection")
            self._document = payload
            self._mtime_ns = stat.st_mtime_ns
        return self._document


class ProjectionUnavailableError(RuntimeError):
    pass


class OpsViewApplication:
    """Dependency-free WSGI app with a fixed read-only route table."""

    def __init__(self, store: ProjectionStore, web_dir: Path | None = None) -> None:
        self._store = store
        self._web_dir = web_dir

    def __call__(self, environ: Mapping[str, Any], start_response: StartResponse) -> list[bytes]:
        method = str(environ.get("REQUEST_METHOD", "GET")).upper()
        path = str(environ.get("PATH_INFO", "/"))
        query = urllib.parse.parse_qs(str(environ.get("QUERY_STRING", "")))
        if method not in {"GET", "HEAD"}:
            response = _error(
                HTTPStatus.METHOD_NOT_ALLOWED, "read-only interface: only GET is implemented"
            )
            return self._send(response, start_response, head=method == "HEAD")
        try:
            response = self._route(path, query)
        except ProjectionUnavailableError as exc:
            response = _error(HTTPStatus.SERVICE_UNAVAILABLE, str(exc))
        return self._send(response, start_response, head=method == "HEAD")

    @staticmethod
    def _send(response: HttpResponse, start_response: StartResponse, head: bool) -> list[bytes]:
        status_line = str(response.status) + " " + HTTPStatus(response.status).phrase
        headers = [
            ("Content-Type", response.content_type),
            ("Content-Length", str(len(response.body))),
            ("Cache-Control", "no-store"),
        ]
        start_response(status_line, headers)
        return [b"" if head else response.body]

    def _route(self, path: str, query: Mapping[str, list[str]]) -> HttpResponse:
        if path in {"/", "/index.html"}:
            return self._static("index.html")
        if path.startswith("/static/"):
            return self._static(path[len("/static/") :])
        if path == "/ops/v1/projection":
            return _json(self._store.current())
        if path == "/ops/v1/tasks":
            return self._tasks(query)
        if path == "/ops/v1/obligations":
            return self._obligations(query)
        if path.startswith("/ops/v1/attempts/"):
            attempt_id = urllib.parse.unquote(path[len("/ops/v1/attempts/") :])
            return self._attempt(attempt_id)
        if path == "/ops/v1/resources-and-locks":
            return self._resources_and_locks()
        if path == "/ops/v1/sources":
            return _json(self._store.current()["freshness"])
        return _error(HTTPStatus.NOT_FOUND, "no such read-only route: " + path)

    def _static(self, name: str) -> HttpResponse:
        if self._web_dir is None:
            return _error(HTTPStatus.NOT_FOUND, "no web directory configured")
        if not name or "/" in name or name.startswith("."):
            return _error(HTTPStatus.NOT_FOUND, "not a static resource")
        candidate = self._web_dir / name
        if not candidate.is_file():
            return _error(HTTPStatus.NOT_FOUND, "static resource not found: " + name)
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if candidate.suffix == ".js":
            content_type = "text/javascript"
        try:
            body = candidate.read_bytes()
        except OSError:
            return _error(HTTPStatus.NOT_FOUND, "static resource unreadable: " + name)
        return HttpResponse(status=200, body=body, content_type=content_type)

    def _tasks(self, query: Mapping[str, list[str]]) -> HttpResponse:
        document = self._store.current()
        tasks = list(document["tasks"])
        node = _first(query, "node")
        category = _first(query, "category")
        state = _first(query, "state")
        if node:
            tasks = [task for task in tasks if task["node"] == node]
        if category:
            tasks = [task for task in tasks if task["category"] == category]
        if state:
            tasks = [task for task in tasks if task["state"] == state]
        return _json(
            {
                "generated_at": document["generated_at"],
                "projection_mode": document["projection_mode"],
                "registry_revision": document["registry_revision"],
                "count": len(tasks),
                "tasks": tasks,
            }
        )

    def _obligations(self, query: Mapping[str, list[str]]) -> HttpResponse:
        document = self._store.current()
        obligations = list(document["obligations"])
        task_id = _first(query, "task_id")
        outcome = _first(query, "business_outcome")
        backfill = _first(query, "backfill")
        if task_id:
            obligations = [item for item in obligations if item["task_id"] == task_id]
        if outcome:
            obligations = [item for item in obligations if item["business_outcome"] == outcome]
        if backfill in {"true", "1"}:
            obligations = [item for item in obligations if item["is_backfill"] or item["is_rerun"]]
        return _json(
            {
                "generated_at": document["generated_at"],
                "count": len(obligations),
                "obligations": obligations,
            }
        )

    def _attempt(self, attempt_id: str) -> HttpResponse:
        document = self._store.current()
        for attempt in document["attempts"]:
            if attempt["attempt_id"] == attempt_id:
                return _json(attempt)
        return _error(HTTPStatus.NOT_FOUND, "unknown attempt_id: " + attempt_id)

    def _resources_and_locks(self) -> HttpResponse:
        document = self._store.current()
        return _json(
            {
                "generated_at": document["generated_at"],
                "nodes": document["nodes"],
                "conflicts": document["conflicts"],
                "schedule": document["schedule"],
            }
        )


def _first(query: Mapping[str, list[str]], key: str) -> str | None:
    values = query.get(key)
    if not values:
        return None
    return values[0]


def make_server(
    projection_path: Path,
    web_dir: Path | None,
    host: str,
    port: int,
) -> WSGIServer:
    """Build a stdlib WSGI server. The caller owns the serve loop."""
    class QuietHandler(WSGIRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002  # type: ignore[no-untyped-def]
            return

    application = OpsViewApplication(ProjectionStore(projection_path), web_dir)
    server: WSGIServer = _make(host, port, application, handler_class=QuietHandler)
    return server
