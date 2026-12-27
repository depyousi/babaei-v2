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
