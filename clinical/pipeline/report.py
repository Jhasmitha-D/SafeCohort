"""What the run tells the user: rows kept and lost, and whether the answer could be affected."""

import json

from ..query.engine import QUESTION

REPEATS = "('repeated_row', 'repeated_patient')"


def make_report(connection):
    _count_losses(connection)
    return _summarise(connection) | {
        "lost_from_answer": _count_lost_from_answer(connection),
        "unconfirmed_for_answer": _count_unconfirmed(connection),
    }


def _question_codes():
    """The research question's code for each type: diagnosis, drug and lab."""
    criteria = json.loads(QUESTION.read_text())["criteria"]
    return {criterion["type"]: criterion["code"] for criterion in criteria}


def _count_losses(connection):
    rejected = "SELECT count(*) FROM out.rejected_rows AS rejected"
    connection.execute(
        f"""
        UPDATE out.input_files AS files SET
            repeated = (
                {rejected}
                WHERE rejected.source_file = files.source_file AND rule IN {REPEATS}
            ),
            lost = (
                {rejected}
                WHERE rejected.source_file = files.source_file AND rule NOT IN {REPEATS}
            )
        """
    )


def _count_lost_from_answer(connection):
    """How many lost rows could have changed the answer to the research question."""
    codes = _question_codes()
    lost = 0
    for table, test, values in [
        ("out.rejected_rows", "rule IN ('unreadable_row', 'unknown_record')", []),
        ("staged_patients", f"rule NOT IN {REPEATS}", []),
        (
            "staged_conditions",
            "rule <> 'repeated_row' AND (CODE IS NULL OR trim(CODE) = ?)",
            [codes["diagnosis"]],
        ),
        (
            "staged_medications",
            """rule <> 'repeated_row' AND (
                CODE IS NULL OR DESCRIPTION IS NULL OR contains(lower(DESCRIPTION), ?)
            )""",
            [codes["drug"]],
        ),
        (
            "staged_observations",
            "rule <> 'repeated_row' AND (CODE IS NULL OR CODE = ?)",
            [codes["lab"]],
        ),
    ]:
        query = f"SELECT count(*) FROM {table} WHERE {test}"
        lost += connection.execute(query, values).fetchone()[0]
    return lost


def _count_unconfirmed(connection):
    """Prescriptions that mention the research question's drug under a name nobody has confirmed."""
    drug = _question_codes()["drug"]
    return connection.execute(
        """
        SELECT coalesce(sum(row_count), 0)::BIGINT
        FROM out.unconfirmed_drugs
        WHERE contains(lower(description), ?)
          AND NOT list_contains(string_split(generic_name, ' / '), ?)
        """,
        [drug, drug],
    ).fetchone()[0]


def _summarise(connection):
    def rows(query):
        return connection.execute(query).fetchall()

    return {
        "kept": {
            table: rows(f"SELECT count(*) FROM out.{table}")[0][0]
            for table in ("patients", "conditions", "medications", "observations")
        },
        "files": rows("SELECT * FROM out.input_files ORDER BY source_file"),
        "unconfirmed_drugs": rows("SELECT * FROM out.unconfirmed_drugs"),
        "rules": rows("SELECT * FROM out.rule_counts ORDER BY source_file, action, rule"),
    }
