"""Messages reused from the desktop application must work, in the interface language, in every runtime process."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import sys

import pytest

from src.language import S, _LanguageNamespace

from test_runtime import client  # noqa: F401 - shared fixture for the real stdio process

QUERY = "SELECT 1 AS pedido WHERE 'Cliente Exemplo' = @cliente"
MISSING = {
    "pt-BR": "@cliente: valor obrigatório não preenchido",
    "en-US": "@cliente: required value is missing",
}


@pytest.fixture
def without_language(monkeypatch):
    """Reproduce a runtime process, which never calls init_language."""
    monkeypatch.setattr(S, "_initialized", False)
    monkeypatch.setattr(S, "_language_code", "en-US")
    monkeypatch.setattr(S, "_data", {})
    monkeypatch.setattr(S, "_ns", _LanguageNamespace())


def scanned_parameters(client, value=None):  # noqa: F811
    """Use the definitions the interface receives, instead of a hand-written copy."""
    parameters = client.request("parameters.scan", {"codes": [QUERY]})["sql_parameters"]
    assert [(item["name"], item["required"], item["value"]) for item in parameters] == [("cliente", True, "")]
    return parameters if value is None else [{**parameters[0], "value": value}]


def test_empty_required_parameter_names_the_field_in_the_current_language(client):  # noqa: F811
    client.session()
    client.request("connection.connect", {"session_id": "a", "config": {"db_type": "sqlite"}})
    empty = scanned_parameters(client)
    # The language can change while a session and its kernel stay open.
    for index, locale in enumerate(["pt-BR", "en-US", "pt-BR"]):
        finished = client.execute(QUERY, f"empty-{index}", language="sql", sql_parameters=empty, locale=locale)
        assert finished["status"] == "failed"
        assert finished["error_info"]["message"] == MISSING[locale]
        assert finished["error_info"]["category"] == "data"
    filled = client.execute(QUERY, "filled", language="sql", locale="pt-BR",
                            sql_parameters=scanned_parameters(client, "Cliente Exemplo"))
    assert client.page(filled)["rows"] == [[1]]


def test_script_export_names_an_empty_required_parameter(client, tmp_path):  # noqa: F811
    client.session()
    block = {"language": "sql", "code": QUERY, "block_name": "pedidos", "sql_parameters": scanned_parameters(client)}
    for locale, extension in (("pt-BR", "sql"), ("en-US", "py")):
        target = tmp_path / f"script.{extension}"
        response = client.response("document.script_export", {
            "session_id": "a", "path": str(target), "blocks": [block], "locale": locale})
        assert response["error"]["error_info"]["message"] == MISSING[locale]
        assert not target.exists()


@pytest.mark.parametrize(("locale", "parameter", "query", "expected"), [
    ("pt-BR", {"value": ""}, "SELECT @campo", "@campo: valor obrigatório não preenchido"),
    ("en-US", {"value": ""}, "SELECT @campo", "@campo: required value is missing"),
    ("pt-BR", {"value": "c", "input_kind": "choice", "options": ["a", "b"]}, "SELECT @campo", "@campo: opção inválida c"),
    ("en-US", {"value": "c", "input_kind": "choice", "options": ["a", "b"]}, "SELECT @campo", "@campo: invalid option c"),
    ("pt-BR", {"value": "a", "input_kind": "multi_choice"}, "SELECT @campo",
     "@campo: parâmetros múltiplos devem ser usados dentro de IN (...)"),
    ("en-US", {"value": "a", "input_kind": "multi_choice"}, "SELECT @campo",
     "@campo: multi-choice parameters must be used inside IN (...)"),
    ("pt-BR", {"value": "abc", "sql_type": "integer"}, "SELECT @campo", "@campo: "),
    ("en-US", {"value": "abc", "sql_type": "integer"}, "SELECT @campo", "@campo: "),
])
def test_every_parameter_message_follows_the_interface(without_language, locale, parameter, query, expected):
    from datapyn_runtime.interface_language import use_interface_language
    from src.utils.sql_parameter_service import SqlParameterError, prepare_generic_sql

    use_interface_language(locale)
    with pytest.raises(SqlParameterError) as raised:
        prepare_generic_sql(query, [{"id": "sqlparam:campo", "name": "campo", "required": True, **parameter}])
    assert str(raised.value).startswith(expected)


def test_parameter_error_survives_a_process_without_a_language(without_language):
    """The supervisor reviews SQL before any kernel has selected a language."""
    from datapyn_runtime.sql_safety_guard import request_risks
    from src.utils.sql_parameter_service import SqlParameterError, prepare_generic_sql

    parameters = [{"id": "sqlparam:cliente", "name": "cliente", "required": True, "value": ""}]
    assert request_risks("execution.run", {"language": "sql", "code": QUERY, "sql_parameters": parameters}) == []
    with pytest.raises(SqlParameterError, match="@cliente"):
        prepare_generic_sql(QUERY, parameters)


def test_missing_mfa_dependency_survives_a_process_without_a_language(without_language, monkeypatch):
    from src.database.database_connector import _create_sqlserver_mfa_credential

    monkeypatch.setitem(sys.modules, "azure.identity", None)
    with pytest.raises(RuntimeError, match="azure-identity"):
        _create_sqlserver_mfa_credential("server.example.test")


def test_interface_language_keeps_the_last_supported_choice(without_language):
    from datapyn_runtime.interface_language import use_interface_language

    # Same default as the interface, then internal jobs keep the current choice.
    assert use_interface_language() == "pt-BR" == S.language_code
    assert use_interface_language("en-US") == "en-US" == S.language_code
    for unsupported in (None, "", "fr-FR", 7):
        assert use_interface_language(unsupported) == "en-US" == S.language_code


def test_interface_language_reads_the_dictionaries_only_when_it_changes(without_language, monkeypatch):
    from datapyn_runtime.interface_language import use_interface_language

    loaded, load = [], type(S).init
    monkeypatch.setattr(type(S), "init", lambda self, code: loaded.append(code) or load(self, code))
    for locale in ("pt-BR", "pt-BR", None, "en-US", "en-US", "pt-BR"):
        use_interface_language(locale)
    assert loaded == ["pt-BR", "en-US", "pt-BR"]


ROOT = Path(__file__).resolve().parents[1]
# These modules choose between their own Portuguese and English texts.
BILINGUAL = {"agent_cli.py", "syntax_diagnostics.py", "sql_schema_diagnostics.py", "document_diagnostics.py", "notifications.py"}
REUSED = ("database_connector.py", "connection_recovery.py", "sqlserver_network_auth.py")
PORTUGUESE = re.compile(
    r"[ãõçáéíóúâêôà]|\b(aceita|aguarde|antes|arquivo|banco|bloco|coluna|confira|confirme|consulta|de|demais|des[st][ae]|deve|entre|erro|"
    r"escolha|est[ae]|falha|foi|informe|linha|nome|para|pel[ao]|porta|requer|selecione|sem|senha|servidor|uma|valor)\b", re.I)


def message_text(node):
    """The text of a literal, an f-string or a concatenation, with {} in place of each value."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        parts = [message_text(node.left), message_text(node.right)]
        return None if parts == [None, None] else "".join("{}" if part is None else part for part in parts)
    return None


