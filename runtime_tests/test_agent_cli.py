"""The `datapyn` command line, in Portuguese and English."""

import argparse
import codecs
import csv
import io
import json
import logging
import os
import sqlite3
import subprocess
import sys
import warnings

import pytest

from datapyn_runtime import agent_cli
from datapyn_runtime.agent_access import write_access
from datapyn_runtime.agent_service import AgentService


@pytest.fixture
def folder(tmp_path, monkeypatch):
    with sqlite3.connect(tmp_path / "loja.db") as database:
        database.executescript("""
            CREATE TABLE clientes (id INTEGER PRIMARY KEY, nome TEXT NOT NULL);
            CREATE TABLE itens (id INTEGER PRIMARY KEY, cliente_id INT REFERENCES clientes(id), nome TEXT);
            CREATE UNIQUE INDEX ux_itens ON itens (nome);
            CREATE VIEW nomes AS SELECT nome FROM itens;""")
        database.executemany("INSERT INTO itens (nome) VALUES (?)", [(f"Maçã {index}",) for index in range(150)])
    database.close()
    (tmp_path / "connections.json").write_text(json.dumps({"version": 1, "groups": [{"id": "g", "name": "Produção"}], "connections": [
        {"id": "c1", "name": "Loja", "group_id": "g", "config": {"db_type": "sqlite", "database": str(tmp_path / "loja.db")}},
        {"id": "c2", "name": "Folha", "config": {"db_type": "sqlite", "database": str(tmp_path / "loja.db")}}]}), encoding="utf-8")
    write_access({"enabled": True, "connections": ["c1"], "locale": "pt-BR"}, tmp_path)
    monkeypatch.setenv("DATAPYN_RUNTIME_STATE_PATH", str(tmp_path))
    monkeypatch.setenv("DATAPYN_TAURI_VERSION", "1.2.3")
    monkeypatch.setattr(argparse, "_", argparse._)
    with warnings.catch_warnings():
        yield tmp_path
    logging.disable(logging.NOTSET)


@pytest.fixture
def datapyn(folder, capsys):
    def run(*arguments, expected=0):
        try:
            code = agent_cli.main(list(arguments))
        except SystemExit as stop:
            code = stop.code
        output = capsys.readouterr()
        assert code == expected, output.err
        return output.out if expected == 0 else output.err
    return run


def test_the_output_is_csv_for_programs_and_json_on_request(datapyn):
    assert datapyn("connections") == "connection,db_type,database,group\nLoja,sqlite,loja.db,Produção\n"
    assert datapyn("databases", "loja") == "database\nmain\n"
    assert datapyn("tables", "Loja", "--search", "ite") == "schema,name,type\nmain,itens,table\n"
    sql = "SELECT 1 AS n, NULL AS vazio, 'a,\"b\"' AS texto"
    assert list(csv.reader(io.StringIO(datapyn("query", "Loja", sql)))) == [["n", "vazio", "texto"], ["1", "", 'a,"b"']]
    assert json.loads(datapyn("query", "Loja", sql, "--json"))["rows"] == [[1, None, 'a,"b"']]
    described = json.loads(datapyn("describe", "Loja", "itens"))
    assert described["foreign_keys"][0]["references"] == "main.clientes" and described["primary_key"] == ["id"]
    assert datapyn("describe", "Loja", "itens", "--csv").splitlines()[1] == "id,integer,true"


def test_tables_are_for_people(datapyn, capsys):
    assert datapyn("query", "Loja", "SELECT id, nome FROM itens ORDER BY id LIMIT 2", "--table") == (
        "id  nome\n--  ------\n 1  Maçã 0\n 2  Maçã 1\n")
    shown = datapyn("query", "Loja", "SELECT char(27) || '[31m' || char(10) || hex(zeroblob(50)) AS x", "--table")
    assert "\x1b" not in shown and "…" in shown and shown.count("\n") == 3
    described = datapyn("describe", "Loja", "itens", "--table")
    for part in ("main.itens  (table)", "Chave primária: id", "Chave estrangeira: cliente_id → main.clientes (id)", "Índice: ux_itens (nome) único"):
        assert part in described
    assert "CREATE VIEW nomes" in datapyn("describe", "Loja", "nomes", "--table")
    assert datapyn("query", "Loja", "SELECT id FROM itens WHERE id < 0", "--table") == "id\n--\n"


