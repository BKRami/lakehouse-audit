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
    saves: bool = True  # False: shows where money or usage is, without claiming a saving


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
          "A visibility gap, not a saving.", saves=False),
    Check("failed_runs", "Failed and repeated runs",
          "Fix the most expensive failing jobs first, then review their retry settings.", "High",
          "Runs on all-purpose clusters are counted but have no cost attributed by billing."),
    Check("powerbi_reports", "Power BI reports",
          "Start with the most expensive reports. Move connections to the ADBC driver so every "
          "report can be identified.", "Medium",
          "Warehouse cost is shared out by compute work, idle time included. Import refreshes, ODBC "
          "connections and gateway traffic carry no report ID.", saves=False),
    Check("repeated_joins", "Repeated table combinations",
          "Review the top combinations as candidates for one shared gold table.", "Medium",
          "Shows which tables are combined, not the join keys. The cost is what these queries cost "
          "today, not what a gold table would save.", saves=False),
    Check("most_used_tables", "Most used tables",
          "Document and certify these tables first, and point new users to them.", "High",
          "Lineage misses some reads. A query on several tables counts its full cost for each, so "
          "do not add this column up.", saves=False),
    Check("query_load", "Query load by tool and user",
          "Talk to the heaviest users first, and check each tool uses the right warehouse.", "High",
          "Covers SQL warehouses and serverless compute, not classic clusters. Only warehouse "
          "queries have a cost.", saves=False),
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
    daily: list[Row] = field(default_factory=list)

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
    sql = sql.replace("{query_cost}", (folder / "_query_cost.sql").read_text("utf-8").rstrip())
    for name, value in settings.sql_values().items():
        sql = sql.replace("{" + name + "}", value)
    ensure_read_only(sql)
    return sql


def _clean(row: Row) -> Row:
    # Billing returns Decimal values; floats keep the arithmetic and the CSV simple.
    return {k: float(v) if type(v).__name__ == "Decimal" else v for k, v in row.items()}


def run_audit(run_query: RunQuery, settings: Settings,
              on_progress: Callable[[str, float], None] = lambda title, done: None) -> AuditResult:
    on_progress("Spend", 0.0)
    totals = [_clean(row) for row in run_query(render("totals", settings))]
    daily = [_clean(row) for row in run_query(render("daily_spend", settings))]
    results = []
    for number, check in enumerate(CHECKS, start=1):
        on_progress(check.title, number / (len(CHECKS) + 1))
        sql = render(check.id, settings)
        try:
            results.append(CheckResult(check, [_clean(row) for row in run_query(sql)]))
        except Exception as error:  # one missing grant must not hide the other checks
            results.append(CheckResult(check, error=str(error).splitlines()[0]))
    return AuditResult(settings, totals, results, daily)
