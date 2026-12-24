"""The `datapyn` command line: the released connections, read-only.

On a terminal it draws tables. When another program reads the output, it writes
CSV, which is short and which every agent and script understands.
"""

from __future__ import annotations

import argparse
import codecs
import csv
import json
import locale
import logging
import os
from pathlib import Path
import re
import sys
import warnings

from .agent_access import read_access, text, use_language
from .agent_service import AgentError, AgentService

DEFAULT_ROWS = 100
WIDEST_CELL = 60
MAX_SQL_BYTES = 4 * 1024 * 1024
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_CONTROL_IN_LINES = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]+")
_ARGPARSE_PORTUGUESE = {
    "usage: ": "uso: ", "positional arguments": "argumentos", "options": "opções",
    "show this help message and exit": "mostra esta ajuda",
    "show program's version number and exit": "mostra a versão",
    "%(prog)s: error: %(message)s\n": "%(prog)s: erro: %(message)s\n",
    "the following arguments are required: %s": "falta informar: %s",
    "unrecognized arguments: %s": "argumentos desconhecidos: %s",
    "argument %(argument_name)s: %(message)s": "argumento %(argument_name)s: %(message)s",
    "expected one argument": "falta o valor",
    "invalid %(type)s value: %(value)r": "valor inválido: %(value)r",
    "invalid choice: %(value)r (choose from %(choices)s)": "opção inválida: %(value)r (use %(choices)s)",
    "not allowed with argument %s": "não pode ser usado junto com %s",
}


def _parser(version):
    argparse._ = lambda message: text(_ARGPARSE_PORTUGUESE.get(message, message), message)
    parser = argparse.ArgumentParser(
        prog="datapyn", formatter_class=argparse.RawDescriptionHelpFormatter,
        description=text("Consulta, só para leitura, os bancos salvos no DataPyn.\n"
                         "As conexões são liberadas no app, em Configurações → MCP.",
                         "Queries the databases saved in DataPyn, read-only.\n"
                         "Connections are released in the app, in Settings → MCP."),
        epilog=text("Exemplos:\n"
                    "  datapyn connections\n"
                    "  datapyn tables Vendas --search pedido\n"
                    "  datapyn query Vendas \"SELECT status, count(*) FROM pedidos GROUP BY status\"\n"
                    "  datapyn export Vendas pedidos.csv --file consulta.sql\n\n"
                    "No terminal a saída é uma tabela. Para outro programa, CSV. Use --json para manter os tipos.",
                    "Examples:\n"
                    "  datapyn connections\n"
                    "  datapyn tables Sales --search order\n"
                    "  datapyn query Sales \"SELECT status, count(*) FROM orders GROUP BY status\"\n"
                    "  datapyn export Sales orders.csv --file query.sql\n\n"
                    "The output is a table on a terminal and CSV for another program. Use --json to keep the types."))
    parser.add_argument("--version", action="version", version=f"DataPyn {version}")
    commands = parser.add_subparsers(dest="command", required=True, metavar=text("comando", "command"))

    def command(name, portuguese, english, *, connection=True, output=True):
        added = commands.add_parser(name, help=text(portuguese, english), description=text(portuguese, english))
        if connection:
            added.add_argument("connection", metavar=text("conexão", "connection"),
                               help=text("o nome mostrado por datapyn connections", "a name shown by datapyn connections"))
        if output:
            formats = added.add_mutually_exclusive_group()
            for form in ("table", "csv", "json"):
                formats.add_argument(f"--{form}", dest="format", action="store_const", const=form,
                                     help=text(f"saída em {'tabela' if form == 'table' else form.upper()}",
                                               f"{form if form == 'table' else form.upper()} output"))
        return added

    def database(added):
        added.add_argument("--database", metavar=text("nome", "name"),
                           help=text("outro banco do mesmo servidor", "another database of the same server"))

    def schema(added):
        added.add_argument("--schema", metavar=text("nome", "name"), help=text("só este schema", "only this schema"))

    def statement(added):
        added.add_argument("sql", nargs="?", metavar="SQL",
                           help=text("uma consulta; sem ela, lê da entrada", "one query; without it, reads the input"))
        added.add_argument("--file", metavar=text("arquivo", "file"), help=text("lê a consulta de um arquivo", "reads the query from a file"))
        database(added)
        added.add_argument("--container", metavar=text("nome", "name"), help=text("container do Azure Cosmos DB", "Azure Cosmos DB container"))

    command("connections", "lista as conexões liberadas", "lists the released connections", connection=False)
    command("databases", "lista os bancos do servidor", "lists the databases of the server")
    tables = command("tables", "lista ou procura tabelas e views", "lists or finds tables and views")
    tables.add_argument("--search", metavar=text("texto", "text"), help=text("partes do nome", "parts of the name"))
    schema(tables)
    database(tables)
    tables.add_argument("--limit", type=_positive, default=1_000, metavar="N", help=text("padrão: 1000", "default: 1000"))
    describe = command("describe", "mostra colunas, chaves e índices", "shows columns, keys and indexes")
    describe.add_argument("table", metavar=text("tabela", "table"))
    schema(describe)
    database(describe)
    query = command("query", "roda uma consulta e mostra as primeiras linhas", "runs a query and shows its first rows")
    statement(query)
    query.add_argument("--max-rows", type=_positive, default=DEFAULT_ROWS, metavar="N",
                       help=text(f"padrão: {DEFAULT_ROWS}", f"default: {DEFAULT_ROWS}"))
    export = command("export", "salva todas as linhas em um arquivo novo (.csv, .parquet ou .xlsx)",
                     "saves every row to a new file (.csv, .parquet or .xlsx)", output=False)
    export.add_argument("path", metavar=text("arquivo", "file"))
    statement(export)
    command("status", "mostra se o acesso está ligado", "shows whether access is on", connection=False, output=False)
    command("mcp", "inicia o servidor MCP para agentes de IA", "starts the MCP server for AI agents", connection=False, output=False)
    return parser


