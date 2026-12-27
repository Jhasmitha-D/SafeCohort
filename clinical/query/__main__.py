"""python -m clinical.query [STORE] [QUERY.json]   Answer one query, or serve the page and API."""

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from . import messages
from .engine import PrivateCounter, Refused, UnknownTerm, UnusableStore
from .model import Query

parser = argparse.ArgumentParser(prog="python -m clinical.query")
parser.add_argument(
    "store", nargs="?", default="out/clinical.duckdb", help="DuckDB file written by the pipeline"
)
parser.add_argument("query", nargs="?", help="JSON query; leave out to serve the API")
parser.add_argument("--history", help="answered queries (default: STORE.answered.jsonl)")
parser.add_argument("--port", type=int, default=8000)
parser.add_argument(
    "--uploads",
    action="store_true",
    help="let the page load a dataset. The server only listens on this computer",
)
parser.add_argument("--key", default="clinical.key", help="secret key file, for uploads")
parser.add_argument(
    "--drug-names", default="drug_names.csv", help="your own confirmed drug names, for uploads"
)
parser.add_argument(
    "--api-only",
    action="store_true",
    help="turn the web page off and open the API documentation instead",
)
arguments = parser.parse_args()
if arguments.api_only and arguments.uploads:
    parser.error("--uploads needs the page, so it can't be used with --api-only")

if not Path(arguments.store).exists() and not arguments.uploads:
    sys.exit(f"No store at {arguments.store}. Run the pipeline first.")
if arguments.query:
    try:
        query = Query.model_validate_json(Path(arguments.query).read_text())
        counter = PrivateCounter(arguments.store, arguments.history)
        print(counter.count(query))
        if check := counter.cleaning_check(query):
            print(f"{check['result'].capitalize()}: {check['meaning']}")
    except (Refused, UnknownTerm) as error:
        sys.exit(messages.as_text(error.reply))
    except ValidationError as error:
        sys.exit(messages.as_text(messages.invalid(error.errors())))
    except (UnusableStore, OSError) as error:
        sys.exit(str(error))
else:
    import uvicorn

    from .api import create_app

    try:
        app = create_app(
            arguments.store,
            arguments.history,
            upload_key=arguments.key if arguments.uploads else None,
            drug_names=arguments.drug_names,
            api_only=arguments.api_only,
        )
    except UnusableStore as error:
        sys.exit(str(error))
    uvicorn.run(app, host="127.0.0.1", port=arguments.port)
