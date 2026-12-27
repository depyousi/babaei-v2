import unittest
from services.panel_manager import build_panel_registry
from adapters.base import PanelError


class PanelManagerTests(unittest.TestCase):
    def test_builds_two_named_adapters_without_network(self):
        env = {"PANELS_JSON": '[{"key":"primary","type":"nexora","base_url":"https://nx.invalid","api_token":"test-token","template_id":2},{"key":"legacy","type":"sanaei","base_url":"https://sx.invalid","api_token":"test-token","inbound_ids":[1],"sub_base_url":"https://sub.invalid"}]',
               "DEFAULT_PANEL": "primary"}
        registry = build_panel_registry(env)
        self.assertEqual(registry.default, "primary")
        self.assertEqual(type(registry.get("primary")).__name__, "NexoraAdapter")
        self.assertEqual(type(registry.get("legacy")).__name__, "SanaeiAdapter")

    def test_rejects_public_http_panel_urls(self):
        with self.assertRaises(PanelError):
            build_panel_registry({"PANELS_JSON": '[{"key":"a","type":"nexora","base_url":"http://panel.example","api_token":"secret","template_id":1}]'})

    def test_allows_private_http_panel_but_not_public_http(self):
        registry = build_panel_registry({"PANELS_JSON": '[{"key":"lan","type":"nexora","base_url":"http://10.0.0.5:8080","api_token":"x","template_id":1}]'})
        self.assertEqual(registry.default, "lan")

    def test_rejects_missing_secrets_and_duplicate_keys(self):
        with self.assertRaises(PanelError):
            build_panel_registry({"PANELS_JSON": '[{"key":"a","type":"nexora","base_url":"https://x.invalid"}]'})
        with self.assertRaises(PanelError):
            build_panel_registry({"PANELS_JSON": '[{"key":"a","type":"nexora","base_url":"https://x.invalid","api_token":"x","template_id":1},{"key":"a","type":"sanaei","base_url":"https://y.invalid","api_token":"y","inbound_ids":[1],"sub_base_url":"https://sub.invalid"}]'})


if __name__ == "__main__":
    unittest.main()
