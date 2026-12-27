"""The rules every cleaning step shares: why a row is rejected, how it is logged and counted.

Each table is cleaned in the same three steps:
1. Stage: parse dates, tidy codes and find the first rule each row breaks.
2. Reject: log broken rows and exact repeats with a reason.
3. Write: copy the good rows out with made-up IDs, shifted dates and ages.
"""
from .dates import learn_date_order
from .privacy import REMOVED

MAX_AGE = 90

REASONS = {
    "blank_field": "a required field is blank",
    "unknown_patient": "the patient is not in patients.csv, or their row was rejected",
    "identifying_code": "the code holds something that identifies a person",
    "ambiguous_date": "the day and month could be either way round, and nothing in the file settles it",
    "impossible_date": "the date can't be read or doesn't exist",
    "before_birth": "the date is before the patient was born",
    "future_date": "the date is in the future",
    "not_a_number": "a numeric result isn't a number",
    "wrong_unit": "the unit doesn't fit this test and can't be converted",
    "implausible_value": "the value is outside the believable range for this test",
    "repeated_row": "an identical record is already kept",
    "repeated_patient": "this patient is already kept, with the same birth date",
    "conflicting_patient": "this patient is listed with different birth dates, so no age can be trusted",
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
-- Whole years, counted on the calendar dates as written.
CREATE TEMP MACRO age_on(birth, day) AS
    year(day) - year(birth) - CASE WHEN strftime(day, '%m%d') < strftime(birth, '%m%d') THEN 1 ELSE 0 END;
"""


def prepare(con):
    """What the cleaning of every table needs first."""
    con.execute(AGE_ON)
    learn_date_order(con)
    _tidy_codes(con)


def _tidy_codes(con):
    """Spreadsheets save the code 44054006 as 44054006.0."""
    for name in ("conditions", "medications", "observations"):
        rows = con.execute(
            f"""UPDATE raw_{name} SET CODE = regexp_replace(trim(CODE), '\\.0+$', '')
                WHERE regexp_full_match(trim(CODE), '\\d+\\.0+')""").fetchone()[0]
        con.execute("INSERT INTO rule_log VALUES (?, 'code_rewritten', 'changed', ?)", [f"{name}.csv", rows])


def count_rows(con, name, rule, action, query):
    rows = con.execute(query).fetchone()[0]
    con.execute("INSERT INTO rule_log VALUES (?, ?, ?, ?)", [f"{name}.csv", rule, action, rows])


def reject(con, name):
    """Log every staged row that broke a rule, and count rows per rule."""
    con.execute("CREATE OR REPLACE TEMP TABLE reasons (rule VARCHAR, reason VARCHAR)")
    con.executemany("INSERT INTO reasons VALUES (?, ?)", list(REASONS.items()))
    con.execute(
        f"""INSERT INTO rejected_rows
            SELECT source, rn, rule, reason FROM staged_{name} JOIN reasons USING (rule)
            ORDER BY source, rn"""
    )
    con.execute(
        f"""INSERT INTO rule_log
            SELECT '{name}.csv', r.rule, 'removed', count(s.rule)
            FROM (SELECT unnest(?) AS rule) r LEFT JOIN staged_{name} s USING (rule) GROUP BY r.rule""",
        [RULES[name]],
    )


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


def total_rules(con):
    """Add up the log to one line per file and rule."""
    con.execute("""INSERT INTO rule_counts
                   SELECT source_file, rule, action, sum(row_count) FROM rule_log GROUP BY ALL ORDER BY ALL""")
