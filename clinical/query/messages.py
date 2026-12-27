"""What the API says when it can't give a count. Every reply has a fixed `error` code and a `message`."""
from difflib import get_close_matches

from .model import Criterion, Query

# status: (code for programs, message for people)
SIMPLE = {
    400: ("bad_request", "The request couldn't be read."),
    404: ("not_found", "Nothing exists at this address. Send queries to POST /count."),
    405: ("wrong_method", "This address doesn't accept that kind of request. Send queries with POST /count."),
    409: ("no_data", "No dataset is loaded."),
    500: ("server_error", "Something went wrong on the server. The query itself may be fine, so try again. "
                          "If it keeps failing, whoever runs the server can find the cause in its log."),
}
KINDS = {"diagnosis": "Diagnosis", "drug": "Drug", "lab": "Lab result"}
FIELDS = ", ".join(Criterion.model_fields)


def refusal(query: Query, terms: list[dict], minimum: int) -> dict:
    """The same words every time. Only `you_asked` differs, and it holds nothing but the query.

    Never add which rule applied, how close the count was, or advice that depends on the data.
    """
    return {
        "error": "count_refused",
        "message": "The query is valid, but its count can't be released under the privacy rules.",
        "you_asked": describe(query, terms),
        "possible_reasons": [
            f"Fewer than {minimum} patients match, and that includes nobody at all.",
            "The count could be added to or subtracted from earlier answers to learn about a group of "
            f"fewer than {minimum} patients. Earlier answers to other people count too.",
        ],
        "why_this_rule_exists":
            "A very small count can point to one person. Someone who knows a patient's age and diagnosis "
            "could use it to learn that patient's test results or medicines.",
        "why_the_reason_is_not_given":
            "This is on purpose. Saying which reason applied, or how close the count was, would itself "
            "reveal something about a small group. Every refusal uses these same words.",
        "what_to_try": [
            "Widen the age range, or remove it.",
            "Use fewer criteria. Each extra one can only keep the count the same or make it smaller.",
            "Loosen the lab limits, or remove 'first' or 'after'.",
            "Repeat a query that was already answered. That always works.",
            "Don't resend this one unchanged. It will be refused again. A wider query can be refused too, "
            "because the same rules apply to it.",
        ],
    }


def describe(query: Query, terms: list[dict]) -> list[str]:
    """The query in plain English, one line per criterion. All of them must be true for a patient."""
    known = {(term["type"], term["code"]): term for term in terms}
    lines, number_of = [], {}
    for number, c in enumerate(query.criteria, 1):
        term = known.get((c.type, c.code), {})
        unit = term.get("unit") or ""
        unit = unit if unit in ("", "%") else f" {unit}"
        line = f"{number}. {KINDS[c.type]}: {term.get('name', c.code)}"
        if c.first:
            line += ", looking only at the first record"
        if c.min_age is not None and c.max_age is not None:
            line += f", at age {c.min_age}" + (f" to {c.max_age}" if c.max_age != c.min_age else "")
        elif c.min_age is not None:
            line += f", at age {c.min_age} or older"
        elif c.max_age is not None:
            line += f", at age {c.max_age} or younger"
        for words, limit in [("above", c.above), ("at least", c.at_least),
                             ("below", c.below), ("at most", c.at_most)]:
            if limit is not None:
                line += f", {words} {str(limit).removesuffix('.0')}{unit}"
        if c.after:
            line += f", on a later day than the first match of number {number_of[c.after]}"
        if c.name:
            number_of[c.name] = number
        lines.append(line)
    return lines


def unknown_term(c: Criterion, terms: list[dict], minimum: int) -> dict:
    """The same for a code that doesn't exist and a rare one. Suggestions come from the public list."""
    names = {term["name"].lower(): term for term in terms if term["type"] == c.type}
    asked = c.code.lower()
    close = [name for name in names if asked in name] if len(asked) > 2 else []
    close += [name for name in get_close_matches(asked, names, cutoff=0.7) if name not in close]
    return {
        "error": "unknown_term",
        "message": f"No {c.type} that can be searched for has the code '{c.code}'.",
        "possible_reasons": [
            "The code is mistyped, or it is a name where a code is needed.",
            "It belongs to another type: use a SNOMED code for a diagnosis, one ingredient for a drug "
            "and a LOINC code for a lab.",
            f"It isn't in this dataset, or fewer than {minimum} patients have it. Both get this same reply, "
            "because telling them apart would reveal that a rare code is present.",
        ],
        "did_you_mean": [{"code": names[name]["code"], "name": names[name]["name"]} for name in close[:5]],
        "what_to_try": ["Look up the code with GET /terms. It lists everything that can be searched for."],
    }


