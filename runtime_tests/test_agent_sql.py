"""Agents may only read: one statement, checked as it will run."""

import random
import sqlite3

import pytest

from datapyn_runtime.agent_sql import MAX_SQL, ReadOnlySqlError, read_only_sql

SQL = ["sqlserver", "postgresql", "mysql", "mariadb", "databricks", "sqlite"]


@pytest.mark.parametrize("sql, points", [("DELETE FROM t", True), ("SELECT 1; SELECT 2", True), ("SELECT * FROM t FOR UPDATE", True), ("USE erp", False),
                                         ("SELECT 'a", False), ("SELECT 1 /* a", False), ("", False)])
def test_a_refusal_points_to_what_runs_it(sql, points):
    with pytest.raises(ReadOnlySqlError) as caught:
        read_only_sql(sql, "sqlserver")
    assert ("use execute" in str(caught.value)) is points


@pytest.mark.parametrize("db_type", SQL)
@pytest.mark.parametrize("sql", [
    "SELECT 1",
    "select nome, valor from clientes where nome like '%insert into%' order by valor desc",
    "WITH a AS (SELECT 1 AS n) SELECT n FROM a",
    "(SELECT 1) UNION ALL (SELECT 2)",
    "SELECT REPLACE(nome, 'a', 'b') FROM clientes",
    "SELECT 'DROP TABLE x; DELETE FROM y', 'it''s' FROM t",
    'SELECT t."update" FROM t',
    "SELECT ultima_update, insert_date, deleted FROM t",
    "SELECT situação, 'ação; delete' FROM vendas",
    "SELECT 1e5, 1E-3, 2.5, .5, 0xFF, 10L FROM t1 JOIN t2_3 ON 1=1",
])
def test_queries_run_as_written(db_type, sql):
    assert read_only_sql(sql, db_type) == sql


@pytest.mark.parametrize("db_type,sql", [
    ("sqlserver", "SELECT TOP 10 [delete], [a]]b;] FROM dbo.[order] WITH (NOLOCK)"),
    ("sqlserver", "SELECT [a]] FROM t; DELETE FROM t --]"),
    ("sqlserver", "SELECT * FROM #temporaria ORDER BY id OFFSET 5 ROWS FETCH NEXT 5 ROWS ONLY"),
    ("sqlserver", "SELECT a.id FROM a INNER MERGE JOIN b ON a.id = b.id"),
    ("sqlserver", "SELECT CASE WHEN n.id = 1 THEN 'a' END conversation, DATEADD(day, 1, n.data) FROM conversation n"),
    ("sqlserver", "SELECT a.[trigger], a.[receive], a.rename FROM a JOIN conversation ON conversation.id = 1"),
    ("sqlserver", r"SELECT 'C:\pasta\' AS caminho, 'fim' AS b"),
    ("sqlserver", "SELECT * FROM OPENROWSET(BULK 'https://exemplo.test/a.parquet', FORMAT = 'PARQUET') AS linhas"),
    ("postgresql", "SELECT dados->>'nome', tags[1], valor::numeric FROM t WHERE dados ? 'nome'"),
    ("postgresql", "EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM t"),
    ("postgresql", "SHOW server_version"),
    ("postgresql", r"SELECT E'linha\n' || 'fim'"),
    ("postgresql", "SELECT table_to_xml('t', true, false, ''), xmlelement(name a, 1), pg_size_pretty(1024)"),
    ("mysql", "SHOW CREATE TABLE clientes"),
    ("mysql", "DESCRIBE clientes"),
    ("mysql", "SELECT TRUNCATE(valor, 2), 5--3 FROM `delete`"),
    ("mariadb", "EXPLAIN SELECT * FROM t"),
    ("databricks", "DESCRIBE EXTENDED catalogo.vendas.pedidos"),
    ("databricks", "SELECT itens[0], dados:cliente.nome FROM `minha tabela`"),
    ("sqlite", "SELECT name FROM pragma_table_info('clientes')"),
    ("sqlite", "EXPLAIN QUERY PLAN SELECT * FROM t"),
])
def test_each_database_keeps_its_own_syntax(db_type, sql):
    assert read_only_sql(sql, db_type) == sql


