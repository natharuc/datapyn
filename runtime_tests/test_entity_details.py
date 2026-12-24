"""Entity dashboard metadata stays catalog-only and retains unknown values."""

from contextlib import contextmanager
from decimal import Decimal
import json

import pytest
from sqlalchemy import Float, Numeric, String
from sqlalchemy.exc import DBAPIError

from datapyn_runtime.database import SQLiteConnector
from datapyn_runtime.entity_details import reflect_entity_details
from datapyn_runtime.entity_metadata_scope import optional_metadata_scope
from datapyn_runtime.explorer import ObjectExplorer, quote
from src.services.entity_metadata_service import EntityMetadataService, _group_indexes, build_display_data_type, split_qualified_name
from src.services.entity_metadata_types import column_metadata, reflected_column_metadata


@pytest.fixture
def connector():
    connector = SQLiteConnector(":memory:")
    connector.execute_query("""
        CREATE TABLE parent(id INTEGER PRIMARY KEY);
        CREATE TABLE child (
            id INTEGER PRIMARY KEY,
            parent_id INTEGER REFERENCES parent(id) ON DELETE CASCADE,
            title VARCHAR(40) NOT NULL UNIQUE,
            amount NUMERIC(12,0) DEFAULT 0,
            doubled NUMERIC GENERATED ALWAYS AS (amount * 2) VIRTUAL,
            CONSTRAINT positive_amount CHECK (amount >= 0)
        );
        CREATE INDEX child_parent ON child(parent_id);
        CREATE VIEW child_titles AS SELECT title FROM child;
    """)
    yield connector
    connector.disconnect()


def test_sqlite_dashboard_reads_declared_types_constraints_and_no_application_rows(connector):
    queries = []
    connector.connection.set_trace_callback(queries.append)
    details = ObjectExplorer(connector).details({"name": "child"})
    columns = {column["name"]: column for column in details["columns"]}
    assert columns["title"]["display_type"] == "VARCHAR(40)"
    assert columns["title"]["character_maximum_length"] == 40
    assert columns["title"]["max_length_unit"] == "characters"
    assert columns["title"]["nullable"] is False
    assert columns["amount"]["numeric_precision"] == 12
    assert columns["amount"]["numeric_scale"] == 0
    assert columns["amount"]["default"] == "0"
    assert "amount * 2" in columns["doubled"]["computed"]["sqltext"]
    assert details["primary_key_supported"] is True
    assert details["primary_key"]["constrained_columns"] == ["id"]
    assert details["foreign_keys_supported"] is True
    assert details["foreign_keys"][0]["referred_table"] == "parent"
    assert details["foreign_keys"][0]["options"]["ondelete"] == "CASCADE"
    assert details["unique_constraints"][0]["column_names"] == ["title"]
    assert details["check_constraints"][0]["name"] == "positive_amount"
    assert details["indexes_supported"] is True
    assert details["indexes"][0]["column_names"] == ["parent_id"]
    assert details["row_count"] is None
    assert details["size_bytes"] is None
    assert not any("COUNT(" in query.upper() for query in queries)
    assert not any('FROM "main"."child"' in query or "FROM child " in query for query in queries)
    json.dumps(details, allow_nan=False)


def test_a_missing_table_is_named_as_not_found(connector):
    from datapyn_runtime.errors import serialize_runtime_error
    with pytest.raises(Exception) as caught:
        ObjectExplorer(connector).details({"name": "clientes", "schema": "main"})
    error = serialize_runtime_error(caught.value)
    assert error["error_info"]["category"] == "not_found"
    assert error["message"] == "Objeto não encontrado: main.clientes"


@pytest.mark.parametrize("db_type", ["sqlserver", "postgresql", "mysql", "mariadb", "databricks"])
def test_the_catalog_of_every_database_names_the_missing_object(db_type):
    from types import SimpleNamespace
    import pandas as pd
    from datapyn_runtime.errors import serialize_runtime_error
    empty = SimpleNamespace(db_type=db_type, execute_query=lambda query: pd.DataFrame(), change_database=lambda target: None)
    for name in ("clientes", "NOTAS"):  # Five capital letters look like a SQLSTATE.
        with pytest.raises(ValueError, match=f"^Entity not found: {name}$") as caught:
            EntityMetadataService().fetch_entity_info(empty, quote(db_type, "loja", name))
        error = serialize_runtime_error(caught.value)
        assert (error["error_info"]["category"], error["message"]) == ("not_found", f"Objeto não encontrado: {name}")


