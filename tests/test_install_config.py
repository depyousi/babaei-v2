import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from dotenv import dotenv_values

SCRIPT = Path(__file__).parents[1] / "scripts" / "configure_install.py"
spec = importlib.util.spec_from_file_location("configure_install", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class InstallConfigTests(unittest.TestCase):
    def test_first_run_prompts_only_for_web_admin_credentials(self):
        import sys
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / "private.env"
            argv = ["configure_install.py", "--env-output", str(env_path),
                    "--db-path", str(Path(tmp) / "store.sqlite3"),
                    "--public-host", "203.0.113.10"]
            with patch.object(sys, "argv", argv), \
                 patch("builtins.input", side_effect=["admin"]), \
                 patch("getpass.getpass", side_effect=["a-very-long-password", "a-very-long-password"]):
                module.main()
            loaded = dotenv_values(env_path)
            self.assertEqual(loaded["BOT_TOKEN"], "SETUP_REQUIRED")
            self.assertEqual(loaded["PANELS_JSON"], "[]")
            self.assertEqual(loaded["OWNER_CENTER_URL"], "")
            self.assertEqual(loaded["PANEL_ADMIN_USER"], "admin")
            self.assertTrue(loaded["PANEL_ADMIN_PASSWORD_HASH"])

    def test_env_writer_round_trips_panel_json_and_escapes_values(self):
        panels = [{"key": "default", "type": "nexora", "base_url": "https://panel.example",
                   "api_token": 'token-with-"quotes"-and-$chars', "template_id": 2}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "private.env"
            module.write_env(path, {"PANELS_JSON": json.dumps(panels, separators=(",", ":")),
                                   "SUPPORT": "@babaei_support"})
            loaded = dotenv_values(path)
            self.assertEqual(json.loads(loaded["PANELS_JSON"]), panels)
            self.assertEqual(loaded["SUPPORT"], "@babaei_support")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
