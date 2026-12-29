"""The settings of the old DataPyn come in, and go out in the format that it reads."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from datapyn_runtime.connection_catalog import ConnectionCatalog
from datapyn_runtime.configurations import ConfigurationTransfer
from datapyn_runtime.legacy_settings import (SHORTCUT_DEFAULTS, ini_values, patch_ini,
                                            preferences_from_ini, shortcuts_from_document,
                                            shortcuts_to_document, strip_ini_secrets)
from old_settings import OLD_SHORTCUTS, old_ini
from test_connection_catalog import Secrets


@pytest.fixture(autouse=True)
def temporary_keyring(monkeypatch):
    import keyring
    values = {}
    monkeypatch.setattr(keyring, "get_password", lambda service, name: values.get((service, name)))
    monkeypatch.setattr(keyring, "set_password", lambda service, name, value: values.__setitem__((service, name), value))
    monkeypatch.setattr(keyring, "delete_password", lambda service, name: values.pop((service, name), None))


@pytest.fixture
def transfer(tmp_path):
    workspace = tmp_path / "preview"
    catalog = ConnectionCatalog(workspace / "connections.json", Secrets())
    return ConfigurationTransfer(workspace, catalog)


def write_json(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")


def fixture_connections():
    def config(group):
        return {"db_type": "postgresql", "host": "localhost", "port": 5432, "database": "analytics", "username": "reader",
                "group": group, "schema": "public", "color": "#5a8dee", "favorite": True, "order": 4,
                "created_at": "2020-01-01T00:00:00", "last_used": "2021-01-01T00:00:00",
                "vendor": {"array": [1, "á", None], "keep": True}, "password": "fixture-password"}
    return {"connections": {"Empty": {}, "Prod": {"Same": config("Prod"), "same": config("Prod")},
                            "QA": {"Same": config("QA")}, "": {}},
            "groups": {"Prod": {"color": "#123", "parent": "", "created_at": "2019", "custom": {"x": 2}},
                       "QA": {"parent": "Prod", "color": "#456"}, "Empty": {"parent": "", "unknown": [1, 2]}},
            "plugin": {"version": 17, "unsupported": True}}


def old_export():
    """What the old version exports from there: no password, and only connections and groups."""
    document = fixture_connections()
    del document["plugin"]
    for connections in document["connections"].values():
        for config in connections.values():
            del config["password"]
    return document


def test_connections_of_the_old_version_come_back_the_same(transfer, tmp_path):
    path = tmp_path / "old.json"
    write_json(path, old_export())
    transfer.catalog.import_file(str(path))
    exported = tmp_path / "exported.json"
    transfer.catalog.dispatch("connections.export", {"path": str(exported)})
    document = json.loads(exported.read_text(encoding="utf-8"))
    assert set(document) == {"connections", "groups"}
    assert document["connections"] == old_export()["connections"]
    # The old version ignores what it does not know, such as the order of the groups.
    assert document["groups"].keys() == old_export()["groups"].keys()
    for name, group in old_export()["groups"].items():
        assert document["groups"][name].items() >= group.items()


def test_exact_ref_overwrite_and_top_level_unknowns_remain(transfer, tmp_path):
    path = tmp_path / "full.json"
    document = fixture_connections()
    write_json(path, document)
    transfer.catalog.import_file(str(path))
    before = {item["name"] + str(item["group_id"]): item["id"] for item in transfer.catalog.data["connections"]}
    document["groups"]["Prod"]["custom"]["x"] = 9
    document["connections"]["Prod"]["Same"]["database"] = "replacement"
    write_json(path, document)
    transfer.catalog.import_file(str(path))
    after = {item["name"] + str(item["group_id"]): item["id"] for item in transfer.catalog.data["connections"]}
    assert before == after
    result = transfer.catalog.export_document()
    assert result["connections"]["Prod"]["Same"]["database"] == "replacement"
    assert result["groups"]["Prod"]["custom"]["x"] == 9
    assert result["plugin"] == document["plugin"]
    assert transfer.catalog.credentials.values == {} and "fixture-password" not in json.dumps(result)


def test_a_connection_without_a_group_goes_where_the_old_version_looks_for_it(transfer):
    transfer.catalog.save_connection({"name": "db", "config": {"db_type": "postgresql", "database": "db"}})
    document = transfer.catalog.export_document()
    assert document["groups"] == {} and list(document["connections"]) == [""]
    assert document["connections"][""]["db"].items() >= {"db_type": "postgresql", "database": "db", "group": ""}.items()


def test_groups_without_connections_are_exported(transfer):
    transfer.catalog.import_document({"connections": {"Empty": {}, "": {}}, "groups": {"Empty": {"parent": "", "custom": "keep"}}})
    document = transfer.catalog.export_document()
    assert document["connections"] == {}
    assert document["groups"]["Empty"].items() >= {"parent": "", "custom": "keep"}.items()


def test_ambiguous_tauri_group_names_are_explicitly_not_silently_flattened(transfer):
    first = transfer.catalog.save_group({"name": "First"})
    second = transfer.catalog.save_group({"name": "Second"})
    transfer.catalog.save_group({"name": "Same", "parent_id": first["id"]})
    with pytest.raises(ValueError, match="A group with this name already exists"):
        transfer.catalog.save_group({"name": "Same", "parent_id": second["id"]})
    # Historical preview catalogs can still be loaded without losing these
    # previously allowed folders; only their public export requires a rename.
    transfer.catalog.data["groups"].append({"id": "old-duplicate", "name": "Same", "parent_id": second["id"], "order": 4})
    with pytest.raises(ValueError, match="Rename one of them"):
        transfer.catalog.export_document()
    assert len(transfer.catalog.export_document("tauri")["groups"]) == 4


def test_qt_ini_known_scalars_and_opaque_variants_survive_both_directions(tmp_path):
    path = tmp_path / "DataPyn.ini"
    old_ini(path, r"""[General]
