"""Database adapters. Existing production drivers are reused without Qt."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
from collections import OrderedDict
from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json
import re
import time


class PendingTransactionError(ConnectionError):
    code = "transaction_pending"

    def __init__(self):
        super().__init__("Há uma transação pendente neste bloco. Mantenha transações automáticas desativadas e execute COMMIT ou ROLLBACK antes de trocar o modo/conexão.")


class ConnectionUnavailableError(ConnectionError):
    """Nothing was open yet, so nothing was interrupted. The cause has the driver's reason."""
    code = "connection_unavailable"

    def __init__(self, message, *, retryable):
        super().__init__(message)
        self.details = {"retryable": retryable}


def _unanswered(config):
    """Say where the connection was going, as the person wrote it."""
    from .database_capabilities import DOCUMENT_DATABASES
    kind, port = str(config.get("db_type", "")).lower(), None
    if kind == "mongodb" or kind == "cosmosdb" and config.get("cosmos_api") == "mongodb":
        server = re.split(r"[/?]", str(config.get("mongodb_uri") or "").partition("://")[2])[0]
    elif kind in DOCUMENT_DATABASES:
        server = str(config.get("endpoint") or "")
    else:
        server = str(config.get("host") or "").strip() or "localhost"
        # LocalDB has no port, and the driver ignores the one of the form.
        port = None if "(localdb)" in server.lower() else config.get("port")
    if port:
        return f"O servidor {server} não atendeu na porta {port}. Confira se o serviço está no ar e verifique o endereço, a porta e a rede."
    return f"O servidor {server} não atendeu. Confira se o serviço está no ar e verifique o endereço e a rede."


def pending_transaction(connector):
    """Uncertain manual sessions are retained, never assumed safe to discard."""
    check = getattr(connector, "has_pending_transaction", None)
    if callable(check):
        try:
            return bool(check())
        except Exception:
            return True
    return getattr(connector, "automatic_transactions", True) is False


def context_mode_changed(params, connector):
    from .transaction_settings import context_automatic_transactions
    return context_automatic_transactions(params) != getattr(connector, "automatic_transactions", True)


class SQLiteConnector:
    """Small offline connector for the migration pilot and deterministic tests."""

    def __init__(self, database: str, automatic_transactions=True, memory_location=None):
        import sqlalchemy
        from sqlalchemy.pool import StaticPool

        if not isinstance(automatic_transactions, bool):
            raise ValueError("automatic_transactions must be a boolean")
        self.automatic_transactions = automatic_transactions
        self.database = database
        if database == ":memory:" and (memory_location or not automatic_transactions):
            import uuid
            location = memory_location or f"file:datapyn-{uuid.uuid4().hex}?mode=memory&cache=shared"
            factory = lambda: sqlite3.connect(location, uri=True, isolation_level="" if automatic_transactions else None)
        else:
            factory = lambda: sqlite3.connect(database, isolation_level="" if automatic_transactions else None)
        self.connection = factory()
        # A real SQLAlchemy engine keeps pd.read_sql(..., db_engine) compatible.
        self.engine = sqlalchemy.create_engine(
            "sqlite://", creator=(lambda: self.connection) if automatic_transactions else factory, poolclass=StaticPool
        )
        # Internal borrowed connections need an initialized dialect, just like
        # the production driver's metadata engine. This precedes user SQL.
        with self.engine.connect():
            pass
        self.db_type = "sqlite"
        self.connection_params = {"database": database, "host": "", "port": 0, "username": ""}
        self._last_command_results = []
        self.command_result_callback = None
        self.result_reader = None  # As in DatabaseConnector.

    def get_last_command_results(self):
        return [dict(result) for result in self._last_command_results]

    def _record_command_result(self, statement, statement_index, rows_affected):
        from .sql_commands import command_label, command_result

        result = command_result({"statement_index": statement_index,
                                 "command": command_label(statement), "rows_affected": rows_affected})
        self._last_command_results.append(result)
        if callable(self.command_result_callback):
            try:
                self.command_result_callback(dict(result))
            except Exception:
                # Feedback observers cannot change the query transaction.
                pass

    def get_transaction_state(self):
        pending = self.connection.in_transaction
        return {"automatic_transactions": self.automatic_transactions, "pending": pending,
                "state": "active" if pending else "idle"}

    def has_pending_transaction(self):
        return self.connection.in_transaction

    @contextmanager
    def table_export_connection(self):
        if self.automatic_transactions:
            with self.engine.begin() as connection:
                yield connection
        else:
            from src.database.transaction_scope import borrowed_sqlalchemy_connection
            with borrowed_sqlalchemy_connection(self.engine, self.connection) as connection:
                yield connection

    def execute_query(self, query: str, parameters=None, *, automatic_transactions=None):
        import pandas as pd
        from .sql_commands import command_label
        from .sql_context import sql_code_mask

        self._last_command_results = []
        if automatic_transactions is not None:
            if not isinstance(automatic_transactions, bool):
                raise ValueError("automatic_transactions must be a boolean")
            if automatic_transactions != self.automatic_transactions:
                raise ValueError("The execution transaction mode differs from its connection")

        if isinstance(parameters, list):
            from src.utils.sql_parameter_service import prepare_generic_sql
            prepared = prepare_generic_sql(query, parameters)
            query, parameters = prepared.query, prepared.params

        statements = []
        buffer = ""
        # complete_statement handles semicolons in SQL strings and comments.
        for char in query:
            buffer += char
            if char == ";" and sqlite3.complete_statement(buffer):
                statements.append(buffer)
                buffer = ""
        if buffer.strip():
            statements.append(buffer)
        statements = [statement for statement in statements if sql_code_mask(statement, "sqlite", identifiers=True).strip(" ;\r\n\t")]
        results = []
        try:
            for statement_index, statement in enumerate(statements, start=1):
                cursor = self.connection.execute(statement, parameters or {})
                try:
                    if cursor.description:
                        columns = [c[0] for c in cursor.description]
                        results.append(self.result_reader(cursor, columns) if self.result_reader
                                       else pd.DataFrame.from_records(cursor.fetchall(), columns=columns))
                    # RETURNING remains tabular and also reports DML completion.
                    if not cursor.description or command_label(statement) in {"INSERT", "UPDATE", "DELETE", "REPLACE"}:
                        self._record_command_result(statement, statement_index, cursor.rowcount)
                finally:
                    cursor.close()
            if self.automatic_transactions:
                self.connection.commit()
        except BaseException:
            if self.automatic_transactions:
                self.connection.rollback()
            raise
        if not results:
            frame = pd.DataFrame({"Result": ["Command(s) executed successfully."]})
            frame.attrs["datapyn_command_result"] = True
            frame.attrs["datapyn_command_results"] = self.get_last_command_results()
            return frame
        results[0].attrs["datapyn_command_results"] = self.get_last_command_results()
        return results[0] if len(results) == 1 else results

    def schema(self):
        tables = []
        namespaces = [("main", "sqlite_master")]
        if not self.automatic_transactions:
            namespaces.append(("temp", "sqlite_temp_master"))
        for schema_name, catalog in namespaces:
            for name, kind in self.connection.execute(
                f"SELECT name, type FROM {catalog} WHERE type IN ('table','view') ORDER BY name LIMIT 1000"
            ):
                escaped = name.replace('"', '""')
                columns = [
                    {"name": row[1], "dtype": row[2] or "unknown", "nullable": not bool(row[3])}
                    for row in self.connection.execute(f'PRAGMA {schema_name}.table_info("{escaped}")')
                ]
                tables.append({"name": name, "schema": schema_name, "kind": kind, "columns": columns})
        return {"db_type": "sqlite", "database": self.database, "schemas": [name for name, _ in namespaces], "tables": tables}

    def disconnect(self):
        self.engine.dispose()
        self.connection.close()