@pytest.mark.parametrize("db_type", SQL)
@pytest.mark.parametrize("sql", [
    "INSERT INTO t VALUES (1)", "UPDATE t SET a = 1", "DELETE FROM t", "DROP TABLE t", "CREATE TABLE t (a INT)",
    "ALTER TABLE t ADD b INT", "TRUNCATE TABLE t", "MERGE INTO t USING s ON 1 = 1 WHEN MATCHED THEN DELETE",
    "GRANT SELECT ON t TO x", "CALL limpar()", "EXEC limpar", "SET x = 1", "BEGIN", "COMMIT", "PRAGMA query_only = 0",
    "COPY t TO '/tmp/x'", "ATTACH 'x' AS y", "VACUUM", "USE outro",
    "SELECT 1; DELETE FROM t",
    "SELECT 1; SELECT 2",
    "SELECT * INTO copia FROM t",
    "WITH a AS (SELECT 1) DELETE FROM t",
    "WITH a AS (DELETE FROM t RETURNING *) SELECT * FROM a",
    "WITH a AS (SELECT 1) REPLACE INTO t SELECT 1",
    "EXPLAIN ANALYZE DELETE FROM t",
    "SELECT * FROM t FOR UPDATE",
    "SELECT 1 /* a */; /* b */ DROP TABLE t",
    "SELECT 1 -- a\n; DROP TABLE t",
    "SELECT 'aberta", "SELECT 1 /* aberto", 'SELECT "aberta', "SELECT 1\x00", "SELECT 1 --\x7f'\n; DELETE FROM t -- '",
    "", "   ", "-- só comentário", ";",
])
def test_anything_else_is_refused(db_type, sql):
    with pytest.raises(ReadOnlySqlError):
        read_only_sql(sql, db_type)


@pytest.mark.parametrize("sql", [
    "SELECT 1 DELETE FROM t", "SELECT 1 DROP TABLE t", "SELECT 1 EXEC sp_who",
    "SELECT 1DELETE FROM t", "SELECT 1.DELETE FROM t", "SELECT 1.5DELETE FROM t", "SELECT 1e5DELETE FROM t",
    "SELECT 1EDELETE FROM t", "SELECT 0xINSERT INTO t SELECT 1", "SELECT $1DELETE FROM t", "SELECT £1DELETE FROM t",
    "SELECT [a]DELETE FROM t", "SELECT 'a'DELETE FROM t", "SELECT 1 a INTO#copia FROM t",
    "SELECT 1\nGO\nSELECT 2", "SELECT 1 SHUTDOWN", "SELECT 1 {call sp_who}", "SELECT 1 WAITFOR DELAY '01:00'",
    "SELECT * FROM OPENQUERY(servidor, 'DELETE FROM t')", "SELECT * FROM OPENROWSET('x', 'y', 'DELETE FROM t')",
    "SELECT NEXT VALUE FOR dbo.sequencia", "SELECT * FROM t WITH (TABLOCKX)", "SELECT 1 DECLARE @x INT",
    "SELECT 1 ADD SENSITIVITY CLASSIFICATION TO dbo.t.a WITH (LABEL = 'x')",
    "SELECT 1 END CONVERSATION '0f8fad5b-d9cb-469f-a165-70867728950e'", "SELECT 1 END CONVERSATION N'x'",
    "SELECT 1 END CONVERSATION 0x00",
    # Most servers ask for a semicolon before these. The check does not count on that.
    "SELECT 1 a DISABLE TRIGGER ALL ON DATABASE", "SELECT 1 a ENABLE TRIGGER x ON t", "SELECT 1 a RECEIVE TOP (1) * FROM fila",
    "SELECT 1 a MOVE CONVERSATION '0f8fad5b' TO '0f8fad5c'", "SELECT 1 a SEND ON CONVERSATION N'0f8fad5b' ('x')",
    "SELECT 1 a RENAME OBJECT dbo.t TO u",
])
def test_sqlserver_needs_no_semicolon_to_start_another_statement(sql):
    with pytest.raises(ReadOnlySqlError):
        read_only_sql(sql, "sqlserver")


@pytest.mark.parametrize("db_type,sql", [
    # Each server, or setting, ends these strings in a different place.
    ("postgresql", r"SELECT '\'; DELETE FROM t; --'"),
    ("postgresql", r"SELECT E'\'; DELETE FROM t; --'"),
    ("postgresql", "SELECT E'a'\n'\\' || ' ; DELETE FROM t; -- '"),
    ("mysql", r"SELECT '\'; DELETE FROM t; -- '"),
    ("mysql", r'SELECT "\"; DELETE FROM t; -- "'),
    ("databricks", r"SELECT r'\', '; DELETE FROM t --'"),
    # A dollar opens a string, or belongs to the name before it.
    ("postgresql", "SELECT $$a$$"), ("postgresql", "SELECT a$$ FROM t; DELETE FROM t; --$$"),
    ("mysql", "SELECT $$'$$; DELETE FROM t; -- '"), ("databricks", "SELECT $$a$$"),
    # A comment for one server is code for another.
    ("mysql", "SELECT 1 a#' \n ; DELETE FROM t -- '"), ("mysql", "SELECT 1 /*!50000 ; DELETE FROM t */"),
    ("mariadb", "SELECT 1 /*M! INTO OUTFILE '/tmp/x' */"),
    # ]] is one bracket for SQL Server, and the end of the name for SQLite.
    ("sqlite", "SELECT [a]] FROM t; DELETE FROM t --]"),
    # A SQLite parameter may contain a quote.
    ("sqlite", "SELECT $a(') ; DELETE FROM t; --'"), ("sqlite", "SELECT :nome"),
])
def test_ambiguous_text_is_refused(db_type, sql):
    with pytest.raises(ReadOnlySqlError):
        read_only_sql(sql, db_type)


