import ast
import asyncio
import os
import pathlib
import sys
import textwrap
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from hermes_hub_gateway.adapters.hermes import legacy_patcher  # noqa: E402


def _fixture(dynamic: bool) -> str:
    if dynamic:
        routes = '''    def _http_route_table(self):
        routes = []
        # HERMES_HUB_DYNAMIC_ROUTES_BEGIN
        routes.extend([
            ("POST", "/v1/audio/speech", self._handle_audio_speech),
        ])
        # HERMES_HUB_DYNAMIC_ROUTES_END
        return routes
'''
    else:
        routes = '''    def connect(self):
            self._app.router.add_get("/v1/capabilities", self._handle_capabilities)
'''
    return '''class Adapter:
''' + routes + '''    async def _handle_models(self, request: "web.Request") -> "web.Response":
        return None

    async def _run_and_signal(self):
        async def inner():
            try:
                history = await self._conversation_history_for_session(session_id)
                result, usage = await self._run_agent(
                    conversation_history=history, stream_delta_callback=_delta,
                    )
            except Exception:
                pass
'''


def _handler(source: str, name: str):
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name:
            return textwrap.dedent(ast.get_source_segment(source, node))
    raise AssertionError(f"handler not found: {name}")


class _Web:
    @staticmethod
    def json_response(payload):
        return payload


def _error(message, status, **kwargs):
    return {"status": status, "code": kwargs.get("code"), "message": message}


class _Response:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    async def json(self, content_type=None):
        return self.payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _Session:
    payload = {}
    requests = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def get(self, url, **kwargs):
        type(self).requests.append((url, kwargs))
        return _Response(self.payload)


class _MissingPath:
    def __init__(self, *args):
        pass

    def read_text(self, encoding=None):
        raise OSError("missing credentials")


class _Adapter:
    def _check_auth(self, request):
        return None


