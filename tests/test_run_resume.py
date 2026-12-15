"""Automated tests for the persistent run-resume engine (no gateway needed)."""

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts" / "hermes_hub_gateway"))

import run_resume as rr  # noqa: E402 (sys.path setup sopra)


def load_legacy_patcher():
    path = REPO / "scripts" / "hermes_hub_gateway" / "adapters" / "hermes" / "legacy_patcher.py"
    spec = importlib.util.spec_from_file_location("hermes_gateway_patcher", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


RUNS_FIXTURE = textwrap.dedent('''\
    import asyncio
    import logging
    import os
    import threading
    import time

    logger = logging.getLogger("x")

    def _make_run_event_callback(self, run_id, loop, *, _api_server):
        def _callback(event_type: str, tool_name: str = None, preview: str = None, args=None, **kwargs):
            pass
        return _callback

    def _execute_run(self, run, *, _api_server):
        run_id = run.run_id
        def _finish(status, extra=None, **fields):
            self._set_run_status(run_id, status, **fields, last_event=f"run.{status}", **extra)
        if admitted is not None:
            task = self._active_run_tasks[run_id] = 1
        else:
            task = self._active_run_tasks[run_id] = asyncio.create_task(_execute_run(self, launch, _api_server=_api_server))

    def _mark_shutdown_interrupted_runs(self, run_ids) -> None:
        """Publish the shutdown outcome before cooperative interruption can race teardown."""
        for run_id in run_ids:
            pass

    async def _handle_stop_run(self, request, *, _api_server):
        self._stopping_run_ids.add(run_id)
        return None
    ''')


class FakeDeps(rr.ReconcileDeps):
    def __init__(self, statuses=None, counts=None, post_code=202, llm="unknown"):
        super().__init__(api_base="http://127.0.0.1:9", api_key="test")
        self.statuses = dict(statuses or {})
        self.counts = dict(counts or {})
        self.post_code = post_code
        self._llm = {"yes": True, "no": False}.get(llm)
        self.posts = []
        self.child_seq = 0

    def upstream_status(self, run_id):
        return self.statuses.get(run_id)

    def transcript_count(self, session_id):
        return self.counts.get(session_id)

    def llm_ready(self):
        return self._llm

    def post_resume(self, body, idempotency_key):
        self.posts.append({"body": body, "key": idempotency_key})
        self.child_seq += 1
        if self.post_code in (200, 201, 202):
            child = f"run_child{self.child_seq:03d}"
            self.statuses.setdefault(child, "running")
            return self.post_code, child
        return self.post_code, None


def make_store():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    return rr.ResumeStore(tmp.name), tmp.name


def simulate_reboot(store):
    """Rewrite stored boot ids: models a fresh process adopting orphaned rows."""
    with store._lock:
        store._conn.execute("UPDATE run_resume SET boot_id = 'boot-old'")
        store._conn.commit()


class LifecycleTests(unittest.TestCase):
    def test_track_event_finish_cycle(self):
        store, _ = make_store()
        store.track_run("run_1", "sess_1", "goal", 3, {"route": "r", "model": "m"})
        row = store.get("run_1")
        self.assertEqual(row["hub_state"], "running")
        self.assertEqual(row["session_id"], "sess_1")
        store.record_started("run_1", "exec_command", {"command": "ls"})
        store.record_completed("run_1", "exec_command", {"command": "ls"},
                               result="ok", duration=1.2, is_error=False, history_count=5)
        row = store.get("run_1")
        self.assertEqual(row["hub_state"], "checkpointed")
        self.assertEqual(row["history_count"], 5)
        completed = json.loads(row["completed_json"])
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["tool"], "exec_command")
        self.assertEqual(json.loads(row["inflight_json"]), [])
        store.finish("run_1", "completed")
        self.assertEqual(store.get("run_1")["hub_state"], "completed")

    def test_terminal_states_are_sticky(self):
        store, _ = make_store()
        store.track_run("run_1", "sess_1", "goal", 0, {})
        for terminal in ("completed", "failed"):
            store.finish("run_1", terminal)
            # finish() always mirrors upstream truthfully, but reconcile must skip them;
            # here assert the stored mirror is exact.
            self.assertEqual(store.get("run_1")["hub_state"], terminal)
        # Plain cancelled (no user stop) is shutdown-caused: resumable, not terminal.
        store.finish("run_1", "cancelled")
        self.assertEqual(store.get("run_1")["hub_state"], "interrupted")
        self.assertEqual(store.get("run_1")["cancel_origin"], "shutdown")
        # A real user stop stays cancelled forever.
        store.note_user_stop("run_1")
        store.finish("run_1", "cancelled")
        row = store.get("run_1")
        self.assertEqual(row["hub_state"], "cancelled")
        self.assertEqual(row["cancel_origin"], "user")

    def test_untracked_run_gets_stub_row(self):
        store, _ = make_store()
        store.record_started("run_ghost", "web_search", {"query": "x"})
        row = store.get("run_ghost")
        self.assertIsNotNone(row)
        self.assertEqual(row["session_id"], "")

    def test_fifo_pairing_prefers_args_match(self):
        store, _ = make_store()
        store.track_run("run_1", "sess_1", "goal", 0, {})
        store.record_started("run_1", "exec_command", {"command": "a"})
        store.record_started("run_1", "exec_command", {"command": "b"})
        store.record_completed("run_1", "exec_command", {"command": "b"}, result="B")
        completed = json.loads(store.get("run_1")["completed_json"])
        inflight = json.loads(store.get("run_1")["inflight_json"])
        self.assertEqual(completed[0]["args_hash"], rr.args_hash({"command": "b"}))
        self.assertEqual(len(inflight), 1)
        self.assertEqual(inflight[0]["args_hash"], rr.args_hash({"command": "a"}))

    def test_subagent_tracking(self):
        store, _ = make_store()
        store.track_run("run_1", "sess_1", "goal", 0, {})
        store.record_subagent("run_1", "subagent.start", "working")
        self.assertEqual(len(json.loads(store.get("run_1")["sub_inflight_json"])), 1)
        store.record_subagent("run_1", "subagent.complete", "")
        self.assertEqual(json.loads(store.get("run_1")["sub_inflight_json"]), [])


class ClassifierTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(rr.tool_class("web_search"), "readonly")
        self.assertEqual(rr.tool_class("exec_command"), "strict")
        self.assertEqual(rr.tool_class("apply_patch"), "strict")
        self.assertEqual(rr.tool_class("mcp.foo.bar"), "strict")
        self.assertEqual(rr.tool_class("something_unknown"), "strict")
        self.assertEqual(rr.tool_class(""), "strict")

    def test_env_overrides(self):
        os.environ["HERMES_RESUME_READONLY_TOOLS"] = "read, glob"
        os.environ["HERMES_RESUME_NOTED_TOOLS"] = "dispatch_subagent"
        try:
            self.assertEqual(rr.tool_class("read"), "readonly")
            self.assertEqual(rr.tool_class("dispatch_subagent"), "noted")
            self.assertEqual(rr.tool_class("exec_command"), "strict")
        finally:
            os.environ.pop("HERMES_RESUME_READONLY_TOOLS", None)
            os.environ.pop("HERMES_RESUME_NOTED_TOOLS", None)


class ReconcileTests(unittest.TestCase):
    def _tracked(self, store, run_id="run_1", session="sess_1", count=4):
        store.track_run(run_id, session, "build the site", count, {"model": "m"})

    def test_completed_upstream_mirrors_and_never_posts(self):
        store, _ = make_store()
        self._tracked(store)
        simulate_reboot(store)
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_1": "completed"}, counts={"sess_1": 4})
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "completed")
        self.assertEqual(deps.posts, [])

    def test_failed_and_cancelled_never_resume(self):
        for terminal in ("failed", "cancelled"):
            store, _ = make_store()
            self._tracked(store)
            if terminal == "cancelled":
                # Upstream-cancelled WITH a recorded user stop stays cancelled.
                store.note_user_stop("run_1")
                store.finish("run_1", "cancelled")
            simulate_reboot(store)
            deps = FakeDeps(statuses={"run_1": terminal}, counts={"sess_1": 4})
            self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), terminal)
            self.assertEqual(deps.posts, [])

    def test_shutdown_cancel_without_user_stop_is_resumable(self):
        # Upstream-cancelled WITHOUT a user stop is shutdown-caused: recorded
        # as interrupted/shutdown (resumable later via reconcile_all adoption),
        # never mirrored as terminal and never resumed inline here.
        store, _ = make_store()
        self._tracked(store)
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_1": "cancelled"}, counts={"sess_1": 4})
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "interrupted")
        self.assertEqual(store.get("run_1")["cancel_origin"], "shutdown")
        self.assertEqual(deps.posts, [])

    def test_waiting_for_approval_needs_recovery(self):
        store, _ = make_store()
        self._tracked(store)
        simulate_reboot(store)
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_1": "waiting_for_approval"}, counts={"sess_1": 4})
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "recovery_required")
        self.assertIn("approval", store.get("run_1")["recovery_reason"])
        self.assertEqual(deps.posts, [])

    def test_clean_resume_posts_once_with_stable_key(self):
        store, _ = make_store()
        self._tracked(store)
        store.record_started("run_1", "web_search", {"query": "x"})
        store.record_completed("run_1", "web_search", {"query": "x"}, result="y", history_count=6)
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_1": "interrupted"}, counts={"sess_1": 6})
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "resuming")
        self.assertEqual(len(deps.posts), 1)
        post = deps.posts[0]
        self.assertEqual(post["body"]["session_id"], "sess_1")
        self.assertIn("do NOT re-execute", post["body"]["input"])
        self.assertTrue(post["key"].startswith("resume-run_1-"))
        child = store.get("run_1")["resumed_child"]
        self.assertTrue(child.startswith("run_child"))
        # Second cycle must not duplicate: child still alive.
        deps.statuses[child] = "running"
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "resuming")
        self.assertEqual(len(deps.posts), 1)

    def test_failed_child_blocks_loop_resume(self):
        store, _ = make_store()
        self._tracked(store)
        simulate_reboot(store)
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_1": "interrupted"}, counts={"sess_1": 4})
        rr.reconcile_row(store, store.get("run_1"), deps)
        child = store.get("run_1")["resumed_child"]
        deps.statuses[child] = "failed"
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "recovery_required")
        self.assertEqual(len(deps.posts), 1)

    def test_unknown_child_assumed_alive_no_duplicate(self):
        store, _ = make_store()
        self._tracked(store)
        simulate_reboot(store)
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_1": "interrupted"}, counts={"sess_1": 4})
        rr.reconcile_row(store, store.get("run_1"), deps)
        child = store.get("run_1")["resumed_child"]
        # Upstream forgot the child (TTL sweep): must not downgrade nor repost.
        del deps.statuses[child]
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "resuming")
        self.assertEqual(len(deps.posts), 1)
        self.assertEqual(store.get("run_1")["resumed_child"], child)

    def test_interrupted_child_triggers_fresh_resume(self):
        store, _ = make_store()
        self._tracked(store)
        simulate_reboot(store)
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_1": "interrupted"}, counts={"sess_1": 4})
        rr.reconcile_row(store, store.get("run_1"), deps)
        child = store.get("run_1")["resumed_child"]
        deps.statuses[child] = "interrupted"
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "resuming")
        self.assertEqual(len(deps.posts), 2)
        self.assertNotEqual(store.get("run_1")["resumed_child"], child)

    def test_strict_inflight_needs_recovery(self):
        store, _ = make_store()
        self._tracked(store)
        store.record_started("run_1", "exec_command", {"command": "rm -rf /tmp/x"})
        store.record_completed("run_1", "web_search", {"query": "x"}, result="y", history_count=5)
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_1": "running"}, counts={"sess_1": 5})
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "recovery_required")
        self.assertIn("exec_command", store.get("run_1")["recovery_reason"])
        self.assertEqual(deps.posts, [])

    def test_noted_and_subagent_inflight_resume_with_notes(self):
        store, _ = make_store()
        os.environ["HERMES_RESUME_NOTED_TOOLS"] = "dispatch_media"
        try:
            self._tracked(store)
            store.record_started("run_1", "dispatch_media", {"kind": "video"})
            store.record_subagent("run_1", "subagent.start", "rendering part 2")
            simulate_reboot(store)
            deps = FakeDeps(statuses={"run_1": None}, counts={"sess_1": 4})
            self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "resuming")
            body = deps.posts[0]["body"]["input"]
            self.assertIn("dispatch_media", body)
            self.assertIn("subagent was interrupted", body)
        finally:
            os.environ.pop("HERMES_RESUME_NOTED_TOOLS", None)

    def test_rewound_or_unreadable_transcript_needs_recovery(self):
        store, _ = make_store()
        self._tracked(store, count=10)
        simulate_reboot(store)
        deps = FakeDeps(statuses={}, counts={"sess_1": 7})
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "recovery_required")
        store2, _ = make_store()
        self._tracked(store2)
        simulate_reboot(store2)
        simulate_reboot(store2)
        deps2 = FakeDeps(statuses={}, counts={})
        self.assertEqual(rr.reconcile_row(store2, store2.get("run_1"), deps2), "recovery_required")

    def test_missing_session_needs_recovery(self):
        store, _ = make_store()
        store.record_started("run_ghost", "web_search", {"query": "x"})
        simulate_reboot(store)
        simulate_reboot(store)
        deps = FakeDeps(statuses={}, counts={})
        self.assertEqual(rr.reconcile_row(store, store.get("run_ghost"), deps), "recovery_required")
        self.assertEqual(deps.posts, [])

    def test_post_failure_stays_interrupted(self):
        store, _ = make_store()
        self._tracked(store)
        simulate_reboot(store)
        deps = FakeDeps(statuses={}, counts={"sess_1": 4}, post_code=500)
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "interrupted")

    def test_unloaded_llm_defers_post_until_ready(self):
        store, _ = make_store()
        self._tracked(store)
        simulate_reboot(store)
        deps = FakeDeps(statuses={}, counts={"sess_1": 4}, llm="no")
        outcomes = rr.reconcile_all(store, deps)
        self.assertEqual(outcomes, {"run_1": "interrupted"})
        self.assertEqual(deps.posts, [])
        # Same cycle with the backend back: resumes normally, no recovery.
        deps._llm = True
        outcomes = rr.reconcile_all(store, deps)
        self.assertEqual(outcomes, {"run_1": "resuming"})
        self.assertEqual(len(deps.posts), 1)

    def test_terminal_rows_skipped(self):
        store, _ = make_store()
        self._tracked(store)
        store.finish("run_1", "completed")
        simulate_reboot(store)
        deps = FakeDeps(statuses={}, counts={"sess_1": 4})
        self.assertEqual(rr.reconcile_all(store, deps), {})

    def test_same_boot_rows_never_reconciled(self):
        # Live run in this process: the periodic loop must not touch it,
        # even with a strict tool in flight.
        store, _ = make_store()
        self._tracked(store)
        store.record_started("run_1", "exec_command", {"command": "sleep 60"})
        deps = FakeDeps(statuses={}, counts={"sess_1": 4})
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "checkpointed")
        self.assertEqual(deps.posts, [])
        self.assertEqual(store.get("run_1")["recovery_reason"], "")

    def test_checkpoint_writes_do_not_regress_decided_states(self):
        store, _ = make_store()
        self._tracked(store)
        store.set_state("run_1", "recovery_required", "strict inflight")
        store.record_started("run_1", "web_search", {"query": "x"})
        store.record_completed("run_1", "web_search", {"query": "x"}, result="y")
        row = store.get("run_1")
        self.assertEqual(row["hub_state"], "recovery_required")
        self.assertEqual(len(json.loads(row["completed_json"])), 1)

    def test_user_stop_cancel_never_resumes(self):
        store, _ = make_store()
        self._tracked(store)
        store.note_user_stop("run_1")
        store.finish("run_1", "cancelled")
        row = store.get("run_1")
        self.assertEqual(row["hub_state"], "cancelled")
        self.assertEqual(row["cancel_origin"], "user")
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_1": "cancelled"}, counts={"sess_1": 4})
        self.assertEqual(rr.reconcile_all(store, deps), {})
        self.assertEqual(deps.posts, [])

    def test_shutdown_drain_cancel_without_user_stop_is_resumable(self):
        store, _ = make_store()
        self._tracked(store)
        store.record_started("run_1", "web_search", {"query": "x"})
        store.record_completed("run_1", "web_search", {"query": "x"}, result="y", history_count=4)
        # Shutdown drain cancels the task; no /stop was ever requested.
        store.finish("run_1", "cancelled")
        row = store.get("run_1")
        self.assertEqual(row["hub_state"], "interrupted")
        self.assertEqual(row["cancel_origin"], "shutdown")
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_1": "interrupted"}, counts={"sess_1": 4})
        self.assertEqual(rr.reconcile_row(store, store.get("run_1"), deps), "resuming")
        self.assertEqual(len(deps.posts), 1)

    def test_shutdown_marker_roundtrip(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        tmp.close()
        os.environ["HERMES_HUB_SHUTDOWN_MARKER"] = tmp.name
        try:
            os.unlink(tmp.name)
            self.assertIsNone(rr.take_shutdown_marker())
            path = rr.note_controlled_shutdown(3)
            self.assertEqual(path, tmp.name)
            marker = rr.take_shutdown_marker()
            self.assertEqual(marker["active_runs"], 3)
            self.assertEqual(marker["reason"], "gateway-shutdown")
            self.assertFalse(os.path.exists(tmp.name))
            self.assertIsNone(rr.take_shutdown_marker())
        finally:
            os.environ.pop("HERMES_HUB_SHUTDOWN_MARKER", None)
            try:
                os.unlink(tmp.name)
            except OSError:
                pass

    def test_double_restart_keeps_single_chain(self):
        store, _ = make_store()
        self._tracked(store, run_id="run_p", session="sess_p")
        # Boot 1: parent resumes as child C1, then everything crashes again.
        simulate_reboot(store)
        deps = FakeDeps(statuses={"run_p": "interrupted"}, counts={"sess_p": 4})
        self.assertEqual(rr.reconcile_row(store, store.get("run_p"), deps), "resuming")
        child1 = store.get("run_p")["resumed_child"]
        # Child C1 tracked in boot 1, interrupted by the second crash.
        store.track_run(child1, "sess_p", "continued", 6, {})
        store.record_started(child1, "web_search", {"query": "x"})
        store.finish(child1, "interrupted")
        # Boot 2: parent must re-resume (new child), old child superseded, no dupes.
        simulate_reboot(store)
        deps.statuses[child1] = "interrupted"
        deps.statuses["run_p"] = "interrupted"
        outcomes = rr.reconcile_all(store, deps)
        self.assertEqual(outcomes["run_p"], "resuming")
        child2 = store.get("run_p")["resumed_child"]
        self.assertNotEqual(child2, child1)
        self.assertEqual(store.get(child1)["hub_state"], "superseded")
        # Exactly two POSTs total across both boots: C1 then C2, never a grandchild.
        self.assertEqual(len(deps.posts), 2)
        self.assertNotEqual(deps.posts[0]["key"], deps.posts[1]["key"])
        self.assertTrue(child2.startswith("run_child"))

    def test_wait_ready_waits_for_hub(self):
        calls = {"hub": 0}
        sleeps = []

        def poll_hub():
            calls["hub"] += 1
            return calls["hub"] >= 3

        ok, llm, elapsed = rr.wait_ready(poll_hub, lambda: True, 30.0, 1.0, sleep=sleeps.append)
        self.assertTrue(ok)
        self.assertTrue(llm)
        self.assertEqual(calls["hub"], 3)
        self.assertEqual(len(sleeps), 2)
        self.assertTrue(all(s == 1.0 for s in sleeps))

    def test_wait_ready_times_out(self):
        ok, llm, elapsed = rr.wait_ready(lambda: False, lambda: None, 3.0, 1.0,
                                         sleep=lambda s: time.sleep(0.01))
        self.assertFalse(ok)
        self.assertIsNone(llm)
        self.assertGreaterEqual(elapsed, 3.0)

    def test_shutdown_mid_checkpoint_keeps_previous_state(self):
        # Deterministic crash-during-write: child holds an uncommitted txn, dies.
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        script = (
            "import sys, time;"
            "sys.path.insert(0, %r);"
            "import run_resume as rr;"
            "s = rr.ResumeStore(%r);"
            "s.track_run('run_victim', 'sess_v', 'goal', 7, {});"
            "s.record_completed('run_victim', 'web_search', {'query': 'x'}, result='seven', history_count=7);"
            "c = s._conn;"
            "c.execute('BEGIN IMMEDIATE');"
            "c.execute(\"UPDATE run_resume SET hub_state='completed' WHERE run_id='run_victim'\");"
            "time.sleep(30)"
            % (str(REPO / "scripts" / "hermes_hub_gateway"), tmp.name)
        )
        proc = subprocess.Popen([sys.executable, "-c", script],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(1.0)
        finally:
            proc.kill()
            proc.wait()
        conn = sqlite3.connect(tmp.name)
        try:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            row = conn.execute("SELECT hub_state, history_count, completed_json FROM run_resume"
                               " WHERE run_id='run_victim'").fetchone()
            # Uncommitted 'completed' rolled back; previous checkpoint intact.
            self.assertEqual(row[0], "checkpointed")
            self.assertEqual(row[1], 7)
            self.assertEqual(len(json.loads(row[2])), 1)
        finally:
            conn.close()
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.unlink(tmp.name + suffix)
                except OSError:
                    pass

    def test_continuation_content(self):
        row = {"run_id": "run_9", "user_goal": "make site",
               "completed_json": "[]", "updated_at": 123.0}
        text = rr.build_continuation(
            row,
            [{"tool": "web_search", "seq": 0}, {"tool": "exec_command", "seq": 1}],
            ["verify X before re-running"])
        self.assertIn("run_9", text)
        self.assertIn("web_search#0", text)
        self.assertIn("verify X before re-running", text)
        self.assertIn("do NOT re-execute", text)

    def test_idempotency_key_stable(self):
        self.assertEqual(rr.resume_idempotency_key("run_1", 1700000000.7), "resume-run_1-1700000000-0")
        self.assertEqual(rr.resume_idempotency_key("run_1", 1700000000.7),
                         rr.resume_idempotency_key("run_1", 1700000000.2))
        # Attempts disambiguate genuinely new resumes sharing a timestamp.
        self.assertNotEqual(rr.resume_idempotency_key("run_1", 1700000000.7, 0),
                            rr.resume_idempotency_key("run_1", 1700000000.7, 1))


class CrashAtomicityTests(unittest.TestCase):
    def test_kill_during_checkpoint_storm_keeps_valid_db(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        writer = REPO / "tests" / "fixtures" / "resume_writer.py"
        env = os.environ.copy()
        env["RESUME_TEST_DB"] = tmp.name
        env["RESUME_TEST_ITERS"] = "200000"
        proc = subprocess.Popen([sys.executable, str(writer)], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(1.0)
        finally:
            proc.kill()
            proc.wait()
        conn = sqlite3.connect(tmp.name)
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            self.assertEqual(integrity, "ok")
            rows = conn.execute("SELECT run_id, hub_state, completed_json, inflight_json,"
                                " sub_inflight_json, created_at, updated_at FROM run_resume").fetchall()
            self.assertGreater(len(rows), 0)
            for row in rows:
                self.assertTrue(row[0].startswith("run_"))
                self.assertIn(row[1], ("running", "checkpointed", "interrupted",
                                       "resuming", "recovery_required",
                                       "completed", "failed", "cancelled"))
                for blob in row[2:5]:
                    parsed = json.loads(blob)
                    self.assertIsInstance(parsed, list)
                self.assertLessEqual(row[5], row[6])
        finally:
            conn.close()
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.unlink(tmp.name + suffix)
                except OSError:
                    pass


if __name__ == "__main__":
    unittest.main()


class PatchEmbeddingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patcher = load_legacy_patcher()

    def test_runs_patch_injects_hooks_and_compiles(self):
        patched, changes = self.patcher._patch_runs_resume(RUNS_FIXTURE)
        self.assertEqual(len(changes), 7)
        self.assertIn("runs resume event hook", changes)
        self.assertIn("runs sources-note hook", changes)
        self.assertIn("runs resume track hook", changes)
        self.assertIn("runs resume finish hook", changes)
        self.assertIn("runs sources-attach hook", changes)
        self.assertIn("runs resume user-stop hook", changes)
        self.assertIn("runs resume shutdown-mark hook", changes)
        self.assertIn("_hermes_hub_rr_event(run_id, event_type, tool_name, preview, args, kwargs)", patched)
        self.assertIn("_hermes_hub_rr_track(run_id, session_id, user_message, conversation_history, launch)", patched)
        self.assertIn("_hermes_hub_rr_finish(run_id, status)", patched)
        self.assertIn("_hermes_hub_rr_user_stop(run_id)", patched)
        self.assertIn("_hermes_hub_rr_shutdown_mark(run_ids)", patched)
        self.assertIn("reconcile_loop_forever", patched)
        self.assertIn("run_resume", patched)
        compile(patched, "api_server_runs.py", "exec")

    def test_runs_patch_backfills_missing_hooks(self):
        patched, _ = self.patcher._patch_runs_resume(RUNS_FIXTURE)
        # Simulate an older deployment that only has the first three hooks.
        regressed = patched.replace(
            "    try:\n        _hermes_hub_rr_user_stop(run_id)\n    except Exception:\n"
            "        logger.debug(\"[run-resume] user-stop hook failed\", exc_info=True)\n", "")
        regressed = regressed.replace(
            "    try:\n        _hermes_hub_rr_shutdown_mark(run_ids)\n    except Exception:\n"
            "        logger.debug(\"[run-resume] shutdown-mark hook failed\", exc_info=True)\n", "")
        backfilled, changes = self.patcher._patch_runs_resume(regressed)
        self.assertEqual(sorted(changes),
                         ["runs resume shutdown-mark hook", "runs resume user-stop hook"])
        self.assertIn("_hermes_hub_rr_user_stop(run_id)", backfilled)
        self.assertIn("_hermes_hub_rr_shutdown_mark(run_ids)", backfilled)
        compile(backfilled, "api_server_runs.py", "exec")
        repached, changes = self.patcher._patch_runs_resume(backfilled)
        self.assertEqual(changes, [])
        self.assertEqual(repached, backfilled)

    def test_runs_patch_fails_closed_on_missing_anchor(self):
        with self.assertRaises(RuntimeError):
            self.patcher._patch_runs_resume("def nothing_here():\n    pass\n")

    def test_engine_source_matches_repo_module(self):
        engine_path = REPO / "scripts" / "hermes_hub_gateway" / "run_resume.py"
        engine_src = engine_path.read_text(encoding="utf-8")
        compile(engine_src, str(engine_path), "exec")
        patched, _ = self.patcher._patch_runs_resume(RUNS_FIXTURE)
        # The embedded engine must be the repo module verbatim (single source of truth).
        self.assertIn(repr(engine_src), patched)

    def test_runs_patch_refreshes_stale_engine_only(self):
        patched, _ = self.patcher._patch_runs_resume(RUNS_FIXTURE)
        stale = patched.replace("def reconcile_loop_forever", "def reconcile_loop_never")
        self.assertNotEqual(stale, patched)
        self.assertIn("# HERMES_HUB_RUN_RESUME_V1_BEGIN", stale)
        refreshed, changes = self.patcher._patch_runs_resume(stale)
        self.assertEqual(changes, ["run resume engine refreshed"])
        self.assertIn("def reconcile_loop_forever", refreshed)
        # Hooks survive the refresh untouched.
        self.assertIn("_hermes_hub_rr_finish(run_id, status)", refreshed)
        compile(refreshed, "api_server_runs.py", "exec")
        repached, changes = self.patcher._patch_runs_resume(refreshed)
        self.assertEqual(changes, [])
        self.assertEqual(repached, refreshed)


class SubagentBackfillTests(unittest.TestCase):
    """La tabella run_subagents registra solo ciò che gli eventi affermano."""

    def test_full_lifecycle_queued_running_completed(self):
        store, _ = make_store()
        store.track_run("run_b1", "sess_b1", "goal", 1, {})
        store.record_subagent_event("run_b1", "subagent.spawn_requested", {
            "subagent_id": "sub_1", "task_index": 0, "task_count": 2, "goal": "fare X"})
        rows = store.list_subagents("run_b1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "queued")
        self.assertEqual(rows[0]["goal"], "fare X")
        store.record_subagent_event("run_b1", "subagent.start", {
            "subagent_id": "sub_1", "task_index": 0, "goal": "fare X"})
        rows = store.list_subagents("run_b1")
        self.assertEqual(rows[0]["status"], "running")
        self.assertIsNotNone(rows[0]["started_at"])
        store.record_subagent_event("run_b1", "subagent.complete", {
            "subagent_id": "sub_1", "status": "completed", "duration_seconds": 42.5,
            "summary": "fatto"})
        rows = store.list_subagents("run_b1")
        self.assertEqual(rows[0]["status"], "completed")
        self.assertAlmostEqual(rows[0]["duration_s"], 42.5)
        self.assertEqual(rows[0]["summary"], "fatto")
        # Il conteggio in-flight legacy non è toccato dalla tabella nuova.
        self.assertEqual(json.loads(store.get("run_b1")["sub_inflight_json"]), [])

    def test_replay_never_downgrades(self):
        store, _ = make_store()
        store.record_subagent_event("run_b2", "subagent.complete", {
            "subagent_id": "sub_x", "status": "failed"})
        store.record_subagent_event("run_b2", "subagent.start", {"subagent_id": "sub_x"})
        store.record_subagent_event("run_b2", "subagent.spawn_requested", {"subagent_id": "sub_x"})
        rows = store.list_subagents("run_b2")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "failed")

    def test_fallback_key_without_subagent_id(self):
        store, _ = make_store()
        store.record_subagent_event("run_b3", "subagent.start", {"task_index": 1, "task_count": 2})
        rows = store.list_subagents("run_b3")
        self.assertEqual(rows[0]["subagent_id"], "task-1")

    def test_unknown_event_and_empty_key_ignored(self):
        store, _ = make_store()
        store.record_subagent_event("run_b4", "tool.started", {"tool": "x"})
        store.record_subagent_event("run_b4", "subagent.start", {})
        self.assertEqual(store.list_subagents("run_b4"), [])

    def test_row_cap_per_run(self):
        store, _ = make_store()
        for i in range(rr.ResumeStore._SUBAGENT_MAX_ROWS + 5):
            store.record_subagent_event("run_b5", "subagent.start", {"subagent_id": "s%d" % i})
        self.assertEqual(len(store.list_subagents("run_b5")), rr.ResumeStore._SUBAGENT_MAX_ROWS)
