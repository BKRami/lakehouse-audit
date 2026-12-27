"""Writes the client-facing HTML report and a CSV of every finding."""

import csv
import io
import json
from html import escape
from pathlib import Path

from .audit import AuditResult, CheckResult
from .recommendations import recommend

COMMON = ("workspace_id", "resource_type", "resource_id", "resource_name", "owner", "cost",
          "estimated_saving")
FIRST = ("resource_name", "resource_id", "cost", "estimated_saving")
LAST = ("owner", "resource_type", "workspace_id")
MAX_ROWS = 20

STYLE = """
body{font:16px/1.5 system-ui,sans-serif;color:#1c2430;max-width:1100px;margin:2rem auto;padding:0 1rem}
h1{margin-bottom:0}h2{margin-top:2.5rem}.muted{color:#5b6675}
.cards{display:flex;flex-wrap:wrap;gap:1rem;margin:1.5rem 0}
.card{border:1px solid #d5dbe3;border-radius:8px;padding:1rem 1.25rem;flex:1 1 200px}
.card b{display:block;font-size:1.7rem}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.9rem}
th,td{text-align:left;padding:.45rem .6rem;border-bottom:1px solid #e3e7ed;vertical-align:top}
.num{text-align:right;font-variant-numeric:tabular-nums}
.warn{background:#fff4d6;border-left:4px solid #b97a00;padding:.6rem 1rem}
"""


def money(value: float | None) -> str:
    return "not priced" if value is None else f"${value:,.0f}"


def _cell(name: str, value: object) -> str:
    if name in ("cost", "estimated_saving"):
        return f'<td class="num">{money(value)}</td>'
    if value is None:
        return "<td>–</td>"
    if isinstance(value, (int, float)):
        return f'<td class="num">{value:,.10g}</td>'
    return f"<td>{escape(str(value))}</td>"


def _table(result: CheckResult) -> str:
    rows = result.rows[:MAX_ROWS]
    always = {"cost", "estimated_saving"} if result.check.saves else {"cost"}
    evidence = [n for n in rows[0] if n not in COMMON]
    names = [n for n in (*FIRST, *evidence, *LAST) if n in always or any(row[n] is not None for row in rows)]
    numeric = {n for n in names if n in ("cost", "estimated_saving")
               or any(isinstance(row[n], (int, float)) for row in rows)}
    head = "".join(f"<th{' class=num' if n in numeric else ''}>"
                   f"{escape(n.replace('_', ' ').capitalize())}</th>" for n in names)
    body = "".join("<tr>" + "".join(_cell(n, row[n]) for n in names) + "</tr>" for row in rows)
    more = len(result.rows) - len(rows)
    note = f'<p class="muted">{more} more in findings.csv.</p>' if more else ""
    return f'<div class="scroll"><table><tr>{head}</tr>{body}</table></div>{note}'


def _section(result: CheckResult) -> str:
    check = result.check
    title = f"<h2>{escape(check.title)}</h2>"
    if result.error:
        return (f'{title}<p class="warn"><b>This check did not run</b>, so its result is unknown: '
                f"{escape(result.error)}</p>")
    if not result.rows:
        return f"{title}<p>Nothing found in this period.</p>"
    return (f"{title}<p><b>Action:</b> {escape(check.action)}<br>"
            f'<span class="muted">Confidence: {check.confidence}. {escape(check.limits)}</span></p>'
            f"{_table(result)}")


def diagnosis(audit: AuditResult) -> str:
    """One sentence a manager can repeat, or nothing when no Power BI traffic was found."""
    rows = {r.check.id: r.rows for r in audit.results}
    powerbi = rows["powerbi_reports"]
    if not powerbi:
        return ""
    days = (audit.settings.end_date - audit.settings.start_date).days
    total = sum(row["cost"] or 0 for row in powerbi)
    reports = [row for row in powerbi if row["resource_type"] == "powerbi_report"]
    known = sum(row["cost"] or 0 for row in reports)
    text = f"Power BI cost {money(total)} in Databricks over {days} days."
    if not reports:
        return text + " No query carried a report ID, so the cost cannot be split by report yet."
    count = len({row["resource_id"] for row in reports})
    text += f" {count} identified report{'s' if count > 1 else ''} account for {money(known)} of it."
    shared = max(rows["repeated_joins"], key=lambda r: r["powerbi_reports"], default=None)
    if shared and shared["powerbi_reports"] > 1:
        text += (f" {shared['powerbi_reports']} of them keep combining the same tables: "
                 f"{shared['resource_name']}.")
    return text


