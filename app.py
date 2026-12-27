"""Databricks App: runs the audit and shows the dashboard, recommendations and reports."""

import logging
import os
import re
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

import altair as alt
import pandas as pd
import streamlit as st

from lakehouse_audit.audit import AuditResult, run_audit
from lakehouse_audit.demo import END, START, sample_workspace
from lakehouse_audit.readonly import grant_sql
from lakehouse_audit.recommendations import recommend
from lakehouse_audit.report import build_csv, build_html, diagnosis, money
from lakehouse_audit.settings import Settings
from lakehouse_audit.warehouse import databricks_runner

log = logging.getLogger("lakehouse_audit")
KEPT_AUDITS = 10


@st.cache_resource
def shared() -> dict:
    """Results are kept in memory and shared, so a second visitor does not pay for a second run."""
    return {"audits": {}, "lock": threading.Lock()}


def plain(text: object) -> str:
    """Names come from the workspace: stop them from being read as Markdown, links or formulas."""
    # Markdown only honours a backslash before ASCII punctuation; elsewhere it would be displayed.
    return re.sub(r"([!-/:-@\[-`{-~])", r"\\\1", str(text)).replace("\n", " ")


def run(settings: Settings, demo: bool) -> None:
    key = (settings, demo)
    bar = st.progress(0.0, "Starting")

    def progress(title: str, done: float) -> None:
        bar.progress(done, f"Checking: {title}")

    try:
        with shared()["lock"]:  # one audit at a time keeps the load on the warehouse low
            if demo:
                audit = run_audit(sample_workspace().runner, settings, progress)
            else:
                with databricks_runner() as runner:
                    audit = run_audit(runner, settings, progress)
            audits = shared()["audits"]
            audits.pop(key, None)
            audits[key] = (audit, datetime.now(timezone.utc))
            while len(audits) > KEPT_AUDITS:
                audits.pop(next(iter(audits)))
        st.session_state.current = key
        st.session_state.pop("failure", None)
    except Exception as error:
        log.exception("The audit could not run")
        st.session_state.failure = str(error).splitlines()[0][:500] or type(error).__name__
        st.session_state.pop("current", None)
    finally:
        bar.empty()


def sidebar() -> None:
    with st.sidebar:
        st.header("Audit settings")
        with st.form("settings"):
            days = st.selectbox("Period", (7, 30, 60, 90), index=1, format_func=lambda d: f"{d} days")
            discount = st.number_input("Negotiated discount (%)", 0.0, 99.0, 0.0, 1.0)
            tags = st.text_input("Tags every cost must have", placeholder="team, env")
            start = st.form_submit_button("Run audit", type="primary", width="stretch")
        sample = st.button("Try with sample data", width="stretch")
        st.caption("Running uses your SQL warehouse, which has a small cost. Longer periods cost more.")
    if not (start or sample):
        return
    try:
        if sample:
            settings = Settings(START, END)
        else:
            end = datetime.now(timezone.utc).date() - timedelta(days=1)
            required = tuple(t.strip() for t in tags.split(",") if t.strip())
            settings = Settings(end - timedelta(days=days), end, discount_pct=discount,
                                required_tags=required)
    except ValueError as error:
        st.session_state.failure = str(error)
        return
    run(settings, demo=sample)


def setup_help() -> None:
    st.subheader("One-time setup")
    st.write("An account admin who is also a metastore admin runs these grants. They allow reading "
             "nine system tables and nothing else.")
    st.code(grant_sql(os.environ.get("DATABRICKS_CLIENT_ID") or "app-service-principal-id"), "sql")
    st.write("If a schema is missing, the admin must first enable it for the metastore.")
    st.warning("Everyone who can open this app sees the same results, including costs and user "
               "emails. Share it only with the people who need it.")


def series_color() -> str:
    return "#338ced" if st.context.theme.type == "dark" else "#257de0"


def bar_chart(data: pd.DataFrame, label: str, value: str) -> None:
    """Ranked bars in one color: the length carries the value, and every bar shows its amount."""
    base = alt.Chart(data).encode(
        y=alt.Y(f"{label}:N", sort="-x", title=None, axis=alt.Axis(labelLimit=220, ticks=False,
                                                                domain=False)),
        x=alt.X(f"{value}:Q", title=None, axis=None,
                scale=alt.Scale(domain=[0, max(data[value].max() * 1.18, 1)])),
        tooltip=[alt.Tooltip(f"{label}:N"), alt.Tooltip(f"{value}:Q", format="$,.0f")])
    bars = base.mark_bar(size=18, cornerRadiusEnd=4, color=series_color())
    amounts = base.mark_text(align="left", dx=5, color="#888").encode(
        text=alt.Text(f"{value}:Q", format="$,.0f"))
    st.altair_chart((bars + amounts).properties(height=max(34 * len(data), 60)), width="stretch")


def daily_chart(audit: AuditResult) -> None:
    s = audit.settings
    every_day = pd.date_range(s.start_date, s.end_date - timedelta(days=1), name="Day")
    data = pd.DataFrame([(row["usage_date"], row["cost"] or 0) for row in audit.daily],
                        columns=["Day", "Spend"])
    data["Day"] = pd.to_datetime(data["Day"])
    data = data.set_index("Day").reindex(every_day, fill_value=0.0).reset_index()
    chart = alt.Chart(data).mark_bar(color=series_color(), cornerRadiusEnd=2).encode(
        x=alt.X("yearmonthdate(Day):T", title=None, axis=alt.Axis(format="%d %b", grid=False)),
        y=alt.Y("Spend:Q", title=None, axis=alt.Axis(format="$,.0f", tickCount=4)),
        tooltip=[alt.Tooltip("Day:T", format="%d %b %Y"), alt.Tooltip("Spend:Q", format="$,.0f")])
    st.altair_chart(chart.properties(height=220), width="stretch")


