"""Pynia ACP client: catalog, handshake, tab lock, persistence, MCP, autocomplete."""

from __future__ import annotations

import sys

from src.services.pynia.acp.catalog import AGENT_IDS, list_agents, probe_status, resolve_launch


def test_acp_prompt_includes_active_result():
    from src.services.pynia.acp.turn_context import format_acp_prompt

    ctx = {
        "tab_id": "t1",
        "execution_state": {
            "active_result": {
                "rows": 10,
                "columns": ["produto", "premio"],
                "preview": "produto premio\nA 1",
            }
        },
    }
    text = format_acp_prompt("grafico", ctx)
    assert "premio" in text
    assert "grafico" in text
    assert '"rows": 10' in text or "rows" in text


def test_acp_prompt_says_already_connected_and_lists_variables():
    from src.services.pynia.acp.turn_context import format_acp_prompt, format_acp_prompt_parts

    ctx = {
        "tab_id": "t1",
        "tab_name": "ESIM",
        "connection_name": "ESIM",
        "database": "ESIM",
        "is_connected": True,
        "variables": {"df": "DataFrame(10, 3)"},
        "execution_state": {"active_result": {"rows": 10, "columns": ["id"]}},
    }
    text = format_acp_prompt("quantas linhas tem o df?", ctx)
    assert "connected=ESIM" in text
    assert "Do NOT call datapyn_database operation=connect or open" in text
    assert '"df": "DataFrame(10, 3)"' in text
    assert "already connected" in text.lower()
    parts = format_acp_prompt_parts("ok", ctx)
    assert "is_connected is true" in parts[2]["text"]


def test_action_directive_chart_and_query():
    from src.services.pynia.acp.turn_context import action_directive, format_acp_prompt_parts

    chart = action_directive(
        "preciso criar um gráfico de valor de emissao por mes",
        {"execution_state": {"active_result": {"columns": ["mes", "valor_emissao"]}}},
    )
    assert "datapyn_chart" in chart
    assert "valor_emissao" in chart
    assert "Do not ask" in chart
    query = action_directive("analisar e escrever uma query de premio por produto")
    assert "datapyn_run" in query
    parts = format_acp_prompt_parts("cria um grafico", {"tab_id": "t1"})
    assert parts[-1]["text"] == "cria um grafico"
    assert parts[0]["type"] == "text"
    assert parts[1]["type"] == "text"
    assert "CURRENT TAB JSON" in parts[1]["text"]
    assert "datapyn://" not in parts[1]["text"]
    assert "INSIDE DataPyn" in parts[0]["text"]
    assert "no DataPyn HTTP" in parts[0]["text"]


def test_catalog_probe_not_installed(monkeypatch):
    monkeypatch.setattr("src.services.pynia.acp.catalog.shutil.which", lambda _cmd: None)
    monkeypatch.setattr("src.services.pynia.acp.catalog.node_available", lambda: True)
    monkeypatch.setattr("src.services.pynia.acp.catalog.extra_bin_dirs", lambda: [])
    for spec in list_agents():
        if spec.id in {"claude", "codex"}:
            assert probe_status(spec) in {"not_installed", "missing_runtime"}
        else:
            assert probe_status(spec) == "not_installed"
        assert resolve_launch(spec) is None


def test_which_command_finds_extra_bin(tmp_path, monkeypatch):
    from src.services.pynia.acp.catalog import which_command

    name = "agent.cmd" if sys.platform == "win32" else "agent"
    exe = tmp_path / name
    exe.write_text("@echo off\n", encoding="utf-8")
    monkeypatch.setattr("src.services.pynia.acp.catalog.shutil.which", lambda _cmd: None)
    monkeypatch.setattr("src.services.pynia.acp.catalog.extra_bin_dirs", lambda: [tmp_path])
    assert which_command("agent") == str(exe)


def test_icon_data_uri_for_brand_svgs():
    from src.services.pynia.acp.catalog import get_agent, icon_data_uri, icon_path

    for agent_id in AGENT_IDS:
        spec = get_agent(agent_id)
        assert icon_path(spec).is_file()
        uri = icon_data_uri(spec)
        assert uri.startswith("data:image/svg+xml;base64,")


