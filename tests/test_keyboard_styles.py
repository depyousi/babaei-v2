import os
import unittest
from unittest.mock import patch

from keyboards import confirm_buy_kb, main_menu, wallet_kb


class KeyboardStyleTests(unittest.TestCase):
    def test_reply_keyboard_uses_configured_main_style(self):
        with patch.dict(os.environ, {"BABAIE_BUTTON_STYLE_MAIN": "danger"}):
            markup = main_menu()
        self.assertEqual(markup.keyboard[0][0].style, "danger")
        self.assertEqual(markup.keyboard[0][1].style, "danger")

    def test_inline_confirm_buttons_use_success_and_danger_styles(self):
        with patch.dict(os.environ, {
            "BABAIE_BUTTON_STYLE_SUCCESS": "success",
            "BABAIE_BUTTON_STYLE_DANGER": "danger",
        }):
            markup = confirm_buy_kb()
        self.assertEqual(markup.inline_keyboard[0][0].style, "success")
        self.assertEqual(markup.inline_keyboard[0][1].style, "danger")

    def test_invalid_style_falls_back_to_safe_default(self):
        with patch.dict(os.environ, {"BABAIE_BUTTON_STYLE_MAIN": "magenta"}):
            markup = main_menu()
        self.assertEqual(markup.keyboard[0][0].style, "primary")


if __name__ == "__main__":
    unittest.main()