language=pt-BR

[editor]
code_font_size=18

[results]
grid_font_size=11

[grid]
display_row_limit=345

[notifications]
enabled=false

[parameters]
shared_delimiter=::name::

[opaque]
bytes=@ByteArray(\0\x1\xffhello)
rect=@Rect(4 5 6 7)
size=@Size(120 99)
list="a,b", á, "x=y"

[custom]
a%E7%E3o="path \\ with\nquotes \";,=@ value"
""")
    raw = path.read_bytes()
    assert preferences_from_ini(raw) == {"locale": "pt-BR", "editorFontSize": 18, "gridFontSize": 11, "displayRowLimit": 345,
                                         "notifications": False, "sharedDelimiter": "::name::"}
    patched = patch_ini(raw, {"editor/code_font_size": 20, "notifications/success_message": "á,=;\n\\hello",
                              "new_group/boolean": True})
    # Everything else stays as it was. Qt joins the sections that repeat.
    expected = tmp_path / "expected.ini"
    old_ini(expected, r"""[notifications]
success_message="á,=;\n\\hello"
[new_group]
boolean=true
""")
    assert patched == raw.replace(b"code_font_size=18", b"code_font_size=20") + expected.read_bytes()


@pytest.mark.parametrize("binding", ["Ctrl+Shift+T", "Alt+Return", ""])
def test_tauri_reopen_shortcut_round_trip_preserves_native_defaults_and_extensions(binding):
    before = dict(SHORTCUT_DEFAULTS)
    document = {"shortcuts": {"reload_schema": "Ctrl+Alt+R", "vendor_action": "Alt+F9"}, "extension": {"version": 1}}
    exported = shortcuts_to_document(document, {"reopenClosedTab": binding})
    imported = shortcuts_from_document(exported)
    assert imported["reopenClosedTab"] == binding.replace("Return", "Enter")
    assert imported["reloadSchema"] == "Ctrl+Alt+R"
    assert exported["shortcuts"]["vendor_action"] == "Alt+F9"
    assert exported["extension"] == {"version": 1}
    assert SHORTCUT_DEFAULTS == before
    assert "reopenClosedTab" not in shortcuts_from_document({"shortcuts": {}})


def test_shortcuts_of_the_old_version_keep_unknown_actions_and_defaults(transfer, tmp_path):
    assert SHORTCUT_DEFAULTS == OLD_SHORTCUTS
    source = tmp_path / "native"
    changed = {**OLD_SHORTCUTS, "execute_sql": "Ctrl+Return", "new_tab": "", "vendor_unknown_action": "Alt+F9"}
    write_json(source / "shortcuts.json", {"shortcuts": changed, "extension": {"revision": 5}})
    preview = transfer.inspect({"path": str(source)})
    assert preview["shortcuts"]["run"] == "Ctrl+Enter" and preview["shortcuts"]["newTab"] == ""
    transfer.import_folder({"path": str(source), "preview_token": preview["preview_token"]})
    output = tmp_path / "out"
    transfer.export_folder({"path": str(output), "shortcuts": {**preview["shortcuts"], "run": "Alt+Enter"}})
    assert json.loads((output / "shortcuts.json").read_text(encoding="utf-8")) == {
        "shortcuts": {**changed, "execute_sql": "Alt+Return"}, "extension": {"revision": 5}}


def test_folder_preview_import_export_preserves_bytes_excludes_sessions_and_credentials(transfer, tmp_path):
    source = tmp_path / "native"
    source.mkdir()
    old_ini(source / "MainWindow.ini", "[General]\ngeometry=@ByteArray(\\0\\x4\\xfflayout)\n\n[vendor]\nunknown=á\n")
    old_ini(source / "PyniaSettings.ini", "[General]\nautocomplete_enabled=true\ndefault_agent_id=copilot\n\n[custom]\nkeep=yes\n")
    old_ini(source / "DataPyn.ini", r"""[General]
