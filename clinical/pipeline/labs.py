"""Clean the lab results and other observations: one unit per test, and only believable values."""

from .privacy import REMOVED, replacements
from .rules import MAX_AGE, count_good_rows, date_rules, log_rule, reject
from .units import CONVERSIONS, MISLABELLED, PLAUSIBLE, STANDARD_UNITS, UNIT_ALIASES

MAX_TEXT = 200


def clean_labs(connection):
    _load_unit_tables(connection)
    _find_number_tests(connection)
    _tidy_readings(connection)
    _choose_other_units(connection)
    _convert_readings(connection)
    _stage_observations(connection)
    reject(connection, "observations")
    _count_changes(connection)
    write_observations(connection)


def _load_unit_tables(connection):
    connection.execute(
        """
        CREATE TEMP TABLE unit_alias (written VARCHAR, unit VARCHAR);
        CREATE TEMP TABLE standard (code VARCHAR, standard_unit VARCHAR);
        CREATE TEMP TABLE conversion (code VARCHAR, unit VARCHAR, factor DOUBLE, plus DOUBLE);
        CREATE TEMP TABLE plausible (code VARCHAR, low DOUBLE, high DOUBLE);
        CREATE TEMP TABLE mislabelled (code VARCHAR, above DOUBLE, factor DOUBLE)
        """
    )
    conversions = [(*test, *change) for test, change in CONVERSIONS.items()]
    believable = [(code, low, high) for code, (_, low, high) in PLAUSIBLE.items()]
    connection.executemany("INSERT INTO unit_alias VALUES (?, ?)", list(UNIT_ALIASES.items()))
    connection.executemany("INSERT INTO standard VALUES (?, ?)", list(STANDARD_UNITS.items()))
    connection.executemany("INSERT INTO conversion VALUES (?, ?, ?, ?)", conversions)
    connection.executemany("INSERT INTO plausible VALUES (?, ?, ?)", believable)
    connection.executemany("INSERT INTO mislabelled VALUES (?, ?, ?)", MISLABELLED)


def _find_number_tests(connection):
    """TYPE can be blank or wrong, so a test is also numeric when most of its values are numbers."""
    connection.execute(
        """
        CREATE TEMP TABLE number_tests AS
        SELECT code FROM standard
        UNION
        SELECT code FROM plausible
        UNION
        SELECT trim(CODE)
        FROM raw_observations
        WHERE trim(VALUE) <> '' AND CODE IS NOT NULL
        GROUP BY trim(CODE)
        HAVING count(try_cast(trim(VALUE) AS DOUBLE)) * 2 > count(*)
        """
    )


def _tidy_readings(connection):
    connection.execute(
        """
        CREATE TEMP TABLE readings AS
        SELECT
            raw.* EXCLUDE (CODE, VALUE),
            trim(raw.CODE) AS CODE,
            trim(raw.VALUE) AS VALUE,
            CASE
                WHEN unit_alias.written IS NULL THEN trim(raw.UNITS)
                ELSE unit_alias.unit
            END AS unit,
            coalesce(lower(trim(raw.TYPE)) = 'numeric', false) AS says_number,
            says_number OR trim(raw.CODE) IN (FROM number_tests) AS is_number
        FROM raw_observations AS raw
        LEFT JOIN unit_alias ON trim(raw.UNITS) = unit_alias.written
        """
    )


def _choose_other_units(connection):
    """Tests without a fixed standard unit use the one seen most often."""
    connection.execute(
        """
        INSERT INTO standard
        WITH used_units AS (
            SELECT CODE, unit, count(*) AS times_used
            FROM readings
            WHERE is_number
              AND unit IS NOT NULL
              AND CODE NOT IN (SELECT code FROM standard)
            GROUP BY CODE, unit
        )
        SELECT CODE, unit
        FROM used_units
        QUALIFY row_number() OVER (PARTITION BY CODE ORDER BY times_used DESC, unit) = 1
        """
    )


