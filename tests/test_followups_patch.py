"""Regression tests for follow-up helper session cleanup."""

import ast
import importlib.util
import sys
import textwrap
import time
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
PATCHER_PATH = (
    REPO_ROOT / "scripts" / "hermes_hub_gateway" / "adapters" / "hermes" / "legacy_patcher.py"
)

# Minimal api_server shape with the anchors used by the device/followups rule.
SOURCE = '''def _hermes_hub_storage_path(key, default):
    return default


class APIServerAdapter:
    def _collect_routes(self):
        routes = [
            ("GET", "/v1/video/library", self._handle_video_library),
        ]
        # HERMES_HUB_DYNAMIC_ROUTES_END
        return routes

    async def _handle_models(self, request: "web.Request") -> "web.Response":
        return web.json_response({})

_CAPABILITIES = [
    ("media_proxy", ("GET/HEAD", "/v1/media/{media_id}")),
]
'''


def load_legacy_patcher():
    spec = importlib.util.spec_from_file_location("legacy_patcher_followups", PATCHER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Web:
    @staticmethod
    def json_response(payload, status=200):
        return types.SimpleNamespace(payload=payload, status=status)


class _Logger:
    def debug(self, *args, **kwargs):
        pass


class _SessionOrder:
    LAST_ACTIVE = "last_active"


class _SessionQuery:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class _SessionWindow:
    def __init__(self, limit, offset=0):
        self.limit = limit
        self.offset = offset


class _Sessions:
    def __init__(self, rows):
        self.rows = rows
        self.hidden = []
        self.queries = []

    async def list_sessions(self, query, window):
        self.queries.append((query, window))
        return self.rows

    async def set_hidden(self, session_id, hidden):
        self.hidden.append((session_id, hidden))


class _ClientSession:
    timeouts = []

    def __init__(self, timeout):
        self.timeouts.append(timeout.total)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def post(self, *args, **kwargs):
        return _TimeoutPost()


class _TimeoutPost:
    async def __aenter__(self):
        raise TimeoutError("simulated timeout")

    async def __aexit__(self, *args):
        return False


class FollowupsPatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.patcher = load_legacy_patcher()

    def _patched(self):
        patched, changes = self.patcher._patch_device_security_v1(SOURCE)
        self.assertTrue(changes)
        compile(patched, "<followups-patch>", "exec")
        return patched

    def test_handler_upgrade_is_idempotent(self):
        patched = self._patched()
        self.assertIn("ClientTimeout(total=120)", patched)
        self.assertIn("t0 = time.time()", patched)
        self.assertIn("list_sessions", patched)
        again, second_changes = self.patcher._patch_device_security_v1(patched)
        self.assertEqual(patched, again)
        self.assertEqual([], second_changes)

    async def test_timeout_hides_recent_matching_sessions(self):
        patched = self._patched()
        tree = ast.parse(patched)
        method_node = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "_handle_run_followups"
        )
        method_source = textwrap.dedent(ast.get_source_segment(patched, method_node))
        namespace = {
            "web": _Web,
            "logger": _Logger(),
            "_api_runs": types.SimpleNamespace(),
        }
        exec(method_source, namespace)
        handler = namespace["_handle_run_followups"]

        now = time.time()
        rows = [
            types.SimpleNamespace(
                session=types.SimpleNamespace(
                    session_id="helper-new",
                    started_at=now,
                    title="You suggest follow-up messages. Given this exchange",
                )
            ),
            types.SimpleNamespace(
                session=types.SimpleNamespace(
                    session_id="helper-old",
                    started_at=now - 10,
                    title="You suggest follow-up messages. Given this exchange",
                )
            ),
            types.SimpleNamespace(
                session=types.SimpleNamespace(
                    session_id="ordinary",
                    started_at=now,
                    title="An ordinary chat",
                )
            ),
        ]
        sessions = _Sessions(rows)
        store = types.SimpleNamespace(aio=types.SimpleNamespace(sessions=sessions))
        adapter = types.SimpleNamespace(
            _run_statuses={
                "run-1": {"status": "completed", "output": "answer", "session_id": ""}
            },
            _check_auth=lambda request: None,
            _ensure_store_async=None,
            _store_beside=lambda db: store,
        )

        async def ensure_store():
            return object()

        adapter._ensure_store_async = ensure_store
        request = types.SimpleNamespace(
            match_info={"run_id": "run-1"},
            path="/v1/runs/run-1/followups",
            url=types.SimpleNamespace(port=8642),
            headers={},
        )
        fake_aiohttp = types.ModuleType("aiohttp")
        fake_aiohttp.ClientTimeout = lambda total: types.SimpleNamespace(total=total)
        fake_aiohttp.ClientSession = _ClientSession
        _ClientSession.timeouts = []
        persistence = types.ModuleType("persistence")
        conversation = types.ModuleType("persistence.conversation")
        session_module = types.ModuleType("persistence.conversation.sessions")
        session_module.SessionOrder = _SessionOrder
        session_module.SessionQuery = _SessionQuery
        session_module.SessionWindow = _SessionWindow
        persistence.conversation = conversation
        conversation.sessions = session_module
        modules = {
            "aiohttp": fake_aiohttp,
            "persistence": persistence,
            "persistence.conversation": conversation,
            "persistence.conversation.sessions": session_module,
        }
        with mock.patch.dict(sys.modules, modules):
            response = await handler(adapter, request)

        self.assertEqual([], response.payload["followups"])
        self.assertEqual([120], _ClientSession.timeouts)
        self.assertEqual([("helper-new", True)], sessions.hidden)
        self.assertEqual(1, len(sessions.queries))
        query, window = sessions.queries[0]
        self.assertEqual("You suggest follow-up", query.search_text)
        self.assertTrue(query.include_hidden)
        self.assertEqual(200, window.limit)


if __name__ == "__main__":
    unittest.main()
