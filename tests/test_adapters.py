import asyncio
import unittest
from adapters import PanelConfig, PanelRegistry, SanaeiAdapter, NexoraAdapter
from adapters.base import GB, PanelError


class FakeTransport:
    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls = []
        self.closed = False

    async def request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        key = (method.upper(), path)
        value = self.routes.get(key)
        if isinstance(value, Exception):
            raise value
        if callable(value):
            return value(method, path, kwargs)
        return value

    async def close(self):
        self.closed = True


class AdapterTests(unittest.TestCase):
    def test_sanaei_normalizes_client_and_uses_configured_path(self):
        transport = FakeTransport({("GET", "tenant/panel/api/clients/get/alice"): {
            "obj": {"client": {"id": "7", "email": "alice", "subId": "sid",
                     "totalGB": GB, "expiryTime": 1234567890000, "enable": True},
                    "usedTraffic": 42}}})
        adapter = SanaeiAdapter(PanelConfig("sanaei", "https://panel.invalid", "x",
                                            base_path="tenant", sub_base_url="https://sub.invalid",
                                            inbound_ids=(1, 2)), transport)
        client = asyncio.run(adapter.get_client("alice"))
        self.assertEqual(client["email"], "alice")
        self.assertEqual(client["totalGB"], GB)
        self.assertEqual(transport.calls[0][1], "tenant/panel/api/clients/get/alice")
        self.assertEqual(adapter.sub_url("sid"), "https://sub.invalid/sid")

    def test_sanaei_normalizes_current_flat_client_response(self):
        transport = FakeTransport({("GET", "panel/api/clients/get/alice"): {
            "success": True,
            "obj": {"id": 7, "email": "alice", "subId": "sid",
                    "totalGB": GB, "expiryTime": 1234567890000,
                    "enable": True, "traffic": {"up": 12, "down": 30}},
        }})
        adapter = SanaeiAdapter(PanelConfig("sanaei", "https://panel.invalid", "x"), transport)
        client = asyncio.run(adapter.get_client("alice"))
        self.assertEqual(client["id"], 7)
        self.assertEqual(client["usedTraffic"], 42)
        self.assertEqual(client["totalGB"], GB)

    def test_sanaei_handles_empty_api_object(self):
        transport = FakeTransport({("GET", "panel/api/clients/get/alice"): {"obj": None}})
        adapter = SanaeiAdapter(PanelConfig("sanaei", "https://panel.invalid", "x"), transport)
        self.assertIsNone(asyncio.run(adapter.get_client("alice")))

    def test_sanaei_create_requires_inbound_configuration(self):
        adapter = SanaeiAdapter(PanelConfig("sanaei", "https://panel.invalid", "x"), FakeTransport())
        with self.assertRaises(PanelError):
            asyncio.run(adapter.add_client("alice", "sid", GB, 1000))

    def test_nexora_normalizes_and_caches_subscription_url(self):
        transport = FakeTransport({("GET", "tenant/api/v1/users"): {
            "items": [{"id": 9, "name": "alice", "subId": "sid",
                       "subUrl": "https://sub.invalid/sid", "volume": GB,
                       "up": 10, "down": 20, "expiry": 1700000000,
                       "enable": True}]}})
        adapter = NexoraAdapter(PanelConfig("nexora", "https://panel.invalid", "x",
                                            base_path="tenant", template_id=2), transport)
        client = asyncio.run(adapter.get_client("alice"))
        self.assertEqual(client["usedTraffic"], 30)
        self.assertEqual(client["expiryTime"], 1700000000000)
        self.assertEqual(adapter.sub_url("sid"), "https://sub.invalid/sid")

    def test_registry_selects_named_adapter_and_default(self):
        a = SanaeiAdapter(PanelConfig("sanaei", "https://a.invalid", "x", inbound_ids=(1,)), FakeTransport())
        b = NexoraAdapter(PanelConfig("nexora", "https://b.invalid", "x", template_id=2), FakeTransport())
        registry = PanelRegistry({"old": a, "new": b}, default="new")
        self.assertIs(registry.get(), b)
        self.assertIs(registry.get("old"), a)
        with self.assertRaises(PanelError):
            registry.get("missing")

    def test_sanaei_create_sends_expected_payload(self):
        transport = FakeTransport({("POST", "panel/api/clients/add"): {"success": True}})
        adapter = SanaeiAdapter(PanelConfig("sanaei", "https://panel.invalid", "x",
                                            inbound_ids=(4,), flow="vision"), transport)
        email, sub_id = asyncio.run(adapter.create_client(2, 30, "alice"))
        method, path, kwargs = transport.calls[-1]
        self.assertEqual((method, path), ("POST", "panel/api/clients/add"))
        self.assertEqual(kwargs["json"]["client"]["email"], email)
        self.assertEqual(kwargs["json"]["inboundIds"], [4])
        self.assertEqual(kwargs["json"]["client"]["subId"], sub_id)

    def test_nexora_create_uses_configured_template_and_idempotency(self):
        transport = FakeTransport({("GET", "/api/v1/users"): {"items": []}})
        def created(_method, _path, kwargs):
            body = kwargs["json"]
            return {"id": 12, "name": body["name"], "subId": body["subId"],
                    "subUrl": "https://sub.invalid/" + body["subId"],
                    "volume": body["volume"], "expiry": body["expiry"]}
        transport.routes[("POST", "/api/v1/users")] = created
        adapter = NexoraAdapter(PanelConfig("nexora", "https://panel.invalid", "x", template_id=5), transport)
        email, sub_id = asyncio.run(adapter.create_client(1, 30, "alice"))
        post_call = next(call for call in transport.calls if call[0] == "POST")
        self.assertEqual(post_call[2]["json"]["templateIds"], [5])
        self.assertIn("Idempotency-Key", post_call[2]["headers"])
        self.assertEqual(adapter.sub_url(sub_id), "https://sub.invalid/" + sub_id)

    def test_nexora_cleans_up_created_user_when_subscription_url_missing(self):
        get_calls = {"count": 0}
        def get_users(_method, _path, _kwargs):
            get_calls["count"] += 1
            if get_calls["count"] == 1:
                return {"items": []}
            return {"items": [{"id": 22, "name": "alice", "subId": "sid",
                               "subUrl": "", "volume": GB, "expiry": 1700000000}]}
        transport = FakeTransport({("GET", "/api/v1/users"): get_users,
                                   ("POST", "/api/v1/users"): {
                                       "id": 22, "name": "alice", "subId": "sid",
                                       "subUrl": "", "volume": GB, "expiry": 1700000000},
                                   ("DELETE", "/api/v1/users/22"): {"success": True}})
        adapter = NexoraAdapter(PanelConfig("nexora", "https://panel.invalid", "x", template_id=2), transport)
        with self.assertRaises(PanelError):
            asyncio.run(adapter.create_client(1, 30, "alice"))
        self.assertTrue(any(call[0] == "DELETE" and call[1] == "/api/v1/users/22"
                            for call in transport.calls))

    def test_panel_config_repr_does_not_expose_api_token(self):
        config = PanelConfig("nexora", "https://panel.invalid", "super-secret", template_id=1)
        self.assertNotIn("super-secret", repr(config))

    def test_common_unit_helpers(self):
        self.assertEqual(SanaeiAdapter.bytes_to_gb(GB), 1.0)
        self.assertEqual(NexoraAdapter.expire_date(0), "نامحدود")


if __name__ == "__main__":
    unittest.main()