def test_popen_argv_wraps_windows_cmd():
    from src.services.pynia.acp.catalog import popen_argv

    wrapped = popen_argv(r"C:\npm\copilot.CMD", ["--acp", "--stdio"])
    if sys.platform == "win32":
        assert wrapped == ["cmd.exe", "/c", r"C:\npm\copilot.CMD", "--acp", "--stdio"]
    else:
        assert wrapped == [r"C:\npm\copilot.CMD", "--acp", "--stdio"]


def test_permission_auto_allows_datapyn_rejects_http_probe():
    from src.services.pynia.acp.permission import (
        permission_should_ask,
        permission_should_reject,
        reject_option_id,
    )

    curl = {
        "toolCall": {
            "toolCallId": "toolu_1",
            "title": "Verificar se o servidor DataPyn está respondendo",
            "kind": "execute",
            "status": "pending",
            "rawInput": {"command": "curl -s http://localhost:3001/api/chart 2>&1 | head -c 100"},
            "commands": ["curl -s http://localhost:3001/api/chart 2>&1 | head -c 100"],
        }
    }
    assert permission_should_reject(curl) is True
    assert permission_should_ask(curl) is False
    assert reject_option_id(curl) == "reject-once"
    assert permission_should_ask({"toolCall": {"title": "datapyn_chart", "kind": "other"}}) is False
    assert permission_should_ask({"toolCall": {"name": "datapyn_snapshot"}}) is False
    assert permission_should_reject({"toolCall": {"name": "datapyn_inspect"}}) is False


def test_permission_asks_only_for_destructive_sql():
    from src.services.pynia.acp.permission import permission_should_ask

    assert permission_should_ask({"toolCall": {"rawInput": {"command": "DROP TABLE foo"}}}) is True
    assert permission_should_ask({"toolCall": {"rawInput": {"sql": "DELETE FROM users"}}}) is True
    assert permission_should_ask({"toolCall": {"rawInput": {"command": "UPDATE accounts SET x=1"}}}) is True
    assert permission_should_ask({"toolCall": {"rawInput": {"sql": "TRUNCATE TABLE logs"}}}) is True
    assert permission_should_ask({"toolCall": {"title": "Update chart", "kind": "execute"}}) is False
    assert permission_should_ask({"toolCall": {"rawInput": {"sql": "SELECT * FROM users"}}}) is False
    assert permission_should_ask({"toolCall": {"kind": "delete", "title": "Remove file"}}) is True


def test_composer_selectors_from_acp_and_saved_prefs():
    from src.services.pynia.acp.session_config import composer_selectors

    snapshot = {
        "configOptions": [
            {
                "id": "model",
                "category": "model",
                "name": "Model",
                "currentValue": "sonnet",
                "options": [
                    {"value": "sonnet", "name": "Sonnet"},
                    {"value": "opus", "name": "Opus"},
                ],
            },
            {
                "id": "thought_level",
                "category": "thought_level",
                "currentValue": "high",
                "options": [{"value": "high", "name": "High"}, {"value": "low", "name": "Low"}],
            },
        ]
    }
    sel = composer_selectors(snapshot)
    assert sel["model"]["current"] == "sonnet"
    assert sel["reasoning"]["current"] == "high"
    assert sel["reasoning"]["hidden"] is False
    preferred = composer_selectors(snapshot, model_id="opus", thought_level="low")
    assert preferred["model"]["current"] == "opus"
    assert preferred["reasoning"]["current"] == "low"
    foreign = composer_selectors(snapshot, model_id="gpt-4.1", thought_level="xhigh")
    assert foreign["model"]["current"] == "sonnet"
    assert foreign["reasoning"]["current"] == "high"
    assert all(item["value"] != "gpt-4.1" for item in foreign["model"]["values"])
    empty = composer_selectors({}, model_id="gpt-4.1", thought_level="low")
    assert empty["model"]["hidden"] is True
    assert empty["model"]["values"] == []
    assert empty["reasoning"]["hidden"] is True
    assert empty["reasoning"]["values"] == []
    loading = composer_selectors({}, loading=True)
    assert loading["model"]["loading"] is True
    assert loading["model"]["hidden"] is False
    assert loading["reasoning"]["hidden"] is True