def portuguese_messages(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    pending = [tree]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Compare):
            continue  # Recognizes the message of a database, such as "não existe" in lowered.
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"text", "_refuse"} and len(node.args) == 2:
            continue  # Has both languages side by side, for the agents that read it outside the interface.
        text = message_text(node)
        if text is not None:
            if " " in text and PORTUGUESE.search(text):
                yield node.lineno, re.sub(r"\{\}: \{\}", "{}", text)
            continue
        docstring = ast.get_docstring(node, clean=False) if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) else None
        pending.extend(child for child in ast.iter_child_nodes(node) if not (
            docstring is not None and isinstance(child, ast.Expr) and child is node.body[0]))


# Written by pandas, or with the kind of item as a value: f"Unknown {kind}: {identifier}".
WRITTEN_ELSEWHERE = {"No columns to parse from file", "Unknown connection: {id}", "Unknown group: {id}", "Unknown ssh_tunnel: {id}"}


def test_errors_translated_to_portuguese_keep_their_english_text():
    """The interface finds the Portuguese by the exact text, so a reworded error would go back to English."""
    trees = [ast.parse(path.read_text(encoding="utf-8")) for path in (ROOT / "source/datapyn_runtime").glob("*.py")]
    written = {message_text(node) for tree in trees for node in ast.walk(tree)}
    shell = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "desktop/src-tauri/src").glob("*.rs"))
    translated = json.loads((ROOT / "desktop/src/runtimePortuguese.json").read_text(encoding="utf-8"))
    assert len(translated) > 300
    assert [text for text in translated if re.sub(r"\{\w+\}", "{}", text) not in written
            and f'"{text}"' not in shell and text not in WRITTEN_ELSEWHERE] == []


def test_every_portuguese_message_has_english_in_the_interface():
    """The interface translates these messages, so the runtime does not need to know its language."""
    sources = set()
    for name in ("i18nEnglish", "featureEnglish", "messagesEnglish"):
        entries = json.loads((ROOT / f"desktop/src/{name}.json").read_text(encoding="utf-8"))
        sources.update(re.sub(r"\{\w+\}", "{}", text) for text in entries)
    files = [path for path in sorted((ROOT / "source/datapyn_runtime").glob("*.py")) if path.name not in BILINGUAL]
    files += [ROOT / "source/src/database" / name for name in REUSED]
    messages = [(path.name, line, text) for path in files for line, text in portuguese_messages(path)]
    assert len(messages) > 90
    # Suffixes are added to another message: "NameError: … (linha 3)".
    assert [item for item in messages if item[2] not in sources and not (
        item[2].startswith(" ") and any(source.endswith(item[2]) for source in sources))] == []
