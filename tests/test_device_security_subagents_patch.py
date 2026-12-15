"""Regressione 0.6.362: il blocco route device viene rigenerato a ogni
passata, il blocco handler grande è insert-one-shot e non viene rigenerato
su file già patchati. Se una route nuova referenzia un handler che il file
non ha, l'adapter crasha su avvio con AttributeError e l'API server non si
solleva (è successo davvero con _handle_run_subagents). La regola dedicata
deve inserire l'handler anche su file già patchati, in modo idempotente."""

import importlib.util
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_legacy_patcher():
    path = (REPO_ROOT / "scripts" / "hermes_hub_gateway" / "adapters" /
            "hermes" / "legacy_patcher.py")
    spec = importlib.util.spec_from_file_location("legacy_patcher_subagents", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Framio minimo di api_server.py: ancoraggi required della regola
# (helpers, handler, route). Niente altro.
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

HANDLER_DEF = "async def _handle_run_subagents"


class RunSubagentsHandlerUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.patcher = load_legacy_patcher()

    def test_fresh_source_gets_route_and_handler_once(self):
        patched, changes = self.patcher._patch_device_security_v1(SOURCE)
        self.assertIn(HANDLER_DEF, patched)
        self.assertIn('"/v1/runs/{run_id}/subagents"', patched)
        self.assertEqual(patched.count(HANDLER_DEF), 1)
        repatched, second = self.patcher._patch_device_security_v1(patched)
        self.assertEqual(repatched, patched)
        self.assertNotIn("run-subagents handler", second)

    def test_already_patched_file_gets_missing_handler(self):
        # Simula il file patchato da una release vecchia: route aggiornate
        # dalla passata ma handler backfill assente (il blocco grande è
        # one-shot). È esattamente lo stato che ha rotto l'avvio su 0.6.362.
        first, _ = self.patcher._patch_device_security_v1(SOURCE)
        start = first.index("    " + HANDLER_DEF)
        end = first.index("    async def _handle_models")
        old_patched = first[:start] + first[end:]
        self.assertNotIn(HANDLER_DEF, old_patched)

        patched, changes = self.patcher._patch_device_security_v1(old_patched)
        self.assertIn("run-subagents handler", changes)
        self.assertEqual(patched.count(HANDLER_DEF), 1)
        # L'handler è prima della route consumer non serve; serve prima di
        # qualunque uso: basta che esista e il file sia idempotente.
        repatched, second = self.patcher._patch_device_security_v1(patched)
        self.assertEqual(repatched, patched)
        self.assertNotIn("run-subagents handler", second)


    def test_upgraded_capability_table_gets_missing_row(self):
        # Il blocco grande (fresh) include gia' la riga; su file gia'
        # patchati la tabella e' one-shot e la riga nuova non arriverebbe:
        # /v1/capabilities pubblicherebbe followups senza run_subagents.
        first, _ = self.patcher._patch_device_security_v1(SOURCE)
        cap_row = '    ("run_subagents", ("GET", "/v1/runs/{run_id}/subagents")),\n'
        old_patched = first.replace(cap_row, "")
        self.assertNotIn('("run_subagents"', old_patched)

        patched, changes = self.patcher._patch_device_security_v1(old_patched)
        self.assertIn("run-subagents capability", changes)
        self.assertIn(cap_row, patched)
        repatched, second = self.patcher._patch_device_security_v1(patched)
        self.assertEqual(repatched, patched)
        self.assertNotIn("run-subagents capability", second)


if __name__ == "__main__":
    unittest.main()
