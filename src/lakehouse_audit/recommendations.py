"""Turns findings into a ranked to-do list. Fixed rules, so the same data gives the same advice."""

from dataclasses import dataclass

from .audit import AuditResult, Row

PER_CHECK = 10  # the most expensive findings of each check; the rest stay in the findings table


@dataclass(frozen=True)
class Recommendation:
    priority: str  # High, Medium or Low
    title: str
    why: str
    action: str
    verify: str
    effort: str
    saving: float | None = None  # None: worth doing, but no saving is claimed


def _money(value: float) -> str:
    return f"${value:,.0f}"


def _name(row: Row) -> str:
    return str(row["resource_name"] or row["resource_id"])


def _idle(row: Row) -> dict:
    minutes = row["auto_termination_minutes"]
    now = f"set to {minutes} minutes" if minutes else "off"
    return dict(
        title=f"Stop {_name(row)} when nobody uses it",
        why=f"It sat idle for {row['idle_hours']:g} of {row['running_hours']:g} hours. "
            f"Auto-termination is {now}.",
        action="Set auto-termination to 15 minutes." if not minutes or minutes > 15 else
               "Find what keeps the cluster awake, or move the work to serverless compute.",
        verify="Compare its running hours one week before and after.",
        effort="Low")


def _oversized(row: Row) -> dict:
    return dict(
        title=f"Try fewer workers on {_name(row)}",
        why=f"While busy, 95% of the time CPU stays under {row['cpu_p95_pct']:g}% and memory under "
            f"{row['mem_p95_pct']:g}%.",
        action=f"Test {row['suggested_workers']:g} workers instead of {row['avg_workers']:g} on one "
               "run, then roll out if the runtime is acceptable.",
        verify="Compare cost and runtime of the same workload before and after.",
        effort="Medium")


def _all_purpose(row: Row) -> dict:
    jobs = row["job_count"]
    return dict(
        title=f"Move {jobs} job{'s' if jobs > 1 else ''} off {_name(row)}",
        why=f"Jobs used this all-purpose cluster for {row['job_hours']:g} hours, at a higher price "
            "than job compute.",
        action=f"Switch the job tasks to job compute, starting with job {row['example_job_id']}.",
        verify="Check the next runs are billed under a jobs SKU.",
        effort="Low")


def _failed(row: Row) -> dict | None:
    if not row["failed_runs"]:
        return None
    return dict(
        title=f"Fix the failing job {_name(row)}",
        why=f"{row['failed_runs']:g} of {row['total_runs']:g} runs ended in failure.",
        action="Read the errors of the latest failed runs, fix the cause, then limit retries.",
        verify="Track the failure rate for two weeks.",
        effort="Medium")


_COST_RULES = {"idle_clusters": _idle, "oversized_clusters": _oversized,
               "jobs_on_all_purpose": _all_purpose, "failed_runs": _failed}


def _share(part: float, whole: float) -> float:
    return part / whole if whole else 0.0


def _usage_rules(rows: dict[str, list[Row]], total: float) -> list[Recommendation]:
    found = []
    untagged = sum(row["cost"] or 0 for row in rows["untagged_spend"])
    if untagged > 0:
        share = _share(untagged, total)
        found.append(Recommendation(
            "High" if share >= 0.2 else "Medium", "Give every cost an owner",
            f"{_money(untagged)} ({share:.0%} of spend) lacks the expected tags.",
            "Require a team tag through compute policies and tag the largest items first.",
            "Run the audit again: untagged spend should fall.", "Medium"))

    powerbi = sum(row["cost"] or 0 for row in rows["powerbi_reports"])
    unknown = sum(row["cost"] or 0 for row in rows["powerbi_reports"]
                  if row["resource_type"] != "powerbi_report")
    if _share(unknown, powerbi) > 0.1:
        found.append(Recommendation(
            "Medium", "Make Power BI costs traceable to reports",
            f"{_money(unknown)} of {_money(powerbi)} Power BI cost has no report ID.",
            "Move ODBC connections to the ADBC driver. Import refreshes and gateway connections "
            "never carry a report ID, so review those by workspace.",
            "Run the audit again: more cost should be linked to reports.", "Medium"))

    for row in rows["repeated_joins"][:3]:
        reports = row["powerbi_reports"]
        used_by = f", from {reports} Power BI reports" if reports > 1 else ""
        found.append(Recommendation(
            "Medium", "Consider one shared gold table for a repeated combination",
            f"{row['queries']} queries{used_by} combined {row['resource_name']}. "
            f"They cost {_money(row['cost'] or 0)}.",
            "Check the queries really need the same join, then build one gold table and point the "
            "reports to it.",
            "Compare the cost of these reports before and after, including the new table's refresh.",
            "High"))

    tables = [row["resource_id"] for row in rows["most_used_tables"][:5]]
    if tables:
        found.append(Recommendation(
            "Low", "Document the most used tables first",
            f"People read these most: {', '.join(tables)}.",
            "Add descriptions and owners in Unity Catalog, certify them, and share the list with new "
            "users.",
            "Ask a new user to find a figure without help.", "Low"))
    return found


def recommend(audit: AuditResult) -> list[Recommendation]:
    total = audit.total_cost
    rows = {result.check.id: result.rows for result in audit.results}
    found = []
    for check_id, rule in _COST_RULES.items():
        for row in rows[check_id][:PER_CHECK]:
            text = rule(row)
            if text is None:
                continue
            saving = row["estimated_saving"]
            share = _share(saving or 0, total)
            priority = "High" if share >= 0.05 else "Medium" if share >= 0.01 else "Low"
            found.append(Recommendation(priority=priority, saving=saving, **text))
    found += _usage_rules(rows, total)
    rank = {"High": 0, "Medium": 1, "Low": 2}
    return sorted(found, key=lambda r: (rank[r.priority], -(r.saving or 0)))
