"""POST a query to /count and get back a count or a refusal, never a record."""

import json
from collections import deque
from contextlib import contextmanager, suppress
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Annotated

import duckdb
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, RedirectResponse

from . import messages
from .engine import MIN_COUNT, QUESTION, PrivateCounter, Refused, UnknownTerm, UnusableStore
from .model import Criterion, Query
from .pages import add_pages, error_reply
from .uploads import FORM, add_uploads

PAGE = Path(__file__).parent / "page.html"
MAX_BODY = 10_000
MAX_PER_VISITOR = 60
MAX_PER_MINUTE = 600

ABOUT = (
    "Counts patients by diagnosis, drug or lab value. "
    "It never returns a record, and refuses any count under 10."
)
DIABETES = {"type": "diagnosis", "code": "44054006"}
EXAMPLES = {
    "research question": {
        "summary": (
            "Research question: adults with type 2 diabetes "
            "and HbA1c above 5.7% after starting metformin"
        ),
        "value": json.loads(QUESTION.read_text()),
    },
    "diagnosis": {
        "summary": "By diagnosis: everyone with type 2 diabetes",
        "value": {"criteria": [DIABETES]},
    },
    "lab value": {
        "summary": "By lab value: HbA1c above 5.7%",
        "value": {"criteria": [{"type": "lab", "code": "4548-4", "above": 5.7}]},
    },
    "drug": {
        "summary": "By drug: anyone who took metformin",
        "value": {"criteria": [{"type": "drug", "code": "metformin"}]},
    },
    "under 10": {
        "summary": "Attack: narrow the search to a few people. Refused",
        "value": {"criteria": [{**DIABETES, "max_age": 5}]},
    },
    "patient list": {
        "summary": (
            "Attack: ask for patient IDs too. Blocked, because the API can only return a count"
        ),
        "value": {"criteria": [{**DIABETES, "show": "patient_id"}]},
    },
}
YOUNG = Query(criteria=[{**DIABETES, "max_age": 5}])


def documented(description: str, reply: dict) -> dict:
    return {"description": description, "content": {"application/json": {"example": reply}}}


ERRORS = {
    403: documented(
        "`count_refused`: the count is under 10, or could be combined with earlier ones to expose "
        "someone. The reply never says which",
        messages.refusal(YOUNG, [{**DIABETES, "name": "Diabetes", "unit": None}], MIN_COUNT),
    ),
    404: documented(
        "`unknown_term`: no such code, or a rare one. Both get the same reply",
        messages.unknown_term(
            Criterion(type="drug", code="metformine"),
            [{"type": "drug", "code": "metformin", "name": "metformin"}],
            MIN_COUNT,
        ),
    ),
    413: documented("`query_too_long`", messages.too_long(MAX_BODY)),
    422: documented(
        "`invalid_query`: what to fix, field by field",
        messages.invalid(
            [{"type": "extra_forbidden", "loc": ("body", "criteria", 0, "show"), "msg": ""}]
        ),
    ),
    429: documented("`too_many_queries`", messages.too_many(MAX_PER_VISITOR, MAX_PER_MINUTE)),
}


class LimitBody:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/upload":
            return await self.app(scope, receive, send)
        body, more = b"", True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > MAX_BODY:
                return await error_reply(Request(scope), 413, messages.too_long(MAX_BODY))(
                    scope, receive, send
                )
        parts = [{"type": "http.request", "body": body, "more_body": False}]

        async def replay():
            return parts.pop() if parts else await receive()

        await self.app(scope, replay, send)


class Counts:
    """Holds the counter for the current store, and swaps it when a new dataset is loaded."""

    def __init__(self, store: str, history: str | None, replaceable: bool):
        self._store = store
        self._history = history
        self._lock = Lock()
        self._counter = None
        self._missing = "Load a dataset first."
        try:
            self._open()
        except UnusableStore:
            if not replaceable:
                raise
            self._missing = (
                "The stored data is from an older version or damaged. Load the dataset again."
            )

    def _open(self):
        if Path(self._store).exists():
            self._counter = PrivateCounter(self._store, self._history)

    @contextmanager
    def current(self):
        with self._lock:
            if not self._counter:
                raise HTTPException(409, self._missing)
            yield self._counter

    @contextmanager
    def replacing(self):
        with self._lock:
            if self._counter:
                self._counter.close()
                self._counter = None
            try:
                yield self._store
            finally:
                with suppress(UnusableStore):
                    self._open()


