"""The shape of a valid query. Anything else is rejected with a clear error."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from ..pipeline.drugs import BRANDS

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Number = Annotated[float, Field(allow_inf_nan=False)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Criterion(Strict):
    """Patients with at least one event that passes every filter below."""

    type: Literal["diagnosis", "drug", "lab"]
    code: Text  # SNOMED code, one drug ingredient, or LOINC code
    name: Text | None = None  # label that a later criterion's `after` can use
    first: bool = False  # look only at the patient's earliest event with this code
    after: Text | None = None  # on a later day than the first match of that criterion
    # The store records 90 and over as 90, so finer limits up there would be wrong.
    min_age: int | None = Field(None, ge=0, le=90)
    max_age: int | None = Field(None, ge=0, le=89)
    above: Number | None = None
    at_least: Number | None = None
    below: Number | None = None
    at_most: Number | None = None

    @model_validator(mode="after")
    def check(self):
        if self.type == "drug":
            self.code = BRANDS.get(self.code.lower(), self.code.lower())
        lows = [v for v in (self.above, self.at_least) if v is not None]
        highs = [v for v in (self.below, self.at_most) if v is not None]
        if (lows or highs) and self.type != "lab":
            raise ValueError("value limits only work on a lab")
        if lows and highs and max(lows) > min(highs):
            raise ValueError("the lower value limit is above the upper one")
        if None not in (self.min_age, self.max_age) and self.min_age > self.max_age:
            raise ValueError("min_age is above max_age")
        return self


class Query(Strict):
    """Patients who meet every criterion."""

    criteria: list[Criterion] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def check(self):
        seen = set()
        for c in self.criteria:
            if c.after and c.after not in seen:
                raise ValueError(f"after: no earlier criterion is named {c.after!r}")
            if c.name in seen:
                raise ValueError(f"two criteria are named {c.name!r}")
            if c.name:
                seen.add(c.name)
        return self

    def meaning(self) -> frozenset:
        """Equal for two queries that differ only in labels, order or repeats."""
        named, parts = {}, set()
        for c in self.criteria:
            fields = c.model_dump(exclude={"name", "after"})
            part = (*fields.values(), named.get(c.after))
            named[c.name or object()] = part
            parts.add(part)
        return frozenset(parts)