def test_dashboard_cache_and_refresh_only_reload_the_requested_entity(connector):
    explorer = ObjectExplorer(connector)
    details = explorer.details({"name": "child"})
    queries = []
    connector.connection.set_trace_callback(queries.append)
    assert explorer.details({"name": "child"}) == details
    assert not queries
    explorer.columns("parent", "main")
    parent_cache = explorer.cache[("columns", "main", "parent")]
    connector.execute_query("ALTER TABLE child ADD COLUMN extra VARCHAR(80)")
    assert "extra" not in [column["name"] for column in explorer.details({"name": "child"})["columns"]]
    refreshed = explorer.details({"name": "child", "refresh": True})
    assert refreshed["columns"][-1]["name"] == "extra"
    assert refreshed["columns"][-1]["character_maximum_length"] == 80
    assert explorer.cache[("columns", "main", "parent")] == parent_cache


def test_view_unknown_statistics_and_unavailable_comment_are_not_fabricated(connector):
    details = ObjectExplorer(connector).details({"name": "child_titles", "kind": "view"})
    assert details["kind"] == "view"
    assert details["row_count"] is None
    assert details["size_bytes"] is None
    assert details["comment"] is None
    assert details["comment_supported"] is False
    assert "CREATE VIEW" in details["definition"]


def test_column_catalog_preserves_zero_false_and_unknown_limits():
    column = column_metadata({"column_name": "amount", "data_type": "decimal", "numeric_precision": 12,
                              "numeric_scale": 0, "nullable": False, "column_default": 0}, "sqlserver")
    assert column["display_type"] == "decimal(12,0)"
    assert column["numeric_scale"] == 0
    assert column["nullable"] is False
    assert column["default"] == 0
    assert column["character_maximum_length"] is None
    unknown = column_metadata({"name": "unknown", "data_type": "varchar"}, "sqlserver")
    assert unknown["nullable"] is None
    assert unknown["character_maximum_length"] is None
    assert unknown["default"] is None


def test_reflection_retains_identity_and_max_length_without_non_json_objects():
    column = reflected_column_metadata({"name": "id", "type": Numeric(20, 0), "nullable": False,
                                        "identity": {"start": Decimal(10), "increment": Decimal(2)}, "comment": "Key"})
    assert column["numeric_scale"] == 0
    assert column["identity"] == {"start": "10", "increment": "2"}
    assert column["comment"] == "Key"
    json.dumps(column, allow_nan=False)
    text = reflected_column_metadata({"name": "title", "type": String(45)})
    assert text["character_maximum_length"] == 45
    assert text["nullable"] is None
    assert column["numeric_precision_radix"] == 10
    binary = reflected_column_metadata({"name": "ratio", "type": Float(53), "numeric_precision_radix": 2})
    assert binary["numeric_precision"] == 53
    assert binary["numeric_precision_radix"] == 2
    assert reflected_column_metadata({"name": "unknown_ratio", "type": Float(53)})["numeric_precision_radix"] is None


def test_included_index_columns_are_not_key_columns_and_order_is_preserved():
    indexes = _group_indexes([
        {"index_name": "ix", "column_name": "payload, raw", "key_ordinal": 0, "index_column_id": 3, "is_included_column": True, "is_unique": True},
        {"index_name": "ix", "column_name": "second", "key_ordinal": 2, "is_unique": True, "is_descending_key": True, "filter_definition": "[second] IS NOT NULL"},
        {"index_name": "ix", "column_name": "first", "key_ordinal": 1, "is_unique": True},
    ])
    assert indexes[0]["column_names"] == ["first", "second"]
    assert indexes[0]["columns"] == "first, second"
    assert indexes[0]["include_columns"] == ["payload, raw"]
    assert indexes[0]["column_sorting"] == {"second": ["desc"]}
    assert indexes[0]["unique"] is True
    assert indexes[0]["filter_definition"] == "[second] IS NOT NULL"


@pytest.mark.parametrize("dialect,parts", [
    ("sqlserver", ["sales.data", "a]b"]),
    ("postgresql", ["schema.with.dot", 'table"name']),
    ("mysql", ["schema.with.dot", "a`b"]),
])
def test_catalog_identifiers_round_trip_dots_and_escaped_quotes(dialect, parts):
    assert split_qualified_name(quote(dialect, *parts)) == parts