def current_tunnel_config(config):
    """Resolve persisted references again in kernels; cached drafts are never authoritative."""
    if not config.get("ssh_tunnel_id"):
        if "ssh_tunnel_id" in config:
            config = dict(config)
            config.pop("ssh", None)
        return config
    from .connection_catalog import ConnectionCatalog
    from .ssh_tunnel import SshTunnelError
    path = config.get("_ssh_catalog_path")
    if not path:
        raise SshTunnelError("O cadastro do túnel SSH não foi resolvido. Reconecte esta aba.", code="ssh_tunnel_missing")
    return ConnectionCatalog(path).resolve_ssh(config)


def connect(config: dict):
    config = current_tunnel_config(config)
    try:
        return _open(config)
    except Exception as error:
        from src.database.connection_recovery import ConnectionLostError, classify_connection_error, server_unreachable
        db_type = config.get("db_type", "")
        # The tunnel has its own messages, about the SSH server or beyond it.
        if str(getattr(error, "code", "")).startswith("ssh_") or not server_unreachable(error, db_type):
            raise
        reason = error.__cause__ if isinstance(error, ConnectionLostError) else error
        raise ConnectionUnavailableError(_unanswered(config), retryable=classify_connection_error(error, db_type)) from reason


def _open(config):
    os.environ.setdefault("DATAPYN_SHARED_PARAMETER_DELIMITER", "{{name}}")
    db_type = str(config.get("db_type", "")).lower()
    from .database_capabilities import DOCUMENT_DATABASES
    if db_type in DOCUMENT_DATABASES:
        from .document_connector import connect_document
        return connect_document(config)
    if db_type == "databricks" and config.get("databricks_auth_mode") == "oauth":
        config = {**config, "password": ""}
    if db_type == "sqlite":
        if (config.get("ssh") or {}).get("enabled"):
            from .ssh_tunnel import SshTunnelError
            raise SshTunnelError("SQLite cannot use an SSH tunnel", code="ssh_database_unsupported")
        return SQLiteConnector(str(config.get("database") or ":memory:"), config.get("automatic_transactions", True),
                               config.get("_sqlite_memory_location"))

    from src.database.database_connector import DatabaseConnector

    if db_type not in DatabaseConnector.SUPPORTED_DATABASES:
        raise ValueError(f"Unsupported database type: {db_type}")
    connector = DatabaseConnector()
    options = dict(config)
    for key in ("db_type", "host", "port", "database", "username", "password", "workspace_path", "name", "group", "color", "created_at", "last_used", "favorite", "order", "save_password", "databricks_auth_mode"):
        options.pop(key, None)
    options.pop("_execution_scope_id", None)
    try:
        connected = connector.connect(
            db_type=db_type,
            host=str(config.get("host", "")),
            port=int(config.get("port", 0)),
            database=str(config.get("database", "")),
            username=str(config.get("username", "")),
            password=str(config.get("password", "")),
            **options,
        )
        if not connected or not connector.is_connected():
            raise ConnectionError("Database connection could not be established")
        if db_type == "sqlserver" and config.get("schema"):
            # SQL Server's reused driver does not retain a selected metadata
            # schema. Keep this editor focus without altering the login/user.
            connector.connection_params["schema"] = str(config["schema"])
        return connector
    except BaseException:
        try:
            connector.disconnect()
        except Exception:
            # Cleanup cannot hide the original SSH identity/authentication error.
            pass
        raise


