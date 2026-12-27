"""A small fake workspace in DuckDB, used by the demo and the tests.

Every number is chosen so the expected findings can be worked out by hand.
"""

from datetime import date, datetime, timedelta

import duckdb
from sqlglot import exp

from .audit import Row, RunQuery
from .readonly import ensure_read_only

START, END = date(2026, 11, 1), date(2026, 12, 1)
DAY = datetime(2026, 11, 10)
WS = "1001"
AP, JOBS = "PREMIUM_ALL_PURPOSE_COMPUTE", "PREMIUM_JOBS_COMPUTE"

SCHEMA = """
CREATE SCHEMA billing; CREATE SCHEMA compute; CREATE SCHEMA lakeflow;
CREATE SCHEMA query; CREATE SCHEMA access;
CREATE TABLE billing.usage (workspace_id VARCHAR, sku_name VARCHAR, cloud VARCHAR,
  usage_unit VARCHAR, usage_end_time TIMESTAMP, usage_date DATE, billing_origin_product VARCHAR,
  custom_tags MAP(VARCHAR, VARCHAR), usage_quantity DECIMAL(38,18), record_type VARCHAR,
  usage_metadata STRUCT(cluster_id VARCHAR, job_id VARCHAR, job_run_id VARCHAR, warehouse_id VARCHAR));
CREATE TABLE billing.list_prices (sku_name VARCHAR, cloud VARCHAR, usage_unit VARCHAR,
  currency_code VARCHAR, price_start_time TIMESTAMP, price_end_time TIMESTAMP,
  pricing STRUCT(effective_list STRUCT("default" VARCHAR)));
CREATE TABLE compute.clusters (workspace_id VARCHAR, cluster_id VARCHAR, cluster_name VARCHAR,
  owned_by VARCHAR, cluster_source VARCHAR, auto_termination_minutes BIGINT,
  worker_node_type VARCHAR, change_time TIMESTAMP);
CREATE TABLE compute.node_timeline (workspace_id VARCHAR, cluster_id VARCHAR, instance_id VARCHAR,
  start_time TIMESTAMP, driver BOOLEAN, cpu_user_percent DOUBLE, cpu_system_percent DOUBLE,
  cpu_wait_percent DOUBLE, mem_used_percent DOUBLE);
CREATE TABLE lakeflow.jobs (workspace_id VARCHAR, job_id VARCHAR, name VARCHAR,
  run_as_user_name VARCHAR, change_time TIMESTAMP);
CREATE TABLE lakeflow.job_run_timeline (workspace_id VARCHAR, job_id VARCHAR, run_id VARCHAR,
  trigger_type VARCHAR, run_type VARCHAR, result_state VARCHAR, period_start_time TIMESTAMP,
  period_end_time TIMESTAMP);
CREATE TABLE lakeflow.job_task_run_timeline (workspace_id VARCHAR, job_id VARCHAR,
  compute_ids VARCHAR[], period_start_time TIMESTAMP, period_end_time TIMESTAMP);
CREATE TABLE query.history (workspace_id VARCHAR, statement_id VARCHAR,
  compute STRUCT(type VARCHAR, warehouse_id VARCHAR), executed_by VARCHAR,
  client_application VARCHAR, total_duration_ms BIGINT, total_task_duration_ms BIGINT,
  start_time TIMESTAMP, query_tags MAP(VARCHAR, VARCHAR));
CREATE TABLE access.table_lineage (workspace_id VARCHAR, source_table_full_name VARCHAR,
  source_table_catalog VARCHAR, target_table_full_name VARCHAR, created_by VARCHAR,
  event_date DATE, event_id VARCHAR, statement_id VARCHAR, direct_access BOOLEAN);
"""


