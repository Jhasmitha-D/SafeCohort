"""What the API says when it can't give a count."""

from difflib import get_close_matches

from .model import Criterion, Query

SIMPLE = {
    400: ("bad_request", "The request couldn't be read."),
    404: ("not_found", "Nothing exists at this address. Send queries to POST /count."),
    405: (
        "wrong_method",
        "This address doesn't accept that kind of request. Send queries with POST /count.",
    ),
    409: ("no_data", "No dataset is loaded."),
    500: (
        "server_error",
        "Something went wrong on the server. The query itself may be fine, so try again. "
        "If it keeps failing, whoever runs the server can find the cause in its log.",
    ),
}
KINDS = {"diagnosis": "Diagnosis", "drug": "Drug", "lab": "Lab result"}
FIELDS = ", ".join(Criterion.model_fields)


def refusal(query: Query, terms: list[dict], minimum: int) -> dict:
    """The same words every time. Only `you_asked` differs, and it holds nothing but the query."""
    return {
        "error": "count_refused",
        "message": "The query is valid, but its count can't be released under the privacy rules.",
        "you_asked": describe(query, terms),
        "possible_reasons": [
            f"Fewer than {minimum} patients match, and that includes nobody at all.",
            "The count could be added to or subtracted from earlier answers to learn about a group "
            f"of fewer than {minimum} patients. Earlier answers to other people count too.",
        ],
        "why_this_rule_exists": (
            "A very small count can point to one person. Someone who knows a patient's age and "
            "diagnosis could use it to learn that patient's test results or medicines."
        ),
        "why_the_reason_is_not_given": (
            "This is on purpose. Saying which reason applied, or how close the count was, would "
            "itself reveal something about a small group. Every refusal uses these same words."
        ),
        "what_to_try": [
            "Widen the age range, or remove it.",
            "Use fewer criteria. "
            "Each extra one can only keep the count the same or make it smaller.",
            "Loosen the lab limits, or remove 'first' or 'after'.",
            "Repeat a query that was already answered. That always works.",
            "Don't resend this one unchanged. It will be refused again. A wider query can be "
            "refused too, because the same rules apply to it.",
        ],
    }


def describe(query: Query, terms: list[dict]) -> list[str]:
    known = {(term["type"], term["code"]): term for term in terms}
    lines, number_of = [], {}
    for number, criterion in enumerate(query.criteria, 1):
        term = known.get((criterion.type, criterion.code), {})
        line = f"{number}. {KINDS[criterion.type]}: {term.get('name', criterion.code)}"
        if criterion.first:
            line += ", looking only at the first record"
        line += _describe_age(criterion.min_age, criterion.max_age)
        line += _describe_limits(criterion, term.get("unit") or "")
        if criterion.after:
            line += f", on a later day than the first match of number {number_of[criterion.after]}"
        if criterion.name:
            number_of[criterion.name] = number
        lines.append(line)
    return lines


def _describe_age(youngest: int | None, oldest: int | None) -> str:
    if youngest is None and oldest is None:
        return ""
    if oldest is None:
        return f", at age {youngest} or older"
    if youngest is None:
        return f", at age {oldest} or younger"
    if youngest == oldest:
        return f", at age {youngest}"
    return f", at age {youngest} to {oldest}"


def _describe_limits(criterion: Criterion, unit: str) -> str:
    unit = unit if unit in ("", "%") else f" {unit}"
    limits = {
        "above": criterion.above,
        "at least": criterion.at_least,
        "below": criterion.below,
        "at most": criterion.at_most,
    }
    return "".join(
        f", {words} {str(limit).removesuffix('.0')}{unit}"
        for words, limit in limits.items()
        if limit is not None
    )


def unknown_term(criterion: Criterion, terms: list[dict], minimum: int) -> dict:
    """The same reply for a code that doesn't exist and a rare one."""
    names = {term["name"].lower(): term for term in terms if term["type"] == criterion.type}
    asked = criterion.code.lower()
    close = [name for name in names if asked in name] if len(asked) > 2 else []
    close += [name for name in get_close_matches(asked, names, cutoff=0.7) if name not in close]
    return {
        "error": "unknown_term",
        "message": f"No {criterion.type} that can be searched for has the code '{criterion.code}'.",
        "possible_reasons": [
            "The code is mistyped, or it is a name where a code is needed.",
            "It belongs to another type: use a SNOMED code for a diagnosis, one ingredient for a "
            "drug and a LOINC code for a lab.",
            f"It isn't in this dataset, or fewer than {minimum} patients have it. Both get this "
            "same reply, because telling them apart would reveal that a rare code is present.",
        ],
        "did_you_mean": [
            {"code": names[name]["code"], "name": names[name]["name"]} for name in close[:5]
        ],
        "what_to_try": [
            "Look up the code with GET /terms. It lists everything that can be searched for."
        ],
    }