def test_databricks_full_type_is_used_instead_of_incomplete_base_type():
    assert build_display_data_type({"data_type": "ARRAY", "full_data_type": "ARRAY<DECIMAL(12,0)>"}, "databricks") == "ARRAY<DECIMAL(12,0)>"
    assert build_display_data_type({"data_type": "time", "datetime_precision": 0}, "sqlserver") == "time(0)"


@pytest.mark.parametrize("dialect", ["postgresql", "mysql", "mariadb"])
def test_routine_metadata_keeps_parameters_without_reflecting_table_constraints(dialect):
    import pandas as pd

    class Connector:
        db_type = dialect

        def get_current_database(self):
            return "db"

        def execute_query(self, query):
            query = query.lower()
            if "information_schema.tables" in query:
                return pd.DataFrame()
            if "information_schema.routines" in query:
                return pd.DataFrame([{"schema_name": "public", "entity_name": "calculate", "entity_type": "FUNCTION"}])
            if "information_schema.parameters" in query:
                return pd.DataFrame([{"parameter_name": "amount", "data_type": "numeric", "numeric_precision": 12,
                                      "numeric_scale": 0, "ordinal_position": 1, "parameter_mode": "IN"}])
            raise AssertionError(query)

    result = EntityMetadataService().fetch_entity_info(Connector(), "public.calculate")
    assert result["section_type"] == "routine"
    assert result["parameters"][0]["display_type"] == "numeric(12,0)"
    assert result["row_count"] is None
    assert result["indexes_supported"] is False


def test_optional_permission_failure_keeps_other_sections_and_does_not_claim_empty_constraints():
    class Inspector:
        def get_pk_constraint(self, *_args, **_kwargs):
            return {"constrained_columns": ["id"], "name": "pk"}

        def get_foreign_keys(self, *_args, **_kwargs):
            raise PermissionError("insufficient privilege")

        def get_unique_constraints(self, *_args, **_kwargs):
            return []

        def get_check_constraints(self, *_args, **_kwargs):
            raise NotImplementedError

    details = reflect_entity_details(Inspector(), "child", "main")
    assert details["primary_key_supported"] is True
    assert details["foreign_keys_supported"] is False
    assert details["unique_constraints_supported"] is True
    assert details["check_constraints_supported"] is False
    assert details["comment_supported"] is False


def test_broken_reflection_connection_reaches_normal_recovery():
    class LostConnection(Exception):
        connection_invalidated = True

    class Inspector:
        def get_pk_constraint(self, *_args, **_kwargs):
            raise LostConnection

    with pytest.raises(LostConnection):
        reflect_entity_details(Inspector(), "child", "main")


def test_all_new_metadata_uses_one_manual_socket_and_does_not_commit(monkeypatch):
    socket = object()
    borrows, calls = [], []

    class Connector:
        db_type, engine, automatic_transactions = "postgresql", object(), False
        connection_params = {"database": "db", "schema": "public"}

        @contextmanager
        def table_export_connection(self):
            borrows.append(socket)
            yield socket

    class Inspector:
        def __getattr__(self, method):
            def read(name, schema=None):
                calls.append((method, name, schema))
                if method == "get_columns":
                    return [{"name": "amount", "type": Numeric(12, 0), "nullable": False, "comment": "Amount"}]
                if method == "get_pk_constraint":
                    return {"constrained_columns": ["amount"], "name": "pk"}
                if method == "get_table_comment":
                    return {"text": "Entity"}
                return []
            return read

    def inspect(connection):
        assert connection is socket
        return Inspector()

    monkeypatch.setattr("sqlalchemy.inspect", inspect)
    monkeypatch.setattr(EntityMetadataService, "fetch_entity_info", lambda *_: {
        "columns": [{"name": "amount", "display_type": "numeric(12,0)", "ordinal_position": 1}],
        "definition": "CREATE TABLE public.child(amount NUMERIC(12,0))", "schema": "public",
    })
    details = ObjectExplorer(Connector()).details({"name": "child"})
    assert borrows == [socket]
    assert len(calls) == 6
    assert details["columns"][0]["nullable"] is False
    assert details["columns"][0]["comment"] == "Amount"
    assert details["primary_key"]["constrained_columns"] == ["amount"]