def test_merge_config_snapshot_keeps_option_lists():
    from src.services.pynia.acp.session_config import composer_selectors, merge_config_snapshot

    previous = {
        "sessionId": "sess-1",
        "configOptions": [
            {
                "id": "model",
                "category": "model",
                "currentValue": "sonnet",
                "options": [
                    {"value": "sonnet", "name": "Sonnet"},
                    {"value": "opus", "name": "Opus"},
                ],
            },
            {
                "id": "thought_level",
                "category": "thought_level",
                "currentValue": "low",
                "options": [{"value": "low", "name": "Low"}, {"value": "high", "name": "High"}],
            },
        ],
    }
    incoming = {
        "configOptions": [
            {"id": "model", "category": "model", "currentValue": "opus"},
            {"id": "thought_level", "category": "thought_level", "currentValue": "high"},
        ]
    }
    merged = merge_config_snapshot(previous, incoming)
    sel = composer_selectors(merged)
    assert sel["model"]["current"] == "opus"
    assert {item["value"] for item in sel["model"]["values"]} == {"sonnet", "opus"}
    assert sel["model"]["hidden"] is False
    assert sel["reasoning"]["current"] == "high"
    assert sel["reasoning"]["hidden"] is False
    wiped = merge_config_snapshot(previous, {"configOptions": []})
    assert wiped["configOptions"] == previous["configOptions"]


def test_composer_selectors_config_id_legacy_models_and_mode():
    from src.services.pynia.acp.session_config import composer_selectors, filter_values

    sel = composer_selectors(
        {
            "configOptions": [
                {
                    "configId": "model",
                    "category": "model",
                    "currentValue": "a",
                    "options": [
                        {"id": "a", "name": "Alpha", "description": "fast"},
                        {"value": "b", "name": "Beta"},
                    ],
                },
                {
                    "id": "mode",
                    "category": "mode",
                    "currentValue": "ask",
                    "options": [{"value": "ask", "name": "Ask"}, {"value": "bypass", "name": "Bypass"}],
                },
            ]
        }
    )
    assert {item["value"] for item in sel["model"]["values"]} == {"a", "b"}
    assert sel["model"]["values"][0]["description"] == "fast"
    assert sel["reasoning"]["hidden"] is True
    assert all(item["value"] != "ask" for item in sel["model"]["values"])

    legacy = composer_selectors(
        {
            "models": {
                "availableModels": [{"modelId": "sonnet", "name": "Sonnet"}],
                "currentModelId": "sonnet",
            }
        }
    )
    assert legacy["model"]["current"] == "sonnet"
    assert legacy["model"]["hidden"] is False
    assert legacy["reasoning"]["hidden"] is True

    values = [
        {"value": "gpt-5", "name": "GPT-5", "description": "flagship"},
        {"value": "sonnet", "name": "Claude Sonnet"},
    ]
    assert [item["value"] for item in filter_values(values, "son")] == ["sonnet"]
    assert [item["value"] for item in filter_values(values, "FLAG")] == ["gpt-5"]
    assert len(filter_values(values, "")) == 2


def test_prompt_parts_include_image_attachments():
    from src.services.pynia.acp.turn_context import format_acp_prompt_parts

    parts = format_acp_prompt_parts(
        "o que e isso?",
        {"tab_id": "t1"},
        attachments=[
            {
                "kind": "image",
                "name": "print.png",
                "mime": "image/png",
                "data": "aGVsbG8=",
            }
        ],
    )
    images = [p for p in parts if p.get("type") == "image"]
    assert len(images) == 1
    assert images[0]["data"] == "aGVsbG8="
    assert images[0]["mimeType"] == "image/png"
    assert parts[-1]["text"] == "o que e isso?"


def test_attachments_normalize_and_prompt_blocks():
    from src.services.pynia.acp.attachments import (
        attachments_from_image_bytes,
        display_attachments,
        normalize_attachments,
        prompt_blocks_for_attachments,
    )

    raw = attachments_from_image_bytes(b"\x89PNG", name="shot.png")
    assert raw and raw["kind"] == "image"
    files = normalize_attachments([raw, {"kind": "file", "name": "a.sql", "text": "SELECT 1"}])
    assert len(files) == 2
    blocks = prompt_blocks_for_attachments(files)
    assert blocks[0]["type"] == "image"
    assert "SELECT 1" in blocks[1]["text"]
    shown = display_attachments(files)
    assert shown[0]["src"].startswith("data:image/png;base64,")
