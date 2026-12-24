"""Regressioni per _patch_run_fanout_v1 (HERMES_HUB_RUN_FANOUT_V1)."""
import ast
import asyncio
import sys
import types
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from hermes_hub_gateway.adapters.hermes import legacy_patcher  # noqa: E402

FIXTURE = '''import asyncio, threading, time
from typing import Any, Optional


class _SessionEventQueue:
    def __init__(self, session_id: str, run_id: str):
        self.loop = asyncio.get_running_loop()
        self.queue: asyncio.Queue[Optional[tuple[str, dict[str, Any]]]] = asyncio.Queue()
        self.session_id = session_id
        self.run_id = run_id
        self.seq = 0
        self._inflight = 0
        self._inflight_lock = threading.Lock()

    def payload(self, name: str, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        self.seq += 1
        payload.setdefault("session_id", self.session_id)
        payload.setdefault("run_id", self.run_id)
        payload.setdefault("seq", self.seq)
        payload.setdefault("ts", time.time())
        return name, payload

    def enqueue(self, name: str, payload: dict[str, Any]) -> None:
        event = self.payload(name, payload)
        self.queue.put_nowait(event)


def _room_grant_delegate(name: str):
    pass


class Adapter:
    @_require_auth
    async def _handle_get_session(self, request: web.Request) -> web.Response:
        """GET /api/sessions/{session_id}."""
        session, err = await self._get_existing_session_or_404(request.match_info["session_id"])
        if err:
            return err
        return web.json_response({"object": "hermes.session", "session": self._session_response(session)})

    async def _handle_session_chat_stream(self, request):
        events = _SessionEventQueue(session_id, run_id)

        async def _run_and_signal():
            try:
                pass
            finally:
                await events.flush()
                await queue.put(_event_payload("done", {}))
                await queue.put(None)
'''


def _load_queue_class(source: str):
    """Estrae ed esegue _SessionEventQueue dal fixture patchato (stub minimi)."""
    tree = ast.parse(source)
    tree.body = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))] + [
        n for n in tree.body
        if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name == "_SessionEventQueue"
    ]
    module = types.ModuleType("fanout_fixture")
    exec(compile(tree, "<fanout>", "exec"), module.__dict__)
    return module._SessionEventQueue


class RunFanoutPatchTest(unittest.TestCase):
    def test_applies_all_pieces_and_is_idempotent(self):
        patched, changes = legacy_patcher._patch_run_fanout_v1(FIXTURE)
        self.assertEqual(len(changes), 6)
        for probe in (
            "def __init__(self, session_id: str, run_id: str, fan=None):",
            "def _fan_publish(self, name: str, payload: dict[str, Any]) -> None:",
            "def fan_finish(self) -> None:",
            "def _register_chat_stream_fanout(adapter, run_id: str):",
            "def _session_active_run(self, session_id: str):",
            'payload["active_run"] = active',
            "fan=_register_chat_stream_fanout(self, run_id))",
            "events.fan_finish()",
        ):
            self.assertEqual(patched.count(probe), 1, probe)
        ast.parse(patched)
        again, second = legacy_patcher._patch_run_fanout_v1(patched)
        self.assertEqual(second, [])
        self.assertEqual(again, patched)

    def test_missing_anchor_raises(self):
        broken = FIXTURE.replace("def _room_grant_delegate(name: str):\n", "")
        with self.assertRaises(legacy_patcher.PatchError):
            legacy_patcher._patch_run_fanout_v1(broken)

    def test_old_upstream_without_stream_queue_is_untouched(self):
        old = "class APIServerAdapter:\n    async def _handle_models(self, request):\n        return None\n"
        self.assertEqual(legacy_patcher._patch_run_fanout_v1(old), (old, []))

    def test_fan_publishes_frames_and_finishes(self):
        patched, _ = legacy_patcher._patch_run_fanout_v1(FIXTURE)
        queue_cls = _load_queue_class(patched)

        frames = []

        class Fan:
            def put_nowait(self, frame):
                frames.append(frame)

        async def scenario():
            events = queue_cls("sid-1", "run-1", fan=Fan())
            name, payload = events.payload("run.started", {"k": "v"})
            self.assertEqual(name, "run.started")
            self.assertEqual(frames[0]["event"], "run.started")
            self.assertEqual(frames[0]["run_id"], "run-1")
            events.fan_finish()
            await asyncio.sleep(0.01)
            self.assertIsNone(frames[-1])

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
