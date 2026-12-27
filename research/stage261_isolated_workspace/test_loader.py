"""Isolated module loader for Stage 2.6.1 remediated backend working copy."""

from __future__ import annotations

import importlib
import os
from pathlib import Path
import sys

ISOLATED_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ISOLATED_ROOT.parent
ISOLATED_BACKEND = ISOLATED_ROOT / "backend"

_BACKEND_MOD_PREFIXES = (
    "app",
    "config",
    "models",
    "routes",
    "schemas",
    "security",
    "services",
)


def load_isolated_backend_modules(db_url: str, upload_dir: str, jwt_secret: str):
    """Load backend modules strictly from stage261_isolated_workspace/backend."""
    os.environ["DATABASE_URL"] = db_url
    os.environ["UPLOAD_DIR"] = upload_dir
    os.environ["JWT_SECRET"] = jwt_secret

    for p in (str(PROJECT_ROOT), str(ISOLATED_ROOT), str(ISOLATED_BACKEND)):
        if p in sys.path:
            sys.path.remove(p)
    sys.path.insert(0, str(ISOLATED_BACKEND))
    sys.path.insert(1, str(ISOLATED_ROOT))
    sys.path.insert(2, str(PROJECT_ROOT))

    # Flush cached root backend module namespaces so isolated workspace resolves cleanly
    for mod_name in list(sys.modules):
        if mod_name == "backend" or mod_name.startswith("backend."):
            continue
        if any(mod_name == pref or mod_name.startswith(f"{pref}.") for pref in _BACKEND_MOD_PREFIXES):
            del sys.modules[mod_name]

    cfg_mod = importlib.import_module("config")
    db_mod = importlib.import_module("models.database")
    importlib.import_module("models")
    app_mod = importlib.import_module("app")
    assert Path(app_mod.__file__).resolve().parent == ISOLATED_BACKEND.resolve()
    return cfg_mod, db_mod, app_mod
