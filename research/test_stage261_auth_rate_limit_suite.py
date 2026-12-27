"""Stage 2.6.1 Authentication Rate Limiting Verification Suite (M-2)."""

from __future__ import annotations

from datetime import timedelta
import logging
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


class Stage261AuthRateLimitTests(unittest.TestCase):
    """Verify per-IP/per-account login & registration throttling, window recovery, and zero secret logging."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = Path(tempfile.mkdtemp(prefix="applyflow_s261_rl_"))
        cls.upload_dir = cls.tmp_dir / "uploads"
        cls.upload_dir.mkdir(parents=True, exist_ok=True)
        cls.cfg_mod, cls.db_mod, cls.app_mod = load_isolated_backend_modules(
            db_url=f"sqlite:///{cls.tmp_dir / 's261_rl.db'}",
            upload_dir=str(cls.upload_dir),
            jwt_secret="stage261-ratelimit-test-secret-32c!",
        )
        cls.s = cls.cfg_mod.settings
        cls._orig_limits = (
            cls.s.AUTH_RATE_LIMIT_ENABLED,
            cls.s.AUTH_LOGIN_IP_LIMIT,
            cls.s.AUTH_LOGIN_ACCOUNT_LIMIT,
            cls.s.AUTH_REGISTER_IP_LIMIT,
            cls.s.AUTH_REGISTER_ACCOUNT_LIMIT,
        )
        cls.s.AUTH_RATE_LIMIT_ENABLED = True
        cls.s.AUTH_LOGIN_IP_LIMIT = 8
        cls.s.AUTH_LOGIN_ACCOUNT_LIMIT = 3
        cls.s.AUTH_REGISTER_IP_LIMIT = 5
        cls.s.AUTH_REGISTER_ACCOUNT_LIMIT = 2

        cls._orig_trusted_proxy = os.environ.get("TRUSTED_PROXY_IPS")
        os.environ["TRUSTED_PROXY_IPS"] = "testclient"
        cls.db_mod.Base.metadata.create_all(bind=cls.db_mod.engine)
        cls.client = TestClient(cls.app_mod.app)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._orig_trusted_proxy is None:
            os.environ.pop("TRUSTED_PROXY_IPS", None)
        else:
            os.environ["TRUSTED_PROXY_IPS"] = cls._orig_trusted_proxy
        (
            cls.s.AUTH_RATE_LIMIT_ENABLED,
            cls.s.AUTH_LOGIN_IP_LIMIT,
            cls.s.AUTH_LOGIN_ACCOUNT_LIMIT,
            cls.s.AUTH_REGISTER_IP_LIMIT,
            cls.s.AUTH_REGISTER_ACCOUNT_LIMIT,
        ) = cls._orig_limits
        cls.db_mod.engine.dispose()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def test_01_login_brute_force_returns_429_without_permanently_locking_legitimate_users(self) -> None:
        reg = self.client.post(
            "/auth/register/",
            headers={"X-Forwarded-For": "203.0.113.10"},
            json={"email": "victim@example.com", "full_name": "Victim", "password": "CorrectPassword123!"},
        )
        self.assertEqual(reg.status_code, 201)

        # 3 wrong attempts from the same attacker IP trigger per-(account, IP) 429 on 4th attempt
        for i in range(3):
            bad = self.client.post(
                "/auth/login/",
                headers={"X-Forwarded-For": "198.51.100.50"},
                json={"email": "victim@example.com", "password": f"WrongPass{i}"},
            )
            self.assertEqual(bad.status_code, 401)

        blocked = self.client.post(
            "/auth/login/",
            headers={"X-Forwarded-For": "198.51.100.50"},
            json={"email": "victim@example.com", "password": "WrongPassFinal"},
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)

        # Legitimate victim on distinct clean IP is NOT globally locked out (Stage 2.6.3 anti-DoS)
        victim_clean = self.client.post(
            "/auth/login/",
            headers={"X-Forwarded-For": "203.0.113.10"},
            json={"email": "victim@example.com", "password": "CorrectPassword123!"},
        )
        self.assertEqual(victim_clean.status_code, 200)

        # Legitimate OTHER user on distinct IP is completely unaffected
        reg2 = self.client.post(
            "/auth/register/",
            headers={"X-Forwarded-For": "203.0.113.99"},
            json={"email": "other.legit@example.com", "full_name": "Other User", "password": "OtherPass123!"},
        )
        self.assertEqual(reg2.status_code, 201)
        ok_other = self.client.post(
            "/auth/login/",
            headers={"X-Forwarded-For": "203.0.113.99"},
            json={"email": "other.legit@example.com", "password": "OtherPass123!"},
        )
        self.assertEqual(ok_other.status_code, 200)

        # Simulate window expiry: victim recovers automatically and resets account streak on valid login
        from models.rate_limit import AuthRateLimitBucket  # noqa: E402

        with self.db_mod.SessionLocal() as db:
            for row in db.query(AuthRateLimitBucket).all():
                row.window_started_at = row.window_started_at - timedelta(seconds=600)
            db.commit()

        recovered = self.client.post(
            "/auth/login/",
            headers={"X-Forwarded-For": "203.0.113.10"},
            json={"email": "victim@example.com", "password": "CorrectPassword123!"},
        )
        self.assertEqual(recovered.status_code, 200)

    def test_02_per_ip_login_flood_and_registration_abuse_throttled(self) -> None:
        # Different emails from same attacker IP -> per-IP login bucket triggers 429 at attempt > 8
        statuses = []
        for i in range(10):
            r = self.client.post(
                "/auth/login/",
                headers={"X-Forwarded-For": "192.0.2.77"},
                json={"email": f"spray{i}@example.com", "password": "GuessPassword1!"},
            )
            statuses.append(r.status_code)
        self.assertEqual(statuses[:8], [401] * 8)
        self.assertEqual(statuses[8:], [429, 429])

        # Registration flood from one IP hits 429 after 5 attempts
        reg_codes = []
        for i in range(7):
            r = self.client.post(
                "/auth/register/",
                headers={"X-Forwarded-For": "192.0.2.88"},
                json={"email": f"botuser{i}@example.com", "full_name": "Bot", "password": "BotPassword123!"},
            )
            reg_codes.append(r.status_code)
        self.assertEqual(reg_codes[:5], [201] * 5)
        self.assertEqual(reg_codes[5:], [429, 429])

    def test_03_rate_limit_logs_and_db_buckets_never_expose_passwords_or_secrets(self) -> None:
        from models.rate_limit import AuthRateLimitBucket  # noqa: E402

        secret_pw = "SuperSensitivePassword987!"
        captured_logs: list[str] = []

        class _ListHandler(logging.Handler):
            def emit(self, record):
                captured_logs.append(self.format(record))

        rl_logger = logging.getLogger("applyflow.security.rate_limit")
        handler = _ListHandler()
        rl_logger.addHandler(handler)
        try:
            for _ in range(4):
                self.client.post(
                    "/auth/login/",
                    headers={"X-Forwarded-For": "198.51.100.200"},
                    json={"email": "logcheck@example.com", "password": secret_pw},
                )
        finally:
            rl_logger.removeHandler(handler)

        joined_logs = "\n".join(captured_logs)
        self.assertNotIn(secret_pw, joined_logs)
        self.assertNotIn("logcheck@example.com", joined_logs)
        with self.db_mod.SessionLocal() as db:
            keys = " ".join(b.bucket_key for b in db.query(AuthRateLimitBucket).all())
            self.assertNotIn("logcheck@example.com", keys)
            self.assertNotIn(secret_pw, keys)

    def test_04_untrusted_proxy_ignores_spoofed_xff(self) -> None:
        from starlette.requests import Request  # noqa: E402
        from security.rate_limit import extract_client_ip  # noqa: E402

        prev = os.environ.get("TRUSTED_PROXY_IPS")
        try:
            os.environ["TRUSTED_PROXY_IPS"] = ""
            self.assertEqual(self.s.TRUSTED_PROXY_IPS, [])
            req = Request({"type": "http", "headers": [(b"x-forwarded-for", b"198.51.100.99")], "client": ("203.0.113.5", 44321)})
            self.assertEqual(extract_client_ip(req), "203.0.113.5")
        finally:
            if prev is None:
                os.environ.pop("TRUSTED_PROXY_IPS", None)
            else:
                os.environ["TRUSTED_PROXY_IPS"] = prev


if __name__ == "__main__":
    unittest.main(verbosity=2)
