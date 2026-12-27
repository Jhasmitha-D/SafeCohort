"""python -m clinical DATA [DATA ...]   Build the store, then answer the research question."""

import argparse
import sys
import textwrap
from pathlib import Path

from .pipeline.privacy import LeakError
from .pipeline.run import build
from .pipeline.sources import InputError
from .pipeline.steps import StepError, failed_step
from .query.engine import QUESTION, PrivateCounter, Refused
from .query.model import Query


def main():
    parser = argparse.ArgumentParser(prog="python -m clinical")
    parser.add_argument("data", nargs="+",
                        help="a folder, a zip or CSV files. Tables can be split or combined")
    parser.add_argument("--out", default="out/clinical.duckdb", help="where to write the store")
    parser.add_argument("--key", default="clinical.key",
                        help="secret key file, made on first use. Keep it private and keep it safe: "
                             "a different key gives different made-up IDs")
    parser.add_argument("--drug-names", default="drug_names.csv",
                        help="your own confirmed drug names: a CSV with the columns name and ingredient")
    args = parser.parse_args()
    own_names = args.drug_names if Path(args.drug_names).exists() else None

    try:
        print("Steps")
        summary = build(args.data, args.out, args.key, own_names, say=print)
    except (InputError, LeakError, StepError, ValueError, OSError) as error:
        sys.exit(f"Stopped while {failed_step(error)}, nothing was written: {error}")

    print("\nHow each file was read")
    for label, tables in summary["read"]:
        for table, rows in tables.items():
            print(f"  {label:<48}{table:<14}{rows:>10,} rows")
    for label, reason in summary["skipped"]:
        print(f"  {label:<48}not used: {reason}")

    print(f"\n{'Rows lost':<50}{'read':>10}{'repaired':>10}{'repeats':>10}{'lost':>10}")
    for label, read, repaired, repeated, lost in summary["files"]:
        share = lost / read if read else 0
        print(f"  {label:<48}{read:>10,}{repaired:>10,}{repeated:>10,}{lost:>10,} ({share:.2%})")

    print("\nRows kept")
    for table, rows in summary["kept"].items():
        print(f"  {table:<14}{rows:>10,}")
    print("\nRows affected by each rule")
    unused = {}
    for source, rule, action, rows in summary["rules"]:
        if rows:
            print(f"  {source:<18}{rule:<24}{action:<9}{rows:>10,}")
        else:
            unused.setdefault(source, []).append(rule)
    for source, rules in unused.items():
        print(textwrap.fill(f"0 rows for: {', '.join(rules)}", 100, initial_indent=f"  {source:<18}",
                            subsequent_indent=" " * 20))

    unconfirmed = summary["unconfirmed_drugs"]
    if unconfirmed:
        print(f"\nDrug names to check ({len(unconfirmed)}). Until then, a count for the right ingredient misses them.")
        print(f"Add each to {args.drug_names} as name,ingredient and run again.")
        for code, description, name, rows in unconfirmed[:20]:
            print(f"  {code:<12}{name:<30}{rows:>8,} rows  {description}")
        if len(unconfirmed) > 20:
            print("  The rest are in the unconfirmed_drugs table.")
    for name, ingredient, why in summary["refused_drug_names"]:
        print(f"  Not used from {args.drug_names}: {name} as {ingredient}, because {why}.")

    print("\nPatients singled out by someone who knows their")
    for dataset, details, patients, unique in summary["risk"]:
        found = "under 10" if unique is None else f"{unique:,}"
        print(f"  {details + ', from ' + dataset:<48}{found:>8} of {patients:,}")

    print("\nAdults with type 2 diabetes and an HbA1c above 5.7% after starting metformin")
    try:
        counter, question = PrivateCounter(args.out), Query.model_validate_json(QUESTION.read_text())
        print(" ", counter.count(question))
        if check := counter.cleaning_check(question):
            print(f"  {check['result'].capitalize()}: {check['meaning']}")
    except Refused as refusal:
        print(" ", refusal)
    if summary["lost_from_answer"]:
        print(f"  Warning: {summary['lost_from_answer']:,} rejected row(s) could have changed this answer. "
              "Their reasons are in the rejected_rows table.")
    if summary["unconfirmed_for_answer"]:
        print(f"  Warning: {summary['unconfirmed_for_answer']:,} prescription(s) may be for this drug, but their "
              "drug name isn't confirmed. See the list above.")
    print(f"\nStore: {args.out}")


if __name__ == "__main__":
    main()
