"""Second line of defence: refuse any SQL that is not one SELECT over known system tables.

The first line is the client's own grants: the audit identity should only hold SELECT.
"""

import sqlglot
from sqlglot import exp

ALLOWED_TABLES = frozenset(
    {
        "system.billing.usage",
        "system.billing.list_prices",
        "system.compute.clusters",
        "system.compute.node_timeline",
        "system.lakeflow.jobs",
        "system.lakeflow.job_run_timeline",
        "system.lakeflow.job_task_run_timeline",
        "system.query.history",
        "system.access.table_lineage",
    }
)

# These can contain business data, such as a customer name in a filter.
PRIVATE_COLUMNS = frozenset({"statement_text", "query_parameters", "error_message"})


class UnsafeQueryError(ValueError):
    pass


def ensure_read_only(sql: str) -> exp.Select:
    try:
        statements = [s for s in sqlglot.parse(sql, read="databricks") if s is not None]
    except sqlglot.errors.SqlglotError as error:
        raise UnsafeQueryError(f"query cannot be parsed: {error}") from error
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        raise UnsafeQueryError("only a single SELECT statement is allowed")
    query = statements[0]
    write = query.find(exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop,
                       exp.Command, exp.Into)
    if write:
        raise UnsafeQueryError(f"write operation found: {write.key}")
    cte_names = {cte.alias for cte in query.find_all(exp.CTE)}
    for table in query.find_all(exp.Table):
        name = ".".join(part.name for part in table.parts)
        if name not in ALLOWED_TABLES and name not in cte_names:
            raise UnsafeQueryError(f"table is not on the allowlist: {name}")
    for identifier in query.find_all(exp.Identifier):
        if identifier.name.lower() in PRIVATE_COLUMNS:
            raise UnsafeQueryError(f"private column is not allowed: {identifier.name}")
    for select in query.find_all(exp.Select):
        source = select.args.get("from_")
        reads_system = any(t.catalog == "system" for t in
                           ([source.this] if source else []) + [j.this for j in select.args.get("joins") or []]
                           if isinstance(t, exp.Table))
        if reads_system and any(e.is_star for e in select.expressions):
            raise UnsafeQueryError("SELECT * is not allowed on system tables")
    return query


def grant_sql(principal: str) -> str:
    """The smallest set of grants the audit needs: nine tables, read only."""
    if not principal or "`" in principal or "\n" in principal:
        raise ValueError("invalid principal name")
    schemas = sorted({table.rsplit(".", 1)[0] for table in ALLOWED_TABLES})
    lines = ["GRANT USE CATALOG ON CATALOG system"]
    lines += [f"GRANT USE SCHEMA ON SCHEMA {schema}" for schema in schemas]
    lines += [f"GRANT SELECT ON TABLE {table}" for table in sorted(ALLOWED_TABLES)]
    return "\n".join(f"{line} TO `{principal}`;" for line in lines)
