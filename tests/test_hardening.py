"""Regression tests for blank environment values, empty passwords and custom exceptions."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import config
from app import create_app
from db import get_db
from models.user import User, hash_password
from pipeline.clean import CleanStage, remember_number
from pipeline.errors import (DuplicateRecordError, InvalidValueError, MissingFieldError,
                             PipelineError, SourceFormatError, SourceNotFoundError, StageFailed)
from pipeline.validate import ValidateStage
from scripts import seed
from tests.base import AppTestCase
from tests.test_pipeline import fresh_context, row


class TestBlankEnvironmentValues(unittest.TestCase):
    def test_blank_values_in_dot_env_do_not_override_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("DATABASE_PATH=\nSEED_ADMIN_PASSWORD=\nSECRET_KEY=abc\n"
                                "# comment\nPSGC_API_BASE=https://example.test/api\n",
                                encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=True):
                config.load_env_file(env_file)
                self.assertNotIn("DATABASE_PATH", os.environ)
                self.assertNotIn("SEED_ADMIN_PASSWORD", os.environ)
                self.assertEqual(os.environ["SECRET_KEY"], "abc")
                self.assertEqual(os.environ["PSGC_API_BASE"], "https://example.test/api")
                self.assertTrue(config._database_path().endswith("pension_tracker.db"))

    def test_blank_variables_still_use_defaults_when_set_directly(self):
        blank = {"DATABASE_PATH": "", "NAGER_API_BASE": "", "PSGC_API_BASE": ""}
        with mock.patch.dict(os.environ, blank, clear=True):
            from services import holidays, psgc
            self.assertTrue(config._database_path().endswith("pension_tracker.db"))
            self.assertEqual(holidays._base_url(), "https://date.nager.at/api/v3")
            self.assertEqual(psgc._base_url(), "https://psgc.gitlab.io/api")


class TestSeedPasswords(unittest.TestCase):
    def run_seed(self, env):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app({"TESTING": True, "DATABASE": str(Path(tmp) / "s.db"),
                              "DATA_DIR": tmp, "CSRF_ENABLED": False, "SECRET_KEY": "k"})
            with mock.patch("app.create_app", return_value=app), \
                    mock.patch.dict(os.environ, env, clear=True):
                code = seed.main(["--empty"])
            client = app.test_client()
            ok = client.post("/api/auth/login", json={"username": "admin01",
                                                       "password": "Admin@12345"}).status_code
            blank = client.post("/api/auth/login", json={"username": "admin01",
                                                          "password": ""}).status_code
            return code, ok, blank

    def test_blank_seed_password_falls_back_to_the_default(self):
        code, ok, blank = self.run_seed({"SEED_ADMIN_PASSWORD": ""})
        self.assertEqual(code, 0)
        self.assertEqual(ok, 200)          # the documented default works
        self.assertEqual(blank, 401)       # an empty password never works

    def test_short_seed_password_is_refused(self):
        code, ok, _ = self.run_seed({"SEED_ADMIN_PASSWORD": "short"})
        self.assertEqual(code, 1)
        self.assertEqual(ok, 401)          # nothing was created


class TestEmptyPasswords(AppTestCase):
    def test_authenticate_rejects_empty_passwords(self):
        self.assertIsNone(User.authenticate("admin", ""))
        self.assertIsNone(User.authenticate("admin", None))
        User.insert({"username": "blank", "full_name": "Blank", "role": "admin"},
                    password_hash=hash_password(""))        # a badly seeded account
        self.assertIsNone(User.authenticate("blank", ""))

    def test_web_and_api_logins_reject_empty_passwords(self):
        client = self.app.test_client()
        self.assertEqual(self.login(client, "admin", "").status_code, 200)   # error page
        self.assertEqual(client.get("/beneficiaries/").status_code, 302)     # still signed out
        api = client.post("/api/auth/login", json={"username": "admin", "password": ""})
        self.assertEqual(api.status_code, 401)


class TestCustomExceptions(unittest.TestCase):
    def test_validate_raises_specific_errors(self):
        stage = ValidateStage(60)
        with self.assertRaises(MissingFieldError):
            stage._check_row(row(last_name=""))
        with self.assertRaises(InvalidValueError):
            stage._check_row(row(birth_date="31/02/1950"))
        with self.assertRaises(PipelineError):             # both are PipelineError children
            stage._check_row(row(beneficiary_no="a!"))

    def test_duplicate_numbers_raise_duplicate_record_error(self):
        seen = set()
        remember_number("IMP-1", seen)
        with self.assertRaises(DuplicateRecordError):
            remember_number("IMP-1", seen)
        context = fresh_context()
        out = CleanStage().run([row(), row(_row=3)], context)
        self.assertEqual(len(out), 1)
        self.assertIn("more than once", context["rejected"][0]["error"])

    def test_every_pipeline_error_is_a_pipeline_error(self):
        for error in (SourceNotFoundError, SourceFormatError, MissingFieldError,
                      InvalidValueError, DuplicateRecordError, StageFailed):
            self.assertTrue(issubclass(error, PipelineError), error.__name__)
        with self.assertRaises(PipelineError):
            raise PipelineError("base class")


if __name__ == "__main__":
    unittest.main()