language=en-US

[editor]
code_font_size=16

[notifications]
enabled=true
email\host=smtp.example.invalid
email\from=fixture@example.invalid
email\to="one@example.invalid; two@example.invalid"

[session_results]
enabled=true
max_size_mb=75
""")
    (source / "vendor.ini").write_bytes(b"[General]\r\nkeep=@ByteArray(\\x0\\xff)\r\n; custom comment\r\n")
    unknown = b'[ { "path": "C:/fixture/sql.sql", "vendor": [1, 2] } ]\n'
    (source / "recent_files.json").write_bytes(unknown)
    write_json(source / "sessions.json", {"must": "not migrate"})
    write_json(source / "workspace.json", {"must": "not migrate"})
    old_ini(source / "NotificationSecrets.ini", "[General]\nemail_password=fixture-secret\n")
    preview = transfer.inspect({"path": str(source)})
    assert preview["preferences"]["editorFontSize"] == 16 and preview["preferences"]["aiAutocomplete"] is True
    assert {"sessions.json", "workspace.json", "NotificationSecrets.ini"} <= set(preview["excluded_files"])
    assert not transfer.workspace.exists()
    imported = transfer.import_folder({"path": str(source), "preview_token": preview["preview_token"]})
    assert imported["notification_settings"]["email"]["to"].startswith("one@")
    assert imported["snapshot_settings"]["max_size_mb"] == 75
    target = tmp_path / "out"
    result = transfer.export_folder({"path": str(target)})
    for name in ("MainWindow.ini", "PyniaSettings.ini", "vendor.ini", "recent_files.json"):
        assert (source / name).read_bytes() == (target / name).read_bytes()
    assert not (target / "sessions.json").exists() and not (target / "NotificationSecrets.ini").exists()
    assert result["passwords_included"] is False and any("Registry" in value for value in result["warnings"])


def test_every_warning_of_the_import_has_a_portuguese_text(transfer, tmp_path):
    source = tmp_path / "old"
    source.mkdir()
    old_ini(source / "MainWindow.ini", "[General]\ngeometry=fixture\n")
    old_ini(source / "PackageManager.ini", "[General]\nextension=fixture\n")
    warnings = transfer.inspect({"path": str(source)})["warnings"]
    texts = Path(__file__).resolve().parents[1] / "desktop" / "src" / "runtimePortuguese.json"
    portuguese = json.loads(texts.read_text(encoding="utf-8"))
    assert len(warnings) == 3 and set(warnings) <= set(portuguese)


def test_secrets_removed_from_nested_json_and_qt_ini_and_never_read_keyring(transfer, tmp_path):
    source = tmp_path / "native"
    source.mkdir()
    # A list with one map: the password "fixture-secret" and the address "https://example.invalid".
    old_ini(source / "PackageManager.ini", r"""[General]
