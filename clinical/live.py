"""python -m clinical.live   Serve the public demo on made-up patients. No real data file is used."""

import csv
import os
import tempfile
from pathlib import Path

import uvicorn

from .pipeline.load import COLUMNS
from .pipeline.run import build
from .query.api import create_app
from .query.engine import PrivateCounter
from .query.model import Query

QUESTION = Path(__file__).parent / "query" / "research_question.json"
DIABETES = {"type": "diagnosis", "code": "44054006"}
NOTICE = ("Public demo on 300 made-up patients, so its counts differ from the full dataset. "
          "All visitors share one privacy history, so a query may be refused because of an earlier one.")


def write_sample(folder):
    """300 patients: 200 have diabetes, 150 of those take metformin, 120 then have a high HbA1c.

    Another 30 have a high HbA1c without diabetes, so "any high HbA1c" is a different group.
    """
    tables = {name: [] for name in COLUMNS}
    for n in range(300):
        who = f"00000000-0000-0000-0000-{n:012d}"
        tables["patients"].append([who, f"{1940 + n % 50}-03-01", "", "FM"[n % 2]])
        if n < 200:
            tables["conditions"].append(["2014-01-01", "", who, DIABETES["code"], "Diabetes"])
        if n < 150:
            tables["medications"].append(
                ["2015-01-01T09:00:00Z", "", who, "860975", "Metformin hydrochloride 500 MG Oral Tablet"])
        value = 6 + n % 30 / 10 if n < 120 or n >= 270 else 5.2
        tables["observations"].append(
            ["2015-06-01T09:00:00Z", who, "4548-4", "Hemoglobin A1c", f"{value:.1f}", "%", "numeric"])
    folder.mkdir()
    for name, rows in tables.items():
        with open(folder / f"{name}.csv", "w", newline="") as f:
            csv.writer(f).writerows([COLUMNS[name], *rows])


def prepare(folder):
    """Build the sample store and answer the page's main examples, so no visitor can block them."""
    write_sample(folder / "data")
    store = folder / "demo.duckdb"
    build(folder / "data", store, folder / "key")
    counter = PrivateCounter(store)
    counter.count(Query.model_validate_json(QUESTION.read_text()))
    counter.count(Query.model_validate({"criteria": [DIABETES]}))
    counter.close()
    return store


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:  # Windows keeps it open
        app = create_app(str(prepare(Path(temp))), notice=NOTICE)
        uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))


if __name__ == "__main__":
    main()
