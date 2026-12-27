"""Apply the cleaning rules and write the de-identified tables.

Each table goes through the same steps:
1. Stage: parse dates, tidy codes and find the first rule each row breaks.
2. Reject: log broken rows and exact repeats with a reason.
3. Write: copy the good rows out with made-up IDs, shifted dates and ages.
"""

from .dates import learn_date_order
from .drugs import name_drugs
from .privacy import IDENTIFYING, REMOVED, replacements
from .units import CONVERSIONS, MISLABELLED, PLAUSIBLE, STANDARD_UNITS, UNIT_ALIASES

MAX_TEXT = 200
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

MACROS = """
-- Whole years, counted on the calendar dates as written.
CREATE TEMP MACRO age_on(birth, day) AS
    year(day) - year(birth) - CASE WHEN strftime(day, '%m%d') < strftime(birth, '%m%d') THEN 1 ELSE 0 END;
"""


def clean_all(con, own_drug_names=None):
    """Clean every table. Returns the entries of the user's drug list that can't be used."""
    con.execute(MACROS)
    learn_date_order(con)
    _tidy_codes(con)
    _patients(con)
    for name in ("conditions", "medications"):
        _stage_events(con, name)
    _stage_observations(con)
    refused = _drug_names(con, own_drug_names or {})
    for name in ("conditions", "medications"):
        write_events(con, name)
    write_observations(con)
    con.execute("""INSERT INTO rule_counts
                   SELECT source_file, rule, action, sum(row_count) FROM rule_log GROUP BY ALL ORDER BY ALL""")
    return refused


def _tidy_codes(con):
    """Spreadsheets save the code 44054006 as 44054006.0."""
    for name in ("conditions", "medications", "observations"):
        rows = con.execute(
            f"""UPDATE raw_{name} SET CODE = regexp_replace(trim(CODE), '\\.0+$', '')
                WHERE regexp_full_match(trim(CODE), '\\d+\\.0+')""").fetchone()[0]
        con.execute("INSERT INTO rule_log VALUES (?, 'code_rewritten', 'changed', ?)", [f"{name}.csv", rows])


def _count(con, name, rule, action, query):
    rows = con.execute(query).fetchone()[0]
    con.execute("INSERT INTO rule_log VALUES (?, ?, ?, ?)", [f"{name}.csv", rule, action, rows])


def _reject(con, name):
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


def _patients(con):
    con.execute(
        """CREATE TEMP TABLE staged_patients AS
           SELECT source, rn, patient, birth, death, gender,
                  CASE WHEN patient IS NULL OR BIRTHDATE IS NULL THEN 'blank_field'
                       WHEN birth IS NULL AND is_ambiguous(BIRTHDATE) THEN 'ambiguous_date'
                       WHEN birth IS NULL THEN 'impossible_date'
                       WHEN birth > current_date THEN 'future_date'
                       WHEN min(birth) OVER same <> max(birth) OVER same THEN 'conflicting_patient'
                       WHEN row_number() OVER (same ORDER BY birth IS NULL, source, rn) > 1
                       THEN 'repeated_patient' END AS rule
           FROM (SELECT *, tidy(Id) AS patient, to_day(BIRTHDATE, day_first) AS birth,
                        CASE WHEN upper(GENDER) IN ('F', 'M') THEN upper(GENDER) END AS gender,
                        to_day(DEATHDATE, day_first) AS death
                 FROM raw_patients LEFT JOIN date_order USING (source))
           WINDOW same AS (PARTITION BY patient)"""
    )
    _reject(con, "patients")
    _count(con, "patients", "date_rewritten", "changed",
           "SELECT count(*) FROM staged_patients JOIN raw_patients USING (source, rn) "
           "WHERE rule IS NULL AND NOT is_iso(BIRTHDATE)")

    # The only link between real and made-up IDs. It is a temp table, so it is never saved.
    con.execute(
        """CREATE TEMP TABLE people AS
           SELECT patient, made_up_patient_id(patient) AS patient_id, shift_days(patient) AS shift, birth, death
           FROM staged_patients WHERE rule IS NULL"""
    )
    # Ordered by made-up ID, so the row order doesn't mirror patients.csv.
    con.execute(
        f"""INSERT INTO patients BY NAME
            SELECT {replacements(IDENTIFYING)}, s.gender
            FROM staged_patients s JOIN raw_patients USING (source, rn) WHERE rule IS NULL ORDER BY patient_id"""
    )