def overview(audit: AuditResult) -> None:
    total = audit.total_cost
    untagged = next(r for r in audit.results if r.check.id == "untagged_spend")
    columns = st.columns(3)
    columns[0].metric("DBU spend", money(total).replace("$", r"\$"), border=True)
    columns[1].metric("Estimated avoidable", money(audit.combined_saving).replace("$", r"\$"),
                      border=True, help="Largest saving per resource, so overlaps are not added up.")
    columns[2].metric("Untagged", "Unknown" if untagged.error else
                      money(untagged.cost).replace("$", r"\$"), border=True)
    finding = diagnosis(audit)
    if finding:
        st.info(plain(finding))

    st.subheader("Spend per day")
    daily_chart(audit)
    left, right = st.columns(2)
    with left:
        st.subheader("Spend by product")
        products = [(str(r["product"]), r["cost"]) for r in audit.totals if (r["cost"] or 0) > 0]
        if products:
            shown = products[:8]
            rest = sum(cost for _, cost in products[8:])
            shown += [("Other", rest)] if rest else []
            bar_chart(pd.DataFrame(shown, columns=["Product", "Spend"]), "Product", "Spend")
        else:
            st.write("No priced spend in this period.")
    with right:
        st.subheader("Avoidable by check")
        savings = [(r.check.title, r.saving) for r in audit.results if r.check.saves and r.saving]
        if savings:
            bar_chart(pd.DataFrame(savings, columns=["Check", "Saving"]), "Check", "Saving")
        else:
            st.write("No avoidable cost found in this period.")


def recommendations(audit: AuditResult) -> None:
    items = recommend(audit)
    if not items:
        st.write("Nothing to recommend for this period.")
    st.caption("Ranked by impact. Savings on the same resource can overlap, so do not add them up.")
    for item in items:
        with st.container(border=True):
            st.markdown(f"**{plain(item.title)}**")
            saving = "" if item.saving is None else f" · Estimated saving: {money(item.saving)}"
            st.caption(plain(f"{item.priority} priority · {item.effort} effort{saving}"))
            st.markdown(plain(item.why))
            st.markdown(f"**Do:** {plain(item.action)}")
            st.markdown(f"**Check:** {plain(item.verify)}")


def findings(audit: AuditResult) -> None:
    titles = {r.check.title: r for r in audit.results}
    result = titles[st.selectbox("Check", list(titles))]
    st.caption(f"Confidence: {result.check.confidence}. {result.check.limits}")
    if result.error:
        st.error("This check did not run, so its result is unknown. " + plain(result.error))
    elif not result.rows:
        st.write("Nothing found in this period.")
    else:
        data = pd.DataFrame(result.rows).dropna(axis="columns", how="all")
        data.columns = [name.replace("_", " ").capitalize() for name in data.columns]
        amount = st.column_config.NumberColumn(format="dollar")
        st.dataframe(data, hide_index=True, width="stretch",
                     column_config={"Cost": amount, "Estimated saving": amount})


def reports(audit: AuditResult, demo: bool) -> None:
    name = f"databricks-audit-{audit.settings.end_date}{'-sample' if demo else ''}"
    st.write("The HTML report opens in any browser and can be printed to PDF. The CSV holds every "
             "finding.")
    st.download_button("Download the report (HTML)", build_html(audit, demo), f"{name}.html",
                       "text/html", type="primary")
    st.download_button("Download the findings (CSV)", build_csv(audit), f"{name}.csv", "text/csv")
    st.caption("Both files contain costs and user emails. Treat them as confidential. Results are "
               "not stored: they disappear when the app restarts, so download what you want to keep.")


def main() -> None:
    st.set_page_config("Databricks audit", layout="wide")
    st.title("Databricks cost and usage audit")
    sidebar()
    if st.session_state.get("failure"):
        st.error("The audit could not run: " + plain(st.session_state.failure))
        setup_help()
        return
    stored = shared()["audits"].get(st.session_state.get("current"))
    if not stored:
        st.write("Read-only: it reads usage metadata, never your business data or query text. "
                 "Choose your settings on the left and run the audit.")
        setup_help()
        return

    audit, finished = stored
    demo = st.session_state.current[1]
    s = audit.settings
    st.caption(f"{s.start_date} to {s.end_date} (end date excluded) · finished "
               f"{finished:%Y-%m-%d %H:%M} UTC")
    if demo:
        st.warning("Sample data. These figures do not describe a real company.")
    failed = [r.check.title for r in audit.results if r.error]
    if failed:
        st.warning(f"Did not run, so unknown: {', '.join(failed)}. See Setup for the permissions.")
    if audit.unpriced_products:
        st.warning("No USD list price, so missing from the totals: "
                   + plain(", ".join(audit.unpriced_products)))
    tabs = st.tabs(["Dashboard", "Recommendations", "Findings", "Reports", "Setup"])
    with tabs[0]:
        overview(audit)
    with tabs[1]:
        recommendations(audit)
    with tabs[2]:
        findings(audit)
    with tabs[3]:
        reports(audit, demo)
    with tabs[4]:
        setup_help()


main()
