import pathlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from hermes_hub_gateway.adapters.hermes import legacy_patcher  # noqa: E402
import hermes_hub_gateway.parity_routes as parity  # noqa: E402


class FakeRequest:
    def __init__(self, value=None, error=None):
        self.value = value
        self.error = error
        self.query = {}
        self.match_info = {}
        self.path = "/"
        self.headers = {}

    async def json(self):
        if self.error is not None:
            raise self.error
        return self.value


class FakeAdapter:
    def _check_auth(self, request):
        return None


class ParityRoutesTest(unittest.TestCase):
    def test_patch_is_idempotent_and_compiles(self):
        source = (
            "class Gateway:\n"
            "    def _http_route_table(self):\n"
            "        routes = []\n"
            "        return routes\n"
        )
        patched, changes = legacy_patcher._patch_parity_routes_v1(source)
        self.assertTrue(changes)
        compile(patched, "<parity>", "exec")
        self.assertEqual(1, patched.count("HERMES_HUB_PARITY_ROUTES_BEGIN"))
        again, second_changes = legacy_patcher._patch_parity_routes_v1(patched)
        self.assertEqual(patched, again)
        self.assertEqual([], second_changes)

    def test_legacy_fixture_registers_routes_in_connect(self):
        source = (ROOT / "tests/fixtures/hermes-agent-v2026.7.7.2-api_server.py").read_text()
        patched, changes = legacy_patcher._patch_parity_routes_v1(source)
        self.assertTrue(changes)
        compile(patched, "<legacy-parity>", "exec")
        self.assertEqual(1, patched.count("self._app.router.add_route"))
        self.assertNotIn("routes.extend(_hermes_parity_routes(self))", patched)
        again, second_changes = legacy_patcher._patch_parity_routes_v1(patched)
        self.assertEqual(patched, again)
        self.assertEqual([], second_changes)

    def test_followups_upgrade_preserves_synchronous_method(self):
        source = (
            "def _hermes_hub_storage_path():\n    pass\n\n"
            "    async def _handle_run_followups(self, request):\n        old = True\n\n"
            "    def synchronous_method(self):\n        return 42\n\n"
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":\n        pass\n"
            "            (\"GET\", \"/v1/media/{media_id:.*}\", self._handle_hub_media),\n"
        )
        patched, _changes = legacy_patcher._patch_device_security_v1(source)
        self.assertEqual(1, patched.count("def synchronous_method"))
        self.assertNotIn("old = True", patched)

    def test_routes_include_workspace_and_capabilities(self):
        routes = parity.parity_routes(object())
        paths = {path for _, path, _ in routes}
        self.assertIn("/api/files", paths)
        self.assertIn("/api/terminal/exec", paths)
        self.assertIn("/api/parity/skills", paths)
        self.assertIn("/api/parity/mcp", paths)
        self.assertIn("/api/parity/providers", paths)
        self.assertIn("/api/parity/plugins/{name:.*}/enable", paths)
        self.assertIn("/api/parity/mcp/{name:.*}/test", paths)

    def test_public_config_redacts_credentials(self):
        result = parity._public_config({
            "url": "https://user:pass@example.test",
            "api_key": "secret",
            "headers": {"Authorization": "Bearer secret"},
            "oauth": {"client_secret": "secret"},
            "env": ["API_TOKEN=secret"],
            "nested": {"apiKey": "secret"},
        })
        self.assertNotIn("pass", result["url"])
        self.assertEqual("***", result["api_key"])
        self.assertEqual("***", result["headers"]["Authorization"])
        self.assertEqual("***", result["oauth"]["client_secret"])
        self.assertEqual(["***"], result["env"])
        self.assertEqual("***", result["nested"]["apiKey"])

    def test_mcp_enabled_honors_legacy_disabled(self):
        self.assertFalse(parity._mcp_enabled({"disabled": True}))
        self.assertFalse(parity._mcp_enabled({"enabled": False}))
        self.assertTrue(parity._mcp_enabled({}))

    def test_domain_failure_is_not_http_success(self):
        self.assertEqual(409, parity._domain_response({"ok": False, "error": "denied"}).status)
        self.assertEqual(200, parity._domain_response({"ok": True}).status)

    def test_paths_outside_home_are_rejected(self):
        with self.assertRaises(PermissionError):
            parity._resolve_path("/etc/passwd")

    def test_sensitive_paths_are_guarded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for relative in (".env", "auth.json", ".ssh/id_rsa", "notes.txt"):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x", encoding="utf-8")
            self.assertTrue(parity._is_sensitive_path(root / ".env"))
            self.assertTrue(parity._is_sensitive_path(root / "auth.json"))
            self.assertTrue(parity._is_sensitive_path(root / ".ssh/id_rsa"))
            self.assertFalse(parity._is_sensitive_path(root / "notes.txt"))

    def test_profile_home_override_is_used(self):
        fake = types.ModuleType("hermes_constants")
        fake.get_hermes_home_override = lambda: "/tmp/hermes-profile-test"
        with mock.patch.dict(sys.modules, {"hermes_constants": fake}):
            self.assertEqual(Path("/tmp/hermes-profile-test").resolve(), parity._home())


class ParityHttpTest(unittest.IsolatedAsyncioTestCase):
    async def test_body_rejects_malformed_and_non_object_json(self):
        with self.assertRaises(web.HTTPBadRequest) as malformed:
            await parity._body(FakeRequest(error=ValueError("bad json")))
        self.assertEqual(400, malformed.exception.status)
        with self.assertRaises(web.HTTPBadRequest) as non_object:
            await parity._body(FakeRequest(value=[]))
        self.assertEqual(400, non_object.exception.status)

    async def test_delete_refuses_allowed_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            request = FakeRequest({"path": str(root)})
            with mock.patch.object(parity, "_home", return_value=root):
                response = await parity.files_delete(FakeAdapter(), request)
            self.assertEqual(403, response.status)
            self.assertTrue(root.exists())

    async def test_namespaced_routes_match(self):
        app = web.Application()

        async def handler(request):
            return web.json_response({"ok": True})

        for method, path, _handler in parity.parity_routes(object()):
            app.router.add_route(method, path, handler)
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            response = await client.post("/api/parity/plugins/delegation/default/enable")
            self.assertEqual(200, response.status)
            response = await client.post("/api/parity/mcp/team/server/test")
            self.assertEqual(200, response.status)
        finally:
            await client.close()


if __name__ == "__main__":
    unittest.main()
