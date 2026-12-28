"""The `datapyn` command line: the released connections, to read and to change.

On a terminal it draws tables. When another program reads the output, it writes
CSV, which is short and which every agent and script understands. Only rows go to
the output. What ran, what went wrong and what was left out go to the errors.
"""

from __future__ import annotations

import argparse
import codecs
import csv
import errno
import json
import locale
import logging
import os
from pathlib import Path
import re
import sys
import warnings

from .agent_access import LIMITS, read_access, text, use_language
from .agent_service import AgentCall, AgentError, AgentService

DEFAULT_ROWS = 100
WIDEST_CELL = 60
MAX_SQL_BYTES = 64 << 20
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
        description=text("Consulta e altera os bancos salvos no DataPyn.\n"
                         "As conexões são liberadas no app, em Configurações → MCP.",
                         "Queries and changes the databases saved in DataPyn.\n"
                         "Connections are released in the app, in Settings → MCP."),
        epilog=text("Exemplos:\n"
                    "  datapyn connections\n"
                    "  datapyn tables Vendas --search pedido\n"
                    "  datapyn query Vendas \"SELECT status, count(*) FROM pedidos GROUP BY status\"\n"
                    "  datapyn execute Vendas \"UPDATE pedidos SET status = 'pago' WHERE id = 7\"\n"
                    "  datapyn execute Vendas --file script.sql\n"
                    "  datapyn export Vendas pedidos.csv --file consulta.sql\n\n"
                    "No terminal a saída é uma tabela. Para outro programa, CSV. Use --json para manter os tipos.",
                    "Examples:\n"
                    "  datapyn connections\n"
                    "  datapyn tables Sales --search order\n"
                    "  datapyn query Sales \"SELECT status, count(*) FROM orders GROUP BY status\"\n"
                    "  datapyn execute Sales \"UPDATE orders SET status = 'paid' WHERE id = 7\"\n"
                    "  datapyn execute Sales --file script.sql\n"
                    "  datapyn export Sales orders.csv --file query.sql\n\n"
                    "The output is a table on a terminal and CSV for another program. Use --json to keep the types."))
    parser.add_argument("--version", action="version", version=f"DataPyn {version}")
    commands = parser.add_subparsers(dest="command", required=True, metavar=text("comando", "command"))

    def command(name, portuguese, english, *, connection=True, output=True, more=("", "")):
        added = commands.add_parser(name, help=text(portuguese, english),
                                    description=" ".join(filter(None, (text(portuguese, english) + ".", text(*more)))))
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
                           help=text("o texto; sem ele, lê da entrada", "the text; without it, reads the input"))
        added.add_argument("--file", metavar=text("arquivo", "file"), help=text("lê o SQL de um arquivo", "reads the SQL from a file"))
        database(added)

    def container(added):
        added.add_argument("--container", metavar=text("nome", "name"), help=text("container do Azure Cosmos DB", "Azure Cosmos DB container"))

    def rows(added):
        added.add_argument("--max-rows", type=_positive, default=DEFAULT_ROWS, metavar="N", help=text(
            f"linhas de cada resultado; padrão: {DEFAULT_ROWS}, até {_number(LIMITS['max_rows'][1])}",
            f"rows of each result; default: {DEFAULT_ROWS}, up to {_number(LIMITS['max_rows'][1])}"))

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
    container(query)
    rows(query)
    execute = command(
        "execute", "roda qualquer comando ou script, como INSERT, UPDATE, CREATE ou EXEC",
        "runs any statement or script, such as INSERT, UPDATE, CREATE or EXEC",
        more=("Cada comando grava assim que roda. Para gravar tudo ou nada, ponha BEGIN e COMMIT na mesma chamada.",
              "Each statement is saved as it runs. For all or nothing, put BEGIN and COMMIT in the same call."))
    statement(execute)
    rows(execute)
    export = command("export", "salva todas as linhas de uma consulta em um arquivo novo (.csv, .parquet ou .xlsx)",
                     "saves every row of a query to a new file (.csv, .parquet or .xlsx)", output=False)
    export.add_argument("path", metavar=text("arquivo", "file"))
    statement(export)
    container(export)
    command("status", "mostra se o acesso está ligado", "shows whether access is on", connection=False, output=False)
    command("mcp", "inicia o servidor MCP para agentes de IA", "starts the MCP server for AI agents", connection=False, output=False)
    return parser


