"""Clean the patients: one row each, with every identifying detail replaced by a made-up ID."""
from .privacy import IDENTIFYING, replacements
from .rules import count_rows, reject


def clean_patients(con):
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
    reject(con, "patients")
    count_rows(con, "patients", "date_rewritten", "changed",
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
