"""Clean the patients: one row each, with every identifying detail replaced by a made-up ID."""

from .privacy import IDENTIFYING, replacements
from .rules import count_good_rows, reject


def clean_patients(connection):
    _stage_patients(connection)
    reject(connection, "patients")
    count_good_rows(
        connection, "patients", [("date_rewritten", "changed", "NOT is_iso(BIRTHDATE)")]
    )
    _link_made_up_ids(connection)
    _write_patients(connection)


def _stage_patients(connection):
    connection.execute(
        """
        CREATE TEMP TABLE staged_patients AS
        WITH read AS (
            SELECT
                *,
                tidy(Id) AS patient,
                to_day(BIRTHDATE, day_first) AS birth,
                to_day(DEATHDATE, day_first) AS death,
                CASE WHEN upper(GENDER) IN ('F', 'M') THEN upper(GENDER) END AS sex
            FROM raw_patients LEFT JOIN date_order USING (source)
        ),
        compared AS (
            SELECT
                *,
                min(birth) OVER same_patient AS earliest_birth,
                max(birth) OVER same_patient AS latest_birth,
                row_number() OVER (
                    same_patient ORDER BY birth IS NULL, source, row_in_file
                ) AS copy_number
            FROM read
            WINDOW same_patient AS (PARTITION BY patient)
        )
        SELECT source, row_in_file, patient, birth, death, sex, BIRTHDATE, CASE
            WHEN patient IS NULL OR BIRTHDATE IS NULL THEN 'blank_field'
            WHEN birth IS NULL AND is_ambiguous(BIRTHDATE) THEN 'ambiguous_date'
            WHEN birth IS NULL THEN 'impossible_date'
            WHEN birth > current_date THEN 'future_date'
            WHEN earliest_birth <> latest_birth THEN 'conflicting_patient'
            WHEN copy_number > 1 THEN 'repeated_patient'
        END AS rule
        FROM compared
        """
    )


def _link_made_up_ids(connection):
    """The only link between real and made-up IDs. It is a temp table, so it is never saved."""
    connection.execute(
        """
        CREATE TEMP TABLE people AS
        SELECT
            patient,
            made_up_patient_id(patient) AS patient_id,
            shift_days(patient) AS shift,
            birth,
            death
        FROM staged_patients
        WHERE rule IS NULL
        """
    )


def _write_patients(connection):
    """Ordered by made-up ID, so the row order doesn't mirror patients.csv."""
    connection.execute(
        f"""
        INSERT INTO patients BY NAME
        SELECT {replacements(IDENTIFYING)}, staged.sex AS gender
        FROM staged_patients AS staged
        JOIN raw_patients USING (source, row_in_file)
        WHERE rule IS NULL
        ORDER BY patient_id
        """
    )