def invalid(errors: list[dict]) -> dict:
    """Say what to fix, from pydantic's list of errors, repeating only labels and field names."""
    return {
        "error": "invalid_query",
        "message": ("The query asks for something the API doesn't do, so nothing was counted."
                    if any(e["type"] == "extra_forbidden" for e in errors)
                    else "The query isn't in the right form, so nothing was counted."),
        "problems": [{"where": "the whole query" if e["type"] == "json_invalid" else _where(e["loc"]),
                      "problem": _problem(e)} for e in errors[:5]],
        "what_to_try": [
            f"Each criterion can have these fields: {FIELDS}. Only type and code are required.",
            'A query that works: {"criteria": [{"type": "drug", "code": "metformin", "min_age": 18}]}',
        ],
    }


def _where(loc) -> str:
    """('body', 'criteria', 0, 'min_age') becomes 'criterion 1, min_age'."""
    parts = [part for part in loc if part != "body"]
    if len(parts) > 1 and parts[0] == "criteria" and isinstance(parts[1], int):
        parts[:2] = [f"criterion {parts[1] + 1}"]
    return ", ".join(str(part)[:40] for part in parts) or "the whole query"


def _problem(error) -> str:
    field = error["loc"][-1] if error["loc"] else None
    if error["type"] == "json_invalid":
        return "This isn't valid JSON. Look for a missing quote, comma or bracket."
    if error["type"] == "extra_forbidden":
        return ("The API has no such field, so the whole request is blocked. This is by design: it can only "
                "return a count, never patient IDs, names or records. If it was a typing mistake, correct it.")
    if error["type"] == "missing":
        return "This field is required."
    if field in ("min_age", "max_age") and error["type"] == "less_than_equal":
        return ("Ages of 90 and over are all stored as 90, so min_age can be 90 at most and max_age 89 at "
                "most. Leave max_age out to include the oldest patients.")
    return error["msg"].removeprefix("Value error, ").rstrip(".") + "."


def cleaning_check(label: str) -> dict:
    change = "add or remove 10 or more patients (or 5% of the count, if that is more)."
    return {"result": label, "meaning": "We also cleaned the data in other reasonable ways. " + {
        "holds": f"None of them would {change}",
        "sensitive": f"At least one would {change} Check the conflicting results, dates after death and "
                     "corrected units before relying on this count.",
    }[label]}


def too_many(per_visitor: int, together: int) -> dict:
    return {
        "error": "too_many_queries",
        "message": "Too many queries in the last minute. Wait a minute, then try again.",
        "possible_reasons": [f"You sent more than {per_visitor} queries in a minute.",
                             f"All visitors together sent more than {together}."],
        "why_this_rule_exists": "It keeps the server usable, and slows down anyone probing for small groups.",
    }


def too_long(limit: int) -> dict:
    return {
        "error": "query_too_long",
        "message": f"The query is over {limit:,} bytes. Ten criteria, the most allowed, fit easily in that.",
        "what_to_try": ["Shorten the labels in 'name', and remove anything that isn't part of the query."],
    }


def body(status: int, detail) -> dict:
    """The JSON for any error: a prepared reply as it is, or a plain message with the status's code."""
    if isinstance(detail, dict):
        return detail
    code, message = SIMPLE.get(status, ("request_failed", str(detail)))
    return {"error": code, "message": str(detail) if status in (400, 409) else message}


def as_text(reply: dict) -> str:
    """The same reply for a terminal."""
    lines = [reply["message"]]
    for key, value in list(reply.items())[2:]:
        if value:
            lines += ["", key.replace("_", " ").capitalize() + ":"]
            for item in value if isinstance(value, list) else [value]:
                lines.append("  " + (item if isinstance(item, str) else ": ".join(dict.fromkeys(item.values()))))
    return "\n".join(lines)