def schema(connector):
    if connector is None:
        raise ConnectionError("Connect this session to a database first")
    if isinstance(connector, SQLiteConnector):
        return connector.schema()
    from .database_capabilities import DOCUMENT_DATABASES
    if connector.db_type in DOCUMENT_DATABASES:
        from .document_explorer import DocumentExplorer
        snapshot = DocumentExplorer(connector).completion_schema()
        return {**snapshot, "tables": [{**table, "columns": snapshot["columns"].get(table["key"], [])}
                                        for table in snapshot["tables"]]}
    from .explorer import ObjectExplorer

    tables = []
    with ObjectExplorer(connector)._inspector() as inspector:
        schemas = inspector.get_schema_names()
        for schema_name in schemas[:100]:
            if schema_name in {"information_schema", "pg_catalog"}:
                continue
            for name in inspector.get_table_names(schema=schema_name):
                columns = [
                    {"name": column["name"], "dtype": str(column["type"]), "nullable": bool(column.get("nullable", True))}
                    for column in inspector.get_columns(name, schema=schema_name)
                ]
                tables.append({"name": name, "schema": schema_name, "kind": "table", "columns": columns})
                if len(tables) >= 1000:
                    break
            if len(tables) >= 1000:
                break
    if getattr(connector, "automatic_transactions", True) is False:
        for name, temporary in getattr(connector, "_datapyn_temporary_tables", {}).items():
            schema_name = temporary.get("schema", "")
            tables = [table for table in tables if (table["name"], table["schema"]) != (name, schema_name)]
            columns = [{"name": column["name"], "dtype": str(column.get("dtype") or column.get("type") or "unknown"),
                        "nullable": bool(column.get("nullable", True))} for column in temporary.get("columns", [])]
            tables.append({"name": name, "schema": schema_name, "kind": "table", "columns": columns})
    return {"db_type": connector.db_type, "database": connector.connection_params.get("database", ""), "schemas": schemas, "tables": tables}