def _positive(value):
    number = int(value)
    if number < 1:
        raise ValueError(value)
    return number


_positive.__name__ = "int"


def _decoded(data):
    """PowerShell and Windows editors still save SQL in several encodings."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode(locale.getencoding(), "replace")


def _statement(options):
    if options.sql and options.sql != "-":
        if options.file:
            raise AgentError(text("Passe a consulta ou --file, não os dois.", "Give the query or --file, not both."))
        return options.sql
    if options.file:
        path = Path(options.file).expanduser()
        try:
            if path.stat().st_size > MAX_SQL_BYTES:
                raise AgentError(text("O arquivo da consulta é grande demais.", "The query file is too large."))
            return _decoded(path.read_bytes())
        except OSError as error:
            raise AgentError(f"{path}: {error.strerror or error}") from None
    if sys.stdin is None or sys.stdin.isatty():
        raise AgentError(text("Falta a consulta. Passe o SQL, --file ou a entrada de outro comando.",
                              "The query is missing. Give the SQL, --file or the input of another command."))
    return _decoded(sys.stdin.buffer.read(MAX_SQL_BYTES))


def _shown(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)


def _plain(value):
    """A stored text must not command the terminal. Its lines and tabs stay."""
    return _CONTROL_IN_LINES.sub(" ", value.replace("\r\n", "\n"))


def _write_table(columns, rows, output):
    def short(value):
        value = _CONTROL.sub(" ", _shown(value))
        return value if len(value) <= WIDEST_CELL else value[:WIDEST_CELL - 1] + "…"
    lines = [[short(value) for value in row] for row in rows]
    names = [short(name) for name in columns]
    widths = [max(map(len, column)) for column in zip(names, *lines)]
    numbers = [bool(rows) and all(isinstance(row[index], (int, float)) or row[index] is None for row in rows)
               for index in range(len(columns))]

    def write(values):
        cells = (value.rjust(width) if number else value.ljust(width) for value, width, number in zip(values, widths, numbers))
        output.write("  ".join(cells).rstrip() + "\n")
    write(names)
    output.write("  ".join("-" * width for width in widths) + "\n")
    for line in lines:
        write(line)


def _write(columns, rows, form, output):
    if form == "table":
        _write_table(columns, rows, output)
    else:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows([_shown(value) for value in row] for row in rows)


def _table_of(entries, names):
    present = [name for name in names if any(name in entry for entry in entries)]
    return present, [[entry.get(name) for name in present] for entry in entries]


def _describe(result, form, output):
    if form != "table":
        return _write(*_table_of(result["columns"], ("name", "type", "nullable", "default", "comment")), form, output)
    output.write(_plain(".".join(filter(None, (result.get("schema"), result["table"]))) + f"  ({result['type']})\n"))
    if result.get("comment"):
        output.write(_CONTROL.sub(" ", result["comment"]) + "\n")
    output.write("\n")
    _write_table(*_table_of(result["columns"], ("name", "type", "nullable", "default", "comment")), output)
    details = []
    if result.get("primary_key"):
        details.append(text("Chave primária: ", "Primary key: ") + ", ".join(result["primary_key"]))
    for key in result.get("foreign_keys", []):
        details.append(text("Chave estrangeira: ", "Foreign key: ")
                       + f"{', '.join(key['columns'])} → {key['references']} ({', '.join(key['referenced_columns'])})")
    for index in result.get("indexes", []):
        details.append(text("Índice: ", "Index: ") + f"{index['name']} ({', '.join(map(str, index['columns']))})"
                       + (text(" único", " unique") if index["unique"] else ""))
    if details:
        output.write(_plain("\n" + "\n".join(details) + "\n"))
    if result.get("definition"):
        output.write(_plain("\n" + result["definition"].rstrip() + "\n"))


def _notice(message):
    print(_plain(message), file=sys.stderr)  # The error of a server may quote a stored value.


def _status(version, output):
    access = read_access()
    output.write(f"DataPyn {version}\n")
    if not access["enabled"]:
        output.write(text("Acesso de agentes: desligado. Ligue no app, em Configurações → MCP.\n",
                          "Agent access: off. Turn it on in the app, in Settings → MCP.\n"))
        return
    released = len(AgentService(channel="cli").connections()["connections"])
    output.write(text(f"Acesso de agentes: ligado\nConexões liberadas: {released}\n"
                      f"Limites por consulta: linhas {access['max_rows']}, tempo {access['timeout_seconds']} s\n",
                      f"Agent access: on\nReleased connections: {released}\n"
                      f"Limits per query: rows {access['max_rows']}, time {access['timeout_seconds']} s\n"))


def run(options, version, output):
    if options.command == "status":
        return _status(version, output)
    # A description has keys and indexes besides its columns, which do not fit in CSV.
    form = getattr(options, "format", None) or (
        "table" if output.isatty() else "json" if options.command == "describe" else "csv")
    service = AgentService(channel="cli")
    try:
        if options.command == "connections":
            result = service.connections()
            shape = _table_of(result["connections"], ("connection", "db_type", "database", "group"))
            shape = shape if result["connections"] else (["connection", "db_type", "database"], [])
        elif options.command == "databases":
            result = service.databases(options.connection)
            shape = ["database"], [[name] for name in result["databases"]]
        elif options.command == "tables":
            result = service.tables(options.connection, database=options.database, schema=options.schema,
                                    search=options.search, limit=options.limit)
            shape = ["schema", "name", "type"], [[item.get("schema"), item["name"], item["type"]] for item in result["tables"]]
        elif options.command == "describe":
            result = service.describe(options.connection, options.table, database=options.database, schema=options.schema)
            shape = None
        elif options.command == "export":
            result = service.export(options.connection, _statement(options), str(Path(options.path).expanduser().absolute()),
                                    database=options.database, container=options.container)
            one = result["row_count"] == 1
            return _notice(text(f"{result['row_count']} {'linha salva' if one else 'linhas salvas'} em {result['path']}",
                                f"{result['row_count']} {'row' if one else 'rows'} saved to {result['path']}"))
        else:
            result = service.query(options.connection, _statement(options), database=options.database,
                                   container=options.container, max_rows=options.max_rows)
            shape = result["columns"], result["rows"]
        if form == "json":
            output.write(json.dumps(result, ensure_ascii=False, indent=2 if output.isatty() else None) + "\n")
        elif shape is None:
            _describe(result, form, output)
        else:
            _write(*shape, form, output)
        output.flush()
        if result.get("truncated"):
            shown = len(shape[1]) if shape else 0
            _notice(text(f"Mostrando só {shown}. Há mais: filtre, aumente --{'limit' if options.command == 'tables' else 'max-rows'}"
                         + ("." if options.command == "tables" else " ou use datapyn export."),
                         f"Showing only {shown}. There are more: filter, raise --{'limit' if options.command == 'tables' else 'max-rows'}"
                         + ("." if options.command == "tables" else " or use datapyn export.")))
    finally:
        service.close(wait=2)


def main(arguments=None):
    # Libraries log the address of the connection. It must not reach the agent.
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            encoding = {} if stream.isatty() else {"encoding": "utf-8"}
            stream.reconfigure(errors="replace", newline="", **encoding)
    try:
        use_language(read_access().get("locale"))
    except (OSError, ValueError):
        use_language()  # The command itself explains the damaged file.
    version = os.environ.get("DATAPYN_TAURI_VERSION", "dev")
    try:
        options = _parser(version).parse_args(arguments)
        if options.command == "mcp":
            from .agent_mcp import main as serve
            return serve()
        run(options, version, sys.stdout)
        return 0
    except KeyboardInterrupt:
        _notice(text("Interrompido.", "Interrupted."))
        return 130
    except BrokenPipeError:
        # The reader, such as head, already has what it wanted.
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
        return 0
    except (AgentError, OSError, ValueError) as error:
        _notice(text("Erro: ", "Error: ") + str(error))
        return 1