def _convert_readings(connection):
    """Match each reading to its patient and test, and turn its value into the standard unit."""
    connection.execute(
        """
        CREATE TEMP TABLE converted_observations AS
        WITH numbered AS (
            SELECT
                *,
                try_cast(VALUE AS DOUBLE) AS written_number,
                CASE WHEN is_number AND isfinite(written_number) THEN written_number END AS number
            FROM readings
        ),
        matched AS (
            SELECT
                numbered.*,
                people.*,
                to_day(DATE, day_first) AS day,
                standard_unit,
                numbered.unit IS NOT DISTINCT FROM standard_unit AS in_standard_unit,
                CASE WHEN in_standard_unit THEN 1 ELSE conversion.factor END AS factor,
                CASE WHEN in_standard_unit THEN 0 ELSE conversion.plus END AS plus,
                mislabelled.factor AS corrected_factor,
                plausible.low,
                plausible.high
            FROM numbered
            LEFT JOIN people ON tidy(numbered.PATIENT) = people.patient
            LEFT JOIN date_order USING (source)
            LEFT JOIN standard ON standard.code = numbered.CODE
            LEFT JOIN conversion
                ON conversion.code = numbered.CODE AND conversion.unit = numbered.unit
            LEFT JOIN plausible ON plausible.code = numbered.CODE
            LEFT JOIN mislabelled
                ON mislabelled.code = numbered.CODE
                AND numbered.unit = standard_unit
                AND written_number > mislabelled.above
        )
        SELECT *, round(number * coalesce(corrected_factor, factor) + plus, 4) AS value_num
        FROM matched
        """
    )


def _stage_observations(connection):
    connection.execute(
        f"""
        CREATE TEMP TABLE staged_observations AS
        WITH checked AS (
            SELECT *, CASE {date_rules("DATE")}
                WHEN VALUE IS NULL OR VALUE = '' THEN 'blank_field'
                WHEN is_number AND number IS NULL THEN 'not_a_number'
                WHEN is_number AND factor IS NULL THEN 'wrong_unit'
                WHEN value_num NOT BETWEEN low AND high THEN 'implausible_value'
            END AS broken_rule,
            CASE WHEN VALUE = '{REMOVED}' THEN row_in_file END AS removed_text_row
            FROM converted_observations
        ),
        numbered AS (
            SELECT *, row_number() OVER (
                PARTITION BY
                    broken_rule, patient_id, CODE, DATE, VALUE, unit, removed_text_row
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


def _count_changes(connection):
    count_good_rows(
        connection,
        "observations",
        [
            ("timestamp_to_date", "changed", "contains(DATE, ':')"),
            ("date_rewritten", "changed", "NOT is_iso(DATE)"),
            ("type_corrected", "changed", "is_number AND NOT says_number"),
            (
                "unit_renamed",
                "changed",
                "is_number AND trim(UNITS) <> standard_unit AND factor = 1",
            ),
            ("unit_converted", "changed", "is_number AND factor <> 1"),
            ("unit_mislabelled", "changed", "is_number AND corrected_factor IS NOT NULL"),
            ("long_text_removed", "changed", f"NOT is_number AND length(VALUE) > {MAX_TEXT}"),
            ("encounter_blank", "flagged", "tidy(ENCOUNTER) IS NULL"),
            ("after_death", "flagged", "day > death"),
        ],
    )
    conflicting = connection.execute(
        """
        WITH same_test_and_time AS (
            SELECT count(*) AS readings
            FROM staged_observations
            WHERE rule IS NULL AND is_number
            GROUP BY patient_id, CODE, DATE
            HAVING count(DISTINCT value_num) > 1
        )
        SELECT coalesce(sum(readings), 0) FROM same_test_and_time
        """
    ).fetchone()[0]
    log_rule(connection, "observations", "conflicting_results", "flagged", conflicting)


def write_observations(connection, only="TRUE", codes=None):
    rows = "SELECT * FROM staged_observations WHERE rule IS NULL"
    values = []
    if codes is not None:
        values = [codes]
        rows = f"""
            SELECT
                *,
                min(value_num) OVER same_day AS lowest,
                max(value_num) OVER same_day AS highest
            FROM ({rows} AND list_contains(?, CODE))
            WINDOW same_day AS (PARTITION BY patient_id, CODE, day)
        """
    connection.execute(
        f"""
        INSERT INTO observations
        SELECT
            patient_id,
            {replacements(["ENCOUNTER"])},
            CODE,
            DESCRIPTION,
            day - shift,
            value_num,
            CASE WHEN NOT is_number AND length(VALUE) <= {MAX_TEXT} THEN VALUE END,
            CASE WHEN is_number THEN standard_unit END,
            least(age_on(birth, day), {MAX_AGE})
        FROM ({rows})
        WHERE {only}
        ORDER BY CODE, patient_id, day
        """,
        values,
    )
