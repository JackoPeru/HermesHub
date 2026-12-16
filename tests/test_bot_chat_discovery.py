"""Rotta hub GET /v1/hub/bot_chat: discovery della sessione canonica 'Bot Chat'.

La sessione esiste, e' hidden: non compare in GET /api/sessions, quindi un client
che vuole la lane continua del bot deve impararne l'id da una rotta di discovery
(in questo caso per il profilo della rotta, quindi anche /p/<profile>/...).

Due contratti, testati offline (niente HTTP, niente gateway):

1. La regola del patcher e' idempotente E upgrade-safe. I blocchi insert-one-shot
   (l'handler grande, la tabella capability) non si rigenerano su un file gia'
   patchato: una rotta messa li' su 0.6.362 e' sopravvissuta all'upgrade mentre
   l'handler no, e l'adapter e' crashato su AttributeError. Qui delega e rotta
   vivono in blocchi a marcatori rigenerati a ogni passata: il test simula lo
   stato "release precedente" cancellandoli e pretende che tornino una volta sola.
2. Il corpo del modulo usa il lookup canonico del repository (get_by_title +
   CANONICAL_BOT_CHAT_TITLE), non una query scritta a mano e non una copia del
   titolo: il test inietta una costante sentinella e verifica che sia quella
   usata, e che i codi siano 200 / 404 bot_chat_absent / 503 store assente.
"""

import asyncio
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests/fixtures/hermes-agent-0a62610f1-api_server.py"

import sys

sys.path.insert(0, str(REPO / "scripts"))
from hermes_hub_gateway.adapters.hermes import legacy_patcher as lp  # noqa: E402

MODULE_NAME = "hermes_hub_botchat"
SENTINEL_TITLE = "SENTINELLA-CANONICA-TEST"

# Framio minimo di un layout hub: l'ancora della tabella route e l'host del
# blocco route. Senza queste ancora la regola si ferma, ed e' il punto.
SOURCE = '''def _hermes_hub_storage_path(key, default):
    return default


class APIServerAdapter:
    def _http_route_table(self) -> list[tuple]:
        routes: list[tuple] = [
            ("GET", "/health", self._handle_health),
        ]
        # HERMES_HUB_DEVICE_ROUTES_END
        return routes

    async def _handle_models(self, request: "web.Request") -> "web.Response":
        return web.json_response({})
'''

ROUTE_ROW = '("GET", "/v1/hub/bot_chat", self._handle_hub_bot_chat)'
HANDLER_DEF = "async def _handle_hub_bot_chat"


def _cut_block(text: str, begin: str, end: str) -> str:
    start = text.index(begin)
    stop = text.index(end, start) + len(end)
    return text[:start] + text[stop + 1:]