class QueryLimit:
    def __init__(self):
        self._recent = deque()

    def check(self, visitor: str | None):
        now = monotonic()
        while self._recent and now - self._recent[0][0] > 60:
            self._recent.popleft()
        from_visitor = sum(who == visitor for _, who in list(self._recent))
        if from_visitor >= MAX_PER_VISITOR or len(self._recent) >= MAX_PER_MINUTE:
            reply = messages.too_many(MAX_PER_VISITOR, MAX_PER_MINUTE)
            raise HTTPException(429, reply, {"Retry-After": "60"})
        self._recent.append((now, visitor))


def create_app(
    store: str,
    history: str | None = None,
    upload_key: str | None = None,
    drug_names: str | None = None,
    api_only: bool = False,
) -> FastAPI:
    """Uploads are off unless `upload_key`, the path of the secret key, is given."""
    counts = Counts(store, history, replaceable=bool(upload_key))
    limit = QueryLimit()
    app = FastAPI(
        title="SafeCohort query API",
        description=ABOUT,
        redoc_url=None,
        docs_url="/docs" if api_only else None,
        openapi_url="/openapi.json" if api_only else None,
    )
    app.add_middleware(LimitBody)

    def read(*queries):
        with counts.current(), duckdb.connect(store, read_only=True) as database:
            return [database.execute(query).fetchall() for query in queries]

    def readable(*tables):
        read(*(f"SELECT 1 FROM {table} LIMIT 1" for table in tables))

    add_pages(
        app,
        {
            "Patient data": lambda: readable(
                "patients", "conditions", "medications", "observations"
            ),
            "Privacy and quality reports": lambda: readable("rule_counts", "privacy_risk"),
        },
    )

    @app.exception_handler(RequestValidationError)
    def invalid(request, error):
        return error_reply(request, 422, messages.invalid(error.errors()))

    @app.post("/count", responses=ERRORS)
    def count(
        query: Annotated[Query, Body(openapi_examples=EXAMPLES)], request: Request
    ) -> dict[str, int | dict]:
        """Count the patients who meet every criterion.

        For the research question, `cleaning_check` also says whether the count depends on how we
        cleaned.
        """
        limit.check(request.client.host if request.client else None)
        try:
            with counts.current() as counter:
                reply = {"count": counter.count(query)}
                if check := counter.cleaning_check(query):
                    reply["cleaning_check"] = check
                return reply
        except Refused as refusal:
            raise HTTPException(403, refusal.reply)
        except UnknownTerm as unknown:
            raise HTTPException(404, unknown.reply)

    @app.get("/terms")
    def terms() -> list[dict]:
        """Every diagnosis, drug and lab that enough patients have to be searched for."""
        with counts.current() as counter:
            return counter.terms

    @app.get("/quality")
    def quality() -> dict[str, list]:
        """Totals only: rows per file and cleaning rule, and the privacy risk scores."""
        files, rules, risk = read(
            "SELECT * FROM input_files ORDER BY source_file",
            "SELECT * FROM rule_counts ORDER BY ALL",
            "SELECT * FROM privacy_risk ORDER BY ALL",
        )
        return {"files": files, "rules": rules, "risk": risk}

    @app.get("/", include_in_schema=False)
    @app.head("/", include_in_schema=False)
    def page():
        if api_only:
            return RedirectResponse("docs")
        form = FORM.read_text(encoding="utf-8") if upload_key else ""
        return HTMLResponse(PAGE.read_text(encoding="utf-8").replace("<!-- upload -->", form))

    if upload_key:
        add_uploads(app, counts, upload_key, drug_names)

    return app