def test_a_stored_text_never_commands_the_terminal(datapyn, folder):
    with sqlite3.connect(folder / "loja.db") as database:
        database.execute('CREATE VIEW "v\x1b[2J" AS\r\n\tSELECT 1 AS "a\x1b[31m" -- \x1b]0;x\x07 \x9b1m')
    database.close()
    described = datapyn("describe", "Loja", "v\x1b[2J", "--table")
    assert not set(described) & set("\x1b\x07\x9b\r") and "AS\n\tSELECT 1" in described
    assert "\x1b" not in datapyn("query", "Loja", "--file", "a\x1b[31m.sql", expected=1)


def test_a_partial_result_says_so_outside_the_data(folder, capsys):
    assert agent_cli.main(["query", "Loja", "SELECT id FROM itens"]) == 0
    output = capsys.readouterr()
    assert len(output.out.splitlines()) == 101 and "Mostrando só 100" in output.err and "--max-rows" in output.err
    assert agent_cli.main(["query", "Loja", "SELECT id FROM itens", "--max-rows", "500"]) == 0
    assert capsys.readouterr().err == ""
    assert agent_cli.main(["tables", "Loja", "--limit", "1"]) == 0
    assert "--limit" in capsys.readouterr().err
    many = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT x FROM n"
    assert agent_cli.main(["execute", "Loja", many, "--max-rows", "12345"]) == 0
    output = capsys.readouterr()
    assert output.out.splitlines()[-1] == "12345" and "Mostrando só 12.345." in output.err
    write_access({"locale": "en-US"}, folder)
    assert agent_cli.main(["execute", "Loja", many, "--max-rows", "1234", "--csv"]) == 0
    assert "Showing only 1,234." in capsys.readouterr().err


def test_execute_keeps_the_rows_apart_from_what_ran(folder, capsys):
    script = ("INSERT INTO clientes VALUES (1, 'Ana'), (2, 'Bia'); SELECT * FROM clientes; SELECT count(*) AS n FROM clientes;"
              "DELETE FROM clientes WHERE id = 2; DROP VIEW nomes")
    assert agent_cli.main(["execute", "Loja", script]) == 0
    output = capsys.readouterr()
    assert output.out == "id,nome\n1,Ana\n2,Bia\n\nn\n2\n" and output.err == "INSERT: 2 linhas\nDELETE: 1 linha\nDROP: concluído\n"
    assert agent_cli.main(["execute", "Loja", "SELECT * FROM clientes; UPDATE clientes SET nome = 'Eva'; UPDATE clientes SET nome = 'Lia'", "--table"]) == 0
    output = capsys.readouterr()
    assert output.out == "id  nome\n--  ----\n 1  Ana\n" and output.err == "UPDATE (2×): 2 linhas\n"
    assert agent_cli.main(["execute", "Loja", "BEGIN; DELETE FROM clientes"]) == 0
    output = capsys.readouterr()
    assert output.out == "" and output.err.startswith("BEGIN: concluído\nDELETE: 1 linha\nA transação ficou aberta e foi desfeita.")
    # A script that stopped says what ran before the error, and ends with the code of an error.
    assert agent_cli.main(["execute", "Loja", "SELECT nome FROM clientes; INSERT INTO clientes VALUES (3, 'Gil'); INSERT INTO nada VALUES (1)"]) == 1
    output = capsys.readouterr()
    assert output.out == "nome\nLia\n"
    assert output.err.splitlines() == ["INSERT: 1 linha", "Erro: no such table: nada", "O que rodou antes do erro pode já estar gravado. Confira antes de repetir."]


