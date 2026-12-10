"""Fast synthetic tests of the exact preflight parser, without Docker."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CHECK = Path(__file__).with_name("preflight_checks.py").resolve()
VALID_HASH = "$2a$14$" + "A" * 53


def config(gateway_hash=VALID_HASH):
    digest = "@sha256:" + "a" * 64
    password = "0123456789abcdef" * 3
    return {
        "name": "wahy-staging",
        "services": {
            "db": {"image": "postgres" + digest, "environment": {"POSTGRES_PASSWORD": password}},
            "odoo": {"image": "odoo" + digest, "environment": {"PASSWORD": password}},
            "proxy": {"image": "caddy" + digest, "ports": [{"target": 80}, {"target": 443}],
                      "environment": {"STAGING_HOST": "staging.wahyacademy.online",
                                      "STAGING_GATE_HASH": gateway_hash}},
        },
        "networks": {"backend": {"internal": True}},
    }


class PreflightTests(unittest.TestCase):
    def check(self, cfg, success, message, serialized=True):
        with tempfile.TemporaryDirectory() as tmp:
            private = Path(tmp) / "private"
            private.mkdir()
            (private / "odoo.conf").write_text(
                "[options]\nadmin_passwd = fedcba9876543210fedcba9876543210\n"
                "http_interface = 0.0.0.0\nlist_db = False\ndbfilter = ^wahy_staging$\n"
                "proxy_mode = True\nmax_cron_threads = 0\n"
            )
            data = json.dumps(cfg)
            if serialized:
                data = data.replace("$", "$$")
            result = subprocess.run([sys.executable, str(CHECK)], input=data,
                                    text=True, capture_output=True, cwd=tmp)
            self.assertEqual(result.returncode == 0, success, result.stderr)
            self.assertIn(message, result.stdout + result.stderr)

    def test_serialized_valid_hash(self):
        self.check(config(), True, "WAHY_STAGING_PREFLIGHT_OK")

    def test_raw_valid_hash(self):
        self.check(config(), True, "WAHY_STAGING_PREFLIGHT_OK", serialized=False)

    def test_literal_doubled_hash_is_invalid(self):
        self.check(config(VALID_HASH.replace("$", "$$")), False, "Missing valid bcrypt gateway hash")

    def test_invalid_hash(self):
        self.check(config("invalid"), False, "Missing valid bcrypt gateway hash")

    def test_invalid_cost(self):
        self.check(config(VALID_HASH.replace("$14$", "$99$")), False, "Missing valid bcrypt gateway hash")

    def test_unpinned_image(self):
        cfg = config()
        cfg["services"]["odoo"]["image"] = "odoo:20.0-20261203"
        self.check(cfg, False, "Image not pinned: odoo")

    def test_wrong_host(self):
        cfg = config()
        cfg["services"]["proxy"]["environment"]["STAGING_HOST"] = "example.invalid"
        self.check(cfg, False, "Unexpected staging hostname")

    def test_public_database_port(self):
        cfg = config()
        cfg["services"]["db"]["ports"] = [{"target": 5432}]
        self.check(cfg, False, "Database or Odoo published")


if __name__ == "__main__":
    unittest.main(verbosity=2)
