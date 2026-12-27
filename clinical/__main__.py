"""python -m clinical DATA_FOLDER   Build the store, then answer the research question."""

import argparse
import sys
from pathlib import Path

import duckdb

from .pipeline.load import InputError
from .pipeline.privacy import LeakError
from .pipeline.run import build
from .query.engine import PrivateCounter, Refused
from .query.model import Query

QUESTION = Path(__file__).parent / "query" / "research_question.json"


def main():
    parser = argparse.ArgumentParser(prog="python -m clinical")
    parser.add_argument("data", help="folder holding the four CSV files")
    parser.add_argument("--out", default="out/clinical.duckdb", help="where to write the store")
    parser.add_argument("--key", default="clinical.key",
                        help="secret key file, made on first use. Keep it private and keep it safe: "
                             "a different key gives different made-up IDs")
    args = parser.parse_args()

    try:
        summary = build(args.data, args.out, args.key)
    except (InputError, LeakError, ValueError, OSError, duckdb.Error) as error:
        sys.exit(f"Stopped, nothing was written: {error}")

    print("Rows kept")
    for table, rows in summary["kept"].items():
        print(f"  {table:<14}{rows:>10,}")
    print("\nRows affected by each rule")
    for source, rule, action, rows in summary["rules"]:
        print(f"  {source:<18}{rule:<22}{action:<9}{rows:>10,}")

    print("\nPatients singled out by someone who knows their")
    for dataset, details, patients, unique in summary["risk"]:
        share = unique / patients if patients else 0
        print(f"  {details + ', from ' + dataset:<48}{unique:>6,} of {patients:,} ({share:.0%})")

    print("\nAdults with type 2 diabetes and an HbA1c above 5.7% after starting metformin")
    try:
        print(" ", PrivateCounter(args.out).count(Query.model_validate_json(QUESTION.read_text())))
    except Refused as refusal:
        print(" ", refusal)
    print(f"\nStore: {args.out}")


if __name__ == "__main__":
    main()
