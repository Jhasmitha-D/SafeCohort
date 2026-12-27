"""POST a query to /count and get back a count or a refusal, never a record."""
from fastapi import FastAPI, HTTPException

from .engine import PrivateCounter, Refused
from .model import Query


def create_app(store: str, history: str | None = None) -> FastAPI:
    counter = PrivateCounter(store, history)
    app = FastAPI(title="Private patient counts")

    @app.post("/count")
    def count(query: Query) -> dict[str, int]:
        try:
            return {"count": counter.count(query)}
        except Refused as refusal:
            raise HTTPException(403, str(refusal))

    return app
