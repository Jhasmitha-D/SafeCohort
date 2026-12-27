"""Score the privacy risk: how many patients are the only match for details someone may know."""

EVENTS = """
    SELECT patient_id, age_at_start AS age FROM out.conditions
    UNION ALL SELECT patient_id, age_at_start FROM out.medications
    UNION ALL SELECT patient_id, age_at_obs FROM out.observations
"""

DIAGNOSES = """
    SELECT patient_id, string_agg(DISTINCT code, ',' ORDER BY code) AS codes
    FROM out.conditions
    GROUP BY patient_id
"""

KNOWN_DETAILS = [
    (
        "raw files",
        "birth date, sex and city",
        """
        SELECT raw_patients.BIRTHDATE, GENDER, CITY
        FROM raw_patients JOIN staged_patients AS staged USING (source, row_in_file)
        WHERE staged.rule IS NULL
        """,
    ),
    (
        "this store",
        "sex and age at the latest record",
        f"""
        SELECT gender, max(age) AS age
        FROM out.patients LEFT JOIN ({EVENTS}) USING (patient_id)
        GROUP BY patient_id, gender
        """,
    ),
    (
        "this store",
        "sex and every diagnosis",
        f"""
        SELECT gender, codes
        FROM out.patients LEFT JOIN ({DIAGNOSES}) USING (patient_id)
        """,
    ),
]


def score_risk(connection):
    """Patients with equal rows can't be told apart. One alone is singled out."""
    for dataset, known_details, people in KNOWN_DETAILS:
        connection.execute(
            f"""
            INSERT INTO out.privacy_risk
            WITH alike AS (
                SELECT count(*) AS patients FROM ({people}) AS person GROUP BY person
            ),
            totals AS (
                SELECT
                    coalesce(sum(patients), 0) AS patients,
                    count(*) FILTER (WHERE patients = 1) AS singled_out
                FROM alike
            )
            SELECT ?, ?, patients, CASE WHEN singled_out >= 10 THEN singled_out END
            FROM totals
            """,
            [dataset, known_details],
        )
    return connection.execute("SELECT * FROM out.privacy_risk").fetchall()
