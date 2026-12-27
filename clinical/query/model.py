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
    code: Text
    name: Text | None = None
    first: bool = False
    after: Text | None = None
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
        lows = [value for value in (self.above, self.at_least) if value is not None]
        highs = [value for value in (self.below, self.at_most) if value is not None]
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
        for criterion in self.criteria:
            if criterion.after and criterion.after not in seen:
                raise ValueError(f"after: no earlier criterion is named {criterion.after!r}")
            if criterion.name in seen:
                raise ValueError(f"two criteria are named {criterion.name!r}")
            if criterion.name:
                seen.add(criterion.name)
        return self

    def meaning(self) -> frozenset:
        """Equal for two queries that differ only in labels, order or repeats."""
        named, parts = {}, set()
        for criterion in self.criteria:
            fields = criterion.model_dump(exclude={"name", "after"})
            part = (*fields.values(), named.get(criterion.after))
            named[criterion.name or object()] = part
            parts.add(part)
        return frozenset(parts)
