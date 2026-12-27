from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("streamlit")
import yaml
from streamlit.testing.v1 import AppTest

import lakehouse_audit.warehouse as warehouse
from lakehouse_audit.audit import run_audit
from lakehouse_audit.cli import main
from lakehouse_audit.demo import END, START, DemoWorkspace, sample_workspace
from lakehouse_audit.readonly import ALLOWED_TABLES, grant_sql
from lakehouse_audit.recommendations import recommend
from lakehouse_audit.report import build_html
from lakehouse_audit.settings import Settings

ROOT = Path(__file__).parent.parent
SETTINGS = Settings(START, END)


@pytest.fixture
def app(monkeypatch):
    import streamlit as st
    st.cache_resource.clear()
    for name in ("DATABRICKS_WAREHOUSE_ID", "DATABRICKS_SERVER_HOSTNAME", "DATABRICKS_HTTP_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", "sp-123")
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()


def click(app, label):
    return next(b for b in app.button if b.label == label).click().run()


def test_first_visit_shows_setup_and_runs_nothing(app):
    assert not app.exception and not app.tabs
    assert "TO `sp-123`;" in app.code[0].value


def test_sample_audit_fills_every_tab(app):
    click(app, "Try with sample data")
    assert not app.exception and not app.error
    assert [t.label for t in app.tabs] == ["Dashboard", "Recommendations", "Findings", "Reports",
                                           "Setup"]
    assert [m.value for m in app.metric] == [r"\$7,065", r"\$3,971", r"\$3,300"]
    assert "Sample data" in app.warning[0].value
    def check():
        return next(box for box in app.selectbox if box.label == "Check")
    assert len(check().options) == 9
    for title in check().options:
        check().select(title).run()
        assert not app.exception


def test_missing_connection_explains_the_setup(app):
    click(app, "Run audit")
    assert not app.exception
    assert "could not run" in app.error[0].value
    assert app.code and not app.tabs


def test_real_run_uses_the_warehouse_and_survives_a_missing_grant(app, monkeypatch):
    from contextlib import contextmanager
    workspace = sample_workspace()
    workspace.db.execute("DROP TABLE access.table_lineage")

    @contextmanager
    def fake_runner():
        yield workspace.runner

    monkeypatch.setattr(warehouse, "databricks_runner", fake_runner)
    click(app, "Run audit")
    assert not app.exception and app.tabs
    assert "Repeated table combinations, Most used tables" in app.warning[0].value


def test_app_signs_in_as_its_own_identity(monkeypatch):
    monkeypatch.setenv("DATABRICKS_WAREHOUSE_ID", "wh1")
    # The real Config looks the host up on the network, so the test uses a stand-in.
    config = SimpleNamespace(host="https://example.cloud.databricks.com", authenticate=dict)
    monkeypatch.setattr("databricks.sdk.core.Config", lambda: config)
    monkeypatch.setenv("DATABRICKS_TOKEN", "must-not-be-used")
    options = warehouse._connection_options()
    assert options["http_path"] == "/sql/1.0/warehouses/wh1"
    assert "access_token" not in options and callable(options["credentials_provider"])


# --- recommendations ---

def test_recommendations_are_ranked_and_complete():
    items = recommend(run_audit(sample_workspace().runner, SETTINGS))
    assert [i.saving and round(i.saving) for i in items] == [1705, 960, 736, 570, None, None, None, None]
    assert [i.priority for i in items] == ["High"] * 5 + ["Medium"] * 2 + ["Low"]
    assert "Test 4 workers instead of 10" in items[2].action


def test_empty_workspace_has_no_recommendations():
    audit = run_audit(DemoWorkspace().runner, SETTINGS)
    assert recommend(audit) == []
    assert "Nothing to recommend" in build_html(audit)


def test_names_are_escaped_in_the_report_and_app(monkeypatch):
    ws = DemoWorkspace()
    ws.cluster("c", "<img src=x>![a](http://evil)", "UI")
    ws.nodes("c", 0, 60, workers=1, cpu=1, mem=10)
    assert "<img" not in build_html(run_audit(ws.runner, SETTINGS))


# --- deployment files ---

def test_grants_cover_exactly_the_allowed_tables():
    granted = {line.split()[4] for line in grant_sql("x").splitlines() if "ON TABLE" in line}
    assert granted == ALLOWED_TABLES
    with pytest.raises(ValueError):
        grant_sql("x`; DROP")


def test_deployment_files_agree():
    app_yaml = yaml.safe_load((ROOT / "app.yaml").read_text())
    bundle = yaml.safe_load((ROOT / "databricks.yml").read_text())
    [resource] = bundle["resources"]["apps"]["lakehouse_audit"]["resources"]
    assert app_yaml["env"][0]["valueFrom"] == resource["name"]
    assert resource["sql_warehouse"]["permission"] == "CAN_USE"


def test_show_grants_command(capsys):
    assert main(["show-grants", "me@example.com"]) == 0
    assert "TO `me@example.com`;" in capsys.readouterr().out


def test_recommendation_captions_show_no_stray_backslash(app):
    click(app, "Try with sample data")
    captions = [c.value for c in app.caption if "priority" in c.value]
    assert captions
    assert not any("\\·" in c for c in captions)
