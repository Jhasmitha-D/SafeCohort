"""Clean the diagnoses and the prescriptions. Both are a code with a start date and an optional stop."""
from .drugs import name_prescriptions
from .privacy import replacements
from .rules import MAX_AGE, count_rows, date_rules, reject


def clean_diagnoses(con):
    _stage_events(con, "conditions")
    write_events(con, "conditions")


def clean_prescriptions(con, own_drug_names):
    """Returns the entries of the user's drug list that can't be used."""
    _stage_events(con, "medications")
    refused = name_prescriptions(con, own_drug_names)
    write_events(con, "medications")
    return refused


def _stage_events(con, name):
    """Conditions and medications: a code with a start and an optional stop."""
    con.execute(
        f"""CREATE TEMP TABLE staged_{name} AS
            WITH parsed AS (
                SELECT r.*, p.*, to_day(START, day_first) AS day, to_day(STOP, day_first) AS stop_day
                FROM raw_{name} r LEFT JOIN people p ON tidy(r.PATIENT) = p.patient
                LEFT JOIN date_order USING (source)
            ), checked AS (
                SELECT *, CASE {date_rules("START")} END AS broken FROM parsed
            )
            SELECT * EXCLUDE broken, coalesce(broken, CASE WHEN row_number() OVER (
                PARTITION BY broken, patient_id, CODE, START, STOP ORDER BY source, rn) > 1
                THEN 'repeated_row' END) AS rule
            FROM checked"""
    )
    reject(con, name)
    good = f"FROM staged_{name} WHERE rule IS NULL"
    count_rows(con, name, "timestamp_to_date", "changed", f"SELECT count(*) {good} AND contains(START, ':')")
    count_rows(con, name, "date_rewritten", "changed", f"SELECT count(*) {good} AND NOT is_iso(START)")
    count_rows(con, name, "stop_date_unusable", "changed",
           f"SELECT count(*) {good} AND STOP IS NOT NULL AND (stop_day IS NULL OR stop_day < day)")
    count_rows(con, name, "stop_date_blank", "flagged", f"SELECT count(*) {good} AND STOP IS NULL")
    count_rows(con, name, "encounter_blank", "flagged", f"SELECT count(*) {good} AND tidy(ENCOUNTER) IS NULL")
    count_rows(con, name, "after_death", "flagged", f"SELECT count(*) {good} AND day > death")


def write_events(con, name, only="TRUE"):
    """`only` picks some of the good rows, for recheck.py."""
    generic = ""
    if name == "medications":
        generic = "generic_name,"
    con.execute(
        f"""INSERT INTO {name}
            SELECT patient_id, {replacements(["ENCOUNTER", "PAYER"] if generic else ["ENCOUNTER"])},
                   trim(CODE), DESCRIPTION, {generic} day - shift,
                   CASE WHEN stop_day >= day THEN stop_day - shift END,
                   least(age_on(birth, day), {MAX_AGE})
            FROM staged_{name} {"JOIN drug_names USING (CODE, DESCRIPTION)" if generic else ""}
            WHERE rule IS NULL AND {only} ORDER BY patient_id, day"""
    )
