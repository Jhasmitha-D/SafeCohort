"""Read the ways dates are written, and give every one of them the same format."""

FORMATS = [
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y.%m.%d",
    "%Y%m%d",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d %Y",
    "%B %d %Y",
]
TIME = r"(T|\s+)\d{1,2}:\d{2}.*$"
SLASHED = r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$"

MACROS = f"""
CREATE TEMP MACRO day_text(text) AS regexp_replace(trim(text), '{TIME}', '');

CREATE TEMP MACRO is_iso(text) AS
    regexp_full_match(text, '\\s*\\d{{4}}-\\d{{2}}-\\d{{2}}([T ].*)?');

CREATE TEMP MACRO is_slashed(text) AS regexp_matches(day_text(text), '{SLASHED}');

CREATE TEMP MACRO part(text, position) AS
    try_cast(regexp_extract(day_text(text), '{SLASHED}', position) AS INTEGER);

CREATE TEMP MACRO with_slashes(text) AS regexp_replace(day_text(text), '[-.]', '/', 'g');

CREATE TEMP MACRO slashed_day(text, day_first) AS CASE
    WHEN part(text, 1) > 12 OR (day_first AND part(text, 2) <= 12)
        THEN try_strptime(with_slashes(text), '%d/%m/%Y')::DATE
    WHEN part(text, 2) > 12 OR NOT day_first OR part(text, 1) = part(text, 2)
        THEN try_strptime(with_slashes(text), '%m/%d/%Y')::DATE
END;

CREATE TEMP MACRO spaced(text) AS CASE
    WHEN regexp_matches(text, '[A-Za-z]{{3}}')
        THEN trim(regexp_replace(day_text(text), '[-/., ]+', ' ', 'g'))
    ELSE day_text(text)
END;

CREATE TEMP MACRO to_day(text, day_first) AS CASE
    WHEN is_iso(text) THEN try_cast(left(trim(text), 10) AS DATE)
    WHEN is_slashed(text) THEN slashed_day(text, day_first)
    WHEN regexp_matches(text, '\\d{{4}}') THEN try_strptime(spaced(text), {FORMATS})::DATE
END;

CREATE TEMP MACRO is_ambiguous(text) AS
    is_slashed(text)
    AND part(text, 1) BETWEEN 1 AND 12
    AND part(text, 2) BETWEEN 1 AND 12;
"""

DATE_COLUMNS = {
    "patients": ["BIRTHDATE", "DEATHDATE"],
    "conditions": ["START", "STOP"],
    "medications": ["START", "STOP"],
    "observations": ["DATE"],
}


def learn_date_order(connection):
    """Make `date_order`: whether a file writes the day first. NULL when nothing settles it."""
    connection.execute(MACROS)
    dates = " UNION ALL ".join(
        f'SELECT source, "{column}" AS text FROM raw_{table} WHERE NOT is_iso("{column}")'
        for table, columns in DATE_COLUMNS.items()
        for column in columns
    )
    connection.execute(
        f"""
        CREATE TEMP TABLE date_order AS
        WITH slashed AS (
            SELECT source, part(text, 1) AS first, part(text, 2) AS second
            FROM ({dates})
            WHERE is_slashed(text)
        ),
        seen AS (
            SELECT
                source,
                bool_or(first > 12 AND second <= 12) AS some_day_first,
                bool_or(second > 12 AND first <= 12) AS some_month_first
            FROM slashed
            GROUP BY source
        )
        SELECT source, CASE
            WHEN some_day_first AND NOT some_month_first THEN true
            WHEN some_month_first AND NOT some_day_first THEN false
        END AS day_first
        FROM seen
        """
    )
