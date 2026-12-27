"""POST a query to /count and get back a count or a refusal, never a record."""
from pathlib import Path

import duckdb
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from .engine import PrivateCounter, Refused
from .model import Query

PAGE = Path(__file__).parent / "page.html"


def create_app(store: str, history: str | None = None) -> FastAPI:
    counter = PrivateCounter(store, history)
    app = FastAPI(title="Private patient counts")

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
    def page():
        return FileResponse(PAGE)

    return app
