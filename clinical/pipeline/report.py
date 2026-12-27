"""What the run tells the user: rows kept and lost, and whether the answer could be affected."""
import json

from ..query.engine import QUESTION

REPEATS = "('repeated_row', 'repeated_patient')"  # nothing is lost, because one copy is kept


def make_report(con):
    lost, unconfirmed = _count_losses(con), _count_unconfirmed(con)
    return _summarise(con) | {"lost_from_answer": lost, "unconfirmed_for_answer": unconfirmed}


def _count_losses(con):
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


def _count_unconfirmed(con):
    """Prescriptions that mention the research question's drug under a name nobody has confirmed."""
    drug = next(c["code"] for c in json.loads(QUESTION.read_text())["criteria"] if c["type"] == "drug")
    return con.execute(
        """SELECT coalesce(sum(row_count), 0)::BIGINT FROM out.unconfirmed_drugs
           WHERE contains(lower(description), ?) AND NOT list_contains(string_split(generic_name, ' / '), ?)""",
        [drug, drug]).fetchone()[0]


def _summarise(con):
    tables = ["patients", "conditions", "medications", "observations"]
    return {
        "kept": {t: con.execute(f"SELECT count(*) FROM out.{t}").fetchone()[0] for t in tables},
        "files": con.execute("SELECT * FROM out.input_files ORDER BY source_file").fetchall(),
        "unconfirmed_drugs": con.execute("SELECT * FROM out.unconfirmed_drugs").fetchall(),
        "rules": con.execute(
            "SELECT * FROM out.rule_counts ORDER BY source_file, action, rule"
        ).fetchall(),
    }
