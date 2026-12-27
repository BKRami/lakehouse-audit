# Lakehouse audit

A read-only cost and usage audit for Databricks. It runs nine checks on system tables and writes an
HTML report plus a CSV of every finding.

**Where money is wasted**

| Check | What it finds | How the saving is estimated |
|---|---|---|
| Idle clusters | All-purpose clusters running with no activity | Cost of idle time beyond a 15-minute grace period |
| Oversized clusters | Workers under 40% p95 CPU **and** memory while active | Projected worker count at 70% use |
| Jobs on all-purpose compute | Scheduled work on the more expensive compute type | List-price gap between the two SKUs |
| Untagged spend | Cost with no tags, or missing a required tag | None: it is a visibility gap |
| Failed and repeated runs | Failed or timed-out runs, retries, repairs | Cost of runs whose final state is a failure |

**Where usage and data are** (these show cost, and never claim a saving)

| Check | What it answers |
|---|---|
| Power BI reports | What does each report cost in Databricks? |
| Repeated table combinations | Which tables are joined again and again, and could become one gold table? |
| Most used tables | Which tables matter, and where should a new user look first? |
| Query load by tool and user | Who and what generates the load? |

## Try it on sample data

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev,databricks]'
.venv/bin/lakehouse-audit demo
.venv/bin/python -m pytest
```

## Run it on a real workspace

1. An admin grants the audit identity `USE CATALOG` on `system`, plus `USE SCHEMA` and `SELECT` on
   `system.billing`, `system.compute`, `system.lakeflow`, `system.query` and `system.access`, and **Can use** on one SQL warehouse.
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
- The code also refuses anything that is not a single `SELECT` over nine allowlisted system
  tables, and refuses the columns that hold query text, parameters or error messages.
- It reads metadata only: no business tables, notebooks or query text. Reports do contain cluster,
  job and table names and user emails, so treat them as confidential. `reports/` is git-ignored.

Running the audit uses the client's SQL warehouse, which has a small cost of its own.

## Known limits

- Tested on simulated data only. **Not yet run on a real Databricks workspace.**
- Costs are DBU list prices in USD, less `--discount`. Cloud machine costs on classic compute are not
  included.
- Serverless compute and SQL warehouses are absent from the compute tables, so the first three checks
  do not cover them.
- A Power BI report ID exists only for DirectQuery over the ADBC driver, since the July 2026 Power BI
  release. Import refreshes, ODBC connections and gateway traffic are shown by workspace or user.
- Warehouses are billed as a whole. Each day's cost is shared between queries by compute work, so
  query and report costs are estimates and include idle warehouse time.
- Lineage does not capture every read, so a table missing from the list is not proof it is unused.
- Compute, job, query and lineage tables are regional. Run once per region.
- Nodes that lived under 10 minutes may be missing from the source data.
- The jobs price is looked up by swapping `ALL_PURPOSE_COMPUTE` for `JOBS_COMPUTE` in the SKU name.
  If no such SKU exists, the saving shows "not priced".
- Idle is judged from CPU and I/O wait, so a cluster waiting on an external system can look idle.