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
    }
)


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
    return query