class ConnectorPool:
    """Session-local engines keyed by profile and database/schema context."""

    def __init__(self, idle_timeout=300):
        import uuid
        self.items = OrderedDict()
        self.explorers = {}
        self.active_key = None
        self.default_config = None
        self.default_id = None
        self.default_active_key = None
        self.last_used = {}
        self.idle_timeout = idle_timeout
        self.configs = {}
        self.block_affinity = {}
        self.namespace_settings = OrderedDict()
        self._ssh_catalog_signature = None
        self._ssh_configs = OrderedDict()
        self._sqlite_memory_prefix = f"file:datapyn-{uuid.uuid4().hex}"
        self.on_recovery = None
        self.last_recovery = None
        self._recovery_cooldowns = {}
        self._blocked_recoveries = {}

    @staticmethod
    def _transaction_snapshot(connector):
        """Publish the replacement's state, never the dead socket's old status."""
        getter = getattr(connector, "get_transaction_state", None)
        if not callable(getter):
            return None
        try:
            value = getter()
        except Exception:
            return None
        if not isinstance(value, dict):
            return None
        fields = {"automatic_transactions", "pending", "state", "transaction_count", "xact_state"}
        return {field: item for field, item in value.items() if field in fields}

    @staticmethod
    def recovery_state(connector, config):
        """Read local transport flags; this method never submits SQL."""
        state = getattr(connector, "get_connection_recovery_state", None)
        if callable(state):
            value = state()
            if isinstance(value, dict) and value.get("required"):
                return value
        if getattr(connector, "_manual_connection_lost", False):
            return {"required": True, "acknowledgement_required": True, "session_state_lost": True}
        connected = getattr(connector, "is_connected", None)
        if (ConnectorPool._ssh_connection_expired(connector, config)
                or callable(connected) and not connected()):
            return {"required": True, "acknowledgement_required": pending_transaction(connector), "session_state_lost": True}
        if isinstance(connector, SQLiteConnector):
            try:
                connector.connection.in_transaction
            except sqlite3.ProgrammingError as error:
                if "closed" in str(error).lower():
                    return {"required": True, "acknowledgement_required": connector.database == ":memory:" or not connector.automatic_transactions,
                            "session_state_lost": True}
                raise
        return None

    def _recovery_event(self, outcome, params):
        self.last_recovery = dict(outcome)
        if callable(self.on_recovery):
            self.on_recovery(dict(outcome), dict(params))

    def _affected_blocks(self, key, params):
        return sorted({block for block, owned in self.block_affinity.items() if owned == key}
                      | ({str(params["block_id"])} if params.get("block_id") else set()))

    @staticmethod
    def _connect_initial(config):
        from src.database.connection_recovery import classify_connection_error
        for attempt in range(2):
            try:
                return connect(config)
            except Exception as error:
                if not classify_connection_error(error, config.get("db_type", "")):
                    raise
                if attempt:
                    if isinstance(error, ConnectionUnavailableError):
                        raise
                    # The SSH tunnel fell while the connection was being opened.
                    raise ConnectionUnavailableError(str(error), retryable=True) from error
                time.sleep(0.2)

    def _recover_key(self, key, params, *, acknowledge=False, force=False):
        """Replace only a dead lane, never replay the job that detected it."""
        import uuid
        from .connection_catalog import SECRET_KEYS
        started = time.perf_counter()
        from src.database.connection_recovery import ConnectionLostError, classify_connection_error
        previous = self.items[key]
        config = dict(self.configs[key])
        fresh = params.get("_connection_config") or params.get("config")
        if isinstance(fresh, dict) and database_credential_identity(fresh) == database_credential_identity(config):
            for field in SECRET_KEYS:
                if field in fresh:
                    config[field] = fresh[field]
        state = self.recovery_state(previous, config) or {"required": True, "session_state_lost": True,
                                                       "acknowledgement_required": pending_transaction(previous)}
        memory = isinstance(previous, SQLiteConnector) and previous.database == ":memory:"
        requires_ack = state.get("acknowledgement_required") is True or memory or bool(getattr(previous, "has_temporary_tables", False))
        outcome = {"recovery_id": uuid.uuid4().hex, "phase": "recovering", "attempt": 0, "max_attempts": 2,
                   "acknowledgement_required": requires_ack, "session_state_lost": True, "duration_ms": 0,
                   "affected_block_ids": self._affected_blocks(key, params)}
        if requires_ack and not acknowledge:
            outcome.update(phase="blocked", error="A conexão foi interrompida. Confirme a abertura de uma nova conexão; transações e objetos temporários anteriores não podem ser recuperados.")
            # Metadata refreshes must not replace the confirmation the user is
            # reading. This is the same lost physical session until replaced.
            previous_outcome = self._blocked_recoveries.get(key)
            if previous_outcome is not None:
                outcome["recovery_id"] = previous_outcome["recovery_id"]
            self._blocked_recoveries[key] = dict(outcome)
            self._recovery_event(outcome, params)
            raise ConnectionLostError(outcome["error"], acknowledgement_required=True, submitted=bool(state.get("submitted")))
        cooldown = self._recovery_cooldowns.get(key)
        if not force and cooldown and time.monotonic() < cooldown[0]:
            self.last_recovery = dict(cooldown[1])
            raise ConnectionLostError(cooldown[1]["error"], acknowledgement_required=requires_ack, submitted=False)
        # A successful transport is published atomically; failed authentication
        # leaves the old lane and its target available to the explicit retry.
        for attempt in range(1, 3):
            outcome.update(attempt=attempt)
            self._recovery_event(outcome, params)
            try:
                replacement = connect(self._current_tunnel_config(config))
                break
            except Exception as error:
                if attempt < 2 and classify_connection_error(error, config.get("db_type", "")):
                    time.sleep(0.2)
                    continue
                from .errors import error_summary, format_error
                info = format_error(error)
                # Its title also says that it was not possible to connect.
                reason = info["message"] if isinstance(error, ConnectionUnavailableError) else error_summary(info)
                outcome.update(phase="error", error=f"Não foi possível reconectar: {reason}",
                               duration_ms=round((time.perf_counter() - started) * 1000, 3))
                self._recovery_cooldowns[key] = (time.monotonic() + 3, dict(outcome))
                self._recovery_event(outcome, params)
                if str(getattr(error, "code", "")).startswith("ssh_"):
                    raise
                raise ConnectionLostError(outcome["error"], acknowledgement_required=requires_ack, submitted=False) from error
        new_key = (*self._key(key[0], config), *key[2:])
        if new_key != key and new_key in self.items:
            new_key = (*new_key[:2], str(time.monotonic_ns()))
        self.items.pop(key)
        self.configs.pop(key, None)
        self.last_used.pop(key, None)
        self.items[new_key] = replacement
        self.configs[new_key] = config
        self.explorers.pop(key, None)
        self.last_used[new_key] = time.monotonic()
        self.block_affinity = {block: new_key if owned == key else owned for block, owned in self.block_affinity.items()}
        if self.active_key == key:
            self.active_key = new_key
        if self.default_active_key == key:
            self.default_active_key = new_key
            if self.default_config is not None:
                self.default_config.update({field: config[field] for field in SECRET_KEYS if field in config})
        self._recovery_cooldowns.pop(key, None)
        self._blocked_recoveries.pop(key, None)
        try:
            previous.disconnect()
        except Exception:
            pass
        outcome.update(phase="ready", acknowledgement_required=False,
                       state_loss_acknowledged=requires_ack and acknowledge,
                       duration_ms=round((time.perf_counter() - started) * 1000, 3))
        transaction_state = self._transaction_snapshot(replacement)
        if transaction_state is not None:
            outcome["transaction_state"] = transaction_state
        self._recovery_event(outcome, params)
        return replacement

    def recover(self, params):
        """Explicit recovery returns a structured outcome even when blocked."""
        from src.database.connection_recovery import ConnectionLostError
        block = str(params.get("block_id") or "")
        key = self.block_affinity.get(block)
        identifier = params.get("connection_id")
        def matches(candidate):
            from .document_explorer import explorer_for
            item = self.items[candidate]
            current = explorer_for(item).context()
            return not ((identifier is not None and candidate[0] != identifier)
                        or (params.get("database") is not None and str(params["database"]) != current["database"])
                        or (params.get("schema") is not None and str(params["schema"]) != current["schema"])
                        or (params.get("container") is not None and str(params["container"]) != current.get("container", ""))
                        or context_mode_changed(params, item))
        if key in self.items and not matches(key):
            return {"recovery_id": __import__("uuid").uuid4().hex, "phase": "error", "acknowledgement_required": False,
                    "session_state_lost": False, "error": "O contexto deste bloco mudou. Revise a conexão atual antes de tentar novamente."}
        if key not in self.items:
            candidates = dict.fromkeys([self.default_active_key, self.active_key, *self.items])
            key = next((candidate for candidate in candidates if candidate in self.items and matches(candidate)
                        and (getattr(self.items[candidate], "automatic_transactions", True)
                             or self.configs[candidate].get("_execution_scope_id") == (block or "__metadata__"))), None)
        if key not in self.items:
            owned = {**params, **({"_execution_scope_id": block} if block else {})}
            self.activate(owned, default=params.get("scope_inherited") is True)
            outcome = {"recovery_id": __import__("uuid").uuid4().hex, "phase": "ready", "acknowledgement_required": False, "session_state_lost": False}
            transaction_state = self._transaction_snapshot(self.active)
            if transaction_state is not None:
                outcome["transaction_state"] = transaction_state
            return outcome
        state = self.recovery_state(self.items[key], self.configs[key])
        if state is None:
            validator = getattr(self.items[key], "validate_connection_for_execution", None)
            if callable(validator):
                try:
                    validator()
                except ConnectionLostError:
                    state = self.recovery_state(self.items[key], self.configs[key])
        if state is None:
            self.active_key = key
            outcome = {"recovery_id": __import__("uuid").uuid4().hex, "phase": "ready", "acknowledgement_required": False,
                       "session_state_lost": False, "affected_block_ids": self._affected_blocks(key, params)}
            transaction_state = self._transaction_snapshot(self.active)
            if transaction_state is not None:
                outcome["transaction_state"] = transaction_state
            return outcome
        try:
            replacement = self._recover_key(key, params, acknowledge=params.get("acknowledge_state_loss") is True, force=True)
        except Exception:
            return dict(self.last_recovery)
        self.active_key = next(candidate for candidate, item in self.items.items() if item is replacement)
        return dict(self.last_recovery)

    def _current_tunnel_config(self, config):
        """An atomic catalog revision invalidates the small, kernel-local secret cache."""
        identifier = config.get("ssh_tunnel_id")
        path = config.get("_ssh_catalog_path")
        if not identifier or not path:
            return current_tunnel_config(config)
        try:
            stat = Path(path).stat()
            signature = (str(path), stat.st_ino, stat.st_mtime_ns, stat.st_size)
        except OSError:
            signature = None
        if signature is None or signature != self._ssh_catalog_signature:
            self._ssh_configs.clear()
            self._ssh_catalog_signature = signature
        if identifier not in self._ssh_configs:
            resolved = current_tunnel_config(config)
            self._ssh_configs[identifier] = deepcopy(resolved["ssh"])
            while len(self._ssh_configs) > 8:
                self._ssh_configs.popitem(last=False)
            return resolved
        self._ssh_configs.move_to_end(identifier)
        return {**config, "ssh": deepcopy(self._ssh_configs[identifier])}

    @staticmethod
    def _normalized_config(config):
        config = dict(config)
        engine = str(config.get("db_type") or "").lower()
        from .database_capabilities import DOCUMENT_DATABASES
        if engine in DOCUMENT_DATABASES:
            config["schema"] = ""
            if engine != "cosmosdb" or config.get("cosmos_api", "nosql") == "mongodb":
                config.pop("container", None)
        explicit_schema = "schema" in config and config["schema"] is not None
        schema = config.get("schema") if explicit_schema else config.get("postgresql_schema") or config.get("databricks_schema")
        if engine in {"mysql", "mariadb"}:
            schema = schema if explicit_schema else config.get("database") or ""
        elif engine == "postgresql":
            schema = schema if explicit_schema else schema or "public"
        elif engine == "databricks":
            schema = schema or "default"
        for field in ("postgresql_schema", "databricks_schema", "databricks_catalog", "postgresql_search_path"):
            config.pop(field, None)
        config["schema"] = str(schema or "")
        return config

    @classmethod
    def _key(cls, identifier, config):
        normalized = cls._normalized_config(config)
        return (identifier or "transient", hashlib.sha256(json.dumps(normalized, sort_keys=True, default=str).encode()).hexdigest())

    def _forget(self, key):
        self.explorers.pop(key, None)
        self.last_used.pop(key, None)
        self.configs.pop(key, None)
        self._recovery_cooldowns.pop(key, None)
        self._blocked_recoveries.pop(key, None)
        self.block_affinity = {block: item for block, item in self.block_affinity.items() if item != key}
        if self.default_active_key == key:
            self.default_active_key = None

    @staticmethod
    def _ssh_connection_expired(connector, config):
        """Only SSH engines need transport liveness checks on cache reuse."""
        tunnel = getattr(connector, "_ssh_tunnel", None)
        ssh = config.get("ssh") or {}
        saved = getattr(connector, "_connection_config", {}) or {}
        connector_ssh = saved.get("ssh") or {} if isinstance(saved, dict) else {}
        uses_ssh = (isinstance(ssh, dict) and ssh.get("enabled")
                    or isinstance(connector_ssh, dict) and connector_ssh.get("enabled") or tunnel is not None)
        if not uses_ssh:
            return False
        # force_disconnect clears the object as well as the engine. The saved
        # pool configuration still identifies it as an SSH connection.
        if tunnel is None or not tunnel.is_alive():
            return True
        connected = getattr(connector, "is_connected", None)
        return callable(connected) and not connected()

    def reindex_active(self, context, params):
        """Move a changed session without reconnecting or keeping an old alias."""
        old_key = self.active_key
        if old_key is None:
            return
        config = dict(self.configs[old_key])
        config.update(database=context["database"], schema=context["schema"])
        if "container" in context:
            config["container"] = context["container"]
        if "postgresql_search_path" in self.active.connection_params:
            config["postgresql_search_path"] = self.active.connection_params["postgresql_search_path"]
        for field in ("postgresql_schema", "databricks_schema", "databricks_catalog"):
            config.pop(field, None)
        new_key = self._key(old_key[0], config)
        block_id = params.get("block_id")
        if new_key != old_key and new_key in self.items:
            # A physical connection in this context already exists. Keep both:
            # they can own different temporary tables in the same database.
            suffix = time.monotonic_ns()
            candidate = (*new_key, str(suffix))
            while candidate in self.items:
                suffix += 1
                candidate = (*new_key, str(suffix))
            new_key = candidate
        if new_key != old_key:
            connector = self.items.pop(old_key)
            explorer = self.explorers.pop(old_key, None)
            last_used = self.last_used.pop(old_key, time.monotonic())
            self.configs.pop(old_key, None)
            self.items[new_key] = connector
            if explorer is not None:
                self.explorers[new_key] = explorer
            self.last_used[new_key] = last_used
            self.active_key = new_key
            self.block_affinity = {block: new_key if item == old_key else item for block, item in self.block_affinity.items()}
        self.configs[new_key] = config
        if "postgresql_search_path" in config:
            settings_key = new_key[:2]
            self.namespace_settings[settings_key] = config["postgresql_search_path"]
            self.namespace_settings.move_to_end(settings_key)
            while len(self.namespace_settings) > 64:
                self.namespace_settings.popitem(last=False)
        if block_id:
            self.block_affinity[str(block_id)] = new_key
        inherits = params.get("scope_inherited") is True or ("scope_inherited" not in params and not params.get("database") and not params.get("schema") and not params.get("container"))
        if inherits and old_key[0] == (self.default_id or "transient"):
            self.default_config = {field: value for field, value in config.items()
                                   if field not in {"automatic_transactions", "_execution_scope_id"}}
            self.default_active_key = new_key
        elif self.default_active_key == old_key:
            self.default_active_key = None

    def activate(self, params, *, default=False, validate=False):
        config = params.get("_connection_config") or params.get("config")
        identifier = params.get("connection_id")
        if config is None:
            if identifier is not None:
                raise ConnectionError("Saved connection configuration was not supplied")
            config = self.default_config
            identifier = self.default_id
        if config is None:
            if self.active_key is not None and not params.get("database") and not params.get("schema") and not params.get("container"):
                current = self.items[self.active_key]
                active_config = self.configs.get(self.active_key, {})
                if not validate and not params.get("_execution_scope_id") and not params.get("_metadata_scope") and not active_config.get("ssh_tunnel_id") and not self.recovery_state(current, active_config):
                    return current
                # A block-only connection may have no default configuration.
                # Recreate its physical transport instead of returning a dead cache.
                config = self.configs[self.active_key]
                identifier = self.active_key[0]
                if identifier == "transient":
                    identifier = None
            else:
                raise ConnectionError("Connect this session to a database first")
        config = dict(config)
        config.pop("_execution_scope_id", None)
        config.pop("automatic_transactions", None)
        if config.get("db_type") == "sqlite" and (config.get("database") or ":memory:") == ":memory:":
            logical = self._key(identifier, {"db_type": "sqlite", "database": ":memory:"})
            suffix = hashlib.sha256(json.dumps(logical).encode()).hexdigest()[:20]
            config["_sqlite_memory_location"] = f"{self._sqlite_memory_prefix}-{suffix}?mode=memory&cache=shared"
        scope_id = params.get("_execution_scope_id")
        from .transaction_settings import context_automatic_transactions
        manual_mode = not context_automatic_transactions(params)
        if manual_mode:
            # Preserve the legacy shared connection for automatic blocks. Only
            # explicit manual lanes require a distinct physical session.
            config["_execution_scope_id"] = str(scope_id or "__metadata__")
            config["automatic_transactions"] = False
        metadata_scope = params.get("_metadata_scope") is True
        affinity = self.block_affinity.get(str(scope_id or (params.get("block_id") if metadata_scope else "") or ""))
        # Check before any credential/SSH invalidation could dispose this lane.
        if scope_id and affinity in self.items and pending_transaction(self.items[affinity]):
            desired = dict(config)
            if params.get("database") and desired.get("db_type") != "sqlite":
                desired["database"] = str(params["database"])
            if params.get("schema") is not None and desired.get("db_type") != "sqlite":
                desired["schema"] = str(params["schema"])
            if params.get("container") is not None:
                desired["container"] = str(params["container"])
            current = self.configs[affinity]
            if self._key(identifier, desired) != self._key(affinity[0], current):
                raise PendingTransactionError()
        try:
            config = dict(self._current_tunnel_config(config))
        except Exception:
            # Deleted/missing reusable tunnels cannot leave old authenticated
            # transports available for a later operation to accidentally reuse.
            for old_key, old_config in list(self.configs.items()):
                if not config.get("ssh_tunnel_id") or old_config.get("ssh_tunnel_id") != config.get("ssh_tunnel_id"):
                    continue
                if pending_transaction(self.items[old_key]):
                    continue
                old = self.items.pop(old_key)
                self._forget(old_key)
                if self.active_key == old_key:
                    self.active_key = None
                try:
                    old.disconnect()
                except Exception:
                    pass
            raise
        was_default = False
        retired_default = None
        tunnel_id = config.get("ssh_tunnel_id")
        if tunnel_id:
            revision = (config.get("ssh") or {}).get("_tunnel_revision")
            for old_key, old_config in list(self.configs.items()):
                if old_config.get("ssh_tunnel_id") != tunnel_id or (old_config.get("ssh") or {}).get("_tunnel_revision") == revision:
                    continue
                if pending_transaction(self.items[old_key]):
                    if old_key == affinity:
                        raise PendingTransactionError()
                    continue
                if self.default_active_key == old_key:
                    retired_default = (old_key[0], old_config)
                old = self.items.pop(old_key)
                self._forget(old_key)
                if self.active_key == old_key:
                    self.active_key = None
                try:
                    old.disconnect()
                except Exception:
                    pass
        database_override = params.get("database")
        schema_override = params.get("schema")
        if database_override and config.get("db_type") != "sqlite":
            if str(database_override) != str(config.get("database") or "") and not schema_override:
                # Schema defaults belong to a database/catalog. An inherited
                # schema from the previous database can be absent in the new one.
                for field in ("schema", "postgresql_schema", "databricks_schema"):
                    config.pop(field, None)
                if config.get("db_type") == "cosmosdb":
                    config.pop("container", None)
            config["database"] = str(database_override)
        if schema_override is not None and config.get("db_type") != "sqlite":
            config["schema"] = str(schema_override)
        if params.get("container") is not None:
            config["container"] = str(params["container"])
        if retired_default and retired_default[0] == (identifier or "transient"):
            previous_scope = self._normalized_config(retired_default[1])
            next_scope = self._normalized_config(config)
            was_default = all(previous_scope.get(field) == next_scope.get(field) for field in ("database", "schema", "container"))
        key = self._key(identifier, config)
        affinity = self.block_affinity.get(str(scope_id or params.get("block_id") or ""))
        owner_scope = False
        if metadata_scope and manual_mode and params.get("block_id"):
            strip = lambda value: {field: item for field, item in value.items()
                                   if field not in {"automatic_transactions", "_execution_scope_id"}}
            # A late metadata request can arrive after this block executed in
            # its other mode. Find its retained manual lane without borrowing
            # another block's connection or changing the current affinity.
            for candidate in dict.fromkeys([affinity, *self.items]):
                stored = self.configs.get(candidate)
                if (stored is None or stored.get("_execution_scope_id") != str(params["block_id"])
                        or getattr(self.items[candidate], "automatic_transactions", True) is not False):
                    continue
                if self._key(identifier, strip(config)) == self._key(candidate[0], strip(stored)):
                    affinity, owner_scope = candidate, True
                    break
        if owner_scope:
            key = affinity
        elif params.get("scope_inherited") and self.default_active_key in self.items and self.default_active_key[:2] == key:
            key = self.default_active_key
        elif affinity in self.items and affinity[:2] == key:
            key = affinity
        elif not params.get("block_id") and self.active_key in self.items and self.active_key[:2] == key:
            key = self.active_key
        elif key not in self.items and not config.get("schema") and config.get("db_type") == "sqlserver":
            # The resolved login schema is not an explicit selector override.
            # Match the moved physical connector when requesting its database.
            for candidate in [self.active_key, *self.items]:
                if candidate not in self.configs or candidate[0] != key[0]:
                    continue
                stored = dict(self.configs[candidate])
                stored.pop("schema", None)
                if self._key(identifier, stored) == key:
                    key = candidate
                    break
        if key in self.items:
            existing = self.items[key]
            state = self.recovery_state(existing, self.configs.get(key, config))
            if state is None and validate:
                validator = getattr(existing, "validate_connection_for_execution", None)
                if callable(validator):
                    from src.database.connection_recovery import ConnectionLostError
                    try:
                        validator()
                    except ConnectionLostError:
                        state = self.recovery_state(existing, self.configs.get(key, config)) or {"required": True}
            if state:
                recovered = self._recover_key(key, params)
                key = next(candidate for candidate, item in self.items.items() if item is recovered)
        if key not in self.items:
            if len(self.items) >= 8:
                evict = next((item for item, existing in self.items.items()
                              if item != self.active_key and not getattr(existing, "has_temporary_tables", False)
                              and not pending_transaction(existing)), None)
                if evict is None:
                    raise ConnectionError("This session retains eight connections with temporary tables or pending transactions; finish a transaction or disconnect one before opening another")
                old_connector = self.items.pop(evict)
                self._forget(evict)
                if self.active_key == evict:
                    self.active_key = None
                old_connector.disconnect()
            if key[:2] in self.namespace_settings:
                config["postgresql_search_path"] = self.namespace_settings[key[:2]]
            connector = self._connect_initial(config)
            self.items[key] = connector
            self.configs[key] = config
        else:
            connector = self.items[key]
            self.items.move_to_end(key)
        self.active_key = key
        self.last_used[key] = time.monotonic()
        if scope_id:
            self.block_affinity[str(scope_id)] = key
        if default or was_default or (params.get("scope_inherited") and self.default_active_key is None):
            self.default_config = dict(config)
            self.default_config.pop("_execution_scope_id", None)
            self.default_config.pop("automatic_transactions", None)
            self.default_id = identifier
            self.default_active_key = key
        return connector

    @property
    def active(self):
        return self.items.get(self.active_key)

    def explorer(self):
        from .document_explorer import explorer_for
        if self.active is None:
            raise ConnectionError("Connect this session to a database first")
        if self.active_key not in self.explorers:
            self.explorers[self.active_key] = explorer_for(self.active)
        return self.explorers[self.active_key]

    def disconnect(self, identifier=None):
        failure = None
        for key, connector in list(self.items.items()):
            if identifier is None or key[0] == identifier:
                try:
                    connector.disconnect()
                except Exception as exc:
                    failure = failure or exc
                finally:
                    del self.items[key]
                    self._forget(key)
                    if self.active_key == key:
                        self.active_key = None
        if identifier is None or identifier == self.default_id:
            self.default_config = None
            self.default_id = None
        self._ssh_configs.clear()
        self._ssh_catalog_signature = None
        if failure is not None:
            raise failure

    def touch_active(self):
        if self.active_key is not None:
            self.last_used[self.active_key] = time.monotonic()

    def reap_idle(self):
        if not self.idle_timeout:
            return []
        now, closed = time.monotonic(), []
        for key, connector in list(self.items.items()):
            if getattr(connector, "has_temporary_tables", False):
                continue
            # Closing an in-memory SQLite database destroys its contents.
            if isinstance(connector, SQLiteConnector) and connector.database == ":memory:":
                continue
            if now - self.last_used.get(key, now) >= self.idle_timeout:
                if pending_transaction(connector):
                    continue
                try:
                    connector.disconnect()
                except Exception:
                    # Idle cleanup must preserve the session's Python namespace.
                    pass
                finally:
                    del self.items[key]
                    self._forget(key)
                    if self.active_key == key:
                        self.active_key = None
                closed.append(key[0])
        return list(dict.fromkeys(closed))