class DemoWorkspace:
    def __init__(self) -> None:
        self.db = duckdb.connect()
        self.statements = 0
        self.db.execute("ATTACH ':memory:' AS demo; USE demo;" + SCHEMA)

    def price(self, sku: str, value: str, start: datetime = datetime(2026, 1, 1),
              end: datetime | None = None) -> None:
        self.db.execute("INSERT INTO billing.list_prices VALUES (?, 'AWS', 'DBU', 'USD', ?, ?, "
                        "{'effective_list': {'default': ?}})", [sku, start, end, value])

    def usage(self, sku: str, product: str, dbus: float, *, cluster: str | None = None,
              job: str | None = None, run: str | None = None, warehouse: str | None = None,
              tags: dict[str, str] | None = None, record_type: str = "ORIGINAL",
              at: datetime = DAY) -> None:
        tags = tags or {}
        self.db.execute(
            "INSERT INTO billing.usage VALUES (?, ?, 'AWS', 'DBU', ?, ?, ?, MAP(?::VARCHAR[], "
            "?::VARCHAR[]), ?, ?, {'cluster_id': ?::VARCHAR, 'job_id': ?::VARCHAR, "
            "'job_run_id': ?::VARCHAR, 'warehouse_id': ?::VARCHAR})",
            [WS, sku, at, at.date(), product, list(tags), list(tags.values()), dbus, record_type,
             cluster, job, run, warehouse])

    def cluster(self, cluster_id: str, name: str, source: str, auto_stop: int | None = None) -> None:
        self.db.execute("INSERT INTO compute.clusters VALUES (?, ?, ?, 'data-team@example.com', ?, ?, "
                        "'m5.xlarge', ?)", [WS, cluster_id, name, source, auto_stop, DAY])

    def nodes(self, cluster_id: str, first_minute: int, minutes: int, workers: int, cpu: float,
              mem: float) -> None:
        for node in range(workers + 1):
            self.db.execute(
                "INSERT INTO compute.node_timeline SELECT ?, ?, ?, ?::TIMESTAMP + to_minutes(i), "
                "?, ?, 0, 0, ? FROM range(?) t(i)",
                [WS, cluster_id, f"{cluster_id}-{node}", DAY + timedelta(minutes=first_minute),
                 node == 0, cpu, mem, minutes])

    def job(self, job_id: str, name: str) -> None:
        self.db.execute("INSERT INTO lakeflow.jobs VALUES (?, ?, ?, 'etl@example.com', ?)",
                        [WS, job_id, name, DAY])

    def run_end(self, job_id: str, run_id: str, state: str | None, *, minute: int = 60,
                trigger: str = "CRON", run_type: str = "JOB_RUN") -> None:
        end = DAY + timedelta(minutes=minute)
        self.db.execute("INSERT INTO lakeflow.job_run_timeline VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        [WS, job_id, run_id, trigger, run_type, state, DAY, end])

    def task(self, job_id: str, cluster_id: str, first_minute: int, minutes: int) -> None:
        start = DAY + timedelta(minutes=first_minute)
        self.db.execute("INSERT INTO lakeflow.job_task_run_timeline VALUES (?, ?, ?, ?, ?)",
                        [WS, job_id, [cluster_id], start, start + timedelta(minutes=minutes)])

    def query(self, tables: list[str], *, user: str = "ana@example.com", tool: str = "Power BI",
              report: str | None = None, pbi_workspace: str | None = None,
              warehouse: str | None = "w-bi", work_ms: int = 1000, times: int = 1,
              target: str | None = None, direct: bool = True, at: datetime = DAY) -> None:
        tags = {"@@powerbi_report_id": report, "@@powerbi_workspace_id": pbi_workspace}
        tags = {name: value for name, value in tags.items() if value}
        for _ in range(times):
            self.statements += 1
            statement = f"s-{self.statements}"
            self.db.execute(
                "INSERT INTO query.history VALUES (?, ?, {'type': ?, 'warehouse_id': ?::VARCHAR}, "
                "?, ?, ?, ?, ?, MAP(?::VARCHAR[], ?::VARCHAR[]))",
                [WS, statement, "WAREHOUSE" if warehouse else "SERVERLESS_COMPUTE", warehouse, user,
                 tool, work_ms, work_ms, at, list(tags), list(tags.values())])
            for table in tables:
                self.db.execute(
                    "INSERT INTO access.table_lineage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [WS, table, table.split(".")[0], target, user, at.date(), f"e-{statement}",
                     statement, direct])

    @property
    def runner(self) -> RunQuery:
        def run(sql: str) -> list[Row]:
            query = ensure_read_only(sql)
            for table in query.find_all(exp.Table):
                if table.catalog == "system":  # DuckDB reserves the name "system"
                    table.set("catalog", exp.to_identifier("demo"))
            cursor = self.db.execute(query.sql(dialect="duckdb"))
            names = [column[0] for column in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]

        return run


def sample_workspace() -> DemoWorkspace:
    ws = DemoWorkspace()
    ws.price(AP, "0.55")
    ws.price(JOBS, "0.15")
    ws.price("PREMIUM_SQL_COMPUTE", "0.22")

    # Notebook cluster: 2 h of work, then 8 h idle with auto-termination off.
    ws.cluster("c-notebook", "analytics-shared", "UI", 0)
    ws.nodes("c-notebook", 0, 120, workers=4, cpu=65, mem=70)
    ws.nodes("c-notebook", 120, 480, workers=4, cpu=1, mem=30)
    ws.usage(AP, "ALL_PURPOSE", 4000, cluster="c-notebook")

    # Nightly job on an all-purpose cluster.
    ws.cluster("c-etl", "etl-interactive", "UI", 20)
    ws.nodes("c-etl", 0, 300, workers=3, cpu=60, mem=65)
    ws.job("501", "nightly-orders")
    ws.task("501", "c-etl", 0, 240)
    ws.usage(AP, "ALL_PURPOSE", 3000, cluster="c-etl", tags={"team": "sales"})

    # Properly scheduled job, but with far more workers than it needs.
    ws.cluster("c-big", "job-502-run-1", "JOB")
    ws.nodes("c-big", 0, 240, workers=10, cpu=20, mem=28)
    ws.job("502", "customer-360")
    ws.run_end("502", "r-1", "SUCCEEDED", minute=240)
    ws.usage(JOBS, "JOBS", 9000, cluster="c-big", job="502", run="r-1", tags={"team": "crm"})

    # Unstable job: two failures, one retry, then success.
    ws.job("503", "inventory-sync")
    for run, state, trigger, dbus in (("r-2", "FAILED", "CRON", 1200),
                                      ("r-3", "TIMED_OUT", "ONETIME_RETRY", 2600),
                                      ("r-4", "SUCCEEDED", "CRON", 1300)):
        ws.run_end("503", run, state, trigger=trigger)
        ws.usage(JOBS, "JOBS", dbus, job="503", run=run, tags={"team": "supply"})

    ws.usage("PREMIUM_SQL_COMPUTE", "SQL", 5000, warehouse="w-bi")

    # Three reports rebuild the same join, one uses its own table, one refresh has no report ID.
    star = ["prod.sales.customers", "prod.sales.orders", "prod.sales.products"]
    for number, user in ((1, "ana@example.com"), (2, "ben@example.com"), (3, "ana@example.com")):
        ws.query(star, report=f"report-{number}", pbi_workspace="pbi-sales", user=user, times=12)
    ws.query(["prod.finance.budget"], report="report-4", pbi_workspace="pbi-finance", times=4)
    ws.query(["prod.sales.orders"], pbi_workspace="pbi-sales", user="svc-powerbi", work_ms=5000)
    ws.query(["prod.sales.orders"], tool="Databricks SQL Editor", user="carl@example.com", times=5)
    return ws
