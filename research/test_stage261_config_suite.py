"""Stage 2.6.1 Production Configuration & Secret Validation Suite (L-2)."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent
ISO_DIR = ROOT_DIR / "stage261_isolated_workspace"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(ISO_DIR) not in sys.path:
    sys.path.insert(0, str(ISO_DIR))

from stage261_isolated_workspace.test_loader import load_isolated_backend_modules  # noqa: E402


class Stage261ConfigSecurityTests(unittest.TestCase):
    """Verify L-2 startup config validation, DEBUG=False default, and secret non-exposure."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = Path(tempfile.mkdtemp(prefix="applyflow_s261_cfg_"))
        cls.cfg_mod, cls.db_mod, cls.app_mod = load_isolated_backend_modules(
            db_url=f"sqlite:///{cls.tmp_dir / 's261_cfg.db'}",
            upload_dir=str(cls.tmp_dir / "uploads"),
            jwt_secret="stage261-initial-valid-32-char-secret!!",
        )
        cls._env_backup = {
            k: os.environ.get(k)
            for k in ("ENVIRONMENT", "DEBUG", "JWT_SECRET", "SECRET_KEY", "ALLOWED_ORIGINS")
        }

    @classmethod
    def tearDownClass(cls) -> None:
        for k, v in cls._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls.db_mod.engine.dispose()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def test_01_debug_disabled_by_default_and_production_rejects_weak_secrets(self) -> None:
        os.environ.pop("DEBUG", None)
        self.assertFalse(self.cfg_mod.settings.DEBUG)

        os.environ["ENVIRONMENT"] = "production"
        os.environ["JWT_SECRET"] = "dev-secret-change-me"
        with self.assertRaises(RuntimeError) as ctx_default:
            self.app_mod.validate_startup_configuration()
        self.assertIn("JWT_SECRET", str(ctx_default.exception))

        os.environ["JWT_SECRET"] = "short"
        with self.assertRaises(RuntimeError) as ctx_short:
            self.app_mod.validate_startup_configuration()
        self.assertIn("32 characters", str(ctx_short.exception))

        os.environ["JWT_SECRET"] = "prod-strong-unique-random-secret-at-least-32-chars"
        os.environ["DEBUG"] = "true"
        with self.assertRaises(RuntimeError) as ctx_dbg:
            self.app_mod.validate_startup_configuration()
        self.assertIn("DEBUG must be disabled", str(ctx_dbg.exception))

        os.environ["DEBUG"] = "false"
        os.environ["ALLOWED_ORIGINS"] = "*"
        with self.assertRaises(RuntimeError) as ctx_cors:
            self.app_mod.validate_startup_configuration()
        self.assertIn("Wildcard CORS", str(ctx_cors.exception))

        os.environ["ALLOWED_ORIGINS"] = "https://app.applyflow.example"
        valid = self.app_mod.validate_startup_configuration()
        self.assertTrue(valid["config_valid"])
        self.assertFalse(valid["debug_enabled"])

    def test_02_health_endpoint_never_exposes_secrets_and_reports_config_status(self) -> None:
        os.environ["ENVIRONMENT"] = "production"
        os.environ["DEBUG"] = "false"
        os.environ["JWT_SECRET"] = "prod-strong-unique-random-secret-at-least-32-chars"
        os.environ["ALLOWED_ORIGINS"] = "https://app.applyflow.example"

        with TestClient(self.app_mod.app) as client:
            r = client.get("/health")
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertTrue(body["security_config_valid"])
            self.assertFalse(body["debug"])
            self.assertTrue(body["rate_limiting_enabled"])
            self.assertNotIn("prod-strong-unique-random-secret", r.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
