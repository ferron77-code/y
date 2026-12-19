"""The HQ web app: a small local server (Python standard library only) and one page.

It listens on this computer only (127.0.0.1) unless started with --lan, which
lets a phone on the same Wi-Fi open it. Every request needs the access key that
`serve` prints; the page keeps it in a cookie after the first visit."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import store, views

PAGE = Path(__file__).with_name("static") / "app.html"
MAX_BODY = 64 * 1024


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class App:
    def __init__(self, db_path, thresholds: dict, key: str | None = None):
        self.db_path = str(db_path)
        self.thresholds = thresholds
        self.key = key or secrets.token_urlsafe(16)
        self.lock = threading.Lock()
        store.open_db(self.db_path).close()  # create any missing tables once

    def db(self):
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        return db

    # ---- routes: (method, path) -> handler(query, body) -> (status, payload)

    def get(self, path: str, q: dict):
        db = self.db()
        try:
            if path == "/api/overview":
                return 200, views.overview(db)
            if path == "/api/suppliers":
                return 200, views.suppliers(db, q.get("kind", "supplier"), q.get("q", ""),
                                            q.get("set"), q.get("model"))
            if path == "/api/supplier":
                found = views.supplier(db, q.get("domain", ""))
                return (200, found) if found else (404, {"error": "no such supplier"})
            if path == "/api/products":
                with self.lock:
                    return 200, views.products(db, self.thresholds, now(), q.get("niche"))
            if path == "/api/board":
                return 200, views.board(db)
            return 404, {"error": "not found"}
        finally:
            db.close()

    def post(self, path: str, body: dict):
        with self.lock:
            db = store.open_db(self.db_path)
            try:
                d = body.get("domain", "")
                if path == "/api/board/add":
                    return 200, store.add_card(db, d, now(), body.get("stage") or "to_contact")
                if path == "/api/board/move":
                    return 200, store.move_card(db, d, body["stage"], body.get("before"), now())
                if path == "/api/board/update":
                    return 200, store.update_card(db, d, body, now())
                if path == "/api/board/remove":
                    store.remove_card(db, d, now())
                    return 200, {"ok": True}
                if path == "/api/terms":
                    store.put_terms(db, d, body, now())
                    return 200, {"ok": True}
                if path == "/api/contacts":
                    cid = store.add_contact(db, d, body.get("kind", ""), body.get("label"),
                                            body.get("value", ""), body.get("source"), "web", now())
                    return 200, {"id": cid}
                if path == "/api/contacts/delete":
                    store.delete_contact(db, int(body["id"]))
                    return 200, {"ok": True}
                return 404, {"error": "not found"}
            except KeyError as e:
                return 400, {"error": str(e.args[0]) if e.args else "missing field"}
            except ValueError as e:
                return 400, {"error": str(e)}
            finally:
                db.close()


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "HQ"

        def log_message(self, fmt, *args):  # keep the terminal quiet
            pass

        def _authorized(self, q: dict) -> bool:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            given = q.get("key") or (cookie["hq_key"].value if "hq_key" in cookie else "")
            return secrets.compare_digest(given, app.key)

        def _send(self, status, payload, ctype="application/json", extra=None):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _query(self):
            url = urlparse(self.path)
            return url.path, {k: v[-1] for k, v in parse_qs(url.query).items()}

        def do_GET(self):
            path, q = self._query()
            if not self._authorized(q):
                return self._send(HTTPStatus.UNAUTHORIZED, b"Open the link that `hq serve` printed.",
                                  "text/plain; charset=utf-8")
            if path in ("/", "/index.html"):
                extra = {"Set-Cookie": f"hq_key={app.key}; Path=/; HttpOnly; SameSite=Strict"}
                if "key" in q:  # drop the key from the address bar once the cookie is set
                    extra["Location"] = "/"
                    return self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", extra)
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8", extra)
            status, payload = app.get(path, q)
            self._send(status, payload)

        def do_POST(self):
            path, q = self._query()
            if not self._authorized(q):
                return self._send(HTTPStatus.UNAUTHORIZED, {"error": "no access key"})
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_BODY:
                return self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "too large"})
            try:
                body = json.loads(self.rfile.read(size) or b"{}")
            except json.JSONDecodeError:
                return self._send(400, {"error": "bad JSON"})
            status, payload = app.post(path, body if isinstance(body, dict) else {})
            self._send(status, payload)

    return Handler


def serve(app: App, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(app))
