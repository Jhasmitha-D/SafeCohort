"""POST a query to /count and get back a count or a refusal, never a record."""
from collections import deque
from pathlib import Path
from time import monotonic

import duckdb
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse

from .engine import PrivateCounter, Refused, UnknownTerm
from .model import Query
from .pages import add_pages, error_reply

PAGE = Path(__file__).parent / "page.html"
MAX_BODY = 10_000  # bytes, far more than ten criteria need
MAX_PER_MINUTE = 300  # queries from all visitors together


class LimitBody:
    """Turn away a large request before it is held in memory."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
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


def create_app(store: str, history: str | None = None, notice: str = "") -> FastAPI:
    counter = PrivateCounter(store, history)
    recent = deque(maxlen=MAX_PER_MINUTE)  # when the latest queries came in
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
    def count(query: Query) -> dict[str, int]:
        now = monotonic()
        if len(recent) == MAX_PER_MINUTE and now - recent[0] < 60:
            raise HTTPException(429, "Too many queries. Wait a minute, then try again.")
        recent.append(now)
        try:
            return {"count": counter.count(query)}
        except Refused as refusal:
            raise HTTPException(403, str(refusal))
        except UnknownTerm as unknown:
            raise HTTPException(404, str(unknown))

    @app.get("/terms")
    def terms() -> list[dict]:
        """Every diagnosis, drug and lab that enough patients have to be searched for."""
        return counter.terms

    @app.get("/quality")
    def quality() -> dict[str, list]:
        """Totals only: rows per file and cleaning rule, and the privacy risk scores."""
        with duckdb.connect(store, read_only=True) as db:
            return {
                "files": db.execute("SELECT * FROM input_files ORDER BY source_file").fetchall(),
                "rules": db.execute("SELECT * FROM rule_counts ORDER BY ALL").fetchall(),
                "risk": db.execute("SELECT * FROM privacy_risk ORDER BY ALL").fetchall(),
            }

    @app.get("/", include_in_schema=False)
    @app.head("/", include_in_schema=False)  # uptime monitors often send HEAD
    def page():
        return HTMLResponse(PAGE.read_text(encoding="utf-8").replace("<!-- notice -->", notice))

    return app
