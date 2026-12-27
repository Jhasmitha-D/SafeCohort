"""Does the answer to the research question depend on how we cleaned?

Some cleaning choices could reasonably have gone another way. This answers the question again under each
of them and keeps one word: "holds" or "sensitive". The other counts are never returned, printed or
stored, because two close counts side by side would describe the few people between them.
query/PRIVACY.md says why only this one question gets a label.

Only our own choices are varied, never what the question itself says.
"""
from ..query.engine import MIN_COUNT, QUESTION, query_sql
from ..query.model import Query
from .events import write_events
from .labs import write_observations

LARGE_SHARE = 0.05

# What we do, and what else would be reasonable -> {table: the rows to use instead}
NOT_AFTER_DEATH = "(death IS NULL OR day <= death)"
CHOICES = {
    "conflicting results on one day: all kept, or only the lowest":
        {"observations": "NOT coalesce(value_num > lowest, FALSE)"},
    "conflicting results on one day: all kept, or only the highest":
        {"observations": "NOT coalesce(value_num < highest, FALSE)"},
    "conflicting results on one day: all kept, or none":
        {"observations": "NOT coalesce(lowest < highest, FALSE)"},
    "records dated after death: flagged, or left out":
        {"conditions": NOT_AFTER_DEATH, "medications": NOT_AFTER_DEATH, "observations": NOT_AFTER_DEATH},
    "results in another unit or with a wrong one: corrected, or left out":
        {"observations": "fix IS NULL AND factor = 1"},
    "drug names taken from the drug code: trusted, or left out":
        {"medications": "how <> 'name_from_code'"},
}


def check_answer(con):
    """Store and return "holds" or "sensitive", or None when there is no answer to release.

    It holds when, under every other choice, fewer than 10 patients would enter or leave the count, or
    fewer than 5% of it if that is more. A finer limit would say something about a small group.
    """
    question = Query.model_validate_json(QUESTION.read_text())
    answer = _patients(con, question)
    if len(answer) < MIN_COUNT:
        return None
    limit = max(MIN_COUNT, LARGE_SHARE * len(answer))
    codes = [c.code for c in question.criteria if c.type == "lab"]
    con.execute("CREATE SCHEMA memory.recheck")
    label = "holds"
    for choice in CHOICES.values():
        con.execute("SET search_path = 'memory.recheck,out,memory,temp'")  # a table made here comes first
        for table, rows in choice.items():
            con.execute(f"CREATE TABLE memory.recheck.{table} AS FROM out.{table} LIMIT 0")
            if table == "observations":
                write_observations(con, rows, codes)
            else:
                write_events(con, table, rows)
        if len(answer ^ _patients(con, question)) >= limit:
            label = "sensitive"
        for table in choice:
            con.execute(f"DROP TABLE memory.recheck.{table}")
    con.execute("SET search_path = 'out,memory,temp'")
    con.execute("INSERT INTO out.answer_check VALUES (?)", [label])
    return label


def _patients(con, question):
    return {patient for (patient,) in con.execute(*query_sql(question)).fetchall()}
