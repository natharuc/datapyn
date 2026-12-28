"""Some connections sign in through the browser. Agents use the sign-in that the person already made in the app."""

import json
from pathlib import Path
from types import SimpleNamespace

import azure.identity
import pyodbc
import pytest

from datapyn_runtime import profiles
from datapyn_runtime.agent_access import write_access
from datapyn_runtime.agent_service import AgentService
from datapyn_runtime.supervisor import Supervisor
from src.database import database_connector
from test_databricks_qualified_sql import physical_databricks
from test_transaction_driver import OdbcConnection

SERVER, WAREHOUSE = "fixture.database.windows.net", "fixture.azuredatabricks.net"
PERSON = azure.identity.AuthenticationRecord("tenant", "client", "login.microsoftonline.com", "account", "person@example.invalid")


@pytest.fixture(params=["first", "another"])
def app(request, monkeypatch, tmp_path):
    """Run something as the process of the app does, in the workspace that is open there."""
    monkeypatch.setenv("DATAPYN_RUNTIME_STATE_PATH", str(tmp_path / "state"))
    monkeypatch.delenv("DATAPYN_WORKSPACE_PATH", raising=False)
    if request.param == "another":
        profiles.select({"profile_id": profiles.create({"name": "Outro"})["id"]})
    supervisor = Supervisor(lambda message: None)
    folder = supervisor.profile_path
    supervisor.close()
    (folder / "connections.json").write_text(json.dumps({"version": 1, "groups": [], "connections": [
        {"id": "server", "name": "Server", "config": {
            "db_type": "sqlserver", "host": SERVER, "port": 1433, "database": "fixture", "username": "person@example.invalid",
            "sqlserver_auth_mode": "entra_mfa", "driver": "ODBC Driver 18 for SQL Server"}},
        {"id": "warehouse", "name": "Warehouse", "config": {
            "db_type": "databricks", "host": WAREHOUSE, "port": 443, "database": "spark_catalog", "schema": "sales",
            "http_path": "/sql/1.0/warehouses/fixture"}}]}), encoding="utf-8")
    write_access({"enabled": True, "connections": ["server", "warehouse"], "locale": "en-US"}, folder)

    def run(action):
        with monkeypatch.context() as process:
            process.setenv("DATAPYN_WORKSPACE_PATH", str(folder))
            return action()
    monkeypatch.delenv("DATAPYN_WORKSPACE_PATH", raising=False)  # An agent opens the command without it.
    return run


@pytest.fixture
def agent():
    service = AgentService(channel="mcp")
    yield service
    service.close(wait=5)


@pytest.fixture
def microsoft(monkeypatch):
    """What each connection asked the sign-in of Microsoft, which answers without a browser."""
    asked = []

    class Credential:
        def __init__(self, **options):
            self.options = options
            asked.append(self)
            self.signed_in = 0

        def authenticate(self, **_):
            self.signed_in += 1
            return PERSON

        def get_token(self, *_):
            return SimpleNamespace(token="token")

        def close(self):
            pass
    monkeypatch.setattr(azure.identity, "InteractiveBrowserCredential", Credential)
    monkeypatch.setattr(pyodbc, "connect", lambda _, **options: OdbcConnection(options.get("autocommit", False)))
    return asked


def test_sql_server_uses_the_sign_in_of_the_app(app, agent, microsoft):
    app(lambda: database_connector._write_sqlserver_auth_record(SERVER, PERSON))
    assert agent.query("Server", "SELECT 1")["rows"] == [[1]]
    assert "error" not in agent.execute("Server", "UPDATE orders SET total = 1")
    name = app(lambda: database_connector._get_sqlserver_entra_cache_name(SERVER))
    assert len(microsoft) == 2 and {item.options["cache_persistence_options"].name for item in microsoft} == {name}
    assert {item.options["authentication_record"].username for item in microsoft} == {PERSON.username}
    assert not any(item.signed_in for item in microsoft), "The person had already signed in"


def test_a_sign_in_asked_by_an_agent_also_serves_the_app(app, agent, microsoft):
    assert app(lambda: database_connector._read_sqlserver_auth_record(SERVER)) is None
    assert agent.query("Server", "SELECT 1")["rows"] == [[1]]
    assert [item.signed_in for item in microsoft] == [1, 0]
    assert app(lambda: database_connector._read_sqlserver_auth_record(SERVER)).username == PERSON.username


def test_databricks_uses_the_sign_in_of_the_app(app, agent, monkeypatch):
    cache = app(lambda: database_connector.DatabricksOAuthTokenCache(database_connector._get_oauth_token_cache_path(WAREHOUSE)))
    cache.persist(WAREHOUSE, SimpleNamespace(access_token="access", refresh_token="refresh"))
    found = []

    def connect(**options):
        token = options["experimental_oauth_persistence"].read(WAREHOUSE)
        found.append(token and (token.access_token, token.refresh_token))
        return physical_databricks(schema="sales")
    monkeypatch.setattr("databricks.sql.connect", connect)
    assert agent.query("Warehouse", "SELECT 1")["row_count"] == 1
    assert "error" not in agent.execute("Warehouse", "UPDATE orders SET total = 1")
    assert found and set(found) == {("access", "refresh")}


def test_the_agent_leaves_nothing_outside_the_workspace(app, agent, microsoft, tmp_path):
    agent.query("Server", "SELECT 1")
    folder = app(lambda: Path(database_connector._get_oauth_cache_dir()))
    assert [path.parent for path in tmp_path.rglob("*_auth_record.json")] == [folder]
