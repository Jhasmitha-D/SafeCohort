"""Read the ways dates are written, and give every one of them the same format.

03/04/2020 can be 3 April or 4 March. It is only read when something settles it: one of the two
numbers is above 12, or every other date in the same file that can be told apart uses one order.
"""

FORMATS = ["%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y"]
TIME = r"(T|\s+)\d{1,2}:\d{2}.*$"
SLASHED = r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$"

MACROS = f"""
CREATE TEMP MACRO day_text(text) AS regexp_replace(trim(text), '{TIME}', '');
CREATE TEMP MACRO is_iso(text) AS
    regexp_full_match(text, '\\s*\\d{{4}}-\\d{{2}}-\\d{{2}}([T ].*)?');
CREATE TEMP MACRO part(text, n) AS try_cast(regexp_extract(day_text(text), '{SLASHED}', n) AS INTEGER);
CREATE TEMP MACRO is_slashed(text) AS regexp_matches(day_text(text), '{SLASHED}');
CREATE TEMP MACRO to_day(text, day_first) AS CASE
    WHEN is_iso(text) THEN try_cast(left(trim(text), 10) AS DATE)
    WHEN is_slashed(text) THEN CASE
        WHEN part(text, 1) > 12 OR (day_first AND part(text, 2) <= 12)
            THEN try_strptime(regexp_replace(day_text(text), '[-.]', '/', 'g'), '%d/%m/%Y')::DATE
        WHEN part(text, 2) > 12 OR NOT day_first OR part(text, 1) = part(text, 2)
            THEN try_strptime(regexp_replace(day_text(text), '[-.]', '/', 'g'), '%m/%d/%Y')::DATE END
    WHEN regexp_matches(text, '\\d{{4}}') THEN try_strptime(
        CASE WHEN regexp_matches(text, '[A-Za-z]{{3}}')
             THEN trim(regexp_replace(day_text(text), '[-/., ]+', ' ', 'g')) ELSE day_text(text) END,
        {FORMATS})::DATE END;
-- Only for a date that could not be read: is that because its order is unclear?
CREATE TEMP MACRO is_ambiguous(text) AS
    is_slashed(text) AND part(text, 1) BETWEEN 1 AND 12 AND part(text, 2) BETWEEN 1 AND 12;
"""

DATE_COLUMNS = {
    "patients": ["BIRTHDATE", "DEATHDATE"],
    "conditions": ["START", "STOP"],
    "medications": ["START", "STOP"],
    "observations": ["DATE"],
}


def learn_date_order(con):
    """Make `date_order`: whether a file writes the day first. NULL when nothing settles it."""
    con.execute(MACROS)
    dates = " UNION ALL ".join(
        f'SELECT source, "{column}" AS text FROM raw_{table} WHERE NOT is_iso("{column}")'
        for table, columns in DATE_COLUMNS.items() for column in columns)
    con.execute(
        f"""CREATE TEMP TABLE date_order AS
            SELECT source, CASE WHEN bool_or(a > 12 AND b <= 12) AND NOT bool_or(b > 12 AND a <= 12) THEN true
                                WHEN bool_or(b > 12 AND a <= 12) AND NOT bool_or(a > 12 AND b <= 12) THEN false
                           END AS day_first
            FROM (SELECT source, part(text, 1) AS a, part(text, 2) AS b FROM ({dates}) WHERE is_slashed(text))
            GROUP BY source"""
    )