def invalid(errors: list[dict]) -> dict:
    """Say what to fix, from pydantic's list of errors, repeating only labels and field names."""
    message = "The query isn't in the right form, so nothing was counted."
    if any(error["type"] == "extra_forbidden" for error in errors):
        message = "The query asks for something the API doesn't do, so nothing was counted."
    return {
        "error": "invalid_query",
        "message": message,
        "problems": [{"where": _where(error), "problem": _problem(error)} for error in errors[:5]],
        "what_to_try": [
            f"Each criterion can have these fields: {FIELDS}. Only type and code are required.",
            "A query that works: "
            '{"criteria": [{"type": "drug", "code": "metformin", "min_age": 18}]}',
        ],
    }


def _where(error: dict) -> str:
    """The place ('body', 'criteria', 0, 'min_age') becomes 'criterion 1, min_age'."""
    parts = [part for part in error["loc"] if part != "body"]
    if error["type"] == "json_invalid" or not parts:
        return "the whole query"
    if len(parts) > 1 and parts[0] == "criteria" and isinstance(parts[1], int):
        parts[:2] = [f"criterion {parts[1] + 1}"]
    return ", ".join(str(part)[:40] for part in parts)


def _problem(error) -> str:
    field = error["loc"][-1] if error["loc"] else None
    if error["type"] == "json_invalid":
        return "This isn't valid JSON. Look for a missing quote, comma or bracket."
    if error["type"] == "extra_forbidden":
        return (
            "The API has no such field, so the whole request is blocked. This is by design: it can "
            "only return a count, never patient IDs, names or records. If it was a typing mistake, "
            "correct it."
        )
    if error["type"] == "missing":
        return "This field is required."
    if field in ("min_age", "max_age") and error["type"] == "less_than_equal":
        return (
            "Ages of 90 and over are all stored as 90, so min_age can be 90 at most and max_age 89 "
            "at most. Leave max_age out to include the oldest patients."
        )
    return error["msg"].removeprefix("Value error, ").rstrip(".") + "."


def cleaning_check(label: str) -> dict:
    change = "add or remove 10 or more patients (or 5% of the count, if that is more)."
    findings = {
        "holds": f"None of them would {change}",
        "sensitive": (
            f"At least one would {change} Check the conflicting results, dates after death and "
            "corrected units before relying on this count."
        ),
    }
    return {
        "result": label,
        "meaning": f"We also cleaned the data in other reasonable ways. {findings[label]}",
    }


def too_many(per_visitor: int, together: int) -> dict:
    return {
        "error": "too_many_queries",
        "message": "Too many queries in the last minute. Wait a minute, then try again.",
        "possible_reasons": [
            f"You sent more than {per_visitor} queries in a minute.",
            f"All visitors together sent more than {together}.",
        ],
        "why_this_rule_exists": (
            "It keeps the server usable, and slows down anyone probing for small groups."
        ),
    }


def too_long(limit: int) -> dict:
    return {
        "error": "query_too_long",
        "message": (
            f"The query is over {limit:,} bytes. "
            "Ten criteria, the most allowed, fit easily in that."
        ),
        "what_to_try": [
            "Shorten the labels in 'name', and remove anything that isn't part of the query."
        ],
    }


def body(status: int, detail) -> dict:
    """The JSON for any error: a prepared reply as it is, or a plain message."""
    if isinstance(detail, dict):
        return detail
    code, message = SIMPLE.get(status, ("request_failed", str(detail)))
    return {"error": code, "message": str(detail) if status in (400, 409) else message}


def as_text(reply: dict) -> str:
    lines = [reply["message"]]
    details = list(reply.items())[2:]
    for key, value in details:
        if not value:
            continue
        lines += ["", key.replace("_", " ").capitalize() + ":"]
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                item = ": ".join(dict.fromkeys(item.values()))
            lines.append(f"  {item}")
    return "\n".join(lines)
