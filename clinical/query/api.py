"""POST a query to /count and get back a count or a refusal, never a record."""
from pathlib import Path

import duckdb
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse

from .engine import PrivateCounter, Refused
from .model import Query
from .pages import add_pages, error_reply

PAGE = Path(__file__).parent / "page.html"
MAX_BODY = 10_000  # bytes, far more than ten criteria need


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
    app = FastAPI(title="Private patient counts")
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
        try:
            return {"count": counter.count(query)}
        except Refused as refusal:
            raise HTTPException(403, str(refusal))

    @app.get("/quality")
    def quality() -> dict[str, list]:
        """Totals only: rows per cleaning rule, and the privacy risk scores."""
        with duckdb.connect(store, read_only=True) as db:
            return {
                "rules": db.execute("SELECT * FROM rule_counts ORDER BY ALL").fetchall(),
                "risk": db.execute("SELECT * FROM privacy_risk ORDER BY ALL").fetchall(),
            }

    @app.get("/", include_in_schema=False)
    @app.head("/", include_in_schema=False)  # uptime monitors often send HEAD
    def page():
        return HTMLResponse(PAGE.read_text(encoding="utf-8").replace("<!-- notice -->", notice))

    return app
