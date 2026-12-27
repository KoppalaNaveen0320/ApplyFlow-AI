"""Deterministic, CWD-independent launcher for the ApplyFlow AI staging frontend.

Always loads the exact module at stage28_staging/serve_staging_frontend.py by absolute
path (bypassing sys.path ordering and stale module caching) and refuses to bind an
already-occupied port.
"""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import sys
from types import ModuleType

STAGING_ROOT = Path(__file__).resolve().parent
SERVER_MODULE_PATH = (STAGING_ROOT / "serve_staging_frontend.py").resolve()
EXPECTED_FRONTEND_DIR = (STAGING_ROOT / "frontend").resolve()
EXPLICIT_MODULE_NAME = "applyflow_stage28_staging_frontend"


def load_staging_frontend_module(*, force_reload: bool = True) -> ModuleType:
    """Load stage28_staging/serve_staging_frontend.py explicitly by absolute path."""
    if not SERVER_MODULE_PATH.is_file():
        raise FileNotFoundError(f"Staging frontend server module not found: {SERVER_MODULE_PATH}")

    if force_reload and EXPLICIT_MODULE_NAME in sys.modules:
        del sys.modules[EXPLICIT_MODULE_NAME]

    spec = importlib.util.spec_from_file_location(EXPLICIT_MODULE_NAME, SERVER_MODULE_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to build import spec for {SERVER_MODULE_PATH}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[EXPLICIT_MODULE_NAME] = module
    spec.loader.exec_module(module)

    loaded_file = Path(module.__file__).resolve()
    if loaded_file != SERVER_MODULE_PATH:
        raise RuntimeError(f"Module path mismatch: expected {SERVER_MODULE_PATH}, got {loaded_file}")
    if Path(module.FRONTEND_DIR).resolve() != EXPECTED_FRONTEND_DIR:
        raise RuntimeError(
            f"Frontend root mismatch: expected {EXPECTED_FRONTEND_DIR}, got {module.FRONTEND_DIR}"
        )
    if "/automation" not in module.CLEAN_ROUTES:
        raise RuntimeError(f"Expected '/automation' route missing in {loaded_file}")
    if not Path(module.CLEAN_ROUTES["/automation"]).resolve().is_file():
        raise RuntimeError(f"Missing target file for '/automation': {module.CLEAN_ROUTES['/automation']}")

    return module


def main() -> int:
    parser = argparse.ArgumentParser(description="Start ApplyFlow AI staging frontend deterministically")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5588, help="Bind port (default: 5588)")
    parser.add_argument("--backend-port", type=int, default=8089, help="Local FastAPI backend port for /api proxy")
    args = parser.parse_args()

    module = load_staging_frontend_module(force_reload=True)
    try:
        server = module.create_server(args.host, args.port, backend_port=args.backend_port)
    except OSError as exc:
        print(
            f"ERROR: Port {args.port} on {args.host} is already in use ({exc}). "
            f"Refusing to start a duplicate server or terminate the existing process.",
            file=sys.stderr,
        )
        return 1

    module.log_startup_info(args.host, args.port, backend_port=args.backend_port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping staging frontend server...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
