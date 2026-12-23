# -*- mode: python ; coding: utf-8 -*-
"""Headless runtime; no Qt frontend or GUI Matplotlib backend."""
from pathlib import Path
import shutil
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPEC).resolve().parents[2]
sys.path.insert(0, str(ROOT / "source"))
from datapyn_runtime.distribution import PACKAGED_DISTRIBUTIONS

hiddenimports = [
    "datapyn_runtime",
    "datapyn_runtime.__main__",
    "src.database.database_connector",
    "src.database.query_stream_exporter",
    "src.utils.sql_parameter_service",
    "pandas",
    "numpy",
    "polars",
    "pyarrow",
    "pyarrow.parquet",
    "pyarrow.csv",
    "pyodbc",
    "pymssql",
    "psycopg2",
    "pymysql",
    "mysql.connector",
    "databricks.sql",
    "databricks.sqlalchemy",
    "azure.identity",
    "azure.cosmos",
    "pymongo",
    "bson",
    "dns.resolver",
    "openpyxl",
    "fastexcel",
    "matplotlib.pyplot",
    "plotly.express",
    "plotly.graph_objects",
    "sqlparse",
    "sqlglot",
    "jedi",
    "jinja2",
    "cryptography",
    "keyring",
    "paramiko",
    "bcrypt",
    "nacl",
    "pytds",
    "sqlalchemy_pytds",
    "spnego",
    "OpenSSL",
    "src.database.sqlserver_network_auth",
    "src.database.sqlserver_network_dialect",
    "src.services.pynia.acp.client_transport",
    "src.services.pynia.acp.activity",
    "src.services.pynia.acp.mcp_helpers",
    "src.services.pynia.acp.permission",
    "src.services.pynia.acp.session_config",
    "src.services.pynia.acp.turn_context",
    "src.services.pynia.tools.definitions",
    "src.services.entity_metadata_service",
]
for package in ("datapyn_runtime", "sqlglot.dialects", "sqlalchemy.dialects", "mysql.connector", "databricks.sqlalchemy", "keyring.backends", "plotly.graph_objs", "bson"):
    hiddenimports += collect_submodules(package)
# Query kernels use the synchronous Cosmos API; its async optional transport
# must not pull an unrelated aiohttp dependency into the frozen runtime.
hiddenimports += collect_submodules("azure.cosmos", filter=lambda name: not name.startswith("azure.cosmos.aio"))
for package in ("pytds", "sqlalchemy_pytds", "spnego", "OpenSSL", *( ("sspilib",) if sys.platform == "win32" else ("gssapi", "krb5") )):
    hiddenimports += collect_submodules(package)

datas = [(str(path), "src/language") for path in (ROOT / "source/src/language").glob("*.json")]
for distribution in PACKAGED_DISTRIBUTIONS:
    datas += copy_metadata(distribution, recursive=True)
datas = list(dict.fromkeys(datas))
for executable in ("uv", "ruff"):
    tool_path = shutil.which(executable)
    if tool_path:
        datas.append((tool_path, "."))
    else:
        raise RuntimeError(f"{executable} is required to build the extensible desktop runtime")
for package in ("pandas", "polars", "pyarrow", "matplotlib", "plotly", "jedi", "parso", "databricks.sql", "azure.identity"):
    datas += collect_data_files(package)

analysis = Analysis(
    [str(ROOT / "scripts/tauri/runtime_entry.py")],
    pathex=[str(ROOT / "source")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={"matplotlib": {"backends": ["Agg"]}},
    runtime_hooks=[],
    excludes=["PyQt6", "PyQt5", "PySide6", "PySide2", "qtawesome", "qt_material", "tkinter", "IPython", "pytest", "pandas.tests", "numpy.tests", "pyarrow.tests"],
    noarchive=False,
)
archive = PYZ(analysis.pure)
# One file unpacks itself at every start, for about ten seconds. Windows gets a
# folder instead. The other systems still bundle one file, as Tauri expects.
UNPACKED = sys.platform == "win32"
executable = EXE(
    archive,
    analysis.scripts,
    *([] if UNPACKED else [analysis.binaries, analysis.datas]),
    [],
    exclude_binaries=UNPACKED,
    name="datapyn-runtime",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
if UNPACKED:
    COLLECT(executable, analysis.binaries, analysis.datas, strip=False, upx=False, name="datapyn-runtime")
