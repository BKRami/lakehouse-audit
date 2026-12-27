# Lakehouse audit

A read-only cost audit for Databricks. It runs five checks on system tables and writes an HTML
report plus a CSV of every finding.

| Check | What it finds | How the saving is estimated |
|---|---|---|
| Idle clusters | All-purpose clusters running with no activity | Cost of idle time beyond a 15-minute grace period |
| Oversized clusters | Workers under 40% p95 CPU **and** memory while active | Projected worker count at 70% use |
| Jobs on all-purpose compute | Scheduled work on the more expensive compute type | List-price gap between the two SKUs |
| Untagged spend | Cost with no tags, or missing a required tag | None: it is a visibility gap |
| Failed and repeated runs | Failed or timed-out runs, retries, repairs | Cost of runs whose final state is a failure |

## Try it on sample data

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev,databricks]'
.venv/bin/lakehouse-audit demo
.venv/bin/python -m pytest
```

## Run it on a real workspace

1. An admin grants the audit identity `USE CATALOG` on `system`, plus `USE SCHEMA` and `SELECT` on
   `system.billing`, `system.compute` and `system.lakeflow`, and **Can use** on one SQL warehouse.
   Grant nothing else.
2. Let the client review the exact queries: `lakehouse-audit show-sql`
3. Set the connection. Without `DATABRICKS_TOKEN`, a browser sign-in opens.

```bash
export DATABRICKS_SERVER_HOSTNAME=...
export DATABRICKS_HTTP_PATH=...
.venv/bin/lakehouse-audit run --days 30 --tags team,env --discount 10
```

Exit code 2 means at least one check could not run. The report marks it as unknown, not as clean.

## What makes it read-only

- The client's grants are the real protection: the identity should only hold `SELECT`.
- The code also refuses anything that is not a single `SELECT` over seven allowlisted system tables.
- It reads metadata only: no business tables, notebooks or query text. Reports do contain cluster
  names, job names and owner emails, so treat them as confidential. `reports/` is git-ignored.

Running the audit uses the client's SQL warehouse, which has a small cost of its own.

## Known limits

- Tested on simulated data only. **Not yet run on a real Databricks workspace.**
- Costs are DBU list prices in USD, less `--discount`. Cloud machine costs on classic compute are not
  included.
- Serverless compute and SQL warehouses are absent from the compute tables, so the first three checks
  do not cover them.
- Compute and job tables are regional. Run once per region.
- Nodes that lived under 10 minutes may be missing from the source data.
- The jobs price is looked up by swapping `ALL_PURPOSE_COMPUTE` for `JOBS_COMPUTE` in the SKU name.
  If no such SKU exists, the saving shows "not priced".
- Idle is judged from CPU and I/O wait, so a cluster waiting on an external system can look idle.
