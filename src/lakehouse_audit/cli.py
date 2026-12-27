"""Read-only cost audit for Databricks workspaces."""

import argparse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .audit import CHECKS, run_audit, render
from .readonly import grant_sql
from .report import money, write_report
from .settings import Settings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lakehouse-audit", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("demo", "run on built-in sample data"),
                       ("run", "audit a real workspace"),
                       ("show-sql", "print the exact queries, for the client to review")):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("--tags", default="", help="comma-separated tags every cost must have")
        sub.add_argument("--discount", type=float, default=0.0, help="negotiated discount in %%")
        if name != "demo":
            sub.add_argument("--days", type=int, default=30, help="days to analyse (default 30)")
            sub.add_argument("--end", type=date.fromisoformat, default=None,
                             help="end date, excluded (default: yesterday, as billing arrives late)")
        if name != "show-sql":
            sub.add_argument("--out", type=Path, default=Path("reports") / name)
    grants = commands.add_parser("show-grants", help="print the permissions an admin must grant")
    grants.add_argument("principal", help="user email, group or service principal ID")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "show-grants":
            print(grant_sql(args.principal))
            return 0
        if args.command == "demo":
            from .demo import END, START
            start, end = START, END
        else:
            end = args.end or datetime.now(timezone.utc).date() - timedelta(days=1)
            start = end - timedelta(days=args.days)
        tags = tuple(t.strip() for t in args.tags.split(",") if t.strip())
        settings = Settings(start, end, discount_pct=args.discount, required_tags=tags)
    except ValueError as error:
        parser.error(str(error))

    if args.command == "show-sql":
        for check_id in ("totals", "daily_spend", *(c.id for c in CHECKS)):
            print(f"-- ===== {check_id} =====\n{render(check_id, settings)};\n")
        return 0
    if args.command == "demo":
        from .demo import sample_workspace
        audit = run_audit(sample_workspace().runner, settings)
    else:
        from .warehouse import NotConfiguredError, databricks_runner
        try:
            with databricks_runner() as runner:
                audit = run_audit(runner, settings)
        except NotConfiguredError as error:
            parser.error(str(error))

    html_path, csv_path = write_report(audit, args.out, demo=args.command == "demo")
    print(f"DBU spend:           {money(audit.total_cost)}")
    print(f"Estimated avoidable: {money(audit.combined_saving)}")
    failed = [r for r in audit.results if r.error]
    for result in audit.results:
        print(f"  {result.check.title}: "
              + (f"DID NOT RUN - {result.error}" if result.error else f"{len(result.rows)} finding(s)"))
    print(f"Report:   {html_path.resolve()}\nFindings: {csv_path.resolve()}")
    return 2 if failed else 0