def _recommendations(audit: AuditResult) -> str:
    items = recommend(audit)
    if not items:
        return "<h2>Recommendations</h2><p>Nothing to recommend for this period.</p>"
    body = "".join(
        f"<tr><td>{r.priority}</td><td><b>{escape(r.title)}</b><br>{escape(r.why)}</td>"
        f"<td>{escape(r.action)}<br><span class=\"muted\">Check: {escape(r.verify)}</span></td>"
        f"<td>{r.effort}</td><td class=\"num\">"
        f"{'–' if r.saving is None else money(r.saving)}</td></tr>" for r in items)
    return ('<h2>Recommendations</h2><div class="scroll"><table><tr><th>Priority</th><th>What and why'
            '</th><th>Action</th><th>Effort</th><th class="num">Estimated saving</th></tr>'
            f'{body}</table></div><p class="muted">Savings on the same resource can overlap, so do not '
            "add them up.</p>")


def build_html(audit: AuditResult, demo: bool = False) -> str:
    s = audit.settings
    days = (s.end_date - s.start_date).days
    total = audit.total_cost
    share = f" ({audit.combined_saving / total:.0%} of spend)" if total else ""
    untagged = next(r for r in audit.results if r.check.id == "untagged_spend")
    warnings = []
    if demo:
        warnings.append("Sample data. These figures do not describe a real company.")
    if audit.unpriced_products:
        warnings.append("Some usage has no USD list price and is missing from the totals: "
                        + ", ".join(audit.unpriced_products) + ".")
    warnings_html = "".join(f'<p class="warn">{escape(w)}</p>' for w in warnings)
    summary = "".join(
        f"<tr><td>{escape(r.check.title)}</td>"
        + ('<td class="num">–</td><td class="num">did not run</td><td>–</td></tr>' if r.error else
           f'<td class="num">{len(r.rows)}</td><td class="num">'
           + ("visibility only" if not r.check.saves else money(r.saving))
           + f"</td><td>{r.check.confidence}</td></tr>")
        for r in audit.results)
    finding = diagnosis(audit)
    finding_html = f"<p><b>{escape(finding)}</b></p>" if finding else ""
    untagged_value = "unknown" if untagged.error else money(untagged.cost)
    price_basis = (f"list price less {s.discount_pct:g}%" if s.discount_pct else "list price")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Databricks cost and usage audit</title><style>{STYLE}</style></head><body>
<h1>Databricks cost and usage audit</h1>
<p class="muted">{s.start_date} to {s.end_date} (end date excluded), {days} days</p>
{warnings_html}
<div class="cards">
<div class="card">DBU spend<b>{money(total)}</b><span class="muted">at {price_basis}</span></div>
<div class="card">Estimated avoidable<b>{money(audit.combined_saving)}</b>
<span class="muted">over {days} days{share}</span></div>
<div class="card">Untagged<b>{untagged_value}</b><span class="muted">no clear owner</span></div>
</div>
{finding_html}
<div class="scroll"><table><tr><th>Check</th><th class="num">Findings</th>
<th class="num">Estimated avoidable</th><th>Confidence</th></tr>{summary}</table></div>
<p class="muted">The headline counts only the largest saving per resource, so it can be lower than
the sum of the checks.</p>
{_recommendations(audit)}
{"".join(_section(r) for r in audit.results)}
<h2>How to read these numbers</h2>
<ul>
<li>Savings are estimates to test, not guarantees. Compare the same workload before and after.</li>
<li>Costs cover Databricks units only. On classic compute, the cloud provider's machine costs come
on top and are not included.</li>
<li>Cluster and job checks do not cover serverless compute or SQL warehouses, and only see clusters in the
region where the audit ran.</li>
<li>Only system metadata was read: no business tables, notebooks or query text.</li>
<li>Thresholds: idle below {s.idle_cpu_pct:g}% CPU for more than {s.idle_grace_minutes} minutes;
oversized below {s.oversized_pct:g}% p95 CPU and memory, resized to a {s.target_util_pct:g}% target.</li>
</ul></body></html>
"""


def _csv_safe(value: object) -> object:
    # Names come from the client's workspace. A leading = + - @ would run as a spreadsheet formula.
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def build_csv(audit: AuditResult) -> str:
    handle = io.StringIO(newline="")
    writer = csv.writer(handle)
    writer.writerow(("check", *COMMON, "evidence"))
    for result in audit.results:
        for row in result.rows:
            evidence = {k: v for k, v in row.items() if k not in COMMON}
            writer.writerow([result.check.id, *(_csv_safe(row[c]) for c in COMMON),
                             json.dumps(evidence, default=str)])
    return handle.getvalue()


def write_report(audit: AuditResult, folder: Path, demo: bool = False) -> tuple[Path, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    html_path, csv_path = folder / "report.html", folder / "findings.csv"
    html_path.write_text(build_html(audit, demo), "utf-8")
    csv_path.write_text(build_csv(audit), "utf-8", newline="")
    return html_path, csv_path
