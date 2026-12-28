"""Let one read-only statement through, and run exactly the text that was checked.

Agents write SQL on their own, so this check cannot trust how a server splits
the text. It removes the comments, keeps strings as they are and refuses what
two servers, or two settings of one server, could end in different places: a
string that ends elsewhere would hide a second statement.

PostgreSQL, MySQL, MariaDB and SQLite also run the result in a read-only
session. SQL Server has none: its transaction ends in a rollback, which does
not undo everything. Databricks has neither, so there this is the only barrier.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from .agent_access import text

MAX_SQL = 200_000


class ReadOnlySqlError(ValueError):
    code = "read_only_sql"


@dataclass(frozen=True)
class _Dialect:
    first: tuple                 # words that may start the statement
    quotes: str = "'\""
    escapes: str = ""            # quotes that a backslash may keep open
    brackets: str = ""           # "doubled": ]] is one bracket; "plain": the first ] ends the name
    nested: bool = False         # /* a /* b */ still a comment */
    hash_comments: bool = False
    spaced_dashes: bool = False  # -- only starts a comment before a space
    refused: str = ""            # characters with another meaning outside strings
    words: frozenset = frozenset()
    functions: str = ""


# Statements that change data or the session, wherever the word appears: after
# WITH, after EXPLAIN or, in SQL Server, right after another statement.
_WRITES = frozenset("INSERT UPDATE DELETE MERGE INTO".split())
# These two are also functions: REPLACE(text, ...), TRUNCATE(number, ...).
_CALLABLE_WRITES = frozenset({"REPLACE", "TRUNCATE"})
# SQL Server runs "SELECT 1 DROP TABLE t" as two statements. These words are
# reserved there, so a column with one of these names already needs brackets.
# RECEIVE and the three locks are not reserved, but hardly ever name a column.
_SQLSERVER_WORDS = frozenset("""
    ADD ALTER BACKUP BEGIN CHECKPOINT CLOSE COMMIT CREATE DBCC DEALLOCATE DECLARE DENY DISK DROP DUMP EXEC EXECUTE GOTO
    GRANT IF KILL LINENO LOAD OPEN OPENDATASOURCE OPENQUERY PRINT PROC PROCEDURE RAISERROR READTEXT RECEIVE RECONFIGURE
    RESTORE RETURN REVERT REVOKE ROLLBACK SAVE SET SETUSER SHUTDOWN TABLOCKX TRAN TRANSACTION TRIGGER UPDATETEXT UPDLOCK
    USE WAITFOR WHILE WRITETEXT XLOCK""".split())
_SEQUENCES = r"|nextval|setval"
_DIALECTS = {
    "sqlserver": _Dialect(("SELECT", "WITH"), brackets="doubled", nested=True, refused="{", words=_SQLSERVER_WORDS),
    "postgresql": _Dialect(
        ("SELECT", "WITH", "VALUES", "TABLE", "SHOW", "EXPLAIN"), escapes="'", nested=True, refused="$",
        functions=r"pg_(?:terminate|cancel)_backend|pg_(?:reload_conf|rotate_logfile|promote|notify)"
                  r"|pg_(?:read|file|ls|create|drop|copy|switch|logical|replication|wal_replay|start|stop|backup)_\w+"
                  r"|pg_(?:restore|clear|set|truncate|background)_\w+|pg_buffercache_evict\w*|pg_stat_file"
                  r"|pg_(?:advisory|try_advisory|sync|import|log_backend)\w*|pg_\w*reset\w*"
                  r"|brin_\w*summarize_\w+|gin_clean_pending_list|heap_force_\w+"
                  r"|dblink\w*|lo_\w+|loread|lowrite|set_config|http|http_(?:get|post|put|patch|delete|head)"
                  r"|query_export_to_s3|blob_put|invoke"
                  # These run a text as another query, which nobody checked.
                  r"|(?:query|cursor)_to_xml\w*|ts_stat|ts_rewrite|crosstab\w*|connectby|xpath_table"
                  r"|run_command_on_\w+|master_run_on_worker" + _SEQUENCES),
    "mysql": _Dialect(
        ("SELECT", "WITH", "VALUES", "TABLE", "SHOW", "DESCRIBE", "DESC", "EXPLAIN"), quotes="'\"`", escapes="'\"",
        hash_comments=True, spaced_dashes=True, refused="$",
        functions=r"load_file|get_lock|release_lock|release_all_locks|sys_\w+|benchmark|(?:master|source)_pos_wait"
                  r"|wait_for_executed_gtid_set|(?:group_replication|asynchronous_connection_failover)_\w+"
                  r"|(?:audit_log|keyring|mysql_firewall|service|spider|version_tokens)_\w+|gen_dictionary_\w+" + _SEQUENCES),
    "databricks": _Dialect(
        ("SELECT", "WITH", "VALUES", "TABLE", "SHOW", "DESCRIBE", "DESC", "EXPLAIN"), quotes="'\"`", escapes="'\"",
        nested=True, refused="$",
        functions=r"java_method|reflect|try_reflect|http_request|remote_query|secret|try_secret|identifier"),
    "sqlite": _Dialect(
        # $name(...) and friends are parameters, and may even contain a quote.
        ("SELECT", "WITH", "VALUES", "EXPLAIN"), quotes="'\"`", brackets="plain", refused="$@:#?",
        functions=r"load_extension|readfile|writefile|edit|fts3_tokenizer|zipfile|sqlar_\w+"),
}
_DIALECTS["mariadb"] = _DIALECTS["mysql"]
# These drivers compile or validate a single SELECT on their own.
_DOCUMENTS = frozenset({"elasticsearch", "cosmosdb", "mongodb"})

# ASCII only, on purpose: another character next to a word never hides it.
_WORD = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_$]*")
# SQL Server reads "1DELETE" and "$1DELETE" as a number followed by DELETE.
_NUMBER = re.compile(r"[0-9_]+(?:e[0-9]*)?(?:[lsyfd]|bd)?|0x[0-9a-f_]*|0b[01_]*|0o[0-7_]*", re.IGNORECASE)
_CONSTANT = re.compile(r"['0-9]|N$", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x9f]")
_LOCKING_READ = re.compile(r"\bFOR\s+(?:NO\s+KEY\s+|KEY\s+)?(?:UPDATE|SHARE)\b|\bLOCK\s+IN\s+SHARE\b", re.IGNORECASE)
_SEQUENCE_READ = re.compile(r"\bNEXT\s+VALUE\s+FOR\b", re.IGNORECASE)
_BATCH_SEPARATOR = re.compile(r"^[ \t]*GO[ \t]*\d*[ \t]*$", re.IGNORECASE | re.MULTILINE)


def _refuse(portuguese, english, execute=True):
    """With execute, also say what runs the statements that are refused here."""
    message = text(portuguese, english)
    if execute:
        message += text(" Para rodar qualquer comando, use execute.", " To run any statement, use execute.")
    raise ReadOnlySqlError(message)


def _skip_comment(sql, index, dialect):
    """Return where the comment at index ends, or None when there is no comment."""
    pair, size = sql[index:index + 2], len(sql)
    dashes = pair == "--" and (not dialect.spaced_dashes or index + 2 == size or sql[index + 2] <= " ")
    if dashes or sql[index] == "#" and dialect.hash_comments:
        while index < size and sql[index] not in "\r\n":
            index += 1
        return index
    if pair != "/*":
        return None
    if dialect.hash_comments and re.match(r"/\*M?!", sql[index:index + 4]):
        _refuse("Comentários /*! ... */ são executados pelo servidor. Escreva a consulta sem eles.",
                "The server runs /*! ... */ comments. Write the query without them.")
    depth, index = 1, index + 2
    while index < size:
        pair = sql[index:index + 2]
        if pair == "*/":
            depth, index = depth - 1, index + 2
            if not depth:
                return index
        elif pair == "/*" and dialect.nested:
            depth, index = depth + 1, index + 2
        else:
            index += 1
    _refuse("Há um comentário sem fechar na consulta.", "The query has an unclosed comment.", execute=False)


def _skip_quoted(sql, index, dialect):
    """Return where the string or name at index ends. A doubled quote belongs to it."""
    opening, size = sql[index], len(sql)
    closing = "]" if opening == "[" else opening
    doubled = opening != "[" or dialect.brackets == "doubled"
    index += 1
    slashes = 0
    while index < size:
        char = sql[index]
        if char == closing:
            if slashes % 2 and opening in dialect.escapes:
                # Whether \' ends the string depends on the server settings.
                _refuse("Não use barra invertida antes de aspas. Para pôr aspas em um texto, repita-as: 'd''água'.",
                        "Do not put a backslash before a quote. To write a quote in a string, double it: 'it''s'.")
            if doubled and sql[index + 1:index + 2] == closing:
                index += 1
            else:
                return index + 1
        slashes = slashes + 1 if char == "\\" else 0
        index += 1
    _refuse("Há aspas ou colchetes sem fechar na consulta.", "The query has an unclosed quote or bracket.", execute=False)


def _tokens(sql, dialect):
    """Split into (kind, text). Each comment becomes one space."""
    result, index, size = [], 0, len(sql)
    while index < size:
        char = sql[index]
        end = _skip_comment(sql, index, dialect)
        if end is not None:
            result.append(("space", " "))
        elif char in dialect.quotes or char == "[" and dialect.brackets:
            end = _skip_quoted(sql, index, dialect)
            # "x" names a column or, in some servers, is a text. Read it as a
            # name: that only makes the function check stricter.
            result.append(("text" if char == "'" else "name", sql[index:end]))
        elif char.isspace():
            end = index + 1
            while end < size and sql[end].isspace():
                end += 1
            result.append(("space", sql[index:end]))
        elif match := _WORD.match(sql, index):
            end = match.end()
            result.append(("word", match.group()))
        else:
            end = index + 1
            result.append(("code", char))
        index = end
    return result


def _refuse_word(word):
    _refuse(f"Só consultas de leitura são aceitas, e “{word.upper()}” não é uma. "
            "Se for o nome de uma coluna, coloque entre aspas.",
            f"Only read-only queries are accepted, and “{word.upper()}” is not one. "
            "If it is the name of a column, quote it.")


def _check_words(tokens, dialect):
    functions = re.compile(dialect.functions, re.IGNORECASE) if dialect.functions else None
    for index, (kind, value) in enumerate(tokens):
        if kind not in {"word", "name"}:
            continue
        following = tokens[index + 1][1] if index + 1 < len(tokens) else ""
        name = value if kind == "word" else value[1:-1]
        if following == "(" and functions and functions.fullmatch(name):
            _refuse(f"A função “{name}” não é aceita: ela pode agir fora da consulta.",
                    f"The function “{name}” is not accepted: it can act outside the query.")
        if kind == "name":
            continue
        if value[0] in "0123456789" and not _NUMBER.fullmatch(value):
            _refuse(f"Separe o número da palavra em “{value}”. Se for um nome, coloque entre aspas.",
                    f"Put a space between the number and the word in “{value}”. If it is a name, quote it.")
        word = value.upper()
        if word in _CALLABLE_WRITES and following != "(":
            _refuse_word(word)
        if word == "MERGE" and following.upper() in {"JOIN", "UNION"}:
            continue  # SQL Server join hints.
        if word in _WRITES or word in dialect.words:
            _refuse_word(word)
        before = tokens[index - 1][1].upper() if index else ""
        if word == "CONVERSATION" and before in {"END", "MOVE", "ON"} and _CONSTANT.match(following):
            _refuse_word(word)  # Neither a column nor the alias of a CASE: SQL Server would act on Service Broker.
        if word == "RENAME" and following.upper() in {"OBJECT", "DATABASE"}:
            _refuse_word(word)  # Azure Synapse.
        if word == "OPENROWSET" and [item[1].upper() for item in tokens[index + 1:index + 3]] != ["(", "BULK"]:
            _refuse_word(word)


def _check_start(tokens, dialect):
    first = next((value for _, value in tokens if value != "("), "")
    word = first.upper()
    if word not in dialect.first:
        if word == "USE":
            _refuse("Escolha o banco no parâmetro database em vez de usar USE.",
                    "Choose the database in the database parameter instead of USE.", execute=False)
        accepted = ", ".join(dialect.first)
        _refuse(f"Só consultas de leitura são aceitas. Comece com {accepted}.",
                f"Only read-only queries are accepted. Start with {accepted}.")
    if word != "EXPLAIN" or "DESCRIBE" in dialect.first:
        return
    # EXPLAIN ANALYZE runs the statement, so it must be a query as well.
    depth, options = 0, {"EXPLAIN", "ANALYZE", "VERBOSE", "QUERY", "PLAN"}
    for kind, value in tokens:
        depth += (value == "(") - (value == ")")
        if kind == "word" and not depth and value.upper() not in options:
            if value.upper() not in {"SELECT", "WITH", "VALUES", "TABLE"}:
                _refuse("EXPLAIN só é aceito com uma consulta de leitura.",
                        "EXPLAIN is only accepted with a read-only query.")
            return


def read_only_sql(sql, db_type):
    """Return the text to run, or raise ReadOnlySqlError saying how to fix it."""
    if not isinstance(sql, str) or not sql.strip():
        _refuse("Escreva a consulta SQL.", "Write the SQL query.", execute=False)
    if len(sql) > MAX_SQL:
        _refuse(f"A consulta passa de {MAX_SQL} caracteres.", f"The query has more than {MAX_SQL} characters.")
    if db_type in _DOCUMENTS:
        return sql
    dialect = _DIALECTS.get(db_type)
    if dialect is None:
        _refuse(f"Consultas de agentes não estão disponíveis para {db_type}.",
                f"Agent queries are not available for {db_type}.", execute=False)
    if _CONTROL.search(sql):
        _refuse("A consulta tem caracteres de controle. Remova-os.", "The query has control characters. Remove them.")

    tokens = _tokens(sql, dialect)
    if db_type == "sqlserver":
        plain = "".join(value if kind != "text" and kind != "name" else "'" for kind, value in tokens)
        if _BATCH_SEPARATOR.search(plain):
            _refuse("Envie uma consulta por vez, sem GO.", "Send one query at a time, without GO.")
    while tokens and (tokens[-1][0] == "space" or tokens[-1][1] == ";"):
        tokens.pop()
    while tokens and (tokens[0][0] == "space" or tokens[0][1] == ";"):
        tokens.pop(0)  # ";WITH" is a common habit in SQL Server.
    solid = [token for token in tokens if token[0] != "space"]
    if not solid:
        _refuse("Escreva a consulta SQL.", "Write the SQL query.", execute=False)
    for kind, value in solid:
        if value == ";" and kind == "code":
            _refuse("Envie uma consulta por vez.", "Send one query at a time.")
        if kind in {"code", "word"} and any(char in dialect.refused for char in value):
            symbol = next(char for char in value if char in dialect.refused)
            _refuse(f"O símbolo “{symbol}” não é aceito fora de aspas. Escreva o valor na própria consulta e "
                    "coloque nomes com esse símbolo entre aspas.",
                    f"The symbol “{symbol}” is not accepted outside quotes. Write the value in the query itself and "
                    "quote names that have this symbol.")

    _check_start(solid, dialect)
    _check_words(solid, dialect)
    # Without strings and quoted names, so that their contents never match.
    plain = " ".join(value for kind, value in solid if kind not in {"text", "name"})
    if _LOCKING_READ.search(plain):
        _refuse("Consultas que bloqueiam linhas não são aceitas. Remova FOR UPDATE, FOR SHARE ou LOCK IN SHARE MODE.",
                "Queries that lock rows are not accepted. Remove FOR UPDATE, FOR SHARE or LOCK IN SHARE MODE.")
    if _SEQUENCE_READ.search(plain):
        _refuse("NEXT VALUE FOR avança a sequência, então não é aceito.",
                "NEXT VALUE FOR advances the sequence, so it is not accepted.")
    # U&"\0064blink" is another way to write the name of a refused function.
    if any(left[1].upper() == "U" and middle[1] == "&" and right[0] == "name"
           for left, middle, right in zip(tokens, tokens[1:], tokens[2:])):
        _refuse("Nomes no formato U&\"...\" não são aceitos. Escreva o nome normalmente.",
                "Names written as U&\"...\" are not accepted. Write the plain name.")
    return "".join(value for _, value in tokens)
