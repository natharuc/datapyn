"""A connection that never opened was not interrupted: it says which server did not answer."""

import errno

import psycopg2
import pymysql
import pyodbc
import pytest

from datapyn_runtime import database
from datapyn_runtime.errors import serialize_runtime_error
from datapyn_runtime.ssh_tunnel import SshTunnelError
from src.database.connection_recovery import ConnectionLostError
from test_connection_recovery_runtime import Connector

ODBC = "[Microsoft][ODBC Driver 18 for SQL Server]"
DRIVERS = {"sqlserver": pyodbc, "mysql": pymysql, "mariadb": pymysql, "postgresql": psycopg2}


def fail(error):
    def connect(*args, **kwargs):
        raise error
    return connect


def answer(**config):
    """What the button that tests a connection receives."""
    if config["db_type"] == "sqlserver":
        config["driver"] = "ODBC Driver 18 for SQL Server"
    with pytest.raises(Exception) as caught:
        database.test_connection({"config": {"database": "Vendas", "username": "ana", "password": "segredo", **config}})
    return serialize_runtime_error(caught.value)


def unanswered(server, port):
    return (f"O servidor {server} não atendeu na porta {port}. "
            "Confira se o serviço está no ar e verifique o endereço, a porta e a rede.")


@pytest.mark.parametrize("db_type", ["mysql", "postgresql"])
def test_a_refused_connection_names_the_server_and_the_port(db_type):
    # Nothing listens on port 1. These are the real drivers, whose texts are not ours.
    result = answer(db_type=db_type, host="127.0.0.1", port=1)
    assert (result["code"], result["error_info"]["category"]) == ("connection_unavailable", "network")
    assert result["message"] == "Não foi possível conectar: " + unanswered("127.0.0.1", 1)
    assert "refused" in result["error_info"]["technical_details"] or "10061" in result["error_info"]["technical_details"]


@pytest.mark.parametrize("db_type,error,retryable", [
    ("sqlserver", pyodbc.OperationalError("08001", f"[08001] {ODBC}TCP Provider: No connection could be made because the target machine "
     f"actively refused it.\r\n (10061) (SQLDriverConnect); [08001] {ODBC}Login timeout expired (0)"), True),
    ("sqlserver", pyodbc.OperationalError("HYT00", f"[HYT00] {ODBC}Login timeout expired (0) (SQLDriverConnect)"), False),
    ("mysql", pymysql.err.OperationalError(2003, "Can't connect to MySQL server on 'db.exemplo' ([Errno 11001] getaddrinfo failed)"), True),
    ("mariadb", pymysql.err.OperationalError(2003, "Can't connect to MySQL server on 'db.exemplo' (timed out)"), True),
    ("postgresql", psycopg2.OperationalError('connection to server at "db.exemplo" (192.0.2.1), port 1433 failed: timeout expired\n'), False),
    ("postgresql", psycopg2.OperationalError('could not translate host name "db.exemplo" to address: Name or service not known\n'), False),
])
def test_every_driver_leads_to_the_same_message(monkeypatch, db_type, error, retryable):
    monkeypatch.setattr(DRIVERS[db_type], "connect", fail(error))
    result = answer(db_type=db_type, host="db.exemplo", port=1433)
    assert result["message"] == "Não foi possível conectar: " + unanswered("db.exemplo", 1433)
    # Only what was already tried again by itself keeps being tried again.
    assert result["details"] == {"retryable": retryable}
    assert result["error_info"]["technical_details"].startswith("OperationalError: ")
    assert "segredo" not in str(result)


