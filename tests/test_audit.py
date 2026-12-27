from datetime import date, datetime

import pytest

from lakehouse_audit.audit import CHECKS, render, run_audit
from lakehouse_audit.cli import main
from lakehouse_audit.demo import AP, DAY, END, JOBS, START, DemoWorkspace, sample_workspace
from lakehouse_audit.readonly import UnsafeQueryError, ensure_read_only
from lakehouse_audit.report import build_html, diagnosis, write_report
from lakehouse_audit.settings import Settings

SETTINGS = Settings(START, END)


def audit(ws, settings=SETTINGS):
    result = run_audit(ws.runner, settings)
    assert [r.error for r in result.results] == [None] * len(CHECKS)
    return result, {r.check.id: r.rows for r in result.results}


@pytest.fixture
def ws():
    workspace = DemoWorkspace()
    workspace.price(AP, "0.50")
    workspace.price(JOBS, "0.10")
    return workspace


# --- the sample workspace, worked out by hand ---

def test_sample_workspace_matches_hand_calculation():
    result, rows = audit(sample_workspace())
    assert result.total_cost == pytest.approx(7065)
    [idle] = rows["idle_clusters"]
    assert idle["estimated_saving"] == pytest.approx(2200 * (480 - 15) / 600)
    [big] = rows["oversized_clusters"]
    assert (big["resource_type"], big["resource_id"], big["suggested_workers"]) == ("job", "502", 4)
    assert big["estimated_saving"] == pytest.approx(1350 * (1 - 5 / 11))
    [job] = rows["jobs_on_all_purpose"]
    assert job["estimated_saving"] == pytest.approx(3000 * (0.55 - 0.15) * 240 / 300)
    [failed] = rows["failed_runs"]
    assert failed["estimated_saving"] == pytest.approx((1200 + 2600) * 0.15)
    assert (failed["total_runs"], failed["failed_runs"], failed["retry_runs"]) == (3, 2, 1)
    assert {r["resource_id"] for r in rows["untagged_spend"]} == {"c-notebook", "w-bi"}


# --- cost ---

def test_corrections_and_price_changes(ws):
    ws.db.execute("DELETE FROM billing.list_prices")
    change = datetime(2026, 11, 15)
    ws.price(AP, "0.50", end=change)
    ws.price(AP, "1.00", start=change)
    ws.usage(AP, "ALL_PURPOSE", 100)
    ws.usage(AP, "ALL_PURPOSE", -100, record_type="RETRACTION")
    ws.usage(AP, "ALL_PURPOSE", 60, record_type="RESTATEMENT")
    ws.usage(AP, "ALL_PURPOSE", 10, at=datetime(2026, 11, 20))
    ws.usage(AP, "ALL_PURPOSE", 999, at=datetime(2026, 12, 1))  # end date is excluded
    assert audit(ws)[0].total_cost == pytest.approx(60 * 0.5 + 10 * 1.0)


def test_discount(ws):
    ws.usage(AP, "ALL_PURPOSE", 100)
    assert audit(ws, Settings(START, END, discount_pct=20))[0].total_cost == pytest.approx(40)


def test_missing_price_is_reported_not_treated_as_free(ws):
    ws.usage("NEW_SKU", "GENIE", 10)
    result, _ = audit(ws)
    assert result.unpriced_products == ["GENIE"]
    assert "missing from the totals: GENIE" in build_html(result)


# --- idle ---

def test_short_pauses_and_restarts_are_not_idle_waste(ws):
    ws.cluster("c", "c", "UI", 10)
    ws.nodes("c", 0, 10, workers=1, cpu=1, mem=10)
    ws.nodes("c", 500, 10, workers=1, cpu=1, mem=10)  # a separate stretch, not 20 minutes
    assert audit(ws)[1]["idle_clusters"] == []


def test_one_busy_node_keeps_the_cluster_active(ws):
    ws.cluster("c", "c", "UI")
    ws.nodes("c", 0, 120, workers=2, cpu=1, mem=10)
    ws.db.execute("UPDATE compute.node_timeline SET cpu_wait_percent = 50 WHERE driver")
    assert audit(ws)[1]["idle_clusters"] == []