def test_optional_postgresql_permission_error_preserves_pending_user_writes(monkeypatch):
    from types import SimpleNamespace

    class Driver:
        status = 2
        writes = ["pending user insert"]

        def get_transaction_status(self):
            return self.status

    driver = Driver()

    class Connection:
        connection = SimpleNamespace(driver_connection=driver)

        def __init__(self):
            self.commands = []
            self.snapshot = None

        def exec_driver_sql(self, command):
            self.commands.append(command)
            if command.startswith("SAVEPOINT "):
                assert driver.status == 2
                self.snapshot = list(driver.writes)
            elif command.startswith("ROLLBACK TO SAVEPOINT "):
                driver.writes = list(self.snapshot)
                driver.status = 2
            elif command.startswith("RELEASE SAVEPOINT "):
                assert driver.status == 2
                self.snapshot = None
            else:
                pytest.fail("Metadata must never commit/rollback the user's transaction")

    connection = Connection()

    class Connector:
        db_type, automatic_transactions, engine = "postgresql", False, object()
        connection_params = {"database": "db", "schema": "public"}

        @contextmanager
        def table_export_connection(self):
            yield connection

    class Inspector:
        bind = connection

        def get_pk_constraint(self, *_args, **_kwargs):
            return {"constrained_columns": ["id"]}

        def get_foreign_keys(self, *_args, **_kwargs):
            driver.status = 3  # PostgreSQL aborts the transaction on this error.
            raise DBAPIError("SELECT metadata", None, PermissionError("42501: insufficient privilege"))

        def get_unique_constraints(self, *_args, **_kwargs):
            assert driver.status == 2
            assert driver.writes == ["pending user insert"]
            return []

        get_check_constraints = get_unique_constraints

        def get_table_comment(self, *_args, **_kwargs):
            return {"text": "Table comment"}

        def get_columns(self, *_args, **_kwargs):
            return [{"name": "id", "type": Numeric(12, 0)}]

    monkeypatch.setattr("sqlalchemy.inspect", lambda bind: Inspector() if bind is connection else pytest.fail("another socket"))
    monkeypatch.setattr(EntityMetadataService, "fetch_entity_info", lambda *_: {
        "columns": [{"name": "id", "display_type": "numeric(12,0)"}], "definition": "CREATE TABLE child(id numeric(12,0))",
    })
    details = ObjectExplorer(Connector()).details({"name": "child"})
    assert details["foreign_keys_supported"] is False
    assert details["unique_constraints_supported"] is True
    assert details["comment"] == "Table comment"
    assert driver.status == 2
    assert driver.writes == ["pending user insert"]
    assert [command.split(' "', 1)[0] for command in connection.commands] == ["SAVEPOINT", "ROLLBACK TO SAVEPOINT", "RELEASE SAVEPOINT"]
    assert len({command.split(' "', 1)[1] for command in connection.commands}) == 1


@pytest.mark.parametrize("status", [0, 3, 4])
def test_metadata_savepoint_only_wraps_an_existing_healthy_postgresql_transaction(status):
    from types import SimpleNamespace
    driver = SimpleNamespace(get_transaction_status=lambda: status)
    connection = SimpleNamespace(connection=SimpleNamespace(driver_connection=driver),
                                 exec_driver_sql=lambda _: pytest.fail("Unnecessary SAVEPOINT"))
    with optional_metadata_scope(SimpleNamespace(bind=connection), enabled=True) as recover:
        assert recover is None


def test_catalog_statistics_provenance_never_turns_unknown_into_zero():
    connector = type("Connector", (), {"db_type": "postgresql"})()
    result = EntityMetadataService()._base_result(connector, database="db", catalog="", schema="public", entity_name="child",
                                                 entity_type="TABLE", row_count=-1, size_bytes=None, columns=[], indexes=[])
    assert result["row_count"] is None
    assert result["row_count_estimated"] is None
    result = EntityMetadataService()._base_result(connector, database="db", catalog="", schema="public", entity_name="child",
                                                 entity_type="TABLE", row_count=0, size_bytes=0, columns=[], indexes=[])
    assert result["row_count"] == 0
    assert result["row_count_estimated"] is True
    assert result["row_count_source"] == "pg_stat_all_tables / pg_class"
    assert result["size_source"] == "pg_total_relation_size"
