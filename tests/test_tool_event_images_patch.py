"""Regola patcher: i frame tool.* del chat stream portano le immagini dei loro args.

Feature reale nata il 2026-12-11 (commit gateway e44bce7016, card HermesChat
v150) e persa con l'upgrade del 15/12 perche' era solo un commit locale. Due
regole SOFT (solo presentazione, mai un raise): la chiamata in api_server e il
resolver appeso a session_api_media. Entrambe byte-idempotenti; un anchor
mosso deve lasciare i frame esattamente come upstream, mai meta' lavoro.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from hermes_hub_gateway.adapters.hermes.legacy_patcher import (  # noqa: E402
    _patch_api_store_history_images_v1,
    _patch_session_api_media_tool_images_v1,
    _patch_tool_event_images_v1,
)

_ENQUEUE = (
    '                events.enqueue(event_name, {"message_id": message_id, '
    '"tool_name": tool_name, "preview": preview, "args": args})'
)

CLEAN = '''class APIServerAdapter:
    def _hermes_hub_media_roots(self):
        return []

    async def _handle_session_chat_stream(self, request):
        def _tool_progress(event_type, tool_name=None, preview=None, args=None, **kwargs):
            if event_type == "reasoning.available":
                events.enqueue("tool.progress", {"message_id": message_id})
            elif event_type in {"tool.started", "tool.completed", "tool.failed"}:
                event_name = event_type
%s
''' % _ENQUEUE


class ToolEventImagesRule(unittest.TestCase):
    def test_clean_call_site_gets_images_payload_once(self):
        patched, changes = _patch_tool_event_images_v1(CLEAN)
        self.assertEqual(len(changes), 1)
        self.assertEqual(patched.count('payload["images"] = images'), 1)
        self.assertIn("tool_event_images(args, _hermes_hub_media_roots)", patched)
        self.assertNotIn(_ENQUEUE, patched)
        again, changes2 = _patch_tool_event_images_v1(patched)
        self.assertEqual(changes2, [])
        self.assertEqual(again, patched)

    def test_new_upstream_payload_shape_gets_images_once(self):
        # Upstream >= 2026-12-24 builds the payload dict first, adds tool_call_id
        # and enqueues at the end: the old enqueue-literal anchor is gone.
        new_clean = '''class APIServerAdapter:
    def _hermes_hub_media_roots(self):
        return []

    async def _handle_session_chat_stream(self, request):
        def _tool_progress(event_type, tool_name=None, preview=None, args=None, **kwargs):
            elif event_type in {"tool.started", "tool.completed", "tool.failed"}:
                event_name = "tool.failed" if event_type == "tool.completed" and kwargs.get("is_error") else event_type
                payload = {"message_id": message_id, "tool_name": tool_name, "preview": preview, "args": args}
                if call_id := kwargs.get("tool_call_id"):
                    payload["tool_call_id"] = call_id
                events.enqueue(event_name, payload)
'''
        patched, changes = _patch_tool_event_images_v1(new_clean)
        self.assertEqual(len(changes), 1)
        self.assertIn('payload["images"] = images', patched)
        self.assertIn("tool_event_images(args, _hermes_hub_media_roots)", patched)
        # Injected right after the dict, before tool_call_id and the enqueue.
        self.assertLess(
            patched.index('payload["images"] = images'),
            patched.index('if call_id := kwargs.get("tool_call_id"):'),
        )
        again, changes2 = _patch_tool_event_images_v1(patched)
        self.assertEqual(changes2, [])
        self.assertEqual(again, patched)

    def test_moved_anchor_leaves_frames_untouched(self):
        # Upstream re-indented the block: a presentation rule must degrade to
        # "no change at all", never half-patch the handler.
        moved = CLEAN.replace(_ENQUEUE, _ENQUEUE.removeprefix(" "))
        out, changes = _patch_tool_event_images_v1(moved)
        self.assertEqual(changes, [])
        self.assertEqual(out, moved)

    def test_upgrade_reinserts_byte_identical(self):
        patched, _ = _patch_tool_event_images_v1(CLEAN)
        # Simulate an upgrade that regenerated ONLY this hunk back to upstream.
        regenerated = patched.replace(
            patched[patched.index("                payload = {"):
                     patched.index("                events.enqueue(event_name, payload)\n")
                     + len("                events.enqueue(event_name, payload)\n")],
            _ENQUEUE + "\n")
        self.assertIn(_ENQUEUE, regenerated)
        out, changes = _patch_tool_event_images_v1(regenerated)
        self.assertEqual(len(changes), 1)
        self.assertEqual(out, patched)


class SessionApiMediaResolverRule(unittest.TestCase):
    MODULE = '''"""API image parts."""
from pathlib import Path


def compact_settled_api_payloads(store, admission_id=None):
    return 0
'''

    def test_bare_module_gets_all_resolvers_once_then_noop(self):
        patched, changes = _patch_session_api_media_tool_images_v1(self.MODULE)
        self.assertEqual(len(changes), 3)
        self.assertEqual(patched.count("def media_id_for_path("), 1)
        self.assertEqual(patched.count("def history_rehydrate_inline_images("), 1)
        self.assertEqual(patched.count("def tool_event_images("), 1)
        again, changes2 = _patch_session_api_media_tool_images_v1(patched)
        self.assertEqual(changes2, [])
        self.assertEqual(again, patched)

    def test_module_with_existing_path_resolver_gets_only_the_missing_blocks(self):
        with_resolver = self.MODULE + '''

def media_id_for_path(raw, roots):
    return None
'''
        patched, changes = _patch_session_api_media_tool_images_v1(with_resolver)
        self.assertEqual(len(changes), 2)
        self.assertEqual(patched.count("def media_id_for_path("), 1)
        self.assertEqual(patched.count("def tool_event_images("), 1)

    def test_regenerated_module_gets_blocks_again(self):
        # The module is upstream-owned: an upgrade can rewrite it wholesale.
        out, changes = _patch_session_api_media_tool_images_v1(self.MODULE.rstrip() + "\n")
        self.assertEqual(len(changes), 3)
        self.assertEqual(out.count("def tool_event_images("), 1)
        again, changes2 = _patch_session_api_media_tool_images_v1(out)
        self.assertEqual(changes2, [])
        self.assertEqual(again, out)

    def test_history_rehydrate_turns_servable_hints_into_image_parts(self):
        import tempfile

        patched, _ = _patch_session_api_media_tool_images_v1(self.MODULE)
        ns: dict = {}
        exec(compile(patched, "session_api_media_fixture.py", "exec"), ns)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            img = root / "sub" / "pic.png"
            img.parent.mkdir()
            img.write_bytes(b"\x89PNG")
            content = f"ciao\n\n[Image attached at: {img}]\n[screenshot]"
            parts = ns["history_rehydrate_inline_images"](content, lambda: [root])
            self.assertIsNotNone(parts)
            self.assertEqual(parts[0]["type"], "text")
            self.assertNotIn("Image attached at", parts[0]["text"])
            self.assertEqual(parts[1]["type"], "image_url")
            self.assertTrue(parts[1]["image_url"]["url"].startswith("/v1/media/"))
            # Non-servable hint: row must stay exactly as stored.
            ghost = ns["history_rehydrate_inline_images"](
                "x [Image attached at: /nonexistent/q.png]", lambda: [root])
            self.assertIsNone(ghost)
            self.assertIsNone(ns["history_rehydrate_inline_images"]("testo semplice", lambda: [root]))


_STORE_CLEAN = '''async def read_session_messages_response(adapter, request, *, json_response):
    pagination = {}
    return json_response({
        "object": "list", "session_id": resolved_id,
        "data": [adapter._message_response(m.as_wire_row()) for m in page.rows],
        "pagination": pagination,
    })
'''


class StoreHistoryImagesRule(unittest.TestCase):
    def test_clean_store_gets_rehydration_once_then_noop(self):
        patched, changes = _patch_api_store_history_images_v1(_STORE_CLEAN)
        self.assertEqual(len(changes), 1)
        self.assertEqual(patched.count("history_rehydrate_inline_images("), 1)
        again, changes2 = _patch_api_store_history_images_v1(patched)
        self.assertEqual(changes2, [])
        self.assertEqual(again, patched)

    def test_moved_anchor_leaves_response_untouched(self):
        # Upstream reshaped the response literal: the exact anchor is gone, so
        # the rule must skip entirely rather than rebuild a half-moved block.
        moved = _STORE_CLEAN.replace(
            '        "object": "list", "session_id": resolved_id,\n',
            '        "session_id": resolved_id, "object": "list",\n')
        out, changes = _patch_api_store_history_images_v1(moved)
        self.assertEqual(changes, [])
        self.assertEqual(out, moved)


if __name__ == "__main__":
    unittest.main()