sources_v2=@Variant(\0\0\0\t\0\0\0\x1\0\0\0\b\0\0\0\x2\0\0\0\x10\0p\0\x61\0s\0s\0w\0o\0r\0\x64\0\0\0\n\0\0\0\x1c\0\x66\0i\0x\0t\0u\0r\0\x65\0-\0s\0\x65\0\x63\0r\0\x65\0t\0\0\0\x6\0u\0r\0l\0\0\0\n\0\0\0.\0h\0t\0t\0p\0s\0:\0/\0/\0\x65\0x\0\x61\0m\0p\0l\0\x65\0.\0i\0n\0v\0\x61\0l\0i\0\x64)

[custom]
keep=y
""")
    old_ini(source / "DataPyn.ini",
            "[notifications]\nemail\\password=fixture-secret\n\n[plugin]\ntoken=fixture-secret\n\n[General]\nlanguage=pt-BR\n")
    write_json(source / "extra.json", {"vendor": {"password": "fixture-secret", "keep": True}})
    preview = transfer.inspect({"path": str(source)})
    transfer.import_folder({"path": str(source), "preview_token": preview["preview_token"]})
    output = tmp_path / "out"
    transfer.export_folder({"path": str(output)})
    assert all(b"fixture-secret" not in file.read_bytes() for file in output.iterdir())
    assert ini_values((output / "PackageManager.ini").read_bytes())["custom/keep"] == "y"
    assert b"sources_v2" not in (output / "PackageManager.ini").read_bytes()
    assert json.loads((output / "extra.json").read_text()) == {"vendor": {"keep": True}}


def test_preview_is_required_and_source_or_catalog_change_invalidates_it(transfer, tmp_path):
    source = tmp_path / "native"
    source.mkdir()
    write_json(source / "shortcuts.json", {"shortcuts": {}})
    with pytest.raises(ValueError, match="preview"):
        transfer.import_folder({"path": str(source)})
    preview = transfer.inspect({"path": str(source)})
    write_json(source / "shortcuts.json", {"shortcuts": {"execute_sql": "F8"}})
    with pytest.raises(ValueError, match="stale"):
        transfer.import_folder({"path": str(source), "preview_token": preview["preview_token"]})
    preview = transfer.inspect({"path": str(source)})
    transfer.catalog.save_group({"name": "Changed"})
    with pytest.raises(ValueError, match="stale"):
        transfer.import_folder({"path": str(source), "preview_token": preview["preview_token"]})


def test_invalid_configuration_validated_before_any_import_mutation(transfer, tmp_path):
    source = tmp_path / "native"
    source.mkdir()
    write_json(source / "connections.json", fixture_connections())
    old_ini(source / "DataPyn.ini", "[notifications]\nemail\\port=bad-number\n")
    before = transfer.catalog.list()
    with pytest.raises(ValueError):
        transfer.inspect({"path": str(source)})
    assert transfer.catalog.list() == before and not transfer.workspace.exists()


def test_import_write_failure_rolls_back_all_files_and_in_memory_catalog(transfer, tmp_path, monkeypatch):
    transfer.catalog.save_group({"name": "Previous"})
    transfer.archive.mkdir()
    (transfer.archive / "old.ini").write_bytes(b"[General]\nkeep=previous\n")
    source = tmp_path / "native"
    source.mkdir()
    write_json(source / "connections.json", fixture_connections())
    old_ini(source / "DataPyn.ini", "[notifications]\nenabled=false\n")
    preview = transfer.inspect({"path": str(source)})
    before = {str(path): path.read_bytes() for path in transfer.workspace.rglob("*") if path.is_file()}
    before_data = transfer.catalog.list()
    real_write = transfer._write
    failures = []
    def fail_once(path, raw):
        if path.name == "notifications.json" and not failures:
            failures.append(path)
            raise OSError("simulated disk failure")
        real_write(path, raw)
    monkeypatch.setattr(transfer, "_write", fail_once)
    with pytest.raises(OSError, match="disk failure"):
        transfer.import_folder({"path": str(source), "preview_token": preview["preview_token"]})
    after = {str(path): path.read_bytes() for path in transfer.workspace.rglob("*") if path.is_file()}
    assert before == after and before_data == transfer.catalog.list()


def test_export_does_not_overwrite_nonempty_folder_and_frontend_only_preferences_roundtrip(transfer, tmp_path):
    target = tmp_path / "out"
    target.mkdir()
    (target / "important").write_text("preserve")
    with pytest.raises(ValueError, match="empty"):
        transfer.export_folder({"path": str(target)})
    target = tmp_path / "portable"
    preferences = {"theme": "light", "uiFont": "Ubuntu", "gridFontSize": 12, "editorFontSize": 14, "wordWrap": True}
    transfer.export_folder({"path": str(target), "preferences": preferences})
    other = ConfigurationTransfer(tmp_path / "other", ConnectionCatalog(tmp_path / "other" / "connections.json", Secrets()))
    assert other.inspect({"path": str(target)})["preferences"] == preferences


def test_notifications_are_exported_with_the_fields_of_the_old_version(transfer, tmp_path):
    source = tmp_path / "native"
    source.mkdir()
    old_ini(source / "DataPyn.ini", r"""[notifications]