def _positive(value):
    number = int(value)
    if number < 1:
        raise ValueError(value)
    return number


_positive.__name__ = "int"


def _number(value):
    return text(f"{value:,}".replace(",", "."), f"{value:,}")


def _count_of_rows(value):
    return _number(value) + (text(" linha", " row") if value == 1 else text(" linhas", " rows"))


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
            raise AgentError(text("Passe o SQL ou --file, não os dois.", "Give the SQL or --file, not both."))
        return options.sql
    if options.file:
        path = Path(options.file).expanduser()
        try:
            with path.open("rb") as source:
                data = source.read(MAX_SQL_BYTES + 1)
        except OSError as error:
            raise AgentError(f"{path}: {error.strerror or error}") from None
    elif sys.stdin is None or sys.stdin.isatty():
        raise AgentError(text("Falta o SQL. Passe o texto, --file ou a entrada de outro comando.",
                              "The SQL is missing. Give the text, --file or the input of another command."))
    else:
        data = sys.stdin.buffer.read(MAX_SQL_BYTES + 1)
    if len(data) > MAX_SQL_BYTES:  # A part of a script must never run as if it were all of it.
        raise AgentError(text(f"O SQL passa de {MAX_SQL_BYTES >> 20} MB.", f"The SQL is over {MAX_SQL_BYTES >> 20} MB."))
    return _decoded(data)


def _shown(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)


_READY = frozenset({str, int, float})  # The CSV writer needs nothing else for these.


def _plain(value):
    """A stored text must not command the terminal. Its lines and tabs stay."""
    return _CONTROL_IN_LINES.sub(" ", value.replace("\r\n", "\n"))


# Each of these writes the first rows and returns what writes the next ones.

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

    def more(rows):
        for row in rows:
            write([short(value) for value in row])
    return more


def _write_csv(columns, rows, output):
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(columns)

    def more(rows):
        writer.writerows([value if type(value) in _READY else _shown(value) for value in row] for row in rows)
    more(rows)
    return more


def _write_json(columns, rows, output):
    """One row per line. Whoever calls this closes the list."""
    output.write(f'{{"columns": {json.dumps(columns, ensure_ascii=False)}, "rows": [')
    separator = "\n"

    def more(rows):
        nonlocal separator
        for row in rows:
            output.write(separator + json.dumps(row, ensure_ascii=False))
            separator = ",\n"
    more(rows)
    return more


_WRITERS = {"table": _write_table, "csv": _write_csv, "json": _write_json}


def _write(columns, rows, form, output):
    _WRITERS[form](columns, rows, output)


class _Results:
    """Write the rows as they arrive, so that a long result never has to fit in memory."""

    def __init__(self, form, output, several):
        self.call = AgentCall(self._receive)
        self.failure = None
        self.form, self.output, self.several = form, output, several
        self.current = self._more = None

    def _receive(self, result, rows):
        try:
            if result is self.current:
                self._more(rows)
            else:
                self._start(result, rows)
            self.output.flush()
        except OSError as error:
            # The reader is gone, or the disk is full. The database stops first.
            self.failure = error
            self.call.cancel()

    def _start(self, result, rows):
        if self.current is not None:
            self._end()
            self.output.write(",\n" if self.form == "json" else "\n")
        elif self.several and self.form == "json":
            self.output.write('{"results": [')
        self.current = result
        self._more = _WRITERS[self.form](result["columns"], rows, self.output)

    def _end(self, **rest):
        if self.form == "json":
            counts = {"row_count": self.current["row_count"], "truncated": self.current["truncated"], **rest}
            self.output.write("\n], " + json.dumps(counts, ensure_ascii=False)[1:])

    def finish(self, result=None, error=None):
        """Close the JSON, also after an error in the middle of the rows."""
        if self.form != "json" or error and self.current is None:
            return
        cut = {"truncated": True} if error else {}
        if not self.several:
            self._end(**cut, **({"error": error} if error else {}))
        else:
            if self.current is None:
                self.output.write('{"results": [')
            else:
                self._end(**cut)
            rest = {"error": error, "commands": []} if error else {name: value for name, value in result.items() if name != "results"}
            self.output.write("], " + json.dumps(rest, ensure_ascii=False)[1:])
        self.output.write("\n")