def test_job_clusters_are_not_reported_as_idle(ws):
    ws.cluster("c", "c", "JOB")
    ws.nodes("c", 0, 120, workers=1, cpu=1, mem=10)
    assert audit(ws)[1]["idle_clusters"] == []


# --- oversized ---

@pytest.mark.parametrize(("cpu", "mem"), [(20, 85), (85, 20)])
def test_busy_cpu_or_memory_blocks_downsizing(ws, cpu, mem):
    ws.cluster("c", "c", "UI")
    ws.nodes("c", 0, 120, workers=8, cpu=cpu, mem=mem)
    assert audit(ws)[1]["oversized_clusters"] == []


def test_smallest_cluster_is_never_oversized(ws):
    ws.cluster("c", "c", "UI")
    ws.nodes("c", 0, 120, workers=1, cpu=10, mem=10)
    assert audit(ws)[1]["oversized_clusters"] == []


def test_job_clusters_are_grouped_by_job(ws):
    ws.job("9", "daily")
    for cluster in ("c1", "c2"):
        ws.cluster(cluster, cluster, "JOB")
        ws.nodes(cluster, 0, 60, workers=6, cpu=20, mem=20)
        ws.usage(JOBS, "JOBS", 100, cluster=cluster, job="9", run=cluster)
    [row] = audit(ws)[1]["oversized_clusters"]
    assert (row["resource_id"], row["resource_name"], row["cost"]) == ("9", "daily", pytest.approx(20))


# --- jobs on all-purpose ---

def test_parallel_jobs_are_not_counted_twice(ws):
    ws.cluster("c", "c", "UI")
    ws.nodes("c", 0, 100, workers=1, cpu=60, mem=60)
    ws.usage(AP, "ALL_PURPOSE", 100, cluster="c")
    ws.task("1", "c", 0, 50)
    ws.task("2", "c", 0, 50)
    [row] = audit(ws)[1]["jobs_on_all_purpose"]
    assert row["job_count"] == 2
    assert row["estimated_saving"] == pytest.approx(100 * 0.4 * 0.5)


def test_no_jobs_price_means_no_invented_saving(ws):
    ws.db.execute("DELETE FROM billing.list_prices WHERE sku_name = ?", [JOBS])
    ws.cluster("c", "c", "UI")
    ws.nodes("c", 0, 60, workers=1, cpu=60, mem=60)
    ws.usage(AP, "ALL_PURPOSE", 100, cluster="c")
    ws.task("1", "c", 0, 60)
    result, rows = audit(ws)
    assert rows["jobs_on_all_purpose"][0]["estimated_saving"] is None
    assert build_html(result).count("not priced") == 2  # summary and detail


def test_jobs_on_job_compute_are_fine(ws):
    ws.cluster("c", "c", "JOB")
    ws.nodes("c", 0, 60, workers=1, cpu=60, mem=60)
    ws.task("1", "c", 0, 60)
    assert audit(ws)[1]["jobs_on_all_purpose"] == []


# --- tags ---

def test_required_tags(ws):
    ws.usage(AP, "ALL_PURPOSE", 10, cluster="full", tags={"team": "a", "env": "prod"})
    ws.usage(AP, "ALL_PURPOSE", 10, cluster="partial", tags={"team": "a"})
    ws.usage(AP, "ALL_PURPOSE", 10, cluster="none")
    found = lambda s: {r["resource_id"] for r in audit(ws, s)[1]["untagged_spend"]}
    assert found(SETTINGS) == {"none"}
    assert found(Settings(START, END, required_tags=("team", "env"))) == {"partial", "none"}


# --- failed runs ---

def test_repaired_run_is_counted_but_not_priced_as_waste(ws):
    ws.job("1", "j")
    ws.run_end("1", "r", "FAILED", minute=30)
    ws.run_end("1", "r", None, minute=45)
    ws.run_end("1", "r", "SUCCEEDED", minute=60)
    ws.usage(JOBS, "JOBS", 100, job="1", run="r")
    [row] = audit(ws)[1]["failed_runs"]
    assert (row["failed_runs"], row["repaired_runs"], row["estimated_saving"]) == (0, 1, 0)


