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
    arguments = read_arguments()
    own_names = arguments.drug_names if Path(arguments.drug_names).exists() else None
    print("Steps")
    try:
        summary = build(arguments.data, arguments.out, arguments.key, own_names, say=print)
    except (InputError, LeakError, StepError, ValueError, OSError) as error:
        sys.exit(f"Stopped while {failed_step(error)}, nothing was written: {error}")

    show_files(summary)
    show_rules(summary)
    show_drug_names(summary, arguments.drug_names)
    show_risk(summary)
    show_answer(summary, arguments.out)
    print(f"\nStore: {arguments.out}")


def read_arguments():
    parser = argparse.ArgumentParser(prog="python -m clinical")
    parser.add_argument(
        "data", nargs="+", help="a folder, a zip or CSV files. Tables can be split or combined"
    )
    parser.add_argument("--out", default="out/clinical.duckdb", help="where to write the store")
    parser.add_argument(
        "--key",
        default="clinical.key",
        help="secret key file, made on first use. Keep it private and keep it safe: "
        "a different key gives different made-up IDs",
    )
    parser.add_argument(
        "--drug-names",
        default="drug_names.csv",
        help="your own confirmed drug names: a CSV with the columns name and ingredient",
    )
    return parser.parse_args()


def show_files(summary):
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


def show_rules(summary):
    print("\nRows affected by each rule")
    unused = {}
    for source, rule, action, rows in summary["rules"]:
        if rows:
            print(f"  {source:<18}{rule:<24}{action:<9}{rows:>10,}")
        else:
            unused.setdefault(source, []).append(rule)
    for source, rules in unused.items():
        text = f"0 rows for: {', '.join(rules)}"
        first_line, other_lines = f"  {source:<18}", " " * 20
        print(textwrap.fill(text, 100, initial_indent=first_line, subsequent_indent=other_lines))


def show_drug_names(summary, own_list):
    unconfirmed = summary["unconfirmed_drugs"]
    if unconfirmed:
        print(
            f"\nDrug names to check ({len(unconfirmed)}). "
            "Until then, a count for the right ingredient misses them."
        )
        print(f"Add each to {own_list} as name,ingredient and run again.")
        for code, description, name, rows in unconfirmed[:20]:
            print(f"  {code:<12}{name:<30}{rows:>8,} rows  {description}")
        if len(unconfirmed) > 20:
            print("  The rest are in the unconfirmed_drugs table.")
    for name, ingredient, why in summary["refused_drug_names"]:
        print(f"  Not used from {own_list}: {name} as {ingredient}, because {why}.")


def show_risk(summary):
    print("\nPatients singled out by someone who knows their")
    for dataset, details, patients, unique in summary["risk"]:
        found = "under 10" if unique is None else f"{unique:,}"
        print(f"  {details + ', from ' + dataset:<48}{found:>8} of {patients:,}")


def show_answer(summary, store):
    print("\nAdults with type 2 diabetes and an HbA1c above 5.7% after starting metformin")
    counter = PrivateCounter(store)
    question = Query.model_validate_json(QUESTION.read_text())
    try:
        print(" ", counter.count(question))
        if check := counter.cleaning_check(question):
            print(f"  {check['result'].capitalize()}: {check['meaning']}")
    except Refused as refusal:
        print(" ", refusal)
    if summary["lost_from_answer"]:
        print(
            f"  Warning: {summary['lost_from_answer']:,} rejected row(s) could have changed this "
            "answer. Their reasons are in the rejected_rows table."
        )
    if summary["unconfirmed_for_answer"]:
        print(
            f"  Warning: {summary['unconfirmed_for_answer']:,} prescription(s) may be for this "
            "drug, but their drug name isn't confirmed. See the list above."
        )


if __name__ == "__main__":
    main()
