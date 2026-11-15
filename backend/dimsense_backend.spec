# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

BACKEND_DIR = Path(SPECPATH)
PROJECT_ROOT = BACKEND_DIR.parent
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
UPLOADS_DIR = BACKEND_DIR / "uploads"

datas = [(str(FRONTEND_DIST), "frontend/dist")]
if UPLOADS_DIR.is_dir():
    datas.append((str(UPLOADS_DIR), "uploads"))

hiddenimports = [
    "uvicorn",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "fastapi",
    "sqlalchemy",
    "greenlet",      # required by sqlalchemy.ext.asyncio; not pulled in by static analysis
    "aiosqlite",
    "pandas",
    "numpy",
    "multipart",
    # Security Onion connector (elasticsearch-py 8.x and its transport layer)
    "elasticsearch",
    "elasticsearch.helpers",
    "elasticsearch._sync.client",
    "elasticsearch.exceptions",
    "elastic_transport",
    "elastic_transport._transport",
    "elastic_transport._node",
    "elastic_transport._node._http_urllib3",   # sync urllib3 node used by the connector
    "elastic_transport._node._urllib3_chain_certs",
    # NOTE: elastic_transport._node._http_aiohttp is intentionally omitted;
    # aiohttp is not installed and the connector only uses the sync client.
    "urllib3",
    "urllib3.util.ssl_",
    "certifi",
]

a = Analysis(
    [str(BACKEND_DIR / "main.py")],
    pathex=[str(BACKEND_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="dimsense-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
