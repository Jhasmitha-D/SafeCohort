"""Run the whole pipeline: CSV files in, one de-identified DuckDB store out."""

import json
from pathlib import Path

import duckdb

from ..query.engine import QUESTION
from ..query.model import Query
from .clean import clean_all
from .drugs import load_own_names
from .load import load_raw
from .privacy import Identifying, add_macros, check_no_leaks, load_key, remove_identifying
from .recheck import check_answer
from .risk import score_risk
from .sources import TABLES

REPEATS = "('repeated_row', 'repeated_patient')"  # nothing is lost, because one copy is kept
SCHEMA = Path(__file__).parent.parent / "schema.sql"


def build(data, store_path, key_path, drug_names=None):
    """Build the store from one path or a list of them, and return a summary.

    The store only appears at store_path once every step, leak check included, passes.
    `drug_names` is an optional CSV with the user's own confirmed drug names.
    """
    store_path = Path(store_path)
    store_path.parent.mkdir(parents=True, exist_ok=True)
    draft = store_path.with_name(store_path.name + ".draft")
    draft.unlink(missing_ok=True)
    _check_free(store_path)
    key = load_key(key_path)
    own_names = load_own_names(drug_names) if drug_names else {}

    # Raw rows live in memory only. They are never written into the store.
    con = duckdb.connect()
    try:
        con.execute(f"ATTACH '{str(draft).replace(chr(39), chr(39) * 2)}' AS out")
        con.execute("USE out")
        con.execute(SCHEMA.read_text())
        con.execute("SET search_path = 'out,memory,temp'")
        files = load_raw(con, [data] if isinstance(data, (str, Path)) else data)
        add_macros(con, key)
        name_dataset(con)
        known = Identifying(con)
        remove_identifying(con, known)
        refused = clean_all(con, own_names)
        score_risk(con)
        check_no_leaks(con, known)
        lost_from_answer = count_losses(con)
        label = check_answer(con, Query.model_validate_json(QUESTION.read_text()))
        if label:
            con.execute("INSERT INTO out.answer_check VALUES (?)", [label])
        summary = {**files, **summarise(con), "lost_from_answer": lost_from_answer,
                   "unconfirmed_for_answer": count_unconfirmed(con), "refused_drug_names": refused,
                   "answer_check": label}
        con.execute("USE memory")
        con.execute("DETACH out")
        _check_free(store_path)  # a server may have started since
        draft.replace(store_path)
        return summary
    finally:
        con.close()
        draft.unlink(missing_ok=True)


def _check_free(store_path):
    """Windows won't replace a file another program has open. Say so before the long build, not after."""
    if not store_path.exists():
        return
    moved = store_path.with_name(store_path.name + ".moved")
    try:
        store_path.replace(moved)
        moved.replace(store_path)
    except PermissionError:
        raise PermissionError(f"{store_path} is in use. Stop the running query server (press Ctrl+C in its "
                              "window), then run this again") from None


def name_dataset(con):
    """Store a keyed fingerprint of the patient data. Row order and file layout don't change it."""
    totals = [str(con.execute(
        f"SELECT coalesce(sum(hash(t)), 0) FROM (SELECT * EXCLUDE (source, rn) FROM raw_{table}) t"
    ).fetchone()[0]) for table in TABLES]
    con.execute("INSERT INTO dataset SELECT made_up_dataset_id(?)", ["-".join(totals)])


def count_losses(con):
    """Total the lost rows per file. Return how many could have changed the research question."""
    con.execute(
        f"""UPDATE out.input_files f SET
               repeated = (SELECT count(*) FROM out.rejected_rows r
                           WHERE r.source_file = f.source_file AND rule IN {REPEATS}),
               lost = (SELECT count(*) FROM out.rejected_rows r
                       WHERE r.source_file = f.source_file AND rule NOT IN {REPEATS})"""
    )
    codes = {c["type"]: c["code"] for c in json.loads(QUESTION.read_text())["criteria"]}
    lost = "rule <> 'repeated_row' AND (CODE IS NULL OR"
    return con.execute(
        f"""SELECT (SELECT count(*) FROM out.rejected_rows
                    WHERE rule IN ('unreadable_row', 'unknown_record'))
                 + (SELECT count(*) FROM staged_patients WHERE rule NOT IN {REPEATS})
                 + (SELECT count(*) FROM staged_conditions WHERE {lost} trim(CODE) = ?))
                 + (SELECT count(*) FROM staged_medications WHERE {lost} DESCRIPTION IS NULL
                                                              OR contains(lower(DESCRIPTION), ?)))
                 + (SELECT count(*) FROM staged_observations WHERE {lost} CODE = ?))""",
        [codes["diagnosis"], codes["drug"], codes["lab"]],
    ).fetchone()[0]


def count_unconfirmed(con):
    """Prescriptions that mention the research question's drug under a name nobody has confirmed."""
    drug = next(c["code"] for c in json.loads(QUESTION.read_text())["criteria"] if c["type"] == "drug")
    return con.execute(
        """SELECT coalesce(sum(row_count), 0)::BIGINT FROM out.unconfirmed_drugs
           WHERE contains(lower(description), ?) AND NOT list_contains(string_split(generic_name, ' / '), ?)""",
        [drug, drug]).fetchone()[0]


def summarise(con):
    tables = ["patients", "conditions", "medications", "observations"]
    return {
        "kept": {t: con.execute(f"SELECT count(*) FROM out.{t}").fetchone()[0] for t in tables},
        "files": con.execute("SELECT * FROM out.input_files ORDER BY source_file").fetchall(),
        "unconfirmed_drugs": con.execute("SELECT * FROM out.unconfirmed_drugs").fetchall(),
        "rules": con.execute(
            "SELECT * FROM out.rule_counts ORDER BY source_file, action, rule"
        ).fetchall(),
        "risk": con.execute("SELECT * FROM out.privacy_risk").fetchall(),
    }
