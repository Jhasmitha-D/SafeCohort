"""python -m clinical.live   Serve the public demo on generated patients. No patient data is needed."""

import os
import tempfile
from pathlib import Path

import uvicorn

from .pipeline.run import build
from .query.api import create_app
from .query.engine import PrivateCounter
from .query.model import Query
from .sample import write_sample

DIABETES = {"type": "diagnosis", "code": "44054006"}
NOTICE = ("Public demo on 3,000 patients generated from the statistics of the supplied dataset. None of "
          "them is an original record, so the counts differ from the real ones. All visitors share one "
          "privacy history, so a query may be refused because of an earlier one.")


def prepare(folder):
    """Build the sample store and answer the page's second example, so no visitor can block it."""
    write_sample(folder / "data")
    store = folder / "demo.duckdb"
    build(folder / "data", store, folder / "key")
    counter = PrivateCounter(store)
    counter.count(Query.model_validate({"criteria": [DIABETES]}))
    counter.close()
    return store


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:  # Windows keeps it open
        app = create_app(str(prepare(Path(temp))), notice=NOTICE)
        # Hosts put a proxy in front, which passes on each visitor's address.
        uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