def database_credential_identity(config):
    """An authentication endpoint remains stable when changing database/schema focus."""
    from .connection_catalog import ssh_identity
    from .database_capabilities import DOCUMENT_DATABASES
    if config.get("db_type") in DOCUMENT_DATABASES:
        return (config["db_type"], config.get("cosmos_api", ""),
                str(config.get("endpoint") or config.get("mongodb_uri") or "").rstrip("/"),
                str(config.get("username") or ""), str(config.get("auth_mode") or ""),
                str(config.get("tenant_id") or ""), str(config.get("auth_source") or ""))

    ssh = config.get("ssh") or {}
    tunnel = (True, *ssh_identity(config)) if ssh.get("enabled") else (False, config.get("ssh_tunnel_id") or None)
    auth_mode = config.get("sqlserver_auth_mode") or ""
    if config.get("db_type") == "sqlserver":
        from src.database.database_connector import normalize_sqlserver_auth_mode
        auth_mode = normalize_sqlserver_auth_mode(auth_mode, bool(config.get("use_windows_auth")))
    return (str(config.get("db_type") or "").lower(), str(config.get("host") or "").strip().casefold(),
            int(config.get("port") or 0), str(config.get("username") or ""),
            auth_mode or "sql_password",
            config.get("databricks_auth_mode") or "token", tunnel)


