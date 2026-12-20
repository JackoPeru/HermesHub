"""Session-home fallback: una chat aperta per id esatto risponde dal profilo che la possiede.

Riproduce il bug visto sull'app il 2026-12-19: una chat creata con il profilo
core viene riaperta sotto un altro bot; la rotta di lane (/p/<profile>/...)
legge solo lo store del profilo chiamato, l'id non c'e' e l'adapter risponde
404 session_not_found: la chat diventa irraggiungibile dal bot corrente.

Due contratti, testati offline (niente HTTP, niente gateway):

1. La regola del patcher e' idempotente e atomica. Le due sostituzioni
   (il miss-path di _get_existing_session_or_404 e l'override in
   _store_beside) entrano insieme o per niente: la sola prima darebbe una
   trascrizione vuota (riga dall'owner, messaggi dalla lane) al posto del
   404. Senza ancoraggi la regola si ferma in silenzio (upstream puo' aver
   spostato il metodo), a meta' applicata alza PatchError perche' lo stato
   misto e' un contratto sbagliato, non un assente.
2. Il corpo del modulo cerca l'owner tra le autorita' del runner, installa
   lo store dell'owner come override request-scoped e mette in cache l'esito
   positivo; senza owner lascia l'override com'era; uno store che esplode non
   e' l'owner e non fa fallire la ricerca.
"""

import sys
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from hermes_hub_gateway.adapters.hermes import legacy_patcher as lp  # noqa: E402

MODULE_NAME = "hermes_hub_session_home"

# I due corpi reali della v1.0.7 che la regola deve riconoscere, incollati in
# un contenitore finto. Il test usa le stesse costanti della regola per pretenderne
# la forma esatta.
SOURCE = (
    "class ApiServerAdapter:\n"
    "    async def _get_existing_session_or_404(self, session_id):\n"
    + lp._SESSION_HOME_GET_ANCHOR
    + "        return _session_row(session), None\n"
    "\n"
    "    def _store_beside(self, db):\n"
    + lp._SESSION_HOME_STORE_ANCHOR
    + "\n"
)


class PatcherRuleTests(unittest.TestCase):
    def test_applies_once_and_is_idempotent(self):
        patched, changes = lp._patch_session_home_v1(SOURCE)
        self.assertEqual(changes, ["session-home fallback on session routes"])
        self.assertIn(lp._SESSION_HOME_GET_MARKER, patched)
        self.assertIn(lp._SESSION_HOME_STORE_MARKER, patched)
        # seconda passata: nessun diff, nessun errore
        again, changes2 = lp._patch_session_home_v1(patched)
        self.assertEqual(again, patched)
        self.assertEqual(changes2, [])

    def test_missing_anchors_is_a_silent_skip(self):
        # Un layout senza i due corpi (upstream ha spostato i metodi, o un
        # checkout pre-multiplex) mantiene il 404 upstream senza rumore.
        source = "class ApiServerAdapter:\n    pass\n"
        patched, changes = lp._patch_session_home_v1(source)
        self.assertEqual(patched, source)
        self.assertEqual(changes, [])

    def test_half_applied_raises(self):
        # Meta' applicata e l'altra ancora non riconoscibile: lo stato misto
        # serviva una trascrizione vuota, quindi va urlato, non taciuto.
        patched, _ = lp._patch_session_home_v1(SOURCE)
        stripped = patched.replace(
            lp._SESSION_HOME_STORE_NEW, lp._SESSION_HOME_STORE_ANCHOR)
        with self.assertRaises(lp.PatchError):
            lp._patch_session_home_v1(stripped)

    def test_module_text_carries_the_contract_marker(self):
        self.assertTrue(
            lp._session_home_module_text().startswith("# HERMES_HUB_SESSION_HOME_V1"))


# ---------------------------------------------------------------------------
# Comportamento del modulo generato: viene caricato con exec (e' sorgente
# generata, non un modulo del repo) su un mondo fatto di fake: runner,
# autorita', stores.
# ---------------------------------------------------------------------------

class _Sessions:
    def __init__(self, records):
        self._records = records

    def get(self, session_id):
        return self._records.get(session_id)


class _BrokenSessions:
    def get(self, session_id):
        raise RuntimeError("store offline")


class _Authority:
    def __init__(self, profile_id, sessions):
        self.profile_id = profile_id
        self.sessions = sessions
        self.persistence = "persistence:" + profile_id


class _Runner:
    def __init__(self, authorities):
        self.authorities = authorities


class _Adapter:
    def __init__(self, runner=None):
        self.gateway_runner = runner


def _load_generated_module():
    ns = {"__name__": MODULE_NAME}
    exec(lp._session_home_module_text(), ns)
    return ns


class ModuleBehaviorTests(unittest.TestCase):
    def setUp(self):
        # Il modulo importa gateway.session_authorities dentro la funzione:
        # iniettiamo un registry finto e lo togliamo a fine test.
        self._saved = {
            name: sys.modules.get(name)
            for name in ("gateway", "gateway.session_authorities")}
        gw = types.ModuleType("gateway")
        sa = types.ModuleType("gateway.session_authorities")
        sa.all_authorities = lambda runner: list(getattr(runner, "authorities", []))
        sa.authority_for_home = lambda runner, home: next(
            (a for a in getattr(runner, "authorities", []) if a.profile_id == home), None)
        gw.session_authorities = sa
        sys.modules["gateway"] = gw
        sys.modules["gateway.session_authorities"] = sa
        self.ns = _load_generated_module()

    def tearDown(self):
        for name, saved in self._saved.items():
            if saved is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = saved

    def test_owner_in_another_store_is_resolved_and_installed_as_override(self):
        lane = _Authority("/home/matteo/.hermes/profiles/coder", _Sessions({}))
        owner = _Authority("/home/matteo/.hermes",
                          _Sessions({"local-abc": {"id": "local-abc"}}))
        adapter = _Adapter(_Runner([lane, owner]))
        record = self.ns["resolve_session_home"](adapter, "local-abc")
        self.assertEqual(record, {"id": "local-abc"})
        self.assertEqual(self.ns["store_override"](), owner.persistence)
        # il percorso in cache risponde allo stesso modo alla seconda chiamata
        record2 = self.ns["resolve_session_home"](adapter, "local-abc")
        self.assertEqual(record2, record)
        self.assertEqual(self.ns["store_override"](), owner.persistence)

    def test_no_owner_leaves_override_untouched(self):
        lane = _Authority("/home/matteo/.hermes/profiles/coder", _Sessions({}))
        other = _Authority("/home/matteo/.hermes/profiles/penna", _Sessions({}))
        adapter = _Adapter(_Runner([lane, other]))
        self.assertIsNone(self.ns["resolve_session_home"](adapter, "local-nope"))
        self.assertIsNone(self.ns["store_override"]())

    def test_broken_store_is_not_the_owner_but_search_continues(self):
        broken = _Authority("/home/matteo/.hermes/profiles/broken", _BrokenSessions())
        owner = _Authority("/home/matteo/.hermes", _Sessions({"local-x": {"id": "local-x"}}))
        adapter = _Adapter(_Runner([broken, owner]))
        record = self.ns["resolve_session_home"](adapter, "local-x")
        self.assertEqual(record, {"id": "local-x"})
        self.assertEqual(self.ns["store_override"](), owner.persistence)

    def test_adapter_without_runner_is_a_noop(self):
        self.assertIsNone(self.ns["resolve_session_home"](_Adapter(None), "local-abc"))
        self.assertIsNone(self.ns["resolve_session_home"](_Adapter(), ""))


if __name__ == "__main__":
    unittest.main()
