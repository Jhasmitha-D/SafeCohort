"""The pages around the main one: errors and system status. API callers get JSON instead."""
import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.exceptions import HTTPException

from . import messages

STYLE = Path(__file__).parent / "style.css"
SHELL = Path(__file__).parent / "message.html"

# Fixed words only. Nothing from the request or the error itself is ever put on a page.
ERRORS = {
    400: ("We couldn't read that", "The request was incomplete or damaged. Go back and try again."),
    403: ("Refused", "This count cannot be released under the privacy rules."),
    404: ("Page not found", "The address may be mistyped, or the page may have moved."),
    405: ("That doesn't work here", "This address exists, but not for this kind of request."),
    413: ("Query too long", "Use fewer criteria, then try again."),
    422: ("Invalid query", "Something in the query isn't allowed. The main page shows what to fix."),
    429: ("Too many queries", "Wait a minute, then try again."),
    500: ("Something went wrong", "The problem is on our side. Try again in a minute."),
}
OTHER = ("That didn't work", "Go back to the main page and try again.")


def wants_page(request: Request) -> bool:
    """Browsers ask for text/html when they open an address. Scripts and fetch() don't."""
    return "text/html" in request.headers.get("accept", "")


def show(status: int, title: str, text: str, extra: str = "") -> HTMLResponse:
    page = SHELL.read_text(encoding="utf-8")
    for slot, value in {"title": title, "text": text, "extra": extra}.items():
        page = page.replace(f"<!-- {slot} -->", value)
    return HTMLResponse(page, status, {"Cache-Control": "no-store"})


def error_reply(request: Request, status: int, detail) -> Response:
    if wants_page(request):
        title, text = ERRORS.get(status, OTHER)
        return show(status, title, text, f'<p class="code">Error {status}</p>')
    # ASCII JSON can carry any character.
    return Response(json.dumps(messages.body(status, detail)), status, media_type="application/json")


def working(check) -> bool:
    try:
        check()
        return True
    except Exception:  # the page says only that it failed, never why
        return False


def add_pages(app: FastAPI, checks: dict) -> None:
    """`checks` maps a name people understand to a function that raises when that part is down."""

    @app.exception_handler(HTTPException)
    def expected(request, error):
        reply = error_reply(request, error.status_code, error.detail)
        reply.headers.update(error.headers or {})
        return reply

    @app.exception_handler(Exception)
    def unexpected(request, _):  # the full error still goes to the server log
        return error_reply(request, 500, None)

    @app.get("/style.css", include_in_schema=False)
    def style():
        return FileResponse(STYLE, headers={"Cache-Control": "no-cache"})

    @app.get("/status")
    @app.head("/status", include_in_schema=False)
    def status(request: Request):
        """Is each part working? Says nothing about patients or earlier queries."""
        results = {"Website": True} | {name: working(check) for name, check in checks.items()}
        code = 200 if all(results.values()) else 503
        if not wants_page(request):
            return Response(json.dumps({"ok": code == 200, "checks": results}), code,
                            {"Cache-Control": "no-store"}, "application/json")
        rows = "".join(
            f'<li class="{"up" if ok else "down"}">{name}<b>{"Working" if ok else "Not working"}</b></li>'
            for name, ok in results.items())
        now = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
        title = "All systems working" if code == 200 else "Some parts are down"
        return show(code, title, f"Checked {now}. Reload to check again.", f'<ul class="checks">{rows}</ul>')
