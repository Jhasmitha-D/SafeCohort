"""POST a query to /count and get back a count or a refusal, never a record."""
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from time import monotonic

import duckdb
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse

from .engine import PrivateCounter, Refused, UnknownTerm
from .model import Query
from .pages import add_pages, error_reply
from .uploads import FORM, add_uploads

PAGE = Path(__file__).parent / "page.html"
MAX_BODY = 10_000  # bytes, far more than ten criteria need
MAX_PER_VISITOR = 60  # queries a minute
MAX_PER_MINUTE = 600  # from all visitors together


class LimitBody:
    """Turn away a large request before it is held in memory."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/upload":  # only exists when uploads are on
            return await self.app(scope, receive, send)
        body, more = b"", True
        while more:  # count what arrives, because the size header can be missing or wrong
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > MAX_BODY:
                return await error_reply(Request(scope), 413, "The query is too long.")(scope, receive, send)
        parts = [{"type": "http.request", "body": body, "more_body": False}]

        async def replay():
            return parts.pop() if parts else await receive()

        await self.app(scope, replay, send)


class Counts:
    """Holds the counter for the current store, and swaps it when a new dataset is loaded."""

    def __init__(self, store: str, history: str | None):
        self._store, self._history, self._lock = store, history, Lock()
        self._counter = PrivateCounter(store, history) if Path(store).exists() else None

    @contextmanager
    def current(self):
        with self._lock:
            if not self._counter:
                raise HTTPException(409, "Load a dataset first.")
            yield self._counter

    @contextmanager
    def replacing(self):
        with self._lock:
            if self._counter:
                self._counter.close()
                self._counter = None
            try:
                yield self._store
            finally:  # after a failed build the old store is still there
                if Path(self._store).exists():
                    self._counter = PrivateCounter(self._store, self._history)


def create_app(store: str, history: str | None = None, notice: str = "",
               upload_key: str | None = None, drug_names: str | None = None) -> FastAPI:
    """Uploads are off unless `upload_key`, the path of the secret key, is given."""
    counts = Counts(store, history)
    recent = deque()  # (time, visitor) of every query in the last minute
    app = FastAPI(title="Private patient counts", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LimitBody)

    def readable(*tables):
        with duckdb.connect(store, read_only=True) as db:
            for table in tables:
                db.execute(f"SELECT 1 FROM {table} LIMIT 1")

    add_pages(app, {
        "Patient data": lambda: readable("patients", "conditions", "medications", "observations"),
        "Privacy and quality reports": lambda: readable("rule_counts", "privacy_risk"),
    })

    @app.exception_handler(RequestValidationError)
    def invalid(request, error):
        # Say what is wrong without echoing the input.
        detail = [{"loc": e["loc"], "msg": e["msg"]} for e in error.errors()]
        return error_reply(request, 422, detail)

    @app.post("/count")
    def count(query: Query, request: Request) -> dict[str, int]:
        now, visitor = monotonic(), request.client.host if request.client else None
        while recent and now - recent[0][0] > 60:
            recent.popleft()
        mine = sum(who == visitor for _, who in list(recent))
        if mine >= MAX_PER_VISITOR or len(recent) >= MAX_PER_MINUTE:
            raise HTTPException(429, "Too many queries. Wait a minute, then try again.")
        recent.append((now, visitor))
        try:
            with counts.current() as counter:
                return {"count": counter.count(query)}
        except Refused as refusal:
            raise HTTPException(403, str(refusal))
        except UnknownTerm as unknown:
            raise HTTPException(404, str(unknown))

    @app.get("/terms")
    def terms() -> list[dict]:
        """Every diagnosis, drug and lab that enough patients have to be searched for."""
        with counts.current() as counter:
            return counter.terms

    @app.get("/quality")
    def quality() -> dict[str, list]:
        """Totals only: rows per file and cleaning rule, and the privacy risk scores."""
        with counts.current(), duckdb.connect(store, read_only=True) as db:
            return {
                "files": db.execute("SELECT * FROM input_files ORDER BY source_file").fetchall(),
                "rules": db.execute("SELECT * FROM rule_counts ORDER BY ALL").fetchall(),
                "risk": db.execute("SELECT * FROM privacy_risk ORDER BY ALL").fetchall(),
            }

    @app.get("/", include_in_schema=False)
    @app.head("/", include_in_schema=False)  # uptime monitors often send HEAD
    def page():
        form = FORM.read_text(encoding="utf-8") if upload_key else ""
        return HTMLResponse(PAGE.read_text(encoding="utf-8").replace("<!-- notice -->", notice)
                            .replace("<!-- upload -->", form))

    if upload_key:
        add_uploads(app, counts, upload_key, drug_names)

    return app
