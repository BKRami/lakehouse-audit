# Lakehouse audit

A read-only cost and usage audit for Databricks. It runs nine checks on system tables and writes an
HTML report with ranked recommendations, plus a CSV of every finding.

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

The same audit runs in two ways: as a **Databricks App** with a dashboard, recommendations and
downloadable reports, or from the **command line**.

## Install as a Databricks App

### What you need

- A workspace with Unity Catalog and Databricks Apps enabled.
- A SQL warehouse. A small one is enough to start.
- Someone allowed to create apps, for steps 1 to 4.
- An **account admin who is also a metastore admin**, for step 5.

### What to change

Only one file needs editing, with two values:

| File | Value | Where to find it |
|---|---|---|
| `databricks.yml` | `host` | The address of the workspace in your browser, up to `.com` or `.net` |
| `databricks.yml` | `warehouse_id` → `default` | **SQL Warehouses** > your warehouse > the ID next to its name |

Leave `app.yaml` and `requirements.txt` as they are.

### Credentials

**There is no password or token to write in any file.**

| Who signs in | How | What you do |
|---|---|---|
| You, to install | Browser sign-in through the Databricks CLI | Step 2 |
| The app, to run the audit | Its own service principal. Databricks creates it and gives the app its credentials | Nothing |
| The app, to read system tables | Read-only grants to that service principal | Step 5, by an admin |

### Steps

**1. Install the Databricks CLI** (macOS shown;
[other systems](https://docs.databricks.com/aws/en/dev-tools/cli/install))

```bash
brew tap databricks/tap
brew trust databricks/tap
brew install databricks
```

**2. Sign in** with the same address as `host`. A browser window opens.

```bash
databricks auth login --host https://your-workspace.cloud.databricks.com
```

**3. Edit `databricks.yml`**: replace the two values marked `CHANGE ME`.

**4. Create and start the app**, from this folder. The first command checks the file, the second
creates the app and uploads the code, the third starts it.

```bash
databricks bundle validate
databricks bundle deploy
databricks bundle run lakehouse_audit
```

**5. Grant read access.** Open the app: its first page shows the exact SQL, already filled in with the
app's ID. The admin copies it into the SQL editor and runs it. It covers nine system tables, read only.

**6. Share it with a small group**: on the app's page, **Share** > choose the people > **Can use**.
Everyone who can open the app sees the same results, including costs and user emails.

**7. Run the audit**: choose the period and click **Run audit**. To see the app before the grants are
done, click **Try with sample data**.

### Without the command line

1. Upload this folder to the workspace, without `.venv`, `reports` and `tests`.
2. **Databricks Apps** > **Create app** > **Create a custom app**, and name it.
3. Under **App resources**, add a **SQL warehouse** with **Can use**. Keep the key `sql-warehouse`.
4. Create the app, then **Deploy** > **From workspace** and select the uploaded folder.
5. Continue with step 5 above. `databricks.yml` is not used this way, so there is nothing to edit.

### If something goes wrong

| What you see | What to do |
|---|---|
| "The audit could not run", with a permission message | Run the grants from step 5 |
| "Did not run, so unknown" for some checks | One of the nine grants is missing, or that schema is not enabled |
| The app does not start | On the app's page, check that the warehouse resource key is exactly `sql-warehouse`, then read **Logs** |
| A check stops after 15 minutes | Choose a shorter period or a larger warehouse |

### Update or remove

To update, run the last two commands of step 4 again. To remove the app, run
`databricks bundle destroy`. Results are kept in memory only and disappear when the app restarts, so download the reports you want to keep. A running app and the
warehouse both cost money: stop the app when you are done.

## Try it on your computer

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev,databricks,app]'
.venv/bin/streamlit run app.py          # the app: click "Try with sample data"
.venv/bin/lakehouse-audit demo          # the command line, on sample data
.venv/bin/python -m pytest              # the tests
```

## Run it from the command line on a real workspace

Install it first, with the first two commands of the previous section.

1. Print the permissions to grant, and send them to the admin:
   `.venv/bin/lakehouse-audit show-grants you@example.com`. Also ask for **Can use** on one warehouse.
2. Print every query, for the client to review: `.venv/bin/lakehouse-audit show-sql`
3. Set these in your terminal, not in a file. Both are in the warehouse's **Connection details** tab.

```bash
export DATABRICKS_SERVER_HOSTNAME=your-workspace.cloud.databricks.com
export DATABRICKS_HTTP_PATH=/sql/1.0/warehouses/your-warehouse-id
.venv/bin/lakehouse-audit run --days 30 --tags team,env --discount 10
```

A browser sign-in opens. Set `DATABRICKS_TOKEN` only if you cannot use the browser.

Exit code 2 means at least one check could not run. The report marks it as unknown, not as clean.

## What makes it read-only

- The client's grants are the real protection: the identity should only hold `SELECT`.
- The code also refuses anything that is not a single `SELECT` over nine allowlisted system
  tables, and refuses the columns that hold query text, parameters or error messages.
- It reads metadata only: no business tables, notebooks or query text. Reports do contain cluster,
  job and table names and user emails, so treat them as confidential. `reports/` is git-ignored.

Running the audit uses the client's SQL warehouse, which has a small cost of its own.

## Known limits

- Tested on simulated data only. **Neither the audit nor the app has run on a real Databricks
  workspace yet**, and `databricks bundle validate` has not been run.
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