class BotChatRuleTests(unittest.TestCase):
    def test_fresh_layout_gets_delegation_and_route_once(self) -> None:
        patched, changes = lp._patch_bot_chat_discovery_v1(SOURCE)
        self.assertIn(HANDLER_DEF, patched)
        self.assertIn(ROUTE_ROW, patched)
        self.assertEqual(1, patched.count(HANDLER_DEF))
        self.assertEqual(1, patched.count(ROUTE_ROW))
        self.assertIn("bot chat discovery handler", changes)
        self.assertIn("bot chat discovery route", changes)
        # La delega deve stare prima della tabella che la referenzia.
        self.assertLess(patched.index(HANDLER_DEF), patched.index(ROUTE_ROW))
        compile(patched, "botchat_fresh", "exec")

        again, second = lp._patch_bot_chat_discovery_v1(patched)
        self.assertEqual(patched, again)
        self.assertEqual([], [c for c in second if "bot chat" in c])

    def test_upgraded_file_regains_missing_pieces_once(self) -> None:
        # Stato reale di un file patchato da una release vecchia: i blocchi non
        # ci sono ancora. Deve riaggiungerli UNA volta, senza duplicarli.
        first, _ = lp._patch_bot_chat_discovery_v1(SOURCE)
        stripped = _cut_block(first, lp._BOTCHAT_HANDLER_BEGIN, lp._BOTCHAT_HANDLER_END)
        stripped = _cut_block(stripped, lp._BOTCHAT_ROUTES_BEGIN, lp._BOTCHAT_ROUTES_END)
        self.assertNotIn(HANDLER_DEF, stripped)
        self.assertNotIn(ROUTE_ROW, stripped)

        patched, changes = lp._patch_bot_chat_discovery_v1(stripped)
        self.assertEqual(1, patched.count(HANDLER_DEF))
        self.assertEqual(1, patched.count(ROUTE_ROW))
        self.assertIn("bot chat discovery handler", changes)
        self.assertIn("bot chat discovery route", changes)

        again, second = lp._patch_bot_chat_discovery_v1(patched)
        self.assertEqual(patched, again)
        self.assertEqual([], [c for c in second if "bot chat" in c])

    def test_marker_block_is_regenerated_not_frozen(self) -> None:
        # Un blocco a marcatori viene rigenerato: se il testo interno e' vecchio
        # (es. firma handler aggiornata tra release) viene sostituito, non lasciato.
        first, _ = lp._patch_bot_chat_discovery_v1(SOURCE)
        stale = first.replace(
            "    async def _handle_hub_bot_chat(self, request: \"web.Request\")",
            "    async def _handle_hub_bot_chat(self, request):")
        self.assertNotEqual(first, stale)
        patched, changes = lp._patch_bot_chat_discovery_v1(stale)
        self.assertIn(HANDLER_DEF + '(self, request: "web.Request")', patched)
        self.assertIn("bot chat discovery handler", changes)

    def test_layout_without_hub_routes_is_skipped(self) -> None:
        # Un layout che non riceve nessuna regione hub non deve ricevere una
        # rotta orfana, ne' tantomeno far fallire la patcha intera.
        source = '''class APIServerAdapter:
    async def _handle_models(self, request: "web.Request") -> "web.Response":
        return web.json_response({})
'''
        patched, changes = lp._patch_bot_chat_discovery_v1(source)
        self.assertEqual(source, patched)
        self.assertEqual([], changes)

    def test_route_without_handler_host_raises(self) -> None:
        # Le route hub ci sono, ma non c'e' nessun punto dove mettere la delega:
        # registrare la rotta senza handler = AttributeError su avvio. Rumoroso.
        source = '''class APIServerAdapter:
    def _build_something(self):
        routes = []
        # HERMES_HUB_DEVICE_ROUTES_END
        return routes
'''
        with self.assertRaises(lp.PatchError):
            lp._patch_bot_chat_discovery_v1(source)

    def test_generated_modern_fixture_wires_route_once(self) -> None:
        generated, changes = lp._patch_text(FIXTURE.read_text(encoding="utf-8"))
        compile(generated, str(FIXTURE), "exec")
        self.assertEqual(1, generated.count(HANDLER_DEF))
        self.assertEqual(1, generated.count(ROUTE_ROW))
        self.assertIn("bot chat discovery route", changes)
        again, second = lp._patch_text(generated)
        self.assertEqual([], [c for c in second if "bot chat" in c])


class BotChatCapabilityRowTests(unittest.TestCase):
    OLD_BLOCK = '''    # HERMES_HUB_CAPABILITY_ENDPOINTS_V1_BEGIN
    ("media_proxy", ("GET/HEAD", "/v1/media/{media_id}")),
    ("hub_sync", ("GET", "/v1/hub/sync?since=revision")),
    # HERMES_HUB_CAPABILITY_ENDPOINTS_V1_END
'''

    def _source(self) -> str:
        return "_CAPABILITY_ENDPOINTS = (\n" + self.OLD_BLOCK + ")\n"

    def test_row_is_regenerated_on_already_patched_file(self) -> None:
        # La tabella pubblicita' e' rigenerata tra i marcatori: un file patchato
        # da una release vecchia riceve la riga nuova, una sola volta.
        source = self._source()
        patched, changed = lp._patch_modern_capability_endpoints(source)
        self.assertTrue(changed)
        self.assertIn('("bot_chat", ("GET", "/v1/hub/bot_chat")),', patched)
        self.assertEqual(1, patched.count('("bot_chat", '))
        again, changed_again = lp._patch_modern_capability_endpoints(patched)
        self.assertEqual(patched, again)
        self.assertFalse(changed_again)


