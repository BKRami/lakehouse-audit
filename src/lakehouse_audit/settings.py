"""Audit settings. Values are validated here because they are written into the SQL text."""

import re
from dataclasses import dataclass
from datetime import date

_TAG_NAME = re.compile(r"[A-Za-z0-9_.:/ -]+")


@dataclass(frozen=True)
class Settings:
    start_date: date
    end_date: date  # exclusive
    discount_pct: float = 0.0
    idle_cpu_pct: float = 5.0
    idle_grace_minutes: int = 15
    oversized_pct: float = 40.0
    target_util_pct: float = 70.0
    min_active_minutes: int = 60
    min_repeats: int = 10
    required_tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.start_date >= self.end_date:
            raise ValueError("start_date must be before end_date")
        if not 0 <= self.discount_pct < 100:
            raise ValueError("discount must be between 0 and 100")
        if not 0 < self.idle_cpu_pct < self.oversized_pct < self.target_util_pct <= 100:
            raise ValueError("thresholds must satisfy 0 < idle < oversized < target <= 100")
        if self.idle_grace_minutes < 0 or self.min_active_minutes < 1 or self.min_repeats < 1:
            raise ValueError("minute and repeat settings must be positive")
        for tag in self.required_tags:
            if not _TAG_NAME.fullmatch(tag):
                raise ValueError(f"unsupported tag name: {tag!r}")

    def sql_values(self) -> dict[str, str]:
        if self.required_tags:
            gap = " OR ".join(f"custom_tags['{t}'] IS NULL" for t in self.required_tags)
            gap = f"(custom_tags IS NULL OR {gap})"
        else:
            gap = "(custom_tags IS NULL OR CARDINALITY(custom_tags) = 0)"
        return {
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "price_factor": repr(float(1 - self.discount_pct / 100)),
            "idle_cpu_pct": repr(float(self.idle_cpu_pct)),
            "idle_grace_minutes": str(int(self.idle_grace_minutes)),
            "oversized_pct": repr(float(self.oversized_pct)),
            "target_util_pct": repr(float(self.target_util_pct)),
            "min_active_minutes": str(int(self.min_active_minutes)),
            "min_repeats": str(int(self.min_repeats)),
            "tag_gap": gap,
        }