def _date_rules(date_column):
    """The checks every dated record shares. The first one that matches is the reason logged."""
    return f"""
        WHEN PATIENT IS NULL OR CODE IS NULL OR {date_column} IS NULL THEN 'blank_field'
        WHEN CODE = '{REMOVED}' THEN 'identifying_code'
        WHEN patient_id IS NULL THEN 'unknown_patient'
        WHEN day IS NULL AND is_ambiguous({date_column}) THEN 'ambiguous_date'
        WHEN day IS NULL THEN 'impossible_date'
        WHEN day < birth THEN 'before_birth'
        WHEN day > current_date THEN 'future_date'"""


def _stage_events(con, name):
    """Conditions and medications: a code with a start and an optional stop."""
    con.execute(
        f"""CREATE TEMP TABLE staged_{name} AS
            WITH parsed AS (
                SELECT r.*, p.*, to_day(START, day_first) AS day, to_day(STOP, day_first) AS stop_day
                FROM raw_{name} r LEFT JOIN people p ON tidy(r.PATIENT) = p.patient
                LEFT JOIN date_order USING (source)
            ), checked AS (
                SELECT *, CASE {_date_rules("START")} END AS broken FROM parsed
            )
            SELECT * EXCLUDE broken, coalesce(broken, CASE WHEN row_number() OVER (
                PARTITION BY broken, patient_id, CODE, START, STOP ORDER BY source, rn) > 1
                THEN 'repeated_row' END) AS rule
            FROM checked"""
    )
    _reject(con, name)
    good = f"FROM staged_{name} WHERE rule IS NULL"
    _count(con, name, "timestamp_to_date", "changed", f"SELECT count(*) {good} AND contains(START, ':')")
    _count(con, name, "date_rewritten", "changed", f"SELECT count(*) {good} AND NOT is_iso(START)")
    _count(con, name, "stop_date_unusable", "changed",
           f"SELECT count(*) {good} AND STOP IS NOT NULL AND (stop_day IS NULL OR stop_day < day)")
    _count(con, name, "stop_date_blank", "flagged", f"SELECT count(*) {good} AND STOP IS NULL")
    _count(con, name, "encounter_blank", "flagged", f"SELECT count(*) {good} AND tidy(ENCOUNTER) IS NULL")
    _count(con, name, "after_death", "flagged", f"SELECT count(*) {good} AND day > death")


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


def _drug_names(con, own):
    """Give every prescription a generic name, and list the names nobody has confirmed."""
    # A blank description can't name a drug, so fall back to another row with the same code.
    con.execute(
        """UPDATE staged_medications s SET DESCRIPTION = coalesce(
               (SELECT min(DESCRIPTION) FROM raw_medications r WHERE r.CODE = s.CODE), 'unknown')
           WHERE DESCRIPTION IS NULL"""
    )
    found = con.execute(
        "SELECT DISTINCT CODE, DESCRIPTION FROM staged_medications WHERE rule IS NULL ORDER BY ALL").fetchall()
    con.execute("CREATE TEMP TABLE drug_names (CODE VARCHAR, DESCRIPTION VARCHAR, generic_name VARCHAR, how VARCHAR)")
    drugs, refused = name_drugs(found, own)
    if drugs:
        con.executemany("INSERT INTO drug_names VALUES (?, ?, ?, ?)", drugs)
    named = "FROM staged_medications JOIN drug_names USING (CODE, DESCRIPTION) WHERE rule IS NULL"
    _count(con, "medications", "generic_name", "changed", f"SELECT count(*) {named} AND DESCRIPTION <> generic_name")
    for how, action in [("name_from_code", "changed"), ("name_from_list", "changed"), ("name_unconfirmed", "flagged")]:
        _count(con, "medications", how, action, f"SELECT count(*) {named} AND how = '{how}'")
    con.execute(
        f"""INSERT INTO unconfirmed_drugs
            SELECT trim(CODE), DESCRIPTION, generic_name, count(*) {named} AND how = 'name_unconfirmed'
            GROUP BY ALL ORDER BY count(*) DESC, DESCRIPTION""")
    return refused


