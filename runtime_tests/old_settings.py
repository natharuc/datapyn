"""Files as the old DataPyn, made in PyQt6, left them.

The texts in the tests were recorded from the real Qt before that application left
the repository. Its last copy is in the tag tauri-v1.4.1.
"""
import os

# The keys that the old version used before the person changed any.
OLD_SHORTCUTS = {
    "execute_sql": "F5", "execute_all": "Ctrl+F5", "execute_block_advance": "Shift+Return", "clear_results": "Ctrl+Shift+L",
    "open_file": "Ctrl+O", "save_file": "Ctrl+S", "save_as": "Ctrl+Shift+S", "export_script": "Ctrl+Shift+E", "new_tab": "Ctrl+T",
    "new_session": "Ctrl+N", "close_tab": "Ctrl+W", "add_block": "Ctrl+Shift+B", "find": "Ctrl+F", "replace": "Ctrl+H",
    "format_code": "Ctrl+Shift+F", "show_entity_info": "Alt+F1", "force_autocomplete": "Ctrl+.", "manage_connections": "Ctrl+Shift+M",
    "new_connection": "Ctrl+Shift+D", "reload_schema": "Ctrl+Shift+T", "settings": "Ctrl+,", "copy_with_headers": "Ctrl+Shift+C",
    "exit_app": "Ctrl+Q", "restore_view": "Ctrl+Shift+R", "reset_layout": "Ctrl+Shift+Alt+R", "editor_newline": "",
    "editor_duplicate_line": "Ctrl+D", "editor_cut_line": "Ctrl+L", "editor_transpose_line": "", "editor_lowercase": "Ctrl+U",
    "editor_uppercase": "Ctrl+Shift+U", "editor_delete_line": "Ctrl+Shift+K"}


def old_ini(path, text):
    """Write a settings file. Qt ends the lines as the system does."""
    path.write_bytes(text.replace("\n", os.linesep).encode("utf-8"))
