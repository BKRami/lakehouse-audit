"""Connection to a real Databricks SQL warehouse."""

import os
from collections.abc import Iterator
from contextlib import contextmanager

from .audit import Row, RunQuery
from .readonly import ensure_read_only


@contextmanager
def databricks_runner() -> Iterator[RunQuery]:
    from databricks import sql

    host = os.environ.get("DATABRICKS_SERVER_HOSTNAME")
    path = os.environ.get("DATABRICKS_HTTP_PATH")
    if not host or not path:
        raise SystemExit("Set DATABRICKS_SERVER_HOSTNAME and DATABRICKS_HTTP_PATH first.")
    token = os.environ.get("DATABRICKS_TOKEN")
    # Without a token, the connector opens the browser so no secret is stored.
    login = {"access_token": token} if token else {"auth_type": "databricks-oauth"}
    with sql.connect(server_hostname=host, http_path=path,
                     user_agent_entry="lakehouse-audit", **login) as connection:

        def run(query: str) -> list[Row]:
            ensure_read_only(query)
            with connection.cursor() as cursor:
                cursor.execute(query)
                names = [column[0] for column in cursor.description]
                return [dict(zip(names, row)) for row in cursor.fetchall()]

        yield run