def test_the_json_is_whole_even_after_an_error(folder, capsys, monkeypatch):
    def ask(*arguments, expected=0):
        assert agent_cli.main([*arguments, "--json"]) == expected
        return json.loads(capsys.readouterr().out or "null")
    assert ask("execute", "Loja", "INSERT INTO clientes VALUES (1, 'Ana'); SELECT * FROM clientes; SELECT id FROM clientes WHERE id < 0") == {
        "results": [{"columns": ["id", "nome"], "rows": [[1, "Ana"]], "row_count": 1, "truncated": False},
                    {"columns": ["id"], "rows": [], "row_count": 0, "truncated": False}],
        "commands": [{"statement": 1, "command": "INSERT", "rows_affected": 1}]}
    assert ask("execute", "Loja", "DELETE FROM clientes") == {"results": [], "commands": [{"statement": 1, "command": "DELETE", "rows_affected": 1}]}
    assert ask("query", "Loja", "SELECT nome FROM itens ORDER BY id", "--max-rows", "2") == {
        "columns": ["nome"], "rows": [["Maçã 0"], ["Maçã 1"]], "row_count": 2, "truncated": True}
    failed = ask("execute", "Loja", "SELECT 1 AS um; DELETE FROM nada", expected=1)
    assert failed["results"][0]["rows"] == [[1]] and failed["commands"] == [] and "no such table" in failed["error"] and "note" in failed
    assert ask("execute", "Loja", "DELETE FROM nada", expected=1) is None
    # The database may also fail in the middle of the rows.
    late = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT x, abs(CASE WHEN x > 7000 THEN -9223372036854775807 - 1 ELSE x END) AS y FROM n"
    failed = ask("query", "Loja", late, "--max-rows", "90000", expected=1)
    assert failed["row_count"] == len(failed["rows"]) == 5_000 and failed["truncated"] is True and "overflow" in failed["error"]
    failed = ask("execute", "Loja", late, "--max-rows", "90000", expected=1)
    assert len(failed["results"][0]["rows"]) == 5_000 and failed["results"][0]["truncated"] is True and "overflow" in failed["error"]


def test_a_script_too_long_never_runs_in_part(datapyn, folder, monkeypatch):
    monkeypatch.setattr(agent_cli, "MAX_SQL_BYTES", 1 << 20)
    (folder / "grande.sql").write_text("DELETE FROM itens;" + " " * (1 << 20), encoding="utf-8")
    assert "passa de 1 MB" in datapyn("execute", "Loja", "--file", str(folder / "grande.sql"), expected=1)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"DELETE FROM itens;" + b" " * (1 << 20))))
    assert "passa de 1 MB" in datapyn("execute", "Loja", expected=1)
    assert datapyn("query", "Loja", "SELECT count(*) AS n FROM itens") == "n\n150\n"


@pytest.mark.parametrize("command, message", [("query", "Interrompido.\n"), ("execute", "Interrompido. Confira o que ficou gravado antes de repetir.\n")])
def test_stopping_a_change_says_to_check_what_was_saved(folder, capsys, monkeypatch, command, message):
    def stop(*_, **__):
        raise KeyboardInterrupt
    monkeypatch.setattr(AgentService, command, stop)
    assert agent_cli.main([command, "Loja", "SELECT 1"]) == 130 and capsys.readouterr().err == message


def test_mistakes_have_a_clear_message_and_code(datapyn, folder):
    assert "não está liberada" in datapyn("query", "Folha", "SELECT 1", expected=1)
    assert "não está liberada" in datapyn("execute", "Folha", "DROP TABLE itens", expected=1)
    assert datapyn("query", "Loja", "DROP TABLE itens", expected=1).endswith("use execute.\n")
    assert "no such table" in datapyn("query", "Loja", "SELECT * FROM nada", expected=1)
    assert "não os dois" in datapyn("query", "Loja", "SELECT 1", "--file", "x.sql", expected=1)
    assert "nada.sql" in datapyn("query", "Loja", "--file", str(folder / "nada.sql"), expected=1)
    assert "falta informar: conexão" in datapyn("query", expected=2)
    assert "valor inválido: '0'" in datapyn("query", "Loja", "SELECT 1", "--max-rows", "0", expected=2)
    assert "opção inválida" in datapyn("apagar", expected=2)


@pytest.mark.parametrize("system, expected", [("pt_BR", "danificadas"), ("Portuguese_Brazil", "danificadas"), ("en_US", "damaged"), (None, "damaged")])
def test_a_damaged_file_answers_in_the_language_of_the_system(datapyn, folder, monkeypatch, system, expected):
    monkeypatch.setattr("datapyn_runtime.agent_access.system_locale.getlocale", lambda: (system, "UTF-8"))
    (folder / "agent_access.json").write_text("{", encoding="utf-8")
    assert expected in datapyn("connections", expected=1)