@pytest.mark.parametrize("db_type,name", [
    ("postgresql", "pg_terminate_backend"), ("postgresql", '"pg_terminate_backend"'), ("postgresql", "pg_catalog.lo_export"),
    ("postgresql", "dblink_exec"), ("postgresql", "pg_read_file"), ("postgresql", 'U&"\\0064blink"'),
    ("postgresql", "set_config"), ("postgresql", "pg_stat_reset"), ("postgresql", "pg_stat_statements_reset"),
    ("postgresql", "query_to_xml"), ("postgresql", '"query_to_xml_and_xmlschema"'), ("postgresql", "cursor_to_xml"),
    ("postgresql", "ts_stat"), ("postgresql", "public.crosstab"), ("postgresql", "run_command_on_workers"),
    ("postgresql", "pg_background_launch"), ("postgresql", "pg_restore_relation_stats"), ("postgresql", "heap_force_kill"),
    ("postgresql", "brin_summarize_new_values"), ("postgresql", "pg_buffercache_evict_all"),
    ("mysql", "group_replication_set_as_primary"), ("mariadb", "spider_direct_sql"), ("mysql", "LOAD_FILE"), ("mysql", "get_lock"), ("mariadb", "nextval"),
    ("databricks", "java_method"), ("databricks", "`reflect`"), ("databricks", "secret"),
    ("sqlite", "load_extension"),
])
def test_functions_that_act_outside_the_query_are_refused(db_type, name):
    with pytest.raises(ReadOnlySqlError):
        read_only_sql(f"SELECT {name} ('x')", db_type)
    # The same word is an ordinary column when nothing calls it.
    if name.isidentifier():
        assert read_only_sql(f"SELECT {name} FROM t", db_type)


@pytest.mark.parametrize("db_type,sql,expected", [
    ("sqlserver", ";WITH a AS (SELECT 1 n) SELECT n FROM a;", "WITH a AS (SELECT 1 n) SELECT n FROM a"),
    ("sqlserver", "SELECT 1 /* a /* b */ c */ + 2 -- fim", "SELECT 1   + 2"),
    ("postgresql", "-- lista\nSELECT/**/1 ; ; ", "SELECT 1"),
    ("mysql", "SELECT 1 # resto\n+ 2 -- fim", "SELECT 1  \n+ 2"),
    ("mysql", "SELECT 1 /* a /* b */ + 2", "SELECT 1   + 2"),
    ("sqlite", "SELECT '--', '/*', \"#\" -- fim", "SELECT '--', '/*', \"#\""),
])
def test_comments_never_reach_the_server(db_type, sql, expected):
    assert read_only_sql(sql, db_type) == expected


def test_messages_say_how_to_fix_the_query():
    with pytest.raises(ReadOnlySqlError, match="parâmetro database"):
        read_only_sql("USE vendas", "sqlserver")
    with pytest.raises(ReadOnlySqlError, match="“UPDATE”.*entre aspas"):
        read_only_sql("SELECT update FROM t", "postgresql")
    with pytest.raises(ReadOnlySqlError, match="Comece com SELECT, WITH"):
        read_only_sql("EXEC sp_help", "sqlserver")
    with pytest.raises(ReadOnlySqlError, match="não estão disponíveis"):
        read_only_sql("SELECT 1", "oracle")
    with pytest.raises(ReadOnlySqlError, match="caracteres"):
        read_only_sql("SELECT " + "1" * MAX_SQL, "sqlite")


def test_random_text_never_changes_a_sqlite_database():
    """What the check accepts is run without the read-only session that normally backs it."""
    pieces = ["SELECT", "WITH a AS (SELECT 1)", "DELETE FROM t", "INSERT INTO t VALUES (9)", "DROP TABLE t", "FROM t", "1",
              "n", ",", ";", "'", "''", '"', "`", "[", "]", "--", "/*", "*/", "\n", " ", "(", ")", "\\", "#", "$a(", ":a",
              "UNION", "REPLACE", "x'00'", "é", "\u00a0", "VALUES (1)", "EXPLAIN"]
    generator, accepted = random.Random(20261223), 0
    connection = sqlite3.connect(":memory:", isolation_level=None)
    connection.execute("CREATE TABLE t (n)")
    connection.execute("INSERT INTO t VALUES (1)")
    before = connection.total_changes
    for _ in range(60_000):
        text = "SELECT 1 " + " ".join(generator.choices(pieces, k=generator.randint(1, 9)))
        if generator.random() < .5:
            text = text.replace(" ", "")
            text = "SELECT 1 " + text[7:]
        try:
            checked = read_only_sql(text, "sqlite")
        except ReadOnlySqlError:
            continue
        accepted += 1
        try:
            connection.execute(checked).fetchall()
        except sqlite3.Warning as error:  # "You can only execute one statement at a time."
            pytest.fail(f"{error}: {text!r}")
        except sqlite3.Error:
            pass
    assert accepted > 1_000
    assert connection.total_changes == before
    assert connection.execute("SELECT n FROM t").fetchall() == [(1,)]
