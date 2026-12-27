"""Clean the diagnoses and prescriptions. Both are a code with a start date and an optional stop."""

from .drugs import name_prescriptions
from .privacy import replacements
from .rules import MAX_AGE, count_good_rows, date_rules, reject


def clean_diagnoses(connection):
    _stage_events(connection, "conditions")
    write_events(connection, "conditions")


def clean_prescriptions(connection, own_drug_names):
    """Returns the entries of the user's drug list that can't be used."""
    _stage_events(connection, "medications")
    refused = name_prescriptions(connection, own_drug_names)
    write_events(connection, "medications")
    return refused


def _stage_events(connection, table):
    connection.execute(
        f"""
        CREATE TEMP TABLE staged_{table} AS
        WITH matched AS (
            SELECT
                raw.*,
                people.*,
                to_day(START, day_first) AS day,
                to_day(STOP, day_first) AS stop_day
            FROM raw_{table} AS raw
            LEFT JOIN people ON tidy(raw.PATIENT) = people.patient
            LEFT JOIN date_order USING (source)
        ),
        checked AS (
            SELECT *, CASE {date_rules("START")} END AS broken_rule
            FROM matched
        ),
        numbered AS (
            SELECT *, row_number() OVER (
                PARTITION BY broken_rule, patient_id, CODE, START, STOP
                ORDER BY source, row_in_file
            ) AS copy_number
            FROM checked
        )
        SELECT
            * EXCLUDE (broken_rule, copy_number),
            CASE
                WHEN broken_rule IS NOT NULL THEN broken_rule
                WHEN copy_number > 1 THEN 'repeated_row'
            END AS rule
        FROM numbered
        """
    )
    reject(connection, table)
    count_good_rows(
        connection,
        table,
        [
            ("timestamp_to_date", "changed", "contains(START, ':')"),
            ("date_rewritten", "changed", "NOT is_iso(START)"),
            (
                "stop_date_unusable",
                "changed",
                "STOP IS NOT NULL AND (stop_day IS NULL OR stop_day < day)",
            ),
            ("stop_date_blank", "flagged", "STOP IS NULL"),
            ("encounter_blank", "flagged", "tidy(ENCOUNTER) IS NULL"),
            ("after_death", "flagged", "day > death"),
        ],
    )


def write_events(connection, table, only="TRUE"):
    """Copy the good rows into the store. `only` picks some of them, for recheck.py."""
    made_up_ids = replacements(["ENCOUNTER"])
    generic_name = ""
    drug_names = ""
    if table == "medications":
        made_up_ids = replacements(["ENCOUNTER", "PAYER"])
        generic_name = "generic_name,"
        drug_names = "JOIN drug_names USING (CODE, DESCRIPTION)"
    connection.execute(
        f"""
        INSERT INTO {table}
        SELECT
            patient_id,
            {made_up_ids},
            trim(CODE),
            DESCRIPTION,
            {generic_name}
            day - shift,
            CASE WHEN stop_day >= day THEN stop_day - shift END,
            least(age_on(birth, day), {MAX_AGE})
        FROM staged_{table} {drug_names}
        WHERE rule IS NULL AND {only}
        ORDER BY patient_id, day
        """
    )
