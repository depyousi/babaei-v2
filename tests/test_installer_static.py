"""Static safety checks for installer behavior that bash -n cannot detect."""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]


class InstallerStaticTests(unittest.TestCase):
    def test_installer_help_exits_without_installing(self):
        result = subprocess.run(
            ["bash", str(ROOT / "install.sh"), "--help"],
            cwd=ROOT, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage:", result.stdout)

    def test_terminal_setup_is_limited_to_admin_credentials(self):
        install_source = (ROOT / "install.sh").read_text(encoding="utf-8")
        config_source = (ROOT / "scripts" / "configure_install.py").read_text(encoding="utf-8")
        self.assertNotIn("read -r -p", install_source)
        self.assertIn("نام کاربری مدیر پنل", config_source)
        self.assertIn("رمز عبور مدیر پنل", config_source)
        self.assertNotIn('ask("Telegram bot token"', config_source)
        self.assertNotIn('ask("Panel API token"', config_source)
        self.assertNotIn('ask("Owner Center', config_source)

    def test_bot_is_not_enabled_before_web_setup(self):
        install_source = (ROOT / "install.sh").read_text(encoding="utf-8")
        sudoers = (ROOT / "deploy" / "babaei-v2.sudoers").read_text(encoding="utf-8")
        self.assertIn("systemctl enable --now babaei-v2-web.service", install_source)
        self.assertNotIn("systemctl enable --now babaei-v2-bot.service", install_source)
        self.assertIn("systemctl enable babaei-v2-bot.service", sudoers)

    def test_installer_has_no_escaped_newline_shell_tokens(self):
        source = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertNotIn('>&2\\n  echo', source)
        self.assertNotIn('repository."\\necho', source)


if __name__ == "__main__":
    unittest.main()
