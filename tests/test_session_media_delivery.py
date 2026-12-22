"""Regola patcher: POST /api/sessions/{id}/media sopravvive agli upgrade upstream.

Reale regression 2026-12-17: l'upgrade dell'agent ha rigenerato api_server.py
cancellando l'endpoint locale (feature 2dc81a0f6a) e media_watch.py non ha piu'
potuto consegnare i job GPU in chat (404). La regola deve essere idempotente e
non deve mai scrivere meta' pezzi se un anchor e' cambiato.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from hermes_hub_gateway.adapters.hermes.legacy_patcher import (  # noqa: E402
    _patch_session_media_delivery_v1,
)


CLEAN = '''import os
from pathlib import Path
from typing import List


def _hermes_hub_media_roots() -> List["Path"]:
    from pathlib import Path as _Path
    roots: List[_Path] = []
    raw_video = os.environ.get("HERMES_VIDEO_LIBRARY_PATH") or str(_Path.home() / "video")
    raw_upload = os.environ.get("HERMES_HUB_UPLOAD_PATH") or str(_Path.home() / ".hermes" / "hub_uploads")
    raw_news = os.environ.get("HERMES_NEWS_LIBRARY_PATH") or str(_Path.home() / "news")
    roots.append(_Path(raw_upload).expanduser())
    roots.append(_Path(raw_news).expanduser())
    unique: List[_Path] = []
    return unique


class APIServerAdapter:
    _CAPABILITY_ENDPOINTS = (
        ("session_messages", ("GET", "/api/sessions/{session_id}/messages")),
        ("session_fork", ("POST", "/api/sessions/{session_id}/fork")),
        ("session_chat", ("POST", "/api/sessions/{session_id}/chat")),
    )

    def _http_route_table(self):
        return [
            ("POST", "/api/sessions/{session_id}/fork", self._handle_fork_session),
            ("POST", "/api/sessions/{session_id}/chat", self._handle_session_chat),
        ]

    async def _prepare_session_chat(self, request: web.Request) -> tuple:
        raise NotImplementedError
'''

CAP_LINE = '    ("session_media_delivery", ("POST", "/api/sessions/{session_id}/media")),\n'
ROUTE_LINE = '            ("POST", "/api/sessions/{session_id}/media", self._handle_session_media_delivery),\n'
HANDLER_DEF = "    async def _handle_session_media_delivery(self, request: web.Request) -> web.Response:"
ROOTS_LINE = '    roots.append(_Path(os.environ.get("HERMES_MEDIA_OUTPUT_PATH") or "/opt/hermes/media-output").expanduser())\n'
BAD_ROOTS_LINE = '    roots.append(_Path(os.environ.get("HERMES_MEDIA_OUTPUT_PATH") or "/opt/hermes/media-output")).expanduser()\n'


class SessionMediaDeliveryPatcherTests(unittest.TestCase):
    def test_clean_source_gets_capability_route_handler_and_root_once(self):
        patched, changes = _patch_session_media_delivery_v1(CLEAN)
        compile(patched, "<session-media-patched>", "exec")
        self.assertEqual(1, patched.count(CAP_LINE))
        self.assertEqual(1, patched.count(ROUTE_LINE))
        self.assertEqual(1, patched.count(HANDLER_DEF))
        self.assertEqual(1, patched.count(ROOTS_LINE))
        # ordine: route inserita subito prima della voce chat nella route table
        self.assertLess(
            patched.index(ROUTE_LINE),
            patched.index('("POST", "/api/sessions/{session_id}/chat", self._handle_session_chat),'),
        )
        self.assertIn("session media delivery: handler", changes)
        self.assertEqual(4, len(changes))

    def test_byte_idempotent_on_already_patched(self):
        patched, _ = _patch_session_media_delivery_v1(CLEAN)
        again, changes = _patch_session_media_delivery_v1(patched)
        self.assertEqual(patched, again)
        self.assertEqual([], changes)

    def test_previously_generated_bad_root_line_is_repaired(self):
        broken = CLEAN.replace(
            "    roots.append(_Path(raw_news).expanduser())\n",
            "    roots.append(_Path(raw_news).expanduser())\n" + BAD_ROOTS_LINE,
            1,
        )
        out, changes = _patch_session_media_delivery_v1(broken)
        compile(out, "<session-media-repaired>", "exec")
        self.assertNotIn(BAD_ROOTS_LINE, out)
        self.assertEqual(1, out.count(ROOTS_LINE))
        self.assertIn("session media delivery: media-output root fix", changes)

    def test_upgrade_path_reinserts_byte_identical(self):
        patched, _ = _patch_session_media_delivery_v1(CLEAN)
        # upstream ha rigenerato il modulo: rimuovi pezzo per pezzo cio' che la
        # regola inserisce (capability, route, handler, root) e riapplica.
        stripped = patched.replace(CAP_LINE, "", 1)
        stripped = stripped.replace(ROUTE_LINE, "", 1)
        stripped = stripped.replace(ROOTS_LINE, "", 1)
        handler_block = re.search(
            r"    @_require_auth\n" + re.escape(HANDLER_DEF)
            + r".*?\n\n(?=    async def _prepare_session_chat)", stripped, re.S)
        self.assertIsNotNone(handler_block)
        stripped = stripped[: handler_block.start()] + stripped[handler_block.end():]
        again, changes = _patch_session_media_delivery_v1(stripped)
        self.assertEqual(patched, again)
        self.assertEqual(4, len(changes))

    def test_moved_anchor_skips_without_partial_write(self):
        # upstream ha rinominato il prelude di chat: nessun insert parziale.
        moved = CLEAN.replace(
            "    async def _prepare_session_chat(self, request: web.Request) -> tuple:",
            "    async def _session_chat_prelude(self, request: web.Request) -> tuple:",
            1,
        )
        out, changes = _patch_session_media_delivery_v1(moved)
        self.assertEqual(moved, out)
        self.assertEqual([], changes)

    def test_foreign_handler_variant_gets_missing_rows_not_second_handler(self):
        # variante con import da gateway.session_api_media (ripristino manuale del
        # 17/12): l'handler esiste gia', vanno riparate solo le righe mancanti.
        foreign = CLEAN.replace(
            "    async def _prepare_session_chat",
            "    async def _handle_session_media_delivery(self):\n        from gateway.session_api_media import media_id_for_path\n\n    async def _prepare_session_chat",
            1,
        )
        out, changes = _patch_session_media_delivery_v1(foreign)
        self.assertEqual(1, out.count(CAP_LINE))
        self.assertEqual(1, out.count(ROUTE_LINE))
        self.assertEqual(1, out.count(ROOTS_LINE))
        self.assertIn("from gateway.session_api_media import media_id_for_path", out)
        self.assertNotIn(HANDLER_DEF, out)  # nessun secondo handler generato
        self.assertEqual(3, len(changes))

    def test_upstream_regenerates_only_capability_table_row_is_repaired(self):
        # caso reale post-upgrade: il table-block rigenerato perde la riga
        # capability mentre handler e route restano in piedi.
        patched, _ = _patch_session_media_delivery_v1(CLEAN)
        stripped = patched.replace(CAP_LINE, "", 1)
        again, changes = _patch_session_media_delivery_v1(stripped)
        self.assertEqual(patched, again)
        self.assertEqual(["session media delivery: capability entry"], changes)


if __name__ == "__main__":
    unittest.main()