def test_healthy_cancelled_and_notebook_runs_are_ignored(ws):
    ws.run_end("1", "a", "SUCCEEDED")
    ws.run_end("1", "b", "CANCELLED")
    ws.run_end("1", "c", "FAILED", run_type="WORKFLOW_RUN")
    assert audit(ws)[1]["failed_runs"] == []


# --- Power BI and usage ---

STAR = ["m.s.a", "m.s.b", "m.s.c"]


def test_sample_usage_matches_hand_calculation():
    # The w-bi warehouse cost 5000 x 0.22 = 1100, shared over 50 units of work: 22 per unit.
    result, rows = audit(sample_workspace())
    cost = {r["resource_id"]: r["cost"] for r in rows["powerbi_reports"]}
    assert cost == pytest.approx({"report-1": 264, "report-2": 264, "report-3": 264,
                                  "report-4": 88, "pbi-sales": 110})
    [join] = rows["repeated_joins"]
    assert (join["queries"], join["users"], join["powerbi_reports"]) == (36, 2, 3)
    assert join["cost"] == pytest.approx(792)
    assert join["resource_name"] == "prod.sales.customers + prod.sales.orders + prod.sales.products"
    top = rows["most_used_tables"][0]
    assert (top["resource_id"], top["reads"], top["users"]) == ("prod.sales.orders", 42, 4)
    assert top["cost"] == pytest.approx(792 + 110 + 110)
    assert sum(r["cost"] for r in rows["query_load"]) == pytest.approx(1100)
    assert diagnosis(result) == (
        "Power BI cost $990 in Databricks over 30 days. 4 identified reports account for $880 of it. "
        "3 of them keep combining the same tables: "
        "prod.sales.customers + prod.sales.orders + prod.sales.products.")


def test_usage_checks_never_claim_a_saving():
    result, _ = audit(sample_workspace())
    assert result.combined_saving == pytest.approx(3971.36, abs=0.01)


def test_cost_stays_with_its_own_warehouse_and_day(ws):
    ws.price("SQL", "1.00")
    other_day = datetime(2026, 11, 12)
    ws.usage("SQL", "SQL", 10, warehouse="w1")
    ws.usage("SQL", "SQL", 50, warehouse="w2")
    ws.usage("SQL", "SQL", 7, warehouse="w1", at=other_day)
    ws.query(["m.s.a"], report="r1", warehouse="w1", work_ms=1)
    ws.query(["m.s.a"], report="r2", warehouse="w1", work_ms=3)
    ws.query(["m.s.a"], report="r3", warehouse="w2")
    ws.query(["m.s.a"], report="r4", warehouse="w1", at=other_day)
    cost = {r["resource_id"]: r["cost"] for r in audit(ws)[1]["powerbi_reports"]}
    assert cost == pytest.approx({"r1": 2.5, "r2": 7.5, "r3": 50, "r4": 7})


def test_powerbi_without_report_id_is_shown_as_unidentified(ws):
    ws.query(["m.s.a"], user="old-odbc")
    ws.query(["m.s.a"], tool="Tableau")
    result, rows = audit(ws)
    [row] = rows["powerbi_reports"]
    assert (row["resource_type"], row["resource_id"]) == ("powerbi_unidentified", "old-odbc")
    assert "No query carried a report ID" in build_html(result)


def test_repeated_joins_ignores_rare_single_table_and_write_queries(ws):
    ws.query(STAR, times=9)
    ws.query(["m.s.a"], times=20)
    ws.query(["m.s.a", "m.s.b"], times=20, target="m.gold.t", tool="dbt")
    assert audit(ws)[1]["repeated_joins"] == []
    ws.query(list(reversed(STAR)))  # same tables in another order is the same combination
    assert [r["queries"] for r in audit(ws)[1]["repeated_joins"]] == [10]


def test_tables_behind_views_and_system_tables_are_not_counted(ws):
    ws.query(["m.s.view"])
    ws.query(["m.s.hidden"], direct=False)
    ws.query(["system.billing.usage"])
    assert [r["resource_id"] for r in audit(ws)[1]["most_used_tables"]] == ["m.s.view"]


