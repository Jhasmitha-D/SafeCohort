"""The main file of the pipeline: CSV files in, one de-identified DuckDB store out.

Every part lives in its own file, and build() calls them in order. To debug one, start from the step
named in the error message.
"""
from pathlib import Path

from .drugs import load_own_names
from .events import clean_diagnoses, clean_prescriptions
from .labs import clean_labs
from .load import load_raw
from .patients import clean_patients
from .privacy import Identifying, check_no_leaks, load_key, make_ids, remove_identifying
from .recheck import check_answer
from .report import make_report
from .risk import score_risk
from .rules import prepare, total_rules
from .sources import TABLES
from .steps import Steps
from .store import new_store


def build(data, store_path, key_path, drug_names=None, say=None):
    """Build the store from one path or a list of them, and return a summary.

    `drug_names` is an optional CSV with the user's own confirmed drug names. `say` gets a line of text
    after each step, for example print.
    """
    inputs = [data] if isinstance(data, (str, Path)) else data

    with new_store(store_path) as con:  # saved only if every step below passes
        key = load_key(key_path)
        own_names = load_own_names(drug_names) if drug_names else {}
        step = Steps(con, say)

        # Ingestion
        files = step("reading the files", load_raw, inputs, rows_in=[f"raw_{table}" for table in TABLES])

        # Privacy, part 1: before anything is written
        step("making up the IDs and date shifts", make_ids, key)
        known = step("listing every identifying detail", Identifying)
        step("removing those details from other text", remove_identifying, known)

        # Normalization: each step writes one clean table with made-up IDs and shifted dates
        step("learning the date formats", prepare)
        step("cleaning the patients", clean_patients, rows_in=["out.patients"])
        step("cleaning the diagnoses", clean_diagnoses, rows_in=["out.conditions"])
        refused = step("cleaning the prescriptions", clean_prescriptions, own_names, rows_in=["out.medications"])
        step("cleaning the lab results", clean_labs, rows_in=["out.observations"])
        step("counting rows per rule", total_rules, rows_in=["out.rejected_rows"])

        # Checks
        label = step("checking if the answer holds", check_answer)
        report = step("counting what was lost", make_report)
        step("scoring the privacy risk", score_risk)
        report["risk"] = con.execute("SELECT * FROM out.privacy_risk").fetchall()

        # Privacy, part 2: the last gate before the store is saved
        step("searching the store for leaks", check_no_leaks, known)

    return {**files, **report, "answer_check": label, "refused_drug_names": refused}