@pytest.mark.parametrize("db_type,error,reason", [
    ("sqlserver", pyodbc.InterfaceError("28000", f"[28000] {ODBC}[SQL Server]Login failed for user 'ana'. (18456) (SQLDriverConnect)"),
     "Falha de autenticação: Login failed for user 'ana'."),
    ("sqlserver", pyodbc.OperationalError("08001", f"[08001] {ODBC}SSL Provider: A cadeia de certificação foi emitida por uma autoridade "
     "que não é de confiança.\r\n (-2146893019) (SQLDriverConnect)"), "SSL Provider: A cadeia de certificação foi emitida por uma autoridade"),
    ("mysql", pymysql.err.OperationalError(2003, "Can't connect to MySQL server on 'db.exemplo' ([SSL: UNSUPPORTED_PROTOCOL] unsupported protocol (_ssl.c:1000))"),
     "unsupported protocol"),
    ("mysql", pymysql.err.OperationalError(1045, "Access denied for user 'ana'@'db.exemplo' (using password: YES)"), "Falha de autenticação: Access denied"),
    # "localhost" has two addresses, and one of them answered.
    ("postgresql", psycopg2.OperationalError('connection to server at "localhost" (::1), port 1433 failed: Connection refused (0x0000274D/10061)\n'
     '\tIs the server running on that host and accepting TCP/IP connections?\n'
     'connection to server at "localhost" (127.0.0.1), port 1433 failed: FATAL:  password authentication failed for user "ana"\n'),
     "Falha de autenticação: connection to server"),
    ("postgresql", psycopg2.OperationalError('connection to server at "db.exemplo" (192.0.2.1), port 1433 failed: FATAL:  the database system is starting up\n'),
     "the database system is starting up"),
])
def test_a_server_that_answered_keeps_its_own_reason(monkeypatch, db_type, error, reason):
    monkeypatch.setattr(DRIVERS[db_type], "connect", fail(error))
    result = answer(db_type=db_type, host="db.exemplo", port=1433)
    assert reason in result["message"]
    assert "não atendeu" not in result["message"] and "interrompida" not in result["message"]


@pytest.mark.parametrize("config,server", [
    ({"db_type": "mongodb", "mongodb_uri": "mongodb://a.exemplo:27017,b.exemplo:27018/Vendas?replicaSet=rs0"}, "a.exemplo:27017,b.exemplo:27018"),
    ({"db_type": "mongodb", "mongodb_uri": "mongodb+srv://grupo.exemplo/?appName=teste"}, "grupo.exemplo"),
    ({"db_type": "cosmosdb", "cosmos_api": "mongodb", "mongodb_uri": "mongodb://conta.exemplo:10255/?ssl=true"}, "conta.exemplo:10255"),
    ({"db_type": "cosmosdb", "cosmos_api": "sql", "endpoint": "https://conta.exemplo:443"}, "https://conta.exemplo:443"),
    ({"db_type": "elasticsearch", "endpoint": "https://busca.exemplo:9200"}, "https://busca.exemplo:9200"),
    ({"db_type": "sqlserver", "host": r"(localdb)\MSSQLLocalDB", "port": 1433}, r"(localdb)\MSSQLLocalDB"),
])
def test_an_address_without_a_port_field_appears_as_it_was_typed(monkeypatch, config, server):
    monkeypatch.setattr(database, "_open", fail(ConnectionLostError()))
    result = answer(**config)
    assert result["message"] == (f"Não foi possível conectar: O servidor {server} não atendeu. "
                                 "Confira se o serviço está no ar e verifique o endereço e a rede.")
    assert result["details"] == {"retryable": True}
    assert "interrompida" not in result["error_info"]["technical_details"]


def test_the_ssh_tunnel_keeps_its_own_messages(monkeypatch):
    for code in ("ssh_connect_failed", "ssh_destination_failed", "ssh_connection_lost"):
        monkeypatch.setattr(database, "_open", fail(SshTunnelError("Mensagem do túnel.", code=code)))
        result = answer(db_type="postgresql", host="db.exemplo", port=5432)
        assert result["code"] == code and result["message"].endswith(": Mensagem do túnel.")


def test_only_an_open_connection_is_interrupted(monkeypatch):
    opened = []

    def connect(config):
        if opened:
            raise ConnectionRefusedError(errno.ECONNREFUSED, "refused")
        opened.append(Connector(config))
        return opened[0]
    monkeypatch.setattr(database, "_open", connect)
    monkeypatch.setattr(database.time, "sleep", lambda delay: None)
    target = {"connection_id": "saved", "automatic_transactions": True,
              "config": {"db_type": "mysql", "host": "db.exemplo", "port": 3306, "database": "Vendas"}}
    pool = database.ConnectorPool()
    pool.activate(target).lost = {"required": True, "acknowledgement_required": False}
    with pytest.raises(ConnectionLostError) as caught:
        pool.activate(target, validate=True)
    assert serialize_runtime_error(caught.value)["message"] == (
        "Conexão interrompida: Não foi possível reconectar: " + unanswered("db.exemplo", 3306))
    with pytest.raises(database.ConnectionUnavailableError) as caught:
        database.ConnectorPool().activate(target)
    assert serialize_runtime_error(caught.value)["message"] == "Não foi possível conectar: " + unanswered("db.exemplo", 3306)