def _load_generated_module(title: str = SENTINEL_TITLE):
    """Esegue il modulo generato in isolamento, con un `persistence` finto.

    La costante sentinella dimostra che il titolo non e' copiato nel modulo:
    arriva dal contratto di persistence, quindi la regola segue la semantica del
    repository (archiviazione deliberata = assente, hidden = trovato).
    """
    modules = {}
    for name in ("persistence", "persistence.conversation", "persistence.conversation.sessions"):
        module = types.ModuleType(name)
        modules[name] = module
    modules["persistence.conversation.sessions"].CANONICAL_BOT_CHAT_TITLE = title
    modules["persistence"].conversation = modules["persistence.conversation"]
    modules["persistence.conversation"].sessions = modules["persistence.conversation.sessions"]
    saved = {name: sys.modules.get(name) for name in modules}
    sys.modules.update(modules)
    source = lp._botchat_module_text()
    namespace = {"__name__": MODULE_NAME}
    exec(compile(source, MODULE_NAME + ".py", "exec"), namespace)  # noqa: S102

    def restore() -> None:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous

    return namespace, restore


class FakeSessions:
    """Il solaio del repository: registra il titolo chiesto, risponde come il true store."""

    def __init__(self, row=None, raises=False) -> None:
        self.row = row
        self.raises = raises
        self.asked: list[str] = []

    def get_by_title(self, title):
        self.asked.append(title)
        if self.raises:
            raise RuntimeError("store contention")
        return self.row


class Row:
    def __init__(self, session_id=None) -> None:
        if session_id is not None:
            self.session_id = session_id


class FakeStore:
    def __init__(self, sessions) -> None:
        self.sessions = sessions


class FakeAdapter:
    def __init__(self, store) -> None:
        self._store = store

    async def _ensure_store_async(self):
        return self._store

    def _store_beside(self, store):
        return store


