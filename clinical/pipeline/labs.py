"""Clean the lab results and other observations: one unit per test, and only believable values."""
from .privacy import REMOVED, replacements
from .rules import MAX_AGE, count_rows, date_rules, reject
from .units import CONVERSIONS, MISLABELLED, PLAUSIBLE, STANDARD_UNITS, UNIT_ALIASES

MAX_TEXT = 200


def clean_labs(con):
    _stage_observations(con)
    write_observations(con)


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
                SELECT *, CASE {date_rules("DATE")}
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
    reject(con, "observations")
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
        count_rows(con, "observations", rule, action, f"SELECT count(*) {good} AND {test}")
    count_rows(con, "observations", "conflicting_results", "flagged",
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