class EngineTelemetryPatchTests(unittest.TestCase):
    def test_dynamic_layout_is_idempotent(self):
        source = _fixture(dynamic=True)
        source, _ = legacy_patcher._patch_dynamic_http_routes(source)
        patched, changes = legacy_patcher._patch_engine_telemetry_v1(source)
        self.assertIn('("GET", "/v1/engine/metrics", self._handle_engine_metrics)', patched)
        self.assertIn('("GET", "/v1/engine/gen-jobs", self._handle_engine_gen_jobs)', patched)
        self.assertIn('events.enqueue("run.phase"', patched)
        self.assertIn("engine metrics handler", changes)
        again, second_changes = legacy_patcher._patch_engine_telemetry_v1(patched)
        self.assertEqual(again, patched)
        self.assertEqual(second_changes, [])
        compile(patched, "<dynamic-fixture>", "exec")

    def test_legacy_layout_is_idempotent(self):
        patched, changes = legacy_patcher._patch_engine_telemetry_v1(_fixture(dynamic=False))
        self.assertIn('self._app.router.add_get("/v1/engine/metrics"', patched)
        self.assertIn('self._app.router.add_get("/v1/engine/gen-jobs"', patched)
        self.assertIn("engine telemetry legacy routes", changes)
        again, second_changes = legacy_patcher._patch_engine_telemetry_v1(patched)
        self.assertEqual(again, patched)
        self.assertEqual(second_changes, [])
        compile(patched, "<legacy-fixture>", "exec")

    def _modules(self, payload):
        _Session.payload = payload
        _Session.requests = []
        aiohttp = types.ModuleType("aiohttp")
        aiohttp.ClientTimeout = lambda total: total
        aiohttp.ClientSession = _Session
        config = types.ModuleType("hermes_cli.config")
        config.load_config_readonly = lambda: {}
        package = types.ModuleType("hermes_cli")
        package.config = config
        return mock.patch.dict(sys.modules, {
            "aiohttp": aiohttp,
            "hermes_cli": package,
            "hermes_cli.config": config,
        })

    def test_metrics_handler_passes_through_provider_payload(self):
        source, _ = legacy_patcher._patch_engine_telemetry_v1(_fixture(dynamic=True))
        namespace = {"web": _Web, "_error_response": _error}
        exec(_handler(source, "_handle_engine_metrics"), namespace)
        payload = {"live": {"phase": "reading the prompt", "prefill_tok_s_mean": 123.4}}
        with self._modules(payload), mock.patch.dict(os.environ, {
            "HERMES_INFERENCE_BASE_URL": "http://engine.test/v1/chat/completions",
        }):
            result = asyncio.run(namespace["_handle_engine_metrics"](_Adapter(), object()))
        self.assertEqual(result, payload)
        self.assertEqual(_Session.requests[-1][0], "http://engine.test/metrics")

    def test_gen_jobs_handler_returns_only_active_jobs(self):
        source, _ = legacy_patcher._patch_engine_telemetry_v1(_fixture(dynamic=True))
        namespace = {"web": _Web, "_error_response": _error, "os": os, "Path": _MissingPath}
        exec(_handler(source, "_handle_engine_gen_jobs"), namespace)
        payload = {"jobs": [
            {"job_id": "a", "kind": "image", "status": "queued", "progress": 0.2, "preset": "p"},
            {"job_id": "b", "kind": "video", "status": "running", "progress": 0.5, "preset": "p"},
            {"job_id": "c", "kind": "image", "status": "done", "progress": 1.0, "preset": "p"},
        ]}
        with self._modules(payload), mock.patch.dict(os.environ, {
            "HERMES_GPU_APP_KEY": "secret",
            "HERMES_GPU_MANAGER_PORT": "9643",
        }):
            result = asyncio.run(namespace["_handle_engine_gen_jobs"](_Adapter(), object()))
        self.assertEqual([job["job_id"] for job in result["jobs"]], ["a", "b"])
        self.assertEqual(_Session.requests[-1][0], "http://127.0.0.1:9643/jobs?limit=12")
        self.assertEqual(_Session.requests[-1][1]["headers"]["Authorization"], "Bearer secret")

    def test_runs_module_phase_is_idempotent(self):
        source = '''class Adapter:
    async def _execute_run(self, run):
        if run_id in self._stopping_run_ids:
            _finish("cancelled")
            return
'''
        patched, changes = legacy_patcher._patch_run_phase_runs_v1(source)
        self.assertIn('loop.call_soon(run.put_event, _run_event(run_id, "run.phase"', patched)
        self.assertIn('run.conversation_history', patched)
        self.assertIn("/v1/runs run.phase prefill event", changes)
        again, second_changes = legacy_patcher._patch_run_phase_runs_v1(patched)
        self.assertEqual(again, patched)
        self.assertEqual(second_changes, [])
        compile(patched, "<runs-fixture>", "exec")

        class Run:
            conversation_history = []
            user_message = "ciao"

            def put_event(self, event):
                self.event = event

        class Loop:
            def call_soon(self, callback, *args):
                callback(*args)

        run = Run()
        namespace = {
            "run": run,
            "run_id": "r",
            "loop": Loop(),
            "_run_event": lambda run_id, name, **fields: {"event": name, **fields},
        }
        block = patched.split("        # HERMES_HUB_RUN_PHASE_V1\n", 1)[1]
        exec(textwrap.dedent(block), namespace)
        self.assertEqual(run.event["event"], "run.phase")
        self.assertEqual(run.event["phase"], "prefill")

        legacy = patched.replace('run.phase", **{', 'run.phase", {')
        fixed, migration_changes = legacy_patcher._patch_run_phase_runs_v1(legacy)
        self.assertIn('run.phase", **{', fixed)
        self.assertIn("/v1/runs run.phase event signature fix", migration_changes)


if __name__ == "__main__":
    unittest.main()
