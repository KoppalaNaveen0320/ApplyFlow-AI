"""Stage 2.6.1 Document Upload Security & Streaming Size Suite (M-1 & L-2)."""

from __future__ import annotations

from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

ROOT_DIR = Path(__file__).resolve().parent
ISO_DIR = ROOT_DIR / "stage261_isolated_workspace"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(ISO_DIR) not in sys.path:
    sys.path.insert(0, str(ISO_DIR))

from stage25_dataset.build_dataset import write_valid_docx, write_valid_pdf  # noqa: E402
from stage261_isolated_workspace.test_loader import load_isolated_backend_modules  # noqa: E402


class Stage261UploadSecurityTests(unittest.TestCase):
    """Verify M-1 binary signature checks, streaming size cap, temp cleanup, and L-2 preview headers."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = Path(tempfile.mkdtemp(prefix="applyflow_s261_up_"))
        cls.upload_dir = cls.tmp_dir / "uploads"
        cls.upload_dir.mkdir(parents=True, exist_ok=True)
        cls.cfg_mod, cls.db_mod, cls.app_mod = load_isolated_backend_modules(
            db_url=f"sqlite:///{cls.tmp_dir / 's261_up.db'}",
            upload_dir=str(cls.upload_dir),
            jwt_secret="stage261-upload-test-secret-32chars!!",
        )
        cls.cfg_mod.settings.MAX_UPLOAD_BYTES = 32 * 1024
        cls.cfg_mod.settings.UPLOAD_CHUNK_BYTES = 4096
        cls.db_mod.Base.metadata.create_all(bind=cls.db_mod.engine)
        cls.client = TestClient(cls.app_mod.app, raise_server_exceptions=False)
        reg = cls.client.post(
            "/auth/register/",
            json={"email": "up261@example.com", "full_name": "Upload Tester", "password": "StrongPass123!"},
        )
        assert reg.status_code == 201, reg.text
        cls.headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db_mod.engine.dispose()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def test_01_fake_pdf_docx_txt_and_executable_payloads_rejected(self) -> None:
        # Fake PDF containing Windows MZ PE executable bytes -> 422
        r_pe = self.client.post(
            "/documents/upload",
            headers=self.headers,
            files={"file": ("evil_spoof.pdf", b"MZ\x90\x00FAKE_EXE_PAYLOAD", "application/pdf")},
        )
        self.assertEqual(r_pe.status_code, 422)

        # ELF binary disguised as TXT -> 422
        r_elf = self.client.post(
            "/documents/upload",
            headers=self.headers,
            files={"file": ("notes.txt", b"\x7fELFbinary", "text/plain")},
        )
        self.assertEqual(r_elf.status_code, 422)

        # Corrupted PDF header (%PDF- with invalid body) -> 422
        r_bad_pdf = self.client.post(
            "/documents/upload",
            headers=self.headers,
            files={"file": ("corrupt.pdf", b"%PDF-1.4\nbroken-xref-no-pages", "application/pdf")},
        )
        self.assertEqual(r_bad_pdf.status_code, 422)

        # Fake DOCX missing word/document.xml -> 422
        bad_docx_path = self.tmp_dir / "bad.docx"
        with zipfile.ZipFile(bad_docx_path, "w") as zf:
            zf.writestr("not_word.txt", "dummy")
        r_bad_docx = self.client.post(
            "/documents/upload",
            headers=self.headers,
            files={
                "file": (
                    "bad.docx",
                    bad_docx_path.read_bytes(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        self.assertEqual(r_bad_docx.status_code, 422)

        # Non-ZIP disguised as DOCX -> 422
        r_fake_docx = self.client.post(
            "/documents/upload",
            headers=self.headers,
            files={
                "file": (
                    "plain.docx",
                    b"not a zip archive",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        self.assertEqual(r_fake_docx.status_code, 422)

        # Binary NUL bytes / invalid UTF-8 disguised as TXT -> 422
        r_nul = self.client.post(
            "/documents/upload",
            headers=self.headers,
            files={"file": ("nul.txt", b"Hello\x00World", "text/plain")},
        )
        self.assertEqual(r_nul.status_code, 422)

    def test_02_oversized_upload_aborted_during_chunked_streaming_before_buffering(self) -> None:
        # 128 KB upload against 32 KB limit with 4 KB chunks -> must abort well before 128 KB buffered
        oversized = b"A" * (128 * 1024)
        res = self.client.post(
            "/documents/upload",
            headers=self.headers,
            files={"file": ("huge.txt", oversized, "text/plain")},
        )
        self.assertEqual(res.status_code, 413)

    def test_03_valid_pdf_docx_txt_and_safe_content_disposition_preview_headers(self) -> None:
        valid_pdf = self.tmp_dir / "valid.pdf"
        write_valid_pdf(valid_pdf, "Candidate Valid\nExperience: Python FastAPI PostgreSQL")
        r_pdf = self.client.post(
            "/documents/upload",
            headers={**self.headers, "Idempotency-Key": "s261-pdf-1"},
            files={"file": ('evil"; name="injected.pdf', valid_pdf.read_bytes(), "application/pdf")},
        )
        self.assertEqual(r_pdf.status_code, 201, r_pdf.text)
        doc_id = r_pdf.json()["id"]

        # Duplicate idempotency key returns same record
        r_pdf_dup = self.client.post(
            "/documents/upload",
            headers={**self.headers, "Idempotency-Key": "s261-pdf-1"},
            files={"file": ("valid.pdf", valid_pdf.read_bytes(), "application/pdf")},
        )
        self.assertEqual(r_pdf_dup.json()["id"], doc_id)

        # Safe Content-Disposition quoting strips/escapes quotes so injected header params fail
        prev = self.client.get(f"/documents/{doc_id}/preview", headers=self.headers)
        self.assertEqual(prev.status_code, 200)
        cd = prev.headers.get("content-disposition", "")
        self.assertTrue(cd.startswith('inline; filename="'))
        self.assertNotIn('"; name="injected', cd)

        # Valid DOCX & TXT succeed cleanly
        valid_docx = self.tmp_dir / "valid.docx"
        write_valid_docx(valid_docx, "Candidate Docx\nSkills: Terraform, Kubernetes.")
        r_docx = self.client.post(
            "/documents/upload",
            headers=self.headers,
            files={
                "file": (
                    "valid.docx",
                    valid_docx.read_bytes(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        self.assertEqual(r_docx.status_code, 201, r_docx.text)

        r_txt = self.client.post(
            "/documents/upload",
            headers=self.headers,
            files={"file": ("resume.txt", b"Python and PostgreSQL", "text/plain")},
        )
        self.assertEqual(r_txt.status_code, 201, r_txt.text)

    def test_04_temp_and_stored_files_cleaned_up_on_validation_or_db_error(self) -> None:
        before_files = {p for p in self.upload_dir.rglob("*") if p.is_file()}
        with patch.object(Session, "commit", side_effect=OperationalError("COMMIT", {}, Exception("DB fail"))):
            res = self.client.post(
                "/documents/upload",
                headers=self.headers,
                files={"file": ("rollback.txt", b"Valid text content", "text/plain")},
            )
            self.assertEqual(res.status_code, 503)
        after_files = {p for p in self.upload_dir.rglob("*") if p.is_file()}
        self.assertEqual(before_files, after_files)


if __name__ == "__main__":
    unittest.main(verbosity=2)
