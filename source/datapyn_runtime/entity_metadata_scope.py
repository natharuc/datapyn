"""Protect an existing PostgreSQL transaction from optional catalog failures."""

from contextlib import contextmanager
from uuid import uuid4


@contextmanager
def optional_metadata_scope(inspector, *, enabled):
    connection = getattr(inspector, "bind", None)
    driver = getattr(getattr(connection, "connection", None), "driver_connection", None) if enabled else None
    status = getattr(driver, "get_transaction_status", None)
    # PQTRANS_INTRANS=2: an existing user transaction, not an idle/autocommit
    # socket or a transaction already failed before opening the dashboard.
    if not callable(status) or status() != 2:
        yield None
        return
    name = f'"datapyn_metadata_{uuid4().hex}"'
    connection.exec_driver_sql(f"SAVEPOINT {name}")

    def recover():
        connection.exec_driver_sql(f"ROLLBACK TO SAVEPOINT {name}")

    try:
        yield recover
    except Exception as exc:
        if not getattr(exc, "connection_invalidated", False):
            recover()
            connection.exec_driver_sql(f"RELEASE SAVEPOINT {name}")
        raise
    else:
        connection.exec_driver_sql(f"RELEASE SAVEPOINT {name}")
