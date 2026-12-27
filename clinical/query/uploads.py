"""Load a dataset from the page. Only for a server on your own computer, never for a public one."""
import re
import shutil
import tempfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..pipeline.privacy import LeakError
from ..pipeline.run import build
from ..pipeline.sources import InputError
from ..pipeline.steps import StepError, failed_step

FORM = Path(__file__).parent / "upload.html"


def add_uploads(app: FastAPI, counts, key: str, drug_names: str | None) -> None:
    """`counts` is the app's holder of the current counter, which is replaced after each build."""
    # Refuses a web page elsewhere that points its own address at this computer.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
    folder = Path(tempfile.mkdtemp(prefix="safecohort-"))
    app.router.on_shutdown.append(lambda: shutil.rmtree(folder, ignore_errors=True))

    # PUT and a custom header make a browser ask first, so other websites can't send files here.
    @app.put("/upload")
    async def upload(request: Request, name: str, number: int) -> dict[str, bool]:
        if number == 0:
            clear(folder)
        place = folder / str(abs(number))
        place.mkdir(exist_ok=True)
        with open(place / _safe_name(name), "wb") as out:
            async for chunk in request.stream():
                out.write(chunk)
        return {"ok": True}

    @app.put("/build")
    def start_build() -> dict:
        files = sorted(folder.glob("*/*"), key=lambda path: int(path.parent.name))
        if not files:
            raise HTTPException(400, "Choose a zip or CSV files first.")
        try:
            with counts.replacing() as store:  # queries wait, because Windows can't replace an open file
                summary = build(files, store, key, drug_names if drug_names and Path(drug_names).exists() else None)
        except (InputError, LeakError, StepError, ValueError, OSError) as error:
            # Name the file, not the folder it was held in.
            why = re.sub(re.escape(str(folder)) + r"[\\/]\d+[\\/]", "", str(error))
            raise HTTPException(400, f"Nothing was loaded. It stopped while {failed_step(error)}: {why}")
        finally:
            clear(folder)  # raw data isn't kept a moment longer than needed
        return {name: summary[name] for name in
                ("read", "skipped", "files", "unconfirmed_drugs", "refused_drug_names", "lost_from_answer",
                 "unconfirmed_for_answer")}


def _safe_name(name: str) -> str:
    """The file's own name without any path, odd characters or excess length. The ending is kept."""
    return re.sub(r"[^\w .()-]", "_", re.split(r"[\\/]", name)[-1])[-100:].strip(". ") or "file"


def clear(folder: Path) -> None:
    for old in folder.iterdir():
        shutil.rmtree(old, ignore_errors=True)  # Windows may still hold a file; the next call retries