def test_table_reads_do_not_depend_on_query_history(ws):
    ws.query(["m.s.a"])
    ws.db.execute("UPDATE access.table_lineage SET statement_id = NULL")  # classic cluster
    [row] = audit(ws)[1]["most_used_tables"]
    assert (row["reads"], row["cost"], row["powerbi_reports"]) == (1, None, 0)


def test_queries_outside_a_warehouse_are_counted_without_a_cost(ws):
    ws.query(["m.s.a"], warehouse=None, tool="Notebook")
    [row] = audit(ws)[1]["query_load"]
    assert (row["resource_type"], row["queries"], row["cost"]) == ("other_compute", 1, None)


def test_no_powerbi_traffic_gives_no_diagnosis(ws):
    ws.query(["m.s.a"], tool="Tableau")
    assert diagnosis(audit(ws)[0]) == ""


# --- combining and reporting ---

def test_overlapping_savings_are_not_added_together(ws):
    ws.cluster("c", "c", "UI")
    ws.nodes("c", 0, 100, workers=1, cpu=1, mem=10)
    ws.usage(AP, "ALL_PURPOSE", 100, cluster="c")
    ws.task("1", "c", 0, 100)
    result, rows = audit(ws)
    savings = [rows[c][0]["estimated_saving"] for c in ("idle_clusters", "jobs_on_all_purpose")]
    assert result.combined_saving == pytest.approx(max(savings))


def test_failed_check_is_shown_as_unknown(ws):
    ws.db.execute("DROP TABLE lakeflow.job_run_timeline")
    result = run_audit(ws.runner, SETTINGS)
    assert [r.check.id for r in result.results if r.error] == ["failed_runs"]
    assert "This check did not run" in build_html(result)


def test_empty_workspace(ws):
    result, _ = audit(ws)
    assert result.total_cost == 0 and "Nothing found" in build_html(result)


def test_hostile_names_are_neutralised(ws, tmp_path):
    ws.cluster("c", "<script>alert(1)</script>", "UI")
    ws.cluster("d", "=HYPERLINK(1)", "UI")
    for cluster in ("c", "d"):
        ws.nodes(cluster, 0, 60, workers=1, cpu=1, mem=10)
    html_path, csv_path = write_report(audit(ws)[0], tmp_path)
    assert "<script>" not in html_path.read_text()
    assert ",'=HYPERLINK(1)" in csv_path.read_text()


# --- read-only guarantee ---

@pytest.mark.parametrize("check_id", ["totals", *(c.id for c in CHECKS)])
def test_every_query_is_read_only(check_id):
    sql = render(check_id, Settings(START, END, required_tags=("team",)))
    ensure_read_only(sql)
    assert "{" not in sql


@pytest.mark.parametrize("sql", [
    "DELETE FROM system.billing.usage",
    "DROP TABLE system.billing.usage",
    "SELECT 1; DROP TABLE x",
    "CREATE TABLE x AS SELECT * FROM system.billing.usage",
    "INSERT INTO x SELECT * FROM system.billing.usage",
    "SELECT * FROM main.sales.customers",
    "SELECT user_name FROM system.access.audit",
    "WITH usage AS (SELECT * FROM main.hr.salaries) SELECT * FROM usage",
    "SELECT statement_text FROM system.query.history",
    "SELECT q.STATEMENT_TEXT FROM system.query.history AS q",
    "SELECT * FROM system.query.history",
    "SELECT q.* FROM system.query.history AS q",
    "GRANT SELECT ON TABLE system.billing.usage TO someone",
    "not sql at all",
])
def test_guard_refuses(sql):
    with pytest.raises(UnsafeQueryError):
        ensure_read_only(sql)


@pytest.mark.parametrize("kwargs", [
    {"required_tags": ("x'] IS NULL) OR (1=1",)}, {"discount_pct": 100}, {"oversized_pct": 80},
])
def test_bad_settings_are_refused(kwargs):
    with pytest.raises(ValueError):
        Settings(START, END, **kwargs)


def test_cli(tmp_path, capsys):
    assert main(["demo", "--out", str(tmp_path)]) == 0
    assert "Sample data" in (tmp_path / "report.html").read_text()
    assert main(["show-sql", "--end", "2026-12-01"]) == 0
    assert "system.billing.usage" in capsys.readouterr().out
