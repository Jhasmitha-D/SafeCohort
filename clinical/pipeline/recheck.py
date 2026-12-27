"""Does the answer to the research question depend on how we cleaned?"""

from ..query.engine import MIN_COUNT, QUESTION, query_sql
from ..query.model import Query
from .events import write_events
from .labs import write_observations

LARGE_SHARE = 0.05

NOT_AFTER_DEATH = "(death IS NULL OR day <= death)"
CHOICES = {
    "conflicting results on one day: all kept, or only the lowest": {
        "observations": "NOT coalesce(value_num > lowest, FALSE)"
    },
    "conflicting results on one day: all kept, or only the highest": {
        "observations": "NOT coalesce(value_num < highest, FALSE)"
    },
    "conflicting results on one day: all kept, or none": {
        "observations": "NOT coalesce(lowest < highest, FALSE)"
    },
    "records dated after death: flagged, or left out": {
        "conditions": NOT_AFTER_DEATH,
        "medications": NOT_AFTER_DEATH,
        "observations": NOT_AFTER_DEATH,
    },
    "results in another unit or with a wrong one: corrected, or left out": {
        "observations": "corrected_factor IS NULL AND factor = 1"
    },
    "drug names taken from the drug code: trusted, or left out": {
        "medications": "how <> 'name_from_code'"
    },
}


def check_answer(connection):
    """Store and return "holds" or "sensitive", or None when there is no answer to release."""
    question = Query.model_validate_json(QUESTION.read_text())
    answer = _patients(connection, question)
    if len(answer) < MIN_COUNT:
        return None
    limit = max(MIN_COUNT, LARGE_SHARE * len(answer))
    lab_codes = [criterion.code for criterion in question.criteria if criterion.type == "lab"]

    label = "holds"
    connection.execute("CREATE SCHEMA memory.recheck")
    for choice in CHOICES.values():
        other_answer = _answer_with(connection, question, choice, lab_codes)
        changed = answer ^ other_answer
        if len(changed) >= limit:
            label = "sensitive"
    connection.execute("INSERT INTO out.answer_check VALUES (?)", [label])
    return label


def _answer_with(connection, question, choice, lab_codes):
    """Answer the question with the tables in `choice` written the other way."""
    connection.execute("SET search_path = 'memory.recheck,out,memory,temp'")
    for table, rows in choice.items():
        connection.execute(f"CREATE TABLE memory.recheck.{table} AS FROM out.{table} LIMIT 0")
        if table == "observations":
            write_observations(connection, rows, lab_codes)
        else:
            write_events(connection, table, rows)
    patients = _patients(connection, question)
    for table in choice:
        connection.execute(f"DROP TABLE memory.recheck.{table}")
    connection.execute("SET search_path = 'out,memory,temp'")
    return patients


def _patients(connection, question):
    return {patient for (patient,) in connection.execute(*query_sql(question)).fetchall()}
