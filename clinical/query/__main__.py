"""python -m clinical.query STORE [QUERY.json]   Answer one query, or serve the API."""
import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from .engine import PrivateCounter, Refused, UnknownTerm
from .model import Query

parser = argparse.ArgumentParser(prog="python -m clinical.query")
parser.add_argument("store", help="DuckDB file written by the pipeline")
parser.add_argument("query", nargs="?", help="JSON query; leave out to serve the API")
parser.add_argument("--history", help="answered queries (default: STORE.answered.jsonl)")
parser.add_argument("--port", type=int, default=8000)
args = parser.parse_args()

if not Path(args.store).exists():
    sys.exit(f"No store at {args.store}. Run the pipeline first.")
if args.query:
    try:
        query = Query.model_validate_json(Path(args.query).read_text())
        print(PrivateCounter(args.store, args.history).count(query))
    except (ValidationError, Refused, UnknownTerm, OSError) as error:
        sys.exit(str(error))
else:
    import uvicorn

    from .api import create_app

    uvicorn.run(create_app(args.store, args.history), port=args.port)
