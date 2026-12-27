"""The rules every cleaning step shares: why a row is rejected, how it is logged and counted."""

from .dates import learn_date_order
from .privacy import REMOVED

MAX_AGE = 90

REASONS = {
    "blank_field": "a required field is blank",
    "unknown_patient": "the patient is not in patients.csv, or their row was rejected",
    "identifying_code": "the code holds something that identifies a person",
    "ambiguous_date": (
        "the day and month could be either way round, and nothing in the file settles it"
    ),
    "impossible_date": "the date can't be read or doesn't exist",
    "before_birth": "the date is before the patient was born",
    "future_date": "the date is in the future",
    "not_a_number": "a numeric result isn't a number",
    "wrong_unit": "the unit doesn't fit this test and can't be converted",
    "implausible_value": "the value is outside the believable range for this test",
    "repeated_row": "an identical record is already kept",
    "repeated_patient": "this patient is already kept, with the same birth date",
    "conflicting_patient": (
        "this patient is listed with different birth dates, so no age can be trusted"
    ),
}

SHARED_RULES = ["blank_field", "ambiguous_date", "impossible_date", "future_date"]
EVENT_RULES = [*SHARED_RULES, "repeated_row", "unknown_patient", "identifying_code", "before_birth"]
RULES = {
    "patients": [*SHARED_RULES, "repeated_patient", "conflicting_patient"],
    "conditions": EVENT_RULES,
    "medications": EVENT_RULES,
    "observations": [*EVENT_RULES, "not_a_number", "wrong_unit", "implausible_value"],
}

AGE_ON = """
    CREATE TEMP MACRO age_on(birth, day) AS
        year(day) - year(birth)
        - CASE WHEN strftime(day, '%m%d') < strftime(birth, '%m%d') THEN 1 ELSE 0 END
"""


def prepare(connection):
    connection.execute(AGE_ON)
    learn_date_order(connection)
    _tidy_codes(connection)


def _tidy_codes(connection):
    """Spreadsheets save the code 44054006 as 44054006.0."""
    for table in ("conditions", "medications", "observations"):
        rows = connection.execute(
            f"""
            UPDATE raw_{table} SET CODE = regexp_replace(trim(CODE), '\\.0+$', '')
            WHERE regexp_full_match(trim(CODE), '\\d+\\.0+')
            """
        ).fetchone()[0]
        log_rule(connection, table, "code_rewritten", "changed", rows)


def log_rule(connection, table, rule, action, rows):
    connection.execute(
        "INSERT INTO rule_log VALUES (?, ?, ?, ?)", [f"{table}.csv", rule, action, rows]
    )


def count_good_rows(connection, table, checks):
    """Log how many of the kept rows pass each test. `checks` lists (rule, action, test)."""
    for rule, action, test in checks:
        rows = connection.execute(
            f"SELECT count(*) FROM staged_{table} WHERE rule IS NULL AND ({test})"
        ).fetchone()[0]
        log_rule(connection, table, rule, action, rows)


def reject(connection, table):
    connection.execute("CREATE OR REPLACE TEMP TABLE reasons (rule VARCHAR, reason VARCHAR)")
    connection.executemany("INSERT INTO reasons VALUES (?, ?)", list(REASONS.items()))
    connection.execute(
        f"""
        INSERT INTO rejected_rows
        SELECT source, row_in_file, rule, reason
        FROM staged_{table} JOIN reasons USING (rule)
        ORDER BY source, row_in_file
        """
    )
    broken = dict(
        connection.execute(f"SELECT rule, count(*) FROM staged_{table} GROUP BY rule").fetchall()
    )
    for rule in RULES[table]:
        log_rule(connection, table, rule, "removed", broken.get(rule, 0))


def date_rules(date_column):
    """The checks every dated record shares. The first one that matches is the reason logged."""
    return f"""
        WHEN PATIENT IS NULL OR CODE IS NULL OR {date_column} IS NULL THEN 'blank_field'
        WHEN CODE = '{REMOVED}' THEN 'identifying_code'
        WHEN patient_id IS NULL THEN 'unknown_patient'
        WHEN day IS NULL AND is_ambiguous({date_column}) THEN 'ambiguous_date'
        WHEN day IS NULL THEN 'impossible_date'
        WHEN day < birth THEN 'before_birth'
        WHEN day > current_date THEN 'future_date'"""


def total_rules(connection):
    connection.execute(
        """
        INSERT INTO rule_counts
        SELECT source_file, rule, action, sum(row_count)
        FROM rule_log
        GROUP BY ALL
        ORDER BY ALL
        """
    )