def test_help_and_status_follow_the_language_of_the_app(datapyn, folder):
    assert "uso: datapyn" in datapyn("--help") and datapyn("--version") == "DataPyn 1.2.3\n"
    assert "ligado\nConexões liberadas: 1\nLimites por comando: 5.000.000 linhas, 600 s\n" in datapyn("status")
    write_access({"locale": "en-US"}, folder)
    english = datapyn("--help") + datapyn("status") + datapyn("query", "--help") + datapyn("execute", "--help")
    assert "usage: datapyn" in english and "Agent access: on\nReleased connections: 1" in english
    assert not any(char in english for char in "áàâãçéêíóôõú")
    write_access({"enabled": False}, folder)
    assert "Turn it on in the app" in datapyn("status")
    assert "Settings → MCP" in datapyn("connections", expected=1)


@pytest.mark.parametrize("data", ["SELECT 'ação' AS t".encode(), codecs.BOM_UTF8 + "SELECT 'ação' AS t".encode(),
                                  codecs.BOM_UTF16_LE + "SELECT 'ação' AS t".encode("utf-16-le")])
def test_the_query_may_come_from_a_file(datapyn, folder, data):
    (folder / "consulta.sql").write_bytes(data)
    assert datapyn("query", "Loja", "--file", str(folder / "consulta.sql")) == "t\nação\n"


def test_export_accepts_a_name_in_the_current_folder(folder, monkeypatch, capsys):
    monkeypatch.chdir(folder)
    assert agent_cli.main(["export", "Loja", "itens.csv", "SELECT id, nome FROM itens"]) == 0
    output = capsys.readouterr()
    assert output.out == "" and "150 linhas salvas em" in output.err
    assert agent_cli.main(["export", "Loja", "um.csv", "SELECT 1 AS n"]) == 0
    assert "1 linha salva em" in capsys.readouterr().err
    assert (folder / "itens.csv").read_text(encoding="utf-8-sig").startswith("id;nome\n1;Maçã 0\n")
    assert agent_cli.main(["export", "Loja", "itens.csv", "SELECT 1"]) == 1


def test_the_real_process_takes_the_query_from_a_pipe(folder):
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "PYTHONIOENCODING": "cp1252"}

    def run(*arguments, **options):
        return subprocess.run([sys.executable, "-m", "datapyn_runtime", "--cli", *arguments], capture_output=True, env=environment,
                              timeout=30, **options)
    result = run("query", "produção/loja", input="SELECT 'ção → ' || nome AS n FROM itens LIMIT 1".encode())
    assert (result.returncode, result.stdout.decode(), result.stderr) == (0, "n\nção → Maçã 0\n", b"")
    result = run("execute", "produção/loja", input="UPDATE itens SET nome = 'é' WHERE id = 1;\nSELECT nome FROM itens WHERE id = 1;".encode())
    assert (result.returncode, result.stdout.decode(), result.stderr.decode()) == (0, "nome\né\n", "UPDATE: 1 linha\n")
    # Whoever reads may leave with what it wanted, as head does. Then the query stops too.
    endless = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT x FROM n"
    for form in ("--csv", "--json"):
        with subprocess.Popen([sys.executable, "-m", "datapyn_runtime", "--cli", "execute", "produção/loja", endless, "--max-rows", "5000000", form],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment) as process:
            assert process.stdout.readline().strip() in {b"x", b'{"results": [{"columns": ["x"], "rows": [' }
            process.stdout.close()
            assert process.wait(30) == 0 and process.stderr.read() == b""
    # No library may tell the agent where the connection goes.
    catalog = json.loads((folder / "connections.json").read_text(encoding="utf-8"))
    catalog["connections"].append({"id": "pg", "name": "Remota", "config": {
        "db_type": "postgresql", "host": "127.0.0.1", "port": 9, "username": "usuario.app", "database": "vendas"}})
    (folder / "connections.json").write_text(json.dumps(catalog), encoding="utf-8")
    write_access({"connections": ["pg"]}, folder)
    result = run("query", "Remota", "SELECT 1")
    assert result.returncode == 1 and result.stdout == b"" and result.stderr.decode().startswith("Erro: ")
    assert "127.0.0.1" not in result.stderr.decode() and "usuario.app" not in result.stderr.decode()
