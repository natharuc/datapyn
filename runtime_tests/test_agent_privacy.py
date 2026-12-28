"""What a server says never tells an agent where the connection goes, or who opens it."""

import time

import pytest

from datapyn_runtime.agent_privacy import LONGEST, without_address


@pytest.mark.parametrize("config, message, expected", [
    ({"host": "db.interno.test", "username": "ana"},
     'connection to server at "db.interno.test" (2001:db8::a1), port 5432 failed: FATAL: password authentication failed for user "ana"',
     'connection to server at "***" (***), port 5432 failed: FATAL: password authentication failed for user "***"'),
    ({"host": "loja.database.windows.net", "username": "ana@loja"},
     "Cannot open server 'loja' requested by the login. Client with IP address '203.0.113.7' is not allowed to access the server.",
     "Cannot open server '***' requested by the login. Client with IP address '***' is not allowed to access the server."),
    ({"host": r"tcp:SRV-ERP\FISCAL,1433"}, r"Servidor srv-erp não encontrado (SRV-ERP\FISCAL,1433)", "Servidor *** não encontrado (***)"),
    ({"host": "erp", "use_windows_auth": True}, r"Login failed for user 'EMPRESA\ana'. Falha de logon do usuário 'EMPRESA\ana'.",
     "Login failed for user '***'. Falha de logon do usuário '***'."),
    ({"host": "10.0.0.9", "username": "sa"}, "Access denied for user 'sa'@'pc-da-ana' (using password: YES)",
     "Access denied for user '***' (using password: YES)"),
    ({"mongodb_uri": "mongodb+srv://ana%40x:segredo@vendas.ab1cd.mongodb.net/loja?retryWrites=true"},
     "vendas-shard-00-01.ab1cd.mongodb.net:27017: connection closed for ana@x", "***:27017: connection closed for ***"),
    ({"mongodb_uri": "mongodb://um.interno:27017,dois.interno:27018/loja"},
     "um.interno:27017: timed out, dois.interno:27018: timed out", "***:27017: timed out, ***:27018: timed out"),
    ({"host": "adb-1.azuredatabricks.net", "http_path": "/sql/1.0/warehouses/abc"},
     "Error during request to https://adb-1.azuredatabricks.net/sql/1.0/warehouses/abc", "Error during request to https://******"),
])
def test_addresses_and_users_are_hidden(config, message, expected):
    assert without_address(message, config) == expected


@pytest.mark.parametrize("config, message", [
    ({"host": "sql", "username": "postgres"}, 'PostgreSQL: relation "mysql_pedidos" does not exist'),
    ({"host": "loja.interno.test"}, "Invalid object name loja.pedidos at 12:30:45, version 16.4.1"),
    ({}, "SELECT valor::numeric, '1'::int, a :: date FROM user u WHERE x = 'y'"),
])
def test_the_rest_of_the_message_stays(config, message):
    assert without_address(message, config) == message


def test_what_the_agent_wrote_stays():
    config = {"host": "loja", "username": "app"}
    message = "Cannot find the user 'maria', because it does not exist. Login failed for user 'app' at 10.0.0.9 or 10.0.0.8, table loja.itens"
    assert without_address(message, config, "GRANT SELECT ON loja.itens TO maria -- 10.0.0.8") == (
        "Cannot find the user 'maria', because it does not exist. Login failed for user '***' at *** or 10.0.0.8, table loja.itens")
    assert "maria" not in without_address(message, config) and "loja" not in without_address(message, config)


def test_a_long_message_is_quick_and_short():
    started = time.monotonic()
    for text in ("a." * 200_000, "a-" * 200_000, "1:" * 200_000, "user '" * 60_000):
        assert len(without_address(text, {"host": "db.interno.test", "mongodb_uri": "mongodb://" + "a." * 500})) <= LONGEST
    assert time.monotonic() - started < 5
