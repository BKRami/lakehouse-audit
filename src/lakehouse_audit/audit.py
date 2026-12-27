"""Loads the checks, runs them and combines the results."""

from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.resources import files
from typing import Any

from .readonly import ensure_read_only
from .settings import Settings

Row = dict[str, Any]
RunQuery = Callable[[str], list[Row]]


@dataclass(frozen=True)
class Check:
    id: str
    title: str
    action: str
    confidence: str
    limits: str


CHECKS = (
    Check("idle_clusters", "Idle clusters",
          "Set or shorten auto-termination, or move the work to serverless.", "Medium",
          "Idle is judged from CPU. A cluster waiting on an external system can look idle."),
    Check("oversized_clusters", "Oversized clusters",
          "Try the suggested worker count on one workload and compare cost and runtime before "
          "rolling it out.", "Medium",
          "A projection, not a measurement. Fewer workers may lengthen the run."),
    Check("jobs_on_all_purpose", "Jobs on all-purpose compute",
          "Move these jobs to job compute.", "High",
          "Assumes nobody was using the cluster interactively while the job ran."),
    Check("untagged_spend", "Untagged spend",
          "Enforce tags with compute policies so every cost has an owner.", "High",
          "A visibility gap, not a saving."),
    Check("failed_runs", "Failed and repeated runs",
          "Fix the most expensive failing jobs first, then review their retry settings.", "High",
          "Runs on all-purpose clusters are counted but have no cost attributed by billing."),
)


@dataclass
class CheckResult:
    check: Check
    rows: list[Row] = field(default_factory=list)
    error: str | None = None

    @property
    def saving(self) -> float | None:
        """None when there are findings but none of them could be priced."""
        known = [row["estimated_saving"] for row in self.rows if row["estimated_saving"] is not None]
        return None if self.rows and not known else sum(known)

    @property
    def cost(self) -> float:
        return sum(row["cost"] or 0 for row in self.rows)


@dataclass
class AuditResult:
    settings: Settings
    totals: list[Row]
    results: list[CheckResult]

    @property
    def total_cost(self) -> float:
        return sum(row["cost"] or 0 for row in self.totals)

    @property
    def unpriced_products(self) -> list[str]:
        return [str(row["product"]) for row in self.totals if (row["unpriced_quantity"] or 0) != 0]

    @property
    def combined_saving(self) -> float:
        """Largest single saving per resource, so overlapping findings are not added together."""
        best: dict[tuple, float] = {}
        for result in self.results:
            for row in result.rows:
                key = (row["workspace_id"], row["resource_type"], row["resource_id"])
                best[key] = max(best.get(key, 0), row["estimated_saving"] or 0)
        return sum(best.values())


def render(check_id: str, settings: Settings) -> str:
    folder = files(__package__) / "checks"
    sql = (folder / f"{check_id}.sql").read_text("utf-8")
    sql = sql.replace("{priced_usage}", (folder / "_priced_usage.sql").read_text("utf-8").rstrip())
    for name, value in settings.sql_values().items():
        sql = sql.replace("{" + name + "}", value)
    ensure_read_only(sql)
    return sql


def _clean(row: Row) -> Row:
    # Billing returns Decimal values; floats keep the arithmetic and the CSV simple.
    return {k: float(v) if type(v).__name__ == "Decimal" else v for k, v in row.items()}


def run_audit(run_query: RunQuery, settings: Settings) -> AuditResult:
    totals = [_clean(row) for row in run_query(render("totals", settings))]
    results = []
    for check in CHECKS:
        sql = render(check.id, settings)
        try:
            results.append(CheckResult(check, [_clean(row) for row in run_query(sql)]))
        except Exception as error:  # one missing grant must not hide the other checks
            results.append(CheckResult(check, error=str(error).splitlines()[0]))
    return AuditResult(settings, totals, results)
