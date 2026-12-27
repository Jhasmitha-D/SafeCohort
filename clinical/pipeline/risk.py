"""Score re-identification risk: how many patients are the only match for details someone may know."""

EVENTS = """
    SELECT patient_id, age_at_start AS age FROM out.conditions
    UNION ALL SELECT patient_id, age_at_start FROM out.medications
    UNION ALL SELECT patient_id, age_at_obs FROM out.observations"""

DIAGNOSES = """
    SELECT patient_id, string_agg(DISTINCT code, ',' ORDER BY code) AS codes
    FROM out.conditions GROUP BY patient_id"""


def score_risk(con):
    con.execute("ALTER TABLE raw_patients ADD COLUMN IF NOT EXISTS CITY VARCHAR")
    _score(con, "raw files", "birth date, sex and city",
           """SELECT BIRTHDATE, GENDER, CITY FROM raw_patients
              WHERE rn IN (SELECT rn FROM staged_patients WHERE rule IS NULL)""")
    _score(con, "this store", "sex and age at the latest record",
           f"""SELECT gender, max(age) AS age FROM out.patients LEFT JOIN ({EVENTS}) USING (patient_id)
               GROUP BY patient_id, gender""")
    _score(con, "this store", "sex and every diagnosis",
           f"SELECT gender, codes FROM out.patients LEFT JOIN ({DIAGNOSES}) USING (patient_id)")


def _score(con, dataset, details, people):
    """`people` gives one row per patient. Equal rows are patients who can't be told apart."""
    con.execute(
        f"""INSERT INTO out.privacy_risk
            SELECT ?, ?, coalesce(sum(n), 0), count(*) FILTER (WHERE n = 1)
            FROM (SELECT count(*) AS n FROM ({people}) p GROUP BY p)""",
        [dataset, details],
    )