class BotChatModuleTests(unittest.TestCase):
    def test_module_marker_and_no_invented_query(self) -> None:
        source = lp._botchat_module_text()
        self.assertEqual(lp.BOTCHAT_MODULE_MARKER, source.splitlines()[0])
        self.assertEqual(lp.BOTCHAT_MODULE_NAME, "hermes_hub_botchat.py")
        for forbidden in ("SELECT ", "sqlite3", "sqlite ", 'title="Bot Chat"'):
            self.assertNotIn(forbidden, source)
        self.assertIn("get_by_title", source)

    def test_resolve_uses_the_persistence_canonical_constant(self) -> None:
        module, restore = _load_generated_module()
        try:
            sessions = FakeSessions(row=Row("20260929_072229_7e18ab"))
            found = module["resolve_bot_chat"](sessions)
            self.assertEqual({"session_id": "20260929_072229_7e18ab", "title": SENTINEL_TITLE}, found)
            self.assertEqual([SENTINEL_TITLE], sessions.asked)
        finally:
            restore()

    def test_resolve_degrades_honestly(self) -> None:
        module, restore = _load_generated_module()
        try:
            self.assertIsNone(module["resolve_bot_chat"](None))
            self.assertIsNone(module["resolve_bot_chat"](FakeSessions(row=None)))
            self.assertIsNone(module["resolve_bot_chat"](FakeSessions(raises=True)))
            self.assertIsNone(module["resolve_bot_chat"](FakeSessions(row=Row(None))))
            # Un record senza id non deve diventare una risposta con id vuoto.
            self.assertEqual({"session_id": "x1", "title": SENTINEL_TITLE},
                             module["resolve_bot_chat"](FakeSessions(row={"session_id": "x1"})))
        finally:
            restore()

    def test_status_mapping(self) -> None:
        module, restore = _load_generated_module()
        try:
            present = FakeAdapter(FakeStore(FakeSessions(row=Row("20260929_072229_7e18ab"))))
            self.assertEqual(
                (200, {"session_id": "20260929_072229_7e18ab", "title": SENTINEL_TITLE}),
                asyncio.run(module["bot_chat_result"](present)))

            absent = FakeAdapter(FakeStore(FakeSessions(row=None)))
            self.assertEqual((404, {"error": "bot_chat_absent"}), asyncio.run(module["bot_chat_result"](absent)))

            # "nessuno store" e "nessuna sessione" sono fatti diversi: un 404
            # inventato farebbe credere al client che la lane non esiste.
            self.assertEqual((503, {"error": "session_store_unavailable"}),
                             asyncio.run(module["bot_chat_result"](FakeAdapter(None))))

            class Broken(FakeAdapter):
                async def _ensure_store_async(self):
                    raise RuntimeError("authority gone")

            self.assertEqual((503, {"error": "session_store_unavailable"}),
                             asyncio.run(module["bot_chat_result"](Broken(None))))
        finally:
            restore()

    def test_generated_module_compiles_and_is_off_loop_capable(self) -> None:
        source = lp._botchat_module_text()
        compile(source, "hermes_hub_botchat.py", "exec")
        module, restore = _load_generated_module()
        try:
            called: list[int] = []

            def run_blocking(fn):
                async def _drive():
                    called.append(1)
                    return fn()

                return _drive()

            adapter = FakeAdapter(FakeStore(FakeSessions(row=Row("s-1"))))
            status, payload = asyncio.run(
                module["bot_chat_result"](adapter, run_blocking=run_blocking))
            self.assertEqual(200, status)
            self.assertEqual("s-1", payload["session_id"])
            self.assertEqual([1], called)
        finally:
            restore()


class HubModuleWriteTests(unittest.TestCase):
    """Il bootstrap deve creare il modulo feature nel transaction con gli altri file."""

    def test_new_module_file_is_written_without_backup(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = root / "api_server.py"
            existing.write_text("x = 1\n", encoding="utf-8")
            created = root / lp.BOTCHAT_MODULE_NAME
            backups = lp._write_compiled_transaction([
                (existing, "x = 2\n"),
                (created, lp._botchat_module_text()),
            ])
            self.assertIn(existing, backups)
            self.assertNotIn(created, backups)
            self.assertEqual("x = 2\n", existing.read_text(encoding="utf-8"))
            self.assertTrue(created.is_file())
            self.assertEqual(lp.BOTCHAT_MODULE_MARKER,
                             created.read_text(encoding="utf-8").splitlines()[0])

    def test_failed_transaction_leaves_no_new_module_behind(self) -> None:
        # Un transaction che fallisce non deve lasciare il modulo nuovo: la rotta
        # in api_server.py sarebbe gia' ritornata indietro, e una coppia meta' e
        # meta' e' esattamente lo stato che ha rotto l'avvio su 0.6.362.
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = root / "api_server.py"
            existing.write_text("x = 1\n", encoding="utf-8")
            created = root / lp.BOTCHAT_MODULE_NAME
            with self.assertRaises(Exception):
                lp._write_compiled_transaction([
                    (existing, "x = 2\n"),
                    (created, lp._botchat_module_text()),
                    (root / "broken.py", "def rotto(:\n"),
                ])
            self.assertEqual("x = 1\n", existing.read_text(encoding="utf-8"))
            self.assertFalse(created.is_file())


if __name__ == "__main__":
    unittest.main()