def connection_test_config(params, *, match_database_identity=False):
    """Merge draft form values without sending old SSH secrets to a new server."""
    from copy import deepcopy
    from .connection_catalog import SECRET_KEYS, ssh_identity

    config = params.get("_connection_config") or params.get("config")
    if not isinstance(config, dict):
        raise ValueError("config must be an object")
    config = deepcopy(config)
    resolve_password = params.get("resolve_database_password", True)
    if not isinstance(resolve_password, bool):
        raise ValueError("resolve_database_password must be a boolean")
    draft = params.get("config")
    same_database = not match_database_identity or not isinstance(draft, dict) or database_credential_identity(config) == database_credential_identity(draft)
    if not resolve_password or not same_database:
        for key in SECRET_KEYS:
            config.pop(key, None)
    elif isinstance(draft, dict):
        for secret, key_path in (("sslpassword", "sslkey"), ("ssl_key_password", "ssl_key")):
            if config.get(key_path) != draft.get(key_path):
                config.pop(secret, None)
    if match_database_identity and isinstance(draft, dict) and "ssh" not in draft:
        config.pop("ssh", None)
    if params.get("_connection_config") and isinstance(params.get("config"), dict):
        for key, value in params["config"].items():
            if key == "ssh":
                if not isinstance(value, dict):
                    raise ValueError("ssh must be an object")
                previous = config.get("ssh") or {}
                same = ssh_identity(config) == ssh_identity({"ssh": value})
                merged = deepcopy(previous) if same else {}
                for field, item in value.items():
                    if field not in SECRET_KEYS or item:
                        merged[field] = deepcopy(item)
                config["ssh"] = merged
            elif key not in SECRET_KEYS or value:
                config[key] = value
    if params.get("password") is not None:
        config["password"] = str(params["password"])
    if "ssh" in config:
        for key in ("password", "passphrase"):
            value = params.get(f"ssh_{key}")
            if value:
                config["ssh"][key] = str(value)
        auth = config["ssh"].get("auth_method", "password")
        config["ssh"].pop("passphrase" if auth == "password" else "password", None)
    return config


def test_connection(params):
    config = connection_test_config(params)
    connector = connect(config)
    try:
        return {"success": True, "db_type": connector.db_type, "message": "Connection established"}
    finally:
        connector.disconnect()
