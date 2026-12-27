"""Connection to a real Databricks SQL warehouse."""

import os
from collections.abc import Iterator
from contextlib import contextmanager

from .audit import Row, RunQuery
from .readonly import ensure_read_only

QUERY_TIMEOUT_SECONDS = 900  # a stuck query must not run up the customer's bill


class NotConfiguredError(RuntimeError):
    pass


def _connection_options() -> dict:
    warehouse = os.environ.get("DATABRICKS_WAREHOUSE_ID")
    if warehouse:  # inside a Databricks App: sign in as the app's own service principal
        from databricks.sdk.core import Config

        config = Config()
        return {"server_hostname": config.host, "http_path": f"/sql/1.0/warehouses/{warehouse}",
                "credentials_provider": lambda: config.authenticate}

    host = os.environ.get("DATABRICKS_SERVER_HOSTNAME")
    path = os.environ.get("DATABRICKS_HTTP_PATH")
    if not host or not path:
        raise NotConfiguredError("Set DATABRICKS_SERVER_HOSTNAME and DATABRICKS_HTTP_PATH first.")
    token = os.environ.get("DATABRICKS_TOKEN")
    # Without a token, the connector opens the browser so no secret is stored.
    login = {"access_token": token} if token else {"auth_type": "databricks-oauth"}
    return {"server_hostname": host, "http_path": path, **login}


@contextmanager
def databricks_runner() -> Iterator[RunQuery]:
    from databricks import sql

    options = _connection_options()
    with sql.connect(user_agent_entry="lakehouse-audit",
                     session_configuration={"STATEMENT_TIMEOUT": str(QUERY_TIMEOUT_SECONDS)},
                     **options) as connection:

        def run(query: str) -> list[Row]:
            ensure_read_only(query)
            with connection.cursor() as cursor:
                cursor.execute(query)
                names = [column[0] for column in cursor.description]
                return [dict(zip(names, row)) for row in cursor.fetchall()]

        yield run