enabled=false
email\host=smtp.invalid
email\port=2525
email\from=one@invalid
email\to="two@invalid;three@invalid"
""")
    preview = transfer.inspect({"path": str(source)})
    transfer.import_folder({"path": str(source), "preview_token": preview["preview_token"]})
    target = tmp_path / "output"
    transfer.export_folder({"path": str(target)})
    assert ini_values((target / "DataPyn.ini").read_bytes()).items() >= {
        "notifications/enabled": "false", "notifications/email/host": "smtp.invalid", "notifications/email/port": "2525",
        "notifications/email/from": "one@invalid", "notifications/email/to": "two@invalid;three@invalid"}.items()


def test_pynia_settings_are_exported_with_the_fields_of_the_old_version(transfer, tmp_path):
    source = tmp_path / "native"
    source.mkdir()
    old_ini(source / "PyniaSettings.ini", r"""[General]
default_agent_id=copilot
autocomplete_enabled=false

[agent_prefs]
copilot\model_id=fixture-model
copilot\thought_level=high
""")
    preview = transfer.inspect({"path": str(source)})
    transfer.import_folder({"path": str(source), "preview_token": preview["preview_token"]})
    target = tmp_path / "output"
    transfer.export_folder({"path": str(target), "preferences": {"aiAutocomplete": True}})
    assert ini_values((target / "PyniaSettings.ini").read_bytes()).items() >= {
        "default_agent_id": "copilot", "autocomplete_enabled": "true", "agent_prefs/copilot/model_id": "fixture-model",
        "agent_prefs/copilot/thought_level": "high"}.items()


def test_crlf_unknown_bytes_remain_exact_and_secrets_are_removed():
    raw = b"[General]\r\ncustom=@Variant(\\0\\xff)\r\npassword=fixture-secret\r\n[plugin]\r\ntoken=fixture-secret\r\nunknown=@@literal\r\n"
    expected = raw.replace(b"password=fixture-secret\r\n", b"").replace(b"token=fixture-secret\r\n", b"")
    assert strip_ini_secrets(raw) == expected
    assert patch_ini(raw, {}) == expected


def test_repeated_ini_keys_all_receive_the_updated_scalar():
    raw = b"[editor]\r\ncode_font_size=13\r\nkeep=x\r\n[editor]\r\ncode_font_size=14\r\n"
    assert patch_ini(raw, {"editor/code_font_size": 17}) == raw.replace(b"=13", b"=17").replace(b"=14", b"=17")


def test_new_groups_always_have_a_public_export_and_names_are_case_sensitive(transfer):
    parent = transfer.catalog.save_group({"name": "Parent"})
    transfer.catalog.save_group({"name": "Reports", "parent_id": parent["id"]})
    with pytest.raises(ValueError, match="A group with this name already exists"):
        transfer.catalog.save_group({"name": "Reports"})
    transfer.catalog.save_group({"name": "reports"})
    transfer.catalog.save_connection({"name": "DB", "config": {"db_type": "postgresql", "database": "db"}})
    transfer.catalog.save_connection({"name": "db", "config": {"db_type": "postgresql", "database": "db"}})
    result = transfer.catalog.export_document()
    assert set(result["groups"]) == {"Parent", "Reports", "reports"}
    assert set(result["connections"][""]) == {"DB", "db"}


def test_stdio_configuration_transfer_busy_guard_and_runtime_stays_qt_free(tmp_path, monkeypatch):
    from test_runtime import Client
    source = tmp_path / "native"
    source.mkdir()
    write_json(source / "connections.json", fixture_connections())
    write_json(source / "shortcuts.json", {"shortcuts": {"execute_sql": "F8"}})
    old_ini(source / "DataPyn.ini", "[editor]\ncode_font_size=17\n")
    runtime_path = tmp_path / "runtime-state"
    monkeypatch.setenv("DATAPYN_RUNTIME_STATE_PATH", str(runtime_path))
    monkeypatch.setenv("DATAPYN_WORKSPACE_PATH", str(runtime_path))
    monkeypatch.setenv("DATAPYN_RUNTIME_DATA_DIR", str(tmp_path / "runtime-data"))
    monkeypatch.setenv("DATAPYN_SNAPSHOT_ROOT", str(tmp_path / "snapshots"))
    client = Client()
    try:
        preview = client.request("configurations.inspect", {"path": str(source)})
        assert preview["preferences"]["editorFontSize"] == 17 and preview["shortcuts"]["run"] == "F8"
        client.session()
        client.request("execution.run", {"session_id": "a", "execution_id": "busy", "language": "python",
                                          "code": "import time\ntime.sleep(30)"})
        client.event("execution.started", "busy")
        blocked = client.response("configurations.import", {"path": str(source), "preview_token": preview["preview_token"]})
        assert blocked["error"]["code"] == "workspace_busy"
        client.request("execution.cancel", {"session_id": "a", "execution_id": "busy"})
        client.event("execution.finished", "busy")
        client.event("session.ready", session_id="a")
        imported = client.request("configurations.import", {"path": str(source), "preview_token": preview["preview_token"]})
        assert imported["imported_connections"] == 3
        output = tmp_path / "output"
        client.request("configurations.export", {"path": str(output), "preferences": {"editorFontSize": 19}})
        assert "groups" in json.loads((output / "connections.json").read_text(encoding="utf-8"))
        assert preferences_from_ini((output / "DataPyn.ini").read_bytes())["editorFontSize"] == 19
        done = client.execute("import sys\nassert not any(name.startswith('PyQt') for name in sys.modules)\nprint('qt-free')", execution_id="qt-free")
        assert done["status"] == "succeeded" and "qt-free" in client.output("qt-free")
        info = client.request("diagnostics.info")
        assert info["runtime"]["qt_loaded"] is False
    finally:
        client.close()