def _unit_tables(con):
    con.execute(
        """CREATE TEMP TABLE unit_alias (written VARCHAR, unit VARCHAR);
           CREATE TEMP TABLE standard (code VARCHAR, standard_unit VARCHAR);
           CREATE TEMP TABLE conversion (code VARCHAR, unit VARCHAR, factor DOUBLE, plus DOUBLE);
           CREATE TEMP TABLE plausible (code VARCHAR, low DOUBLE, high DOUBLE);
           CREATE TEMP TABLE mislabelled (code VARCHAR, above DOUBLE, factor DOUBLE)"""
    )
    con.executemany("INSERT INTO unit_alias VALUES (?, ?)", list(UNIT_ALIASES.items()))
    con.executemany("INSERT INTO standard VALUES (?, ?)", list(STANDARD_UNITS.items()))
    con.executemany("INSERT INTO conversion VALUES (?, ?, ?, ?)",
                    [(*test, *change) for test, change in CONVERSIONS.items()])
    con.executemany("INSERT INTO plausible VALUES (?, ?, ?)",
                    [(code, *limits) for code, limits in PLAUSIBLE.items()])
    con.executemany("INSERT INTO mislabelled VALUES (?, ?, ?)", MISLABELLED)


def _stage_observations(con):
    _unit_tables(con)
    # TYPE can be blank or wrong, so a test also counts as numeric when most of its values are numbers.
    con.execute(
        """CREATE TEMP TABLE number_tests AS
           SELECT code FROM standard UNION SELECT code FROM plausible
           UNION SELECT trim(CODE) FROM raw_observations WHERE trim(VALUE) <> '' AND CODE IS NOT NULL
           GROUP BY 1 HAVING count(try_cast(trim(VALUE) AS DOUBLE)) * 2 > count(*)"""
    )
    con.execute(
        """CREATE TEMP TABLE readings AS
           SELECT r.* EXCLUDE (CODE, VALUE), trim(CODE) AS CODE, trim(VALUE) AS VALUE,
                  CASE WHEN a.written IS NULL THEN trim(UNITS) ELSE a.unit END AS unit,
                  coalesce(lower(trim(TYPE)) = 'numeric', false) AS says_number,
                  says_number OR trim(CODE) IN (FROM number_tests) AS is_number
           FROM raw_observations r LEFT JOIN unit_alias a ON trim(r.UNITS) = a.written"""
    )
    # Tests without a fixed standard unit use the one seen most often.
    con.execute(
        """INSERT INTO standard
           SELECT CODE, unit FROM readings
           WHERE is_number AND unit IS NOT NULL AND CODE NOT IN (SELECT code FROM standard)
           GROUP BY CODE, unit
           QUALIFY row_number() OVER (PARTITION BY CODE ORDER BY count(*) DESC, unit) = 1"""
    )
    con.execute(
        f"""CREATE TEMP TABLE staged_observations AS
            WITH parsed AS (
                SELECT r.*, p.*, standard_unit, m.factor AS fix, plausible.low, plausible.high,
                       to_day(DATE, day_first) AS day,
                       CASE WHEN is_number AND isfinite(try_cast(VALUE AS DOUBLE))
                            THEN try_cast(VALUE AS DOUBLE) END AS number,
                       CASE WHEN r.unit IS NOT DISTINCT FROM standard_unit THEN 1 ELSE v.factor END AS factor,
                       CASE WHEN r.unit IS NOT DISTINCT FROM standard_unit THEN 0 ELSE v.plus END AS plus
                FROM readings r
                LEFT JOIN people p ON tidy(r.PATIENT) = p.patient
                LEFT JOIN date_order USING (source)
                LEFT JOIN standard ON standard.code = r.CODE
                LEFT JOIN conversion v ON v.code = r.CODE AND v.unit = r.unit
                LEFT JOIN plausible ON plausible.code = r.CODE
                LEFT JOIN mislabelled m ON m.code = r.CODE AND r.unit = standard_unit
                     AND try_cast(r.VALUE AS DOUBLE) > m.above
            ), converted AS (
                SELECT *, round(number * coalesce(fix, factor) + plus, 4) AS value_num FROM parsed
            ), checked AS (
                SELECT *, CASE {_date_rules("DATE")}
                    WHEN VALUE IS NULL OR VALUE = '' THEN 'blank_field'
                    WHEN is_number AND number IS NULL THEN 'not_a_number'
                    WHEN is_number AND factor IS NULL THEN 'wrong_unit'
                    WHEN value_num NOT BETWEEN low AND high THEN 'implausible_value'
                    END AS broken
                FROM converted
            )
            SELECT * EXCLUDE broken, coalesce(broken, CASE WHEN row_number() OVER (
                PARTITION BY broken, patient_id, CODE, DATE, VALUE, unit,
                    CASE WHEN VALUE = '{REMOVED}' THEN rn END ORDER BY source, rn) > 1
                THEN 'repeated_row' END) AS rule
            FROM checked"""
    )
    _reject(con, "observations")
    good = "FROM staged_observations WHERE rule IS NULL"
    for rule, action, test in [
        ("timestamp_to_date", "changed", "contains(DATE, ':')"),
        ("date_rewritten", "changed", "NOT is_iso(DATE)"),
        ("type_corrected", "changed", "is_number AND NOT says_number"),
        ("unit_renamed", "changed", "is_number AND trim(UNITS) <> standard_unit AND factor = 1"),
        ("unit_converted", "changed", "is_number AND factor <> 1"),
        ("unit_mislabelled", "changed", "is_number AND fix IS NOT NULL"),
        ("long_text_removed", "changed", f"NOT is_number AND length(VALUE) > {MAX_TEXT}"),
        ("encounter_blank", "flagged", "tidy(ENCOUNTER) IS NULL"),
        ("after_death", "flagged", "day > death"),
    ]:
        _count(con, "observations", rule, action, f"SELECT count(*) {good} AND {test}")
    _count(con, "observations", "conflicting_results", "flagged",
           f"""SELECT coalesce(sum(n), 0) FROM (SELECT count(*) AS n {good} AND is_number
               GROUP BY patient_id, CODE, DATE HAVING count(DISTINCT value_num) > 1)""")


def write_observations(con, only="TRUE", codes=None):
    """`only` picks some of the good rows of the tests in `codes`, for recheck.py."""
    rows = "SELECT * FROM staged_observations WHERE rule IS NULL"
    if codes is not None:
        rows = f"""SELECT *, min(value_num) OVER same AS lowest, max(value_num) OVER same AS highest
                   FROM ({rows} AND list_contains(?, CODE))
                   WINDOW same AS (PARTITION BY patient_id, CODE, day)"""
    # Long text is ECG images and waveforms. They can't be counted on, and an ECG can identify someone.
    con.execute(
        f"""INSERT INTO observations
            SELECT patient_id, {replacements(["ENCOUNTER"])}, CODE, DESCRIPTION,
                   day - shift, value_num,
                   CASE WHEN NOT is_number AND length(VALUE) <= {MAX_TEXT} THEN VALUE END,
                   CASE WHEN is_number THEN standard_unit END,
                   least(age_on(birth, day), {MAX_AGE})
            FROM ({rows}) WHERE {only} ORDER BY CODE, patient_id, day""",
        [codes] if codes is not None else [],
    )