def _run_sql(service, options, form, output):
    several = options.command == "execute"
    results = _Results(form, output, several)
    more = {} if several else {"container": options.container}
    run = service.execute if several else service.query
    try:
        result = run(options.connection, _statement(options), database=options.database, max_rows=options.max_rows,
                     call=results.call, **more)
    except AgentError as error:
        if results.failure:
            raise results.failure from None
        results.finish(error=str(error))
        raise
    results.finish(result)
    output.flush()
    for item in result.get("results", [result]):
        if item["truncated"]:
            shown = _number(item["row_count"])
            _notice(text(f"Mostrando só {shown}. Há mais: aumente --max-rows, filtre ou use datapyn export.",
                         f"Showing only {shown}. There are more: raise --max-rows, filter or use datapyn export."))
    for item in result.get("commands", []):
        _notice(_ran(item))
    if result.get("error"):
        raise AgentError("\n".join(filter(None, (result["error"], result.get("note")))))
    if result.get("note"):
        _notice(result["note"])


def _ran(item):
    if "omitted" in item:
        return f"… (+{_number(item['omitted'])})"
    times = item.get("until", item["statement"]) - item["statement"] + 1
    return (item["command"] + (f" ({_number(times)}×)" if times > 1 else "") + ": "
            + (_count_of_rows(item["rows_affected"]) if "rows_affected" in item else text("concluído", "done")))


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
                      f"Limites por comando: {_number(access['max_rows'])} linhas, {_number(access['timeout_seconds'])} s\n",
                      f"Agent access: on\nReleased connections: {released}\n"
                      f"Limits per statement: {_number(access['max_rows'])} rows, {_number(access['timeout_seconds'])} s\n"))


def run(options, version, output):
    if options.command == "status":
        return _status(version, output)
    # A description has keys and indexes besides its columns, which do not fit in CSV.
    form = getattr(options, "format", None) or (
        "table" if output.isatty() else "json" if options.command == "describe" else "csv")
    service = AgentService(channel="cli")
    try:
        if options.command in {"query", "execute"}:
            return _run_sql(service, options, form, output)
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
        else:
            result = service.export(options.connection, _statement(options), str(Path(options.path).expanduser().absolute()),
                                    database=options.database, container=options.container)
            one = result["row_count"] == 1
            return _notice(text(f"{_count_of_rows(result['row_count'])} {'salva' if one else 'salvas'} em {result['path']}",
                                f"{_count_of_rows(result['row_count'])} saved to {result['path']}"))
        if form == "json":
            output.write(json.dumps(result, ensure_ascii=False, indent=2 if output.isatty() else None) + "\n")
        elif shape is None:
            _describe(result, form, output)
        else:
            _write(*shape, form, output)
        output.flush()
        if result.get("truncated"):
            shown = _number(len(result["tables"]))
            _notice(text(f"Mostrando só {shown}. Há mais: aumente --limit ou use --search.",
                         f"Showing only {shown}. There are more: raise --limit or use --search."))
    finally:
        # Some servers go on with a statement whose client is gone, so give time to stop it.
        service.close(wait=10 if options.command == "execute" else 2)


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
    version, options = os.environ.get("DATAPYN_TAURI_VERSION", "dev"), None
    try:
        options = _parser(version).parse_args(arguments)
        if options.command == "mcp":
            from .agent_mcp import main as serve
            return serve()
        run(options, version, sys.stdout)
        return 0
    except KeyboardInterrupt:
        _notice(text("Interrompido.", "Interrupted.") + (
            text(" Confira o que ficou gravado antes de repetir.", " Check what was saved before running it again.")
            if options and options.command == "execute" else ""))
        return 130
    except (AgentError, OSError, ValueError) as error:
        if isinstance(error, OSError) and error.errno in {errno.EPIPE, errno.EINVAL} and not error.filename:
            # The reader, such as head, already has what it wanted. Windows gives the second code.
            os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
            return 0
        _notice(text("Erro: ", "Error: ") + str(error))
        return 1
