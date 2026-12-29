#!/usr/bin/env python3
"""Patch Hermes Gateway API server for Hermes Hub native mode.

This is intentionally idempotent. It is used by the Ubuntu/headless launcher
until the same contract lands upstream in Hermes.
"""

from __future__ import annotations

import argparse
import os
import py_compile
import re
import shutil
import sys
import time
from pathlib import Path


class PatchError(RuntimeError):
    """Raised when a supported Hermes source cannot be patched safely."""


_HARDWARE_DISK_FILTER_MARKER = "# HERMES_HUB_HARDWARE_DISK_FILTER_V1"
_MODEL_ROUTE_TOOLSETS_MARKER = "# HERMES_HUB_MODEL_ROUTE_TOOLSETS_V1"
_MODEL_ROUTE_LIMITS_MARKER = "# HERMES_HUB_MODEL_ROUTE_LIMITS_V1"
_MODEL_ROUTE_MAX_TOKENS_MARKER = "# HERMES_HUB_MODEL_ROUTE_MAX_TOKENS_V1"
_MODEL_ROUTE_MAX_TOKENS_FIX_MARKER = "# HERMES_HUB_MODEL_ROUTE_MAX_TOKENS_FIX_V1"
_JARVIS_MARKER = "# HERMES_HUB_JARVIS_MODE_V2"
_JARVIS_RUNTIME_BEGIN = "# HERMES_HUB_JARVIS_RUNTIME_BEGIN"
_JARVIS_RUNTIME_END = "# HERMES_HUB_JARVIS_RUNTIME_END"
_JARVIS_HANDLERS_BEGIN = "    # HERMES_HUB_JARVIS_HANDLERS_BEGIN"
_JARVIS_HANDLERS_END = "    # HERMES_HUB_JARVIS_HANDLERS_END"
_JARVIS_CAPABILITIES_BEGIN = "            # HERMES_HUB_JARVIS_CAPABILITIES_BEGIN"
_JARVIS_CAPABILITIES_END = "            # HERMES_HUB_JARVIS_CAPABILITIES_END"
_JARVIS_ROUTES_BEGIN = "            # HERMES_HUB_JARVIS_ROUTES_BEGIN"
_JARVIS_ROUTES_END = "            # HERMES_HUB_JARVIS_ROUTES_END"
_JARVIS_CLEANUP_BEGIN = "            # HERMES_HUB_JARVIS_CLEANUP_BEGIN"
_JARVIS_CLEANUP_END = "            # HERMES_HUB_JARVIS_CLEANUP_END"
_DYNAMIC_ROUTES_BEGIN = "        # HERMES_HUB_DYNAMIC_ROUTES_BEGIN"
_DYNAMIC_ROUTES_END = "        # HERMES_HUB_DYNAMIC_ROUTES_END"
_BOTS_HANDLERS_BEGIN = "    # HERMES_HUB_BOTS_HANDLERS_BEGIN"
_BOTS_HANDLERS_END = "    # HERMES_HUB_BOTS_HANDLERS_END"
_BOTS_CAPABILITIES_BEGIN = "            # HERMES_HUB_BOTS_CAPABILITIES_BEGIN"
_BOTS_CAPABILITIES_END = "            # HERMES_HUB_BOTS_CAPABILITIES_END"
_BOTS_ENDPOINTS_BEGIN = "                # HERMES_HUB_BOTS_ENDPOINTS_BEGIN"
_BOTS_ENDPOINTS_END = "                # HERMES_HUB_BOTS_ENDPOINTS_END"
_HUB_CAPABILITY_ENDPOINTS_BEGIN = "    # HERMES_HUB_CAPABILITY_ENDPOINTS_V1_BEGIN"
_HUB_CAPABILITY_ENDPOINTS_END = "    # HERMES_HUB_CAPABILITY_ENDPOINTS_V1_END"
_HUB_CAPABILITY_ENDPOINTS_MARKER = _HUB_CAPABILITY_ENDPOINTS_BEGIN
_BOTS_DYNAMIC_ROUTES_BEGIN = "        # HERMES_HUB_BOTS_DYNAMIC_ROUTES_BEGIN"
_BOTS_DYNAMIC_ROUTES_END = "        # HERMES_HUB_BOTS_DYNAMIC_ROUTES_END"
_BOTS_LEGACY_ROUTES_BEGIN = "            # HERMES_HUB_BOTS_LEGACY_ROUTES_BEGIN"
_BOTS_LEGACY_ROUTES_END = "            # HERMES_HUB_BOTS_LEGACY_ROUTES_END"
_WELLBEING_RUNTIME_BEGIN = "# WELLBEING_HERMES_HUB_RUNTIME_BEGIN"
_WELLBEING_RUNTIME_END = "# WELLBEING_HERMES_HUB_RUNTIME_END"
_WELLBEING_HANDLERS_BEGIN = "    # HERMES_HUB_WELLBEING_HANDLERS_BEGIN"
_WELLBEING_HANDLERS_END = "    # HERMES_HUB_WELLBEING_HANDLERS_END"
_BOT_GROUPS_RUNTIME_BEGIN = "# HERMES_HUB_BOT_GROUPS_RUNTIME_BEGIN"
_BOT_GROUPS_RUNTIME_END = "# HERMES_HUB_BOT_GROUPS_RUNTIME_END"
_BOT_GROUPS_HANDLERS_BEGIN = "    # HERMES_HUB_BOT_GROUPS_HANDLERS_BEGIN"
_BOT_GROUPS_HANDLERS_END = "    # HERMES_HUB_BOT_GROUPS_HANDLERS_END"
_BOT_GROUPS_ROUTE_MARKER = "# HERMES_HUB_BOT_GROUPS_ROUTES_V1"
_SQLITE_SYNC_MARKER = "# HERMES_HUB_SQLITE_SYNC_V1"
_CORRELATION_RUNTIME_MARKER = "# HERMES_HUB_CORRELATION_RUNTIME_V1"
_AGENT_RUNTIME_MARKER = "# HERMES_HUB_AGENT_RUNTIME_ADAPTER_V1"
_FASTER_WHISPER_PYAV_MARKER = "# HERMES_HUB_PYAV_COMPAT_V1"
_HARDWARE_DISK_BLOCK_V1 = f'''    {_HARDWARE_DISK_FILTER_MARKER}
    disks: List[Dict[str, Any]] = []
    ignored_filesystems = {{
        "autofs", "cgroup", "cgroup2", "configfs", "debugfs", "devtmpfs",
        "efivarfs", "fusectl", "hugetlbfs", "mqueue", "nsfs", "overlay",
        "proc", "pstore", "ramfs", "securityfs", "squashfs", "sysfs",
        "tmpfs", "tracefs",
    }}
    for part in psutil.disk_partitions(all=False):
        filesystem = (part.fstype or '').strip().lower()
        device = (part.device or '').strip()
        if filesystem in ignored_filesystems or device.startswith('/dev/loop'):
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except Exception:
            continue
        disks.append({{
            "device": device,
            "mountpoint": part.mountpoint,
            "fstype": filesystem,
            "total_bytes": int(usage.total),
            "used_bytes": int(usage.used),
            "free_bytes": int(usage.free),
            "percent": float(usage.percent),
        }})
    snapshot["disks"] = disks
'''


def _upgrade_hardware_disk_filter(text: str) -> tuple[str, bool]:
    """Upgrade the injected hardware collector without replacing upstream code."""
    collector_match = re.search(
        r"(?ms)^def _collect_hardware_snapshot\([^\n]*\)[^\n]*:\n.*?(?=^def |\Z)",
        text,
    )
    if collector_match is None:
        return text, False

    collector = collector_match.group(0)
    if _HARDWARE_DISK_FILTER_MARKER in collector:
        return text, False

    disk_block_pattern = re.compile(
        r'(?ms)^    disks: List\[Dict\[str, Any\]\] = \[\]\n'
        r'.*?^    snapshot\["disks"\] = disks\n'
    )
    upgraded_collector, count = disk_block_pattern.subn(
        _HARDWARE_DISK_BLOCK_V1,
        collector,
        count=1,
    )
    if count == 0:
        # A future upstream collector with a different layout remains owned by
        # upstream; only the Hermes Hub collector shape is migrated here.
        return text, False

    return (
        text[:collector_match.start()] + upgraded_collector + text[collector_match.end():],
        True,
    )


def _candidate_paths() -> list[Path]:
    candidates: list[Path] = []

    explicit = os.environ.get("HERMES_GATEWAY_API_SERVER_PATH")
    if explicit:
        candidates.append(Path(explicit).expanduser())

    # Do not import gateway.platforms.api_server here: patched installations
    # contain model preload side effects at module import time.
    for entry in sys.path:
        if entry:
            candidates.append(Path(entry) / "gateway" / "platforms" / "api_server.py")

    home = Path.home()
    hermes_home = Path(os.environ.get("HERMES_HOME", home / ".hermes")).expanduser()
    roots = [
        hermes_home,
        home / ".local",
        home / ".cache",
        Path.cwd(),
    ]
    rels = [
        Path("hermes-agent/gateway/platforms/api_server.py"),
        Path("gateway/platforms/api_server.py"),
        Path("src/hermes_agent/gateway/platforms/api_server.py"),
    ]
    for root in roots:
        for rel in rels:
            candidates.append(root / rel)

    # Bounded fallback for common editable/source layouts. Avoid recursive **
    # scans across HERMES_HOME, which can include models and large media trees.
    for root in (hermes_home, Path.cwd()):
        if root.exists():
            for pattern in (
                "*/gateway/platforms/api_server.py",
                "*/*/gateway/platforms/api_server.py",
                "src/*/gateway/platforms/api_server.py",
            ):
                try:
                    candidates.extend(root.glob(pattern))
                except Exception:
                    pass

    unique: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        resolved = str(path.expanduser())
        if resolved not in seen:
            unique.append(path.expanduser())
            seen.add(resolved)
    return unique


def _find_target(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_file():
            return path
        raise FileNotFoundError(f"Gateway api_server.py not found: {path}")

    for path in _candidate_paths():
        if path.is_file():
            return path

    raise FileNotFoundError(
        "Gateway api_server.py not found. Set HERMES_GATEWAY_API_SERVER_PATH "
        "to the full path of gateway/platforms/api_server.py."
    )


def _find_agent_chat_completion_helpers(api_server_path: Path) -> Path | None:
    """Find Hermes Agent chat_completion_helpers.py next to gateway sources."""
    candidates: list[Path] = []
    resolved = api_server_path.expanduser().resolve()
    for parent in [resolved.parent, *resolved.parents]:
        candidates.append(parent / "agent" / "chat_completion_helpers.py")
    candidates.extend([
        Path.home() / ".hermes" / "hermes-agent" / "agent" / "chat_completion_helpers.py",
        Path.cwd() / "agent" / "chat_completion_helpers.py",
    ])
    seen: set[str] = set()
    for path in candidates:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        if path.is_file():
            return path
    return None


def _find_openai_routes_target(api_server_path: Path) -> Path | None:
    """Resolve the OpenAI mixin file when upstream moved handlers out of api_server.py."""
    source = api_server_path.read_text(encoding="utf-8")
    module_import = "api_server_openai_routes" in source
    if not module_import:
        return None
    route_target = api_server_path.with_name("api_server_openai_routes.py")
    if not route_target.is_file():
        raise PatchError(f"OpenAI routes module missing beside api_server.py: {route_target}")
    if not re.search(
        r"(?m)^from\s+gateway\.platforms\.api_server_openai_routes\s+import\s+OpenAICompatRoutesMixin\b",
        source,
    ):
        raise PatchError("Unsupported api_server_openai_routes import layout")
    return route_target


def _find_runs_module_target(api_server_path: Path) -> Path | None:
    """Resolve extracted run lifecycle code when api_server.py delegates to it."""
    source = api_server_path.read_text(encoding="utf-8")
    if "api_server_runs" not in source:
        return None
    run_target = api_server_path.with_name("api_server_runs.py")
    if not run_target.is_file():
        raise PatchError(f"Run lifecycle module missing beside api_server.py: {run_target}")
    return run_target


def _runs_module_preserves_active_tasks(text: str) -> bool:
    """Verify upstream's extracted stream sweeper leaves live run tasks registered."""
    sweep_start = text.find("def _sweep_orphaned_runs_once(")
    if sweep_start < 0:
        return False
    sweep_end = text.find("\ndef ", sweep_start + 1)
    sweep = text[sweep_start:sweep_end] if sweep_end >= 0 else text[sweep_start:]
    transport_drop = sweep.find("_drop_run_transport(self, run_id)")
    active_guard = sweep.find("if task is None or task.done():")
    retire = sweep.find("_retire_live_run(self, run_id)")
    return (
        "task = self._active_run_tasks.get(run_id)" in sweep
        and transport_drop >= 0
        and active_guard > transport_drop
        and retire > active_guard
    )


_RUN_RESUME_BEGIN = "# HERMES_HUB_RUN_RESUME_V1_BEGIN"
_RUN_RESUME_END = "# HERMES_HUB_RUN_RESUME_V1_END"

_RUN_RESUME_EVENT_ANCHOR = (
    "    def _callback(event_type: str, tool_name: str = None, preview: str = None, args=None, **kwargs):\n"
)
# hermes-agent ha migrato la firma a PEP 604 (str | None); entrambe le
# varianti devono restare patchabili finche' i layout convivono.
_RUN_RESUME_EVENT_ANCHORS = (
    "    def _callback(event_type: str, tool_name: str | None = None, preview: str | None = None, args=None, **kwargs):\n",
    _RUN_RESUME_EVENT_ANCHOR,
)


def _resolve_runs_event_anchor(patched: str) -> str | None:
    """Prima variante di firma _callback presente (nuova e poi legacy)."""
    for candidate in _RUN_RESUME_EVENT_ANCHORS:
        if candidate in patched:
            return candidate
    return None
_RUN_RESUME_TRACK_ANCHOR = (
    "    else:\n"
    "        task = self._active_run_tasks[run_id] = asyncio.create_task(_execute_run(self, launch, _api_server=_api_server))\n"
)
_RUN_RESUME_FINISH_ANCHOR = (
    '        self._set_run_status(run_id, status, **fields, last_event=f"run.{status}", **extra)\n'
)
_RUN_RESUME_STOP_ANCHOR = (
    "    self._stopping_run_ids.add(run_id)\n"
)
_RUN_RESUME_SHUTDOWN_ANCHOR = (
    "def _mark_shutdown_interrupted_runs(self, run_ids) -> None:\n"
    '    """Publish the shutdown outcome before cooperative interruption can race teardown."""\n'
)
_RUN_RESUME_EVENT_HOOK = (
    "        try:\n"
    "            _hermes_hub_rr_event(run_id, event_type, tool_name, preview, args, kwargs)\n"
    "        except Exception:\n"
    "            logger.debug(\"[run-resume] event hook failed\", exc_info=True)\n"
)
_RUN_RESUME_TRACK_HOOK = (
    "    try:\n"
    "        _hermes_hub_rr_track(run_id, session_id, user_message, conversation_history, launch)\n"
    "    except Exception:\n"
    "        logger.debug(\"[run-resume] track hook failed\", exc_info=True)\n"
)
_RUN_RESUME_FINISH_HOOK = (
    "        try:\n"
    "            _hermes_hub_rr_finish(run_id, status)\n"
    "        except Exception:\n"
    "            logger.debug(\"[run-resume] finish hook failed\", exc_info=True)\n"
)
# Web sources ride the terminal run event so clients can render citable sources
# under the answer (the tool results themselves never reach the wire in full).
_RUN_RESUME_SOURCES_NOTE_HOOK = (
    "        try:\n"
    "            _hermes_hub_note_web_sources(run_id, tool_name, (kwargs or {}).get(\"result\"))\n"
    "        except Exception:\n"
    "            logger.debug(\"[run-resume] sources-note hook failed\", exc_info=True)\n"
)
_RUN_RESUME_SOURCES_ATTACH_HOOK = (
    "        try:\n"
    "            _hermes_hub_attach_run_sources(run_id, extra)\n"
    "        except Exception:\n"
    "            logger.debug(\"[run-resume] sources-attach hook failed\", exc_info=True)\n"
)
_RUN_RESUME_STOP_HOOK = (
    "    try:\n"
    "        _hermes_hub_rr_user_stop(run_id)\n"
    "    except Exception:\n"
    "        logger.debug(\"[run-resume] user-stop hook failed\", exc_info=True)\n"
)
_RUN_RESUME_SHUTDOWN_HOOK = (
    "    try:\n"
    "        _hermes_hub_rr_shutdown_mark(run_ids)\n"
    "    except Exception:\n"
    "        logger.debug(\"[run-resume] shutdown-mark hook failed\", exc_info=True)\n"
)

_RUN_RESUME_HOOKS = (
    (_RUN_RESUME_EVENT_ANCHOR, _RUN_RESUME_EVENT_HOOK, "runs resume event hook", False),
    (_RUN_RESUME_EVENT_HOOK, _RUN_RESUME_SOURCES_NOTE_HOOK, "runs sources-note hook", False),
    (_RUN_RESUME_TRACK_ANCHOR, _RUN_RESUME_TRACK_HOOK, "runs resume track hook", False),
    (_RUN_RESUME_FINISH_ANCHOR, _RUN_RESUME_FINISH_HOOK, "runs resume finish hook", True),
    (_RUN_RESUME_FINISH_ANCHOR, _RUN_RESUME_SOURCES_ATTACH_HOOK, "runs sources-attach hook", True),
    (_RUN_RESUME_STOP_ANCHOR, _RUN_RESUME_STOP_HOOK, "runs resume user-stop hook", False),
    (_RUN_RESUME_SHUTDOWN_ANCHOR, _RUN_RESUME_SHUTDOWN_HOOK, "runs resume shutdown-mark hook", False),
)


def _apply_runs_resume_hooks(patched: str) -> tuple[str, list[str]]:
    """Ensure every resume hook is present (idempotent; future-proof for new hooks).

    Probes keep their exact indentation: the engine block defines wrappers
    with the same call text, so only the indented call sites count.
    """
    changes: list[str] = []
    for anchor, hook, label, prepend in _RUN_RESUME_HOOKS:
        probe = hook.splitlines()[1]
        assert probe.startswith((" ", "\t")) and probe.strip(), label
        if probe in patched:
            continue
        if anchor not in patched and label == "runs resume event hook":
            resolved = _resolve_runs_event_anchor(patched)
            if resolved is not None:
                anchor = resolved
        if anchor not in patched:
            raise PatchError(f"Patch anchor not found: {label}")
        if prepend:
            patched = patched.replace(anchor, hook + anchor, 1)
        else:
            patched = patched.replace(anchor, anchor + hook, 1)
        changes.append(label)
    return patched, changes


def _run_resume_loader_block() -> str:
    """Build the self-contained block injected into api_server_runs.py.

    The engine source is embedded as data and executed in an isolated
    namespace, so no gateway sys.path entry is required and upstream names
    can never collide with ours.
    """
    engine = _run_resume_engine_source()
    lines = [
        _RUN_RESUME_BEGIN,
        '"""Hermes Hub persistent run resume (checkpoint + boot reconcile)."""',
        "_HERMES_RUN_RESUME_SOURCE = " + repr(engine),
        "_HERMES_RUN_RESUME_NS: dict = {}",
        "try:",
        "    exec(compile(_HERMES_RUN_RESUME_SOURCE, \"hermes_run_resume\", \"exec\"), _HERMES_RUN_RESUME_NS)",
        "except Exception:",
        "    logger.warning(\"[run-resume] engine load failed\", exc_info=True)",
        "    _HERMES_RUN_RESUME_NS = {}",
        "try:",
        "    _HERMES_RUN_RESUME_STORE = _HERMES_RUN_RESUME_NS[\"ResumeStore\"]()",
        "except Exception:",
        "    logger.warning(\"[run-resume] store unavailable\", exc_info=True)",
        "    _HERMES_RUN_RESUME_STORE = None",
        "",
        "",
        "_HERMES_HUB_WEB_TOOLS = {\"web_search\", \"web_extract\", \"web_open\"}",
        "_HERMES_HUB_RUN_SOURCES: dict = {}",
        "_HERMES_HUB_RUN_SOURCES_MAX_RUNS = 64",
        "_HERMES_HUB_RUN_SOURCES_MAX_ITEMS = 8",
        "",
        "",
        "def _hermes_hub_extract_web_sources(result, _depth=0, _seen=None, _out=None):",
        "    \"\"\"Collect bounded {url,title} entries from any web-tool result shape.\"\"\"",
        "    if _seen is None:",
        "        _seen = set()",
        "    if _out is None:",
        "        _out = []",
        "    if _depth > 6 or len(_out) >= _HERMES_HUB_RUN_SOURCES_MAX_ITEMS:",
        "        return _out",
        "    if isinstance(result, str):",
        "        text = result.strip()",
        "        if text[:1] in \"{[\":",
        "            try:",
        "                _hermes_hub_extract_web_sources(json.loads(text), _depth + 1, _seen, _out)",
        "            except Exception:",
        "                pass",
        "        return _out",
        "    if isinstance(result, dict):",
        "        url = result.get(\"url\")",
        "        if isinstance(url, str) and url.startswith((\"http://\", \"https://\")) and url not in _seen:",
        "            _seen.add(url)",
        "            title = str(result.get(\"title\") or result.get(\"name\") or \"\").strip()[:120]",
        "            if not title:",
        "                with suppress(Exception):",
        "                    title = url.split(\"/\")[2]",
        "            _out.append({\"url\": url[:300], \"title\": title})",
        "            return _out",
        "        for value in result.values():",
        "            _hermes_hub_extract_web_sources(value, _depth + 1, _seen, _out)",
        "        return _out",
        "    if isinstance(result, (list, tuple)):",
        "        for value in result:",
        "            _hermes_hub_extract_web_sources(value, _depth + 1, _seen, _out)",
        "    return _out",
        "",
        "",
        "def _hermes_hub_note_web_sources(run_id, tool_name, result):",
        "    if tool_name not in _HERMES_HUB_WEB_TOOLS or result is None:",
        "        return",
        "    found = _hermes_hub_extract_web_sources(result)",
        "    if not found:",
        "        return",
        "    existing = _HERMES_HUB_RUN_SOURCES.setdefault(str(run_id), [])",
        "    have = {item[\"url\"] for item in existing}",
        "    for item in found:",
        "        if item[\"url\"] not in have and len(existing) < _HERMES_HUB_RUN_SOURCES_MAX_ITEMS:",
        "            existing.append(item)",
        "            have.add(item[\"url\"])",
        "    while len(_HERMES_HUB_RUN_SOURCES) > _HERMES_HUB_RUN_SOURCES_MAX_RUNS:",
        "        _HERMES_HUB_RUN_SOURCES.pop(next(iter(_HERMES_HUB_RUN_SOURCES)))",
        "",
        "",
        "def _hermes_hub_attach_run_sources(run_id, extra):",
        "    if not isinstance(extra, dict):",
        "        return",
        "    sources = _HERMES_HUB_RUN_SOURCES.pop(str(run_id), None)",
        "    if sources:",
        "        extra[\"sources\"] = sources",
        "",
        "",
        "def _hermes_hub_rr_track(run_id, session_id, user_message, conversation_history, launch):",
        "    try:",
        '        store = globals().get("_HERMES_RUN_RESUME_STORE")',
        "        if store is None:",
        "            return",
        "        route = \"\"",
        "        model = \"\"",
        "        try:",
        '            agent_kwargs = getattr(launch, "agent_kwargs", {}) or {}',
        '            route = agent_kwargs.get("route", "")',
        '            model = agent_kwargs.get("requested_model", "") or agent_kwargs.get("model_options", "")',
        "        except Exception:",
        "            pass",
        "        try:",
        "            history_count = len(conversation_history or [])",
        "        except Exception:",
        "            history_count = -1",
        "        store.track_run(run_id, session_id, user_message, history_count,",
        '                        {"route": route, "model": model})',
        "    except Exception:",
        '        logger.debug("[run-resume] track failed", exc_info=True)',
        "",
        "",
        "def _hermes_hub_rr_event(run_id, event_type, tool_name, preview, args, kwargs):",
        "    try:",
        '        store = globals().get("_HERMES_RUN_RESUME_STORE")',
        '        ns = globals().get("_HERMES_RUN_RESUME_NS") or {}',
        "        if store is None or not ns:",
        "            return",
        '        if event_type == "tool.started":',
        "            store.record_started(run_id, tool_name, args)",
        '        elif event_type == "tool.completed":',
        "            kw = kwargs or {}",
        "            session_id = \"\"",
        "            try:",
        "                row = store.get(run_id) or {}",
        '                session_id = row.get("session_id") or ""',
        "            except Exception:",
        "                pass",
        "            history_count = -1",
        "            try:",
        '                count_fn = ns.get("transcript_message_count")',
        "                if count_fn is not None and session_id:",
        "                    live = count_fn(session_id)",
        "                    history_count = -1 if live is None else int(live)",
        "            except Exception:",
        "                pass",
        "            store.record_completed(run_id, tool_name, args, result=kw.get(\"result\"),",
        "                                 duration=kw.get(\"duration\"), is_error=bool(kw.get(\"is_error\")),",
        "                                 history_count=history_count)",
        '        elif event_type in ("subagent.start", "subagent.complete"):',
        "            store.record_subagent(run_id, event_type, preview or \"\")",
        '        if event_type in ("subagent.spawn_requested", "subagent.start", "subagent.complete"):',
        "            store.record_subagent_event(run_id, event_type, kwargs or {})",
        "    except Exception:",
        '        logger.debug("[run-resume] event hook failed", exc_info=True)',
        "",
        "",
        "def _hermes_hub_rr_finish(run_id, status):",
        "    try:",
        '        store = globals().get("_HERMES_RUN_RESUME_STORE")',
        "        if store is None:",
        "            return",
        "        store.finish(run_id, status)",
        "    except Exception:",
        '        logger.debug("[run-resume] finish hook failed", exc_info=True)',
        "",
        "",
        "def _hermes_hub_rr_user_stop(run_id):",
        "    try:",
        '        store = globals().get("_HERMES_RUN_RESUME_STORE")',
        "        if store is None:",
        "            return",
        "        store.note_user_stop(run_id)",
        "    except Exception:",
        '        logger.debug("[run-resume] user-stop hook failed", exc_info=True)',
        "",
        "",
        "def _hermes_hub_rr_shutdown_mark(run_ids):",
        "    try:",
        '        ns = globals().get("_HERMES_RUN_RESUME_NS") or {}',
        "        if not ns:",
        "            return",
        "        try:",
        "            count = len(list(run_ids or []))",
        "        except Exception:",
        "            count = -1",
        '        fn = ns.get("note_controlled_shutdown")',
        "        if fn is not None:",
        "            fn(count)",
        "    except Exception:",
        '        logger.debug("[run-resume] shutdown-mark hook failed", exc_info=True)',
        "",
        "",
        "def _hermes_hub_rr_boot():",
        "    try:",
        '        ns = globals().get("_HERMES_RUN_RESUME_NS") or {}',
        "        if not ns:",
        "            return",
        '        if str(os.environ.get("HERMES_HUB_RESUME_RECONCILE", "1")).lower() in {"0", "false", "no"}:',
        "            return",
        "        base = \"http://127.0.0.1:%s\" % os.environ.get(\"HERMES_API_PORT\", \"8642\")",
        "        key = os.environ.get(\"HERMES_API_KEY\", \"\") or os.environ.get(\"HERMES_HUB_API_KEY\", \"\")",
        "        delay = float(os.environ.get(\"HERMES_HUB_RESUME_DELAY_S\", \"10\"))",
        "        period = float(os.environ.get(\"HERMES_HUB_RESUME_PERIOD_S\", \"600\"))",
        "        thread = threading.Thread(",
        '            target=ns["reconcile_loop_forever"],',
        '            kwargs={"api_base": base, "api_key": key, "delay_s": delay, "period_s": period},',
        '            name="hermes-run-resume", daemon=True)',
        "        thread.start()",
        "    except Exception:",
        '        logger.debug("[run-resume] boot hook failed", exc_info=True)',
        "",
        "",
        "_hermes_hub_rr_boot()",
        _RUN_RESUME_END,
    ]
    return "\n".join(lines)


_DETACH_BEGIN = "# HERMES_HUB_DETACH_V1_BEGIN"
_DETACH_END = "# HERMES_HUB_DETACH_V1_END"

_DETACH_SESSION_RUN_ANCHOR = (
    '        message_id = f"msg_{uuid.uuid4().hex}"\n'
    '        run_id = f"run_{uuid.uuid4().hex}"\n'
)
_DETACH_SESSION_FLAG = (
    "        try:\n"
    '            _hermes_hub_detach_body = ctx.get("body") if isinstance(ctx, dict) else {}\n'
    "            _hermes_hub_detach_on_disconnect = bool(\n"
    "                isinstance(_hermes_hub_detach_body, dict)\n"
    '                and (_hermes_hub_detach_body.get("continue_on_disconnect")\n'
    '                     or _hermes_hub_detach_body.get("background")))\n'
    "        except Exception:\n"
    "            _hermes_hub_detach_on_disconnect = False\n"
)
_DETACH_SESSION_DRAIN_OLD = (
    "        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):\n"
    "            await self._drain_session_stream_task_on_disconnect(\n"
    '                run_id, task, interrupt_message="SSE client disconnected", shield_wait=False)\n'
    '            logger.info("Session SSE client disconnected; interrupted live run %s", run_id)\n'
)
_DETACH_SESSION_DRAIN_NEW = (
    "        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):\n"
    "            if _hermes_hub_detach_on_disconnect:\n"
    '                logger.info("Session SSE client disconnected; detached run %s continues", run_id)\n'
    "            else:\n"
    "                await self._drain_session_stream_task_on_disconnect(\n"
    '                    run_id, task, interrupt_message="SSE client disconnected", shield_wait=False)\n'
    '                logger.info("Session SSE client disconnected; interrupted live run %s", run_id)\n'
)
_DETACH_ROUTES_HELPER = (
    "async def _hermes_hub_detach_requested(source) -> bool:\n"
    '    """Opt-in continue-on-disconnect: the client declares the turn must survive transport loss."""\n'
    "    try:\n"
    "        body = source\n"
    "        if not isinstance(body, dict):\n"
    "            reader = getattr(body, \"json\", None)\n"
    "            if not callable(reader):\n"
    "                return False\n"
    "            body = await reader()\n"
    "        if not isinstance(body, dict):\n"
    "            return False\n"
    '        return bool(body.get("continue_on_disconnect") or body.get("background"))\n'
    "    except Exception:\n"
    "        return False\n"
)
_DETACH_CHAT_ABANDON_OLD = (
    "        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):\n"
    '            await _abandon_agent_task(agent_ref, agent_task, "SSE client disconnected")\n'
    '            logger.info("SSE client disconnected; interrupted agent task %s", completion_id)\n'
)
_DETACH_CHAT_ABANDON_NEW = (
    "        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):\n"
    "            if await _hermes_hub_detach_requested(request):\n"
    '                logger.info("SSE client disconnected; detached agent task %s continues", completion_id)\n'
    "            else:\n"
    '                await _abandon_agent_task(agent_ref, agent_task, "SSE client disconnected")\n'
    '                logger.info("SSE client disconnected; interrupted agent task %s", completion_id)\n'
)
_DETACH_RESPONSES_ABANDON_OLD = (
    "        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):\n"
    "            st.persist_incomplete_if_needed()\n"
    '            await _abandon_agent_task(agent_ref, agent_task, "SSE client disconnected")\n'
    '            logger.info("SSE client disconnected; interrupted agent task %s", response_id)\n'
)
_DETACH_RESPONSES_ABANDON_NEW = (
    "        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):\n"
    "            st.persist_incomplete_if_needed()\n"
    "            if await _hermes_hub_detach_requested(request):\n"
    '                logger.info("SSE client disconnected; detached agent task %s continues", response_id)\n'
    "            else:\n"
    '                await _abandon_agent_task(agent_ref, agent_task, "SSE client disconnected")\n'
    '                logger.info("SSE client disconnected; interrupted agent task %s", response_id)\n'
)
# Upstream later awaited the incomplete-snapshot persist (a cancel landing during
# the terminal commit must not skip it). Same anchor semantics plus one await, so
# both upstream shapes keep the detach gate.
_DETACH_RESPONSES_ABANDON_OLD_AWAITED_PERSIST = (
    "        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):\n"
    "            await st.persist_incomplete_if_needed()\n"
    '            await _abandon_agent_task(agent_ref, agent_task, "SSE client disconnected")\n'
    '            logger.info("SSE client disconnected; interrupted agent task %s", response_id)\n'
)
_DETACH_RESPONSES_ABANDON_NEW_AWAITED_PERSIST = (
    "        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):\n"
    "            await st.persist_incomplete_if_needed()\n"
    "            if await _hermes_hub_detach_requested(request):\n"
    '                logger.info("SSE client disconnected; detached agent task %s continues", response_id)\n'
    "            else:\n"
    '                await _abandon_agent_task(agent_ref, agent_task, "SSE client disconnected")\n'
    '                logger.info("SSE client disconnected; interrupted agent task %s", response_id)\n'
)


def _patch_detach_api_server(text: str) -> tuple[str, list[str]]:
    """Opt-in continue-on-disconnect for session chat streams.

    With ``continue_on_disconnect`` (or ``background``) in the request body,
    an SSE transport loss no longer interrupts the turn: the agent keeps
    working and the final status/output stays readable via GET /v1/runs/{id}.
    Fail-closed: any missing anchor raises instead of half-patching.
    """
    if _DETACH_BEGIN in text:
        return text, []
    if "_hermes_hub_detach_on_disconnect" in text:
        return text, []
    if text.count(_DETACH_SESSION_RUN_ANCHOR) != 1:
        raise PatchError("detach session run anchor not found or ambiguous")
    if text.count(_DETACH_SESSION_DRAIN_OLD) != 1:
        raise PatchError("detach session drain anchor not found or ambiguous")
    patched = text.replace(_DETACH_SESSION_RUN_ANCHOR,
                            _DETACH_SESSION_RUN_ANCHOR + _DETACH_SESSION_FLAG, 1)
    patched = patched.replace(_DETACH_SESSION_DRAIN_OLD, _DETACH_SESSION_DRAIN_NEW, 1)
    return patched, ["session chat continue-on-disconnect"]


def _patch_detach_openai_routes(text: str) -> tuple[str, list[str]]:
    """Opt-in continue-on-disconnect for chat completions and responses streams.

    Same contract as the session path: flagged turns survive transport loss,
    unflagged behavior is unchanged. Fail-closed on missing anchors.
    """
    if "_hermes_hub_detach_requested" in text:
        return text, []
    if text.count(_DETACH_CHAT_ABANDON_OLD) != 1:
        raise PatchError("detach chat abandon anchor not found or ambiguous")
    responses_old, responses_new = _DETACH_RESPONSES_ABANDON_OLD, _DETACH_RESPONSES_ABANDON_NEW
    if text.count(responses_old) != 1:
        # Upstream awaited the incomplete-snapshot persist: same block, one
        # await more. Prefer the exact old shape, fall back to the awaited one.
        if text.count(_DETACH_RESPONSES_ABANDON_OLD_AWAITED_PERSIST) == 1:
            responses_old = _DETACH_RESPONSES_ABANDON_OLD_AWAITED_PERSIST
            responses_new = _DETACH_RESPONSES_ABANDON_NEW_AWAITED_PERSIST
        else:
            raise PatchError("detach responses abandon anchor not found or ambiguous")
    patched = text.replace(_DETACH_CHAT_ABANDON_OLD, _DETACH_CHAT_ABANDON_NEW, 1)
    patched = patched.replace(responses_old, responses_new, 1)
    block = "\n\n" + _DETACH_BEGIN + "\n" + _DETACH_ROUTES_HELPER + _DETACH_END + "\n"
    patched = patched.rstrip("\n") + block
    return patched, ["openai routes continue-on-disconnect"]


# Upstream's public run stream forwards only start/complete: a child queued on a
# saturated pool emits NOTHING, so chat clients cannot show the "queued" count the
# Desktop panel has (spawn_requested carries the same subagent_id/goal/task_index/
# task_count fields through _SUBAGENT_EVENT_KEYS already). Soft-apply: layouts
# without the anchor simply keep upstream behavior (visual-only feature).
_RUNS_SUBAGENT_FORWARD_ANCHOR = '        elif event_type in {"subagent.start", "subagent.complete"}:'
_RUNS_SUBAGENT_FORWARD_WIDE = (
    '        elif event_type in {"subagent.start", "subagent.complete", "subagent.spawn_requested"}:'
)


def _apply_runs_subagent_forward(patched: str) -> tuple[str, list[str]]:
    if _RUNS_SUBAGENT_FORWARD_WIDE in patched:
        return patched, []
    if patched.count(_RUNS_SUBAGENT_FORWARD_ANCHOR) != 1:
        return patched, []
    return patched.replace(_RUNS_SUBAGENT_FORWARD_ANCHOR, _RUNS_SUBAGENT_FORWARD_WIDE, 1), [
        "runs subagent-spawn forward"
    ]


def _patch_runs_resume(runs_original: str) -> tuple[str, list[str]]:
    """Inject the persistent run-resume engine into the upstream runs module.

    Fail-closed: any missing anchor raises instead of half-patching. When the
    block is already present but stale, only the block is refreshed; hooks
    are always ensured idempotently afterwards.
    """
    runs_original, forward_changes = _apply_runs_subagent_forward(runs_original)
    rebuilt = _run_resume_loader_block()
    if _RUN_RESUME_BEGIN in runs_original:
        block_pattern = re.compile(
            re.escape(_RUN_RESUME_BEGIN) + r".*?" + re.escape(_RUN_RESUME_END),
            re.DOTALL,
        )
        match = block_pattern.search(runs_original)
        if match is None:
            raise PatchError("run resume markers are unbalanced; refusing to patch")
        if match.group(0) == rebuilt:
            patched, hook_changes = _apply_runs_resume_hooks(runs_original)
            return patched, forward_changes + hook_changes
        refreshed = runs_original[:match.start()] + rebuilt + runs_original[match.end():]
        refreshed, hook_changes = _apply_runs_resume_hooks(refreshed)
        return refreshed, forward_changes + ["run resume engine refreshed"] + hook_changes
    patched = runs_original.rstrip("\n") + "\n\n" + rebuilt + "\n"
    patched, hook_changes = _apply_runs_resume_hooks(patched)
    return patched, forward_changes + hook_changes


def _run_resume_engine_source() -> str:
    """Load the canonical resume engine (single source of truth for tests)."""
    path = Path(__file__).resolve().parents[2] / "run_resume.py"
    source = path.read_text(encoding="utf-8")
    compile(source, str(path), "exec")
    return source


def _replace_once(text: str, old: str, new: str, label: str) -> tuple[str, bool]:
    if old not in text:
        raise RuntimeError(f"Patch anchor not found: {label}")
    return text.replace(old, new, 1), True


def _replace_regex_once(text: str, pattern: str, repl: str, label: str) -> tuple[str, bool]:
    patched, count = re.subn(pattern, repl, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise RuntimeError(f"Patch anchor not found: {label}")
    return patched, True


def _patch_modular_openai_routes(text: str) -> tuple[str, list[str]]:
    """Patch Hermes-native stream events in the extracted OpenAI route module."""
    changes: list[str] = []

    if '"type": "hermes.native.protocol"' not in text:
        text, _ = _replace_once(
            text,
            "            await st.emit_created()\n",
            '            await st.emit_created()\n'
            '            await st.write_event("hermes.native.protocol", {\n'
            '                "type": "hermes.native.protocol",\n'
            '                "protocol": "hermes-native",\n'
            '                "transport": "responses",\n'
            '                "endpoint": "/v1/responses",\n'
            '                "native_endpoint": "/v1/hermes/native",\n'
            '                "context_owner": "hermes-agent",\n'
            '                "raw_event_passthrough": True,\n'
            '                "strict_native_compatible": True,\n'
            '                "session_id": session_id,\n'
            '            })\n',
            "modular responses hermes.native.protocol",
        )
        changes.append("modular responses hermes.native.protocol")

    if "async def emit_raw_hermes_event" not in text:
        text, _ = _replace_once(
            text,
            "    # queue tag -> (method name, payload adapter)\n",
            '    async def emit_raw_hermes_event(self, payload: Any) -> None:\n'
            '        """Forward Hermes-native metadata as a custom SSE event."""\n'
            '        if not isinstance(payload, dict):\n'
            '            payload = {"type": "hermes.event", "payload": payload}\n'
            '        event_type = str(payload.get("event") or payload.get("type") or "hermes.event")\n'
            '        payload.setdefault("session_id", self.session_id)\n'
            '        await self.write_event(event_type, payload)\n'
            '\n'
            '    # queue tag -> (method name, payload adapter)\n',
            "modular Responses raw Hermes emitter",
        )
        changes.append("modular Responses raw Hermes emitter")

    raw_dispatch = '            if tag == "__hermes_raw_event__":\n'
    if raw_dispatch not in text:
        text, _ = _replace_once(
            text,
            '            handler = self._TAG_HANDLERS.get(tag)\n'
            '            if handler is not None:\n'
            '                method, adapt = handler\n'
            '                await getattr(self, method)(adapt(payload))',
            '            if tag == "__hermes_raw_event__":\n'
            '                await self.emit_raw_hermes_event(payload)\n'
            '            else:\n'
            '                handler = self._TAG_HANDLERS.get(tag)\n'
            '                if handler is not None:\n'
            '                    method, adapt = handler\n'
            '                    await getattr(self, method)(adapt(payload))',
            "modular Responses raw Hermes dispatch",
        )
        changes.append("modular Responses raw Hermes dispatch")

    if 'delta[0] == "__hermes_raw_event__"' not in text:
        text, _ = _replace_once(
            text,
            '                elif isinstance(delta, tuple) and len(delta) == 2 and delta[0] == "__reasoning__":\n',
            '                elif isinstance(delta, tuple) and len(delta) == 2 and delta[0] == "__hermes_raw_event__":\n'
            '                    payload = delta[1] if isinstance(delta[1], dict) else {"type": "hermes.event", "payload": delta[1]}\n'
            '                    event_name = str(payload.get("event") or payload.get("type") or "hermes.event")\n'
            '                    payload.setdefault("session_id", session_id)\n'
            '                    await response.write(_sse_frame(payload, event=event_name))\n'
            '                elif isinstance(delta, tuple) and len(delta) == 2 and delta[0] == "__reasoning__":\n',
            "modular Chat Completions raw Hermes dispatch",
        )
        changes.append("modular Chat Completions raw Hermes dispatch")

    chat_callback_marker = '                """Forward Hermes progress and reasoning without duplicating lifecycle callbacks."""\n'
    if chat_callback_marker not in text:
        chat_callback = (
            '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
            '                """Forward Hermes progress and reasoning without duplicating lifecycle callbacks."""\n'
            '                event_name = str(event_type or "hermes.tool.progress")\n'
            '                if event_name in {"tool.started", "tool.completed"}:\n'
            '                    return\n'
            '                is_reasoning = "reasoning" in event_name.lower()\n'
            '                if str(name).startswith("_") and not is_reasoning:\n'
            '                    return\n'
            '                payload = {\n'
            '                    "type": "hermes.reasoning.available" if is_reasoning else event_name,\n'
            '                    "event": "reasoning.available" if is_reasoning else event_name,\n'
            '                    "tool": name,\n'
            '                    "label": preview,\n'
            '                    "reasoning": (preview or "") if is_reasoning else None,\n'
            '                    "arguments": args or {},\n'
            '                    "session_id": session_id,\n'
            '                }\n'
            '                payload.update({k: v for k, v in (kwargs or {}).items() if k not in {"type", "event", "session_id", "run_id", "sequence", "event_id", "request_id", "correlation_id", "protocol_version", "source_type"}})\n'
            '                _stream_q.put_threadsafe(("__hermes_raw_event__", payload))\n'
            '\n'
        )
        text, _ = _replace_once(
            text,
            '            # tool_progress_callback deliberately NOT wired: it would duplicate the structured\n',
            chat_callback + '            # Tool lifecycle callbacks already carry exact call ids.\n',
            "modular Chat Completions raw Hermes callback",
        )
        text, _ = _replace_once(
            text,
            '                tool_complete_callback=_on_tool_complete, approval_notify_callback=approval_notify,\n',
            '                tool_complete_callback=_on_tool_complete, tool_progress_callback=_on_tool_progress,\n'
            '                approval_notify_callback=approval_notify,\n',
            "modular Chat Completions wire Hermes callback",
        )
        changes.append("modular Chat Completions raw Hermes callback")

    response_callback_marker = '                """Forward Responses progress and reasoning without duplicating lifecycle callbacks."""\n'
    if response_callback_marker not in text:
        text, _ = _replace_once(
            text,
            '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
            '                return  # structured start/complete callbacks carry the call id; progress ignored\n',
            '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
            '                """Forward Responses progress and reasoning without duplicating lifecycle callbacks."""\n'
            '                event_name = str(event_type or "hermes.tool.progress")\n'
            '                if event_name in {"tool.started", "tool.completed"}:\n'
            '                    return\n'
            '                is_reasoning = "reasoning" in event_name.lower()\n'
            '                if str(name).startswith("_") and not is_reasoning:\n'
            '                    return\n'
            '                payload = {\n'
            '                    "type": "hermes.reasoning.available" if is_reasoning else event_name,\n'
            '                    "event": "reasoning.available" if is_reasoning else event_name,\n'
            '                    "tool": name,\n'
            '                    "label": preview,\n'
            '                    "reasoning": (preview or "") if is_reasoning else None,\n'
            '                    "arguments": args or {},\n'
            '                    "session_id": session_id,\n'
            '                }\n'
            '                payload.update({k: v for k, v in (kwargs or {}).items() if k not in {"type", "event", "session_id", "run_id", "sequence", "event_id", "request_id", "correlation_id", "protocol_version", "source_type"}})\n'
            '                _stream_q.put_threadsafe(("__hermes_raw_event__", payload))\n',
            "modular Responses progress and reasoning callback",
        )
        changes.append("modular Responses progress and reasoning callback")

    if '"event": "tool.started"' not in text:
        text, _ = _replace_once(
            text,
            '            def _on_tool_start(tool_call_id, function_name, function_args):\n'
            '                _stream_q.put_threadsafe(("__tool_started__", {\n',
            '            def _on_tool_start(tool_call_id, function_name, function_args):\n'
            '                _stream_q.put_threadsafe(("__hermes_raw_event__", {\n'
            '                    "type": "hermes.tool.progress", "event": "tool.started",\n'
            '                    "tool": function_name, "toolCallId": tool_call_id,\n'
            '                    "status": "running", "arguments": function_args or {},\n'
            '                }))\n'
            '                _stream_q.put_threadsafe(("__tool_started__", {\n',
            "modular Responses raw tool-start event",
        )
        changes.append("modular Responses raw tool-start event")

    if '"event": "tool.completed"' not in text:
        text, _ = _replace_once(
            text,
            '            def _on_tool_complete(tool_call_id, function_name, function_args, function_result):\n'
            '                _stream_q.put_threadsafe(("__tool_completed__", {\n',
            '            def _on_tool_complete(tool_call_id, function_name, function_args, function_result):\n'
            '                _stream_q.put_threadsafe(("__hermes_raw_event__", {\n'
            '                    "type": "hermes.tool.progress", "event": "tool.completed",\n'
            '                    "tool": function_name, "toolCallId": tool_call_id,\n'
            '                    "status": "completed", "arguments": function_args or {},\n'
            '                    "result": function_result,\n'
            '                }))\n'
            '                _stream_q.put_threadsafe(("__tool_completed__", {\n',
            "modular Responses raw tool-complete event",
        )
        changes.append("modular Responses raw tool-complete event")

    return text, changes


def _patch_legacy_openai_routes(text: str) -> tuple[str, list[str]]:
    """Keep the single-file stream transformations for older Hermes releases."""
    changes: list[str] = []

    if '"type": "hermes.native.protocol"' not in text:
        text, _ = _replace_once(
            text,
            '            await _write_event("response.created", {\n'
            '                "type": "response.created",\n'
            '                "response": created_env,\n'
            '            })\n'
            '            _persist_response_snapshot(created_env)',
            '            await _write_event("response.created", {\n'
            '                "type": "response.created",\n'
            '                "response": created_env,\n'
            '            })\n'
            '            await _write_event("hermes.native.protocol", {\n'
            '                "type": "hermes.native.protocol",\n'
            '                "protocol": "hermes-native",\n'
            '                "transport": "responses",\n'
            '                "endpoint": "/v1/responses",\n'
            '                "native_endpoint": "/v1/hermes/native",\n'
            '                "context_owner": "hermes-agent",\n'
            '                "raw_event_passthrough": True,\n'
            '                "strict_native_compatible": True,\n'
            '                "session_id": session_id,\n'
            '            })\n'
            '            _persist_response_snapshot(created_env)',
            "responses stream hermes.native.protocol",
        )
        changes.append("responses stream hermes.native.protocol")

    if "def _emit_raw_hermes_event" not in text:
        text, _ = _replace_once(
            text,
            "            async def _dispatch(it) -> None:",
            '            async def _emit_raw_hermes_event(payload: Dict[str, Any]) -> None:\n'
            '                """Forward Hermes-native metadata without forcing OpenAI shape."""\n'
            '                event_type = str(payload.get("type") or payload.get("event") or "hermes.event")\n'
            '                if not event_type.startswith("hermes."):\n'
            '                    event_type = "hermes." + event_type\n'
            '                payload["type"] = event_type\n'
            '                payload.setdefault("session_id", session_id)\n'
            '                await _write_event(event_type, payload)\n'
            "\n"
            "            async def _dispatch(it) -> None:",
            "responses stream raw hermes emitter",
        )
        changes.append("responses stream raw hermes emitter")

    if "def _agent_context_usage" not in text:
        text, _ = _replace_once(
            text,
            '                await _write_event(event_type, payload)\n'
            "\n"
            "            async def _dispatch(it) -> None:",
            '                await _write_event(event_type, payload)\n'
            "\n"
            '            def _agent_context_usage() -> Optional[Dict[str, Any]]:\n'
            "                agent = agent_ref[0] if agent_ref else None\n"
            '                compressor = getattr(agent, "context_compressor", None) if agent is not None else None\n'
            "                if compressor is None:\n"
            "                    return None\n"
            '                context_tokens = int(getattr(compressor, "last_prompt_tokens", 0) or 0)\n'
            '                context_length = int(getattr(compressor, "context_length", 0) or 0)\n'
            "                if context_tokens <= 0 and context_length <= 0:\n"
            "                    return None\n"
            "                payload: Dict[str, Any] = {\n"
            '                    "type": "hermes.context.usage",\n'
            '                    "source": "hermes-cli-status",\n'
            '                    "context_tokens": context_tokens,\n'
            '                    "context_length": context_length,\n'
            '                    "threshold_tokens": int(getattr(compressor, "threshold_tokens", 0) or 0),\n'
            '                    "compressions": int(getattr(compressor, "compression_count", 0) or 0),\n'
            "                }\n"
            "                if context_length > 0:\n"
            '                    payload["context_percent"] = max(0, min(100, round((context_tokens / context_length) * 100)))\n'
            "                return payload\n"
            "\n"
            "            async def _dispatch(it) -> None:",
            "responses stream cli context usage helper",
        )
        changes.append("responses stream cli context usage helper")

    if "context_usage = _agent_context_usage()" not in text:
        text, _ = _replace_once(
            text,
            "                result, agent_usage = await agent_task\n"
            "                usage = agent_usage or usage\n"
            "                # If the agent produced a final_response but no text",
            "                result, agent_usage = await agent_task\n"
            "                usage = agent_usage or usage\n"
            "                context_usage = _agent_context_usage()\n"
            "                if context_usage is not None:\n"
            "                    await _emit_raw_hermes_event(context_usage)\n"
            "                # If the agent produced a final_response but no text",
            "responses stream emit cli context usage",
        )
        changes.append("responses stream emit cli context usage")

    if "chat completions final_response fallback" not in text:
        text, _ = _replace_once(
            text,
            "            async def _emit(item):\n"
            "                \"\"\"Write a single queue item to the SSE stream.\n",
            "            emitted_text = False\n"
            "            # Hermes Hub patch: Chat Completions may receive only a final_response.\n"
            "            # In that case emit it as one delta instead of returning an empty stream.\n"
            "\n"
            "            async def _emit(item):\n"
            "                \"\"\"Write a single queue item to the SSE stream.\n",
            "chat completions emitted_text tracker",
        )
        text, _ = _replace_once(
            text,
            "                    content_chunk = {\n"
            "                        \"id\": completion_id, \"object\": \"chat.completion.chunk\",\n"
            "                        \"created\": created, \"model\": model,\n"
            "                        \"choices\": [{\"index\": 0, \"delta\": {\"content\": item}, \"finish_reason\": None}],\n"
            "                    }\n"
            "                    await response.write(f\"data: {json.dumps(content_chunk)}\\n\\n\".encode())",
            "                    nonlocal emitted_text\n"
            "                    if isinstance(item, str) and item:\n"
            "                        emitted_text = True\n"
            "                    content_chunk = {\n"
            "                        \"id\": completion_id, \"object\": \"chat.completion.chunk\",\n"
            "                        \"created\": created, \"model\": model,\n"
            "                        \"choices\": [{\"index\": 0, \"delta\": {\"content\": item}, \"finish_reason\": None}],\n"
            "                    }\n"
            "                    await response.write(f\"data: {json.dumps(content_chunk)}\\n\\n\".encode())",
            "chat completions mark emitted_text",
        )
        text, _ = _replace_once(
            text,
            "            try:\n"
            "                result, agent_usage = await agent_task\n"
            "                usage = agent_usage or usage\n"
            "            except Exception as exc:",
            "            try:\n"
            "                result, agent_usage = await agent_task\n"
            "                usage = agent_usage or usage\n"
            "                agent_final = result.get(\"final_response\", \"\") if isinstance(result, dict) else \"\"\n"
            "                if agent_final and not emitted_text:\n"
            "                    # chat completions final_response fallback\n"
            "                    last_activity = await _emit(agent_final)\n"
            "            except Exception as exc:",
            "chat completions final_response fallback",
        )
        changes.append("chat completions final_response fallback")

    if 'tag == "__hermes_raw_event__"' not in text:
        text, _ = _replace_once(
            text,
            '                    elif tag == "__tool_completed__":\n'
            '                        await _emit_tool_completed(payload)',
            '                    elif tag == "__tool_completed__":\n'
            '                        await _emit_tool_completed(payload)\n'
            '                    elif tag == "__hermes_raw_event__":\n'
            '                        await _emit_raw_hermes_event(payload)',
            "responses stream raw hermes dispatch",
        )
        changes.append("responses stream raw hermes dispatch")

    if 'item[0] == "__hermes_raw_event__"' not in text:
        text, _ = _replace_once(
            text,
            '                if isinstance(item, tuple) and len(item) == 2 and item[0] == "__tool_progress__":\n'
            '                    event_data = json.dumps(item[1])\n'
            '                    await response.write(\n'
            '                        f"event: hermes.tool.progress\\ndata: {event_data}\\n\\n".encode()\n'
            '                    )\n'
            '                else:',
            '                if isinstance(item, tuple) and len(item) == 2 and item[0] == "__tool_progress__":\n'
            '                    event_data = json.dumps(item[1])\n'
            '                    await response.write(\n'
            '                        f"event: hermes.tool.progress\\ndata: {event_data}\\n\\n".encode()\n'
            '                    )\n'
            '                elif isinstance(item, tuple) and len(item) == 2 and item[0] == "__hermes_raw_event__":\n'
            '                    payload = item[1] if isinstance(item[1], dict) else {"type": "hermes.event", "payload": item[1]}\n'
            '                    event_name = str(payload.get("event") or payload.get("type") or "hermes.event")\n'
            '                    await response.write(\n'
            '                        f"event: {event_name}\\ndata: {json.dumps(payload)}\\n\\n".encode()\n'
            '                    )\n'
            '                else:',
            "chat completions raw hermes dispatch",
        )
        changes.append("chat completions raw hermes dispatch")

    if (
        'def _on_tool_progress(event_type, name, preview, args, **kwargs):\n                """Forward real llama.cpp processing/timing events to Chat Completions SSE."""' not in text
        and '"""Pass through Hermes-native tool/progress metadata' not in text
    ):
        text, _ = _replace_once(
            text,
            '            # Start agent in background.  agent_ref is a mutable container\n',
            '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
            '                """Forward real llama.cpp processing/timing events to Chat Completions SSE."""\n'
            '                if str(event_type or "") != "hermes.processing.progress":\n'
            '                    return\n'
            '                payload = {\n'
            '                    "type": "hermes.processing.progress",\n'
            '                    "event": "hermes.processing.progress",\n'
            '                    "tool": name,\n'
            '                    "label": preview,\n'
            '                    "arguments": args or {},\n'
            '                    "estimated": False,\n'
            '                }\n'
            '                payload.update({k: v for k, v in (kwargs or {}).items() if k not in {"type", "event", "session_id", "run_id", "sequence", "event_id", "request_id", "correlation_id", "protocol_version", "source_type"}})\n'
            '                _stream_q.put(("__hermes_raw_event__", payload))\n'
            '\n'
            '            # Start agent in background.  agent_ref is a mutable container\n',
            "chat completions processing progress callback",
        )
        text, _ = _replace_once(
            text,
            '                tool_start_callback=_on_tool_start,\n'
            '                tool_complete_callback=_on_tool_complete,\n'
            '                agent_ref=agent_ref,\n',
            '                tool_start_callback=_on_tool_start,\n'
            '                tool_complete_callback=_on_tool_complete,\n'
            '                tool_progress_callback=_on_tool_progress,\n'
            '                agent_ref=agent_ref,\n',
            "chat completions wire processing progress callback",
        )
        changes.append("chat completions processing progress callback")

    progress_passthrough = '"""Pass through Hermes-native tool/progress metadata including reasoning."""'
    if progress_passthrough not in text:
        text, count = re.subn(
            r'(?m)^            def _on_tool_progress\(event_type, name, preview, args, \*\*kwargs\):\n'
            r'(?:^ {16,}.*\n|^[ \t]*\n)*',
            '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
            '                """Pass through Hermes-native tool/progress metadata including reasoning."""\n'
            '                event_name = str(event_type or "hermes.tool.progress")\n'
            '                is_reasoning = "reasoning" in event_name.lower()\n'
            '                if str(name).startswith("_") and not is_reasoning:\n'
            "                    return\n"
            "                payload = {\n"
            '                    "type": "hermes.reasoning.available" if is_reasoning else event_name,\n'
            '                    "event": "reasoning.available" if is_reasoning else event_name,\n'
            '                    "tool": name,\n'
            '                    "label": preview,\n'
            '                    "reasoning": (preview or "") if is_reasoning else None,\n'
            '                    "arguments": args or {},\n'
            "                }\n"
            "                payload.update({k: v for k, v in (kwargs or {}).items() if k not in {'type', 'event', 'session_id', 'run_id', 'sequence', 'event_id', 'request_id', 'correlation_id', 'protocol_version', 'source_type'}})\n"
            '                _stream_q.put(("__hermes_raw_event__", payload))\n',
            text,
            count=1,
        )
        if count != 1:
            raise RuntimeError("Patch anchor not found: responses tool_progress callback")
        changes.append("responses tool_progress raw passthrough")

    responses_reasoning_passthrough = '"""Forward Responses progress metadata and reasoning."""'
    if responses_reasoning_passthrough not in text:
        # Matcher per file patchati con versioni vecchie (forma vulnerabile):
        # deve restare com'era per riconoscere il codice da aggiornare.
        legacy_responses_progress = (
            '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
            '                """Pass through Hermes-native tool/progress metadata."""\n'
            '                if str(name).startswith("_"):\n'
            '                    return\n'
            '                payload = {\n'
            '                    "type": str(event_type or "hermes.tool.progress"),\n'
            '                    "event": str(event_type or "hermes.tool.progress"),\n'
            '                    "tool": name,\n'
            '                    "label": preview,\n'
            '                    "arguments": args or {},\n'
            '                }\n'
            '                payload.update(kwargs or {})\n'
            '                _stream_q.put(("__hermes_raw_event__", payload))\n'
        )
        unpatched_responses_progress = (
            '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
            '                """Queue non-start tool progress events if needed in future.\n'
            '\n'
            '                The structured Responses stream uses ``tool_start_callback``\n'
            '                and ``tool_complete_callback`` for exact call-id correlation,\n'
            '                so progress events are currently ignored here.\n'
            '                """\n'
            '                return\n'
        )
        responses_progress_source = (
            legacy_responses_progress
            if legacy_responses_progress in text
            else unpatched_responses_progress
        )
        text, _ = _replace_once(
            text,
            responses_progress_source,
            '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
            '                """Forward Responses progress metadata and reasoning."""\n'
            '                event_name = str(event_type or "hermes.tool.progress")\n'
            '                is_reasoning = "reasoning" in event_name.lower()\n'
            '                if str(name).startswith("_") and not is_reasoning:\n'
            '                    return\n'
            '                payload = {\n'
            '                    "type": "hermes.reasoning.available" if is_reasoning else event_name,\n'
            '                    "event": "reasoning.available" if is_reasoning else event_name,\n'
            '                    "tool": name,\n'
            '                    "label": preview,\n'
            '                    "reasoning": (preview or "") if is_reasoning else None,\n'
            '                    "arguments": args or {},\n'
            '                }\n'
            '                payload.update({k: v for k, v in (kwargs or {}).items() if k not in {"type", "event", "session_id", "run_id", "sequence", "event_id", "request_id", "correlation_id", "protocol_version", "source_type"}})\n'
            '                _stream_q.put(("__hermes_raw_event__", payload))\n',
            "responses reasoning passthrough callback",
        )
        changes.append("responses reasoning passthrough callback")

    if '"event": "tool.started",' not in text:
        text, _ = _replace_once(
            text,
            '            def _on_tool_start(tool_call_id, function_name, function_args):\n'
            '                """Queue a started tool for live function_call streaming."""\n'
            '                _stream_q.put(("__tool_started__", {',
            '            def _on_tool_start(tool_call_id, function_name, function_args):\n'
            '                """Queue a started tool for live function_call streaming."""\n'
            '                _stream_q.put(("__hermes_raw_event__", {\n'
            '                    "type": "hermes.tool.progress",\n'
            '                    "event": "tool.started",\n'
            '                    "tool": function_name,\n'
            '                    "toolCallId": tool_call_id,\n'
            '                    "status": "running",\n'
            '                    "arguments": function_args or {},\n'
            "                }))\n"
            '                _stream_q.put(("__tool_started__", {',
            "responses tool_start raw passthrough",
        )
        changes.append("responses tool_start raw passthrough")

    if '"event": "tool.completed",' not in text:
        text, _ = _replace_once(
            text,
            '            def _on_tool_complete(tool_call_id, function_name, function_args, function_result):\n'
            '                """Queue a completed tool result for live function_call_output streaming."""\n'
            '                _stream_q.put(("__tool_completed__", {',
            '            def _on_tool_complete(tool_call_id, function_name, function_args, function_result):\n'
            '                """Queue a completed tool result for live function_call_output streaming."""\n'
            '                _stream_q.put(("__hermes_raw_event__", {\n'
            '                    "type": "hermes.tool.progress",\n'
            '                    "event": "tool.completed",\n'
            '                    "tool": function_name,\n'
            '                    "toolCallId": tool_call_id,\n'
            '                    "status": "completed",\n'
            '                    "arguments": function_args or {},\n'
            '                    "result": function_result,\n'
            "                }))\n"
            '                _stream_q.put(("__tool_completed__", {',
            "responses tool_complete raw passthrough",
        )
        changes.append("responses tool_complete raw passthrough")

    return text, changes


def _write_compiled_transaction(updates: list[tuple[Path, str]]) -> dict[Path, Path]:
    """Compile every replacement first, then atomically replace all targets.

    Python cannot atomically exchange multiple files, so a failure after the
    first os.replace is recovered from durable sibling backups before raising.
    A target may not exist yet (a Hub module created by its own rule): there is
    nothing to back up, and a rollback removes the file instead of restoring one.
    """
    if not updates:
        return {}

    stamp = f"{int(time.time())}-{os.getpid()}-{time.time_ns()}"
    prepared: dict[Path, Path] = {}
    backups: dict[Path, Path] = {}
    created: set[Path] = set()
    bytecode: list[Path] = []
    try:
        for target, content in updates:
            if not target.is_file():
                created.add(target)  # creato da questa chiamata: un rollback lo rimuove
            temporary = target.with_name(f".{target.name}.hermes-native-{stamp}.tmp")
            compiled = temporary.with_suffix(temporary.suffix + ".pyc")
            temporary.write_text(content, encoding="utf-8", newline="")
            if target.is_file():
                os.chmod(temporary, target.stat().st_mode & 0o777)
            py_compile.compile(str(temporary), cfile=str(compiled), doraise=True)
            prepared[target] = temporary
            bytecode.append(compiled)

        for target, _ in updates:
            if not target.is_file():
                continue  # file nuovo: non c'e' nulla da conservare
            backup = target.with_suffix(target.suffix + f".bak-hermes-native-{stamp}")
            shutil.copy2(target, backup)
            backups[target] = backup

        for target, _ in updates:
            os.replace(prepared[target], target)
        return backups
    except Exception:
        for target, _ in updates:
            if target not in created:
                continue  # non esisteva prima: l'ha creato questa chiamata
            try:
                target.unlink(missing_ok=True)
            except Exception as recovery_error:
                print(f"CRITICAL: failed to remove {target}: {recovery_error}", file=sys.stderr)
        for target, backup in reversed(list(backups.items())):
            try:
                recovery = target.with_name(f".{target.name}.hermes-recovery-{stamp}.tmp")
                shutil.copy2(backup, recovery)
                os.replace(recovery, target)
            except Exception as recovery_error:
                print(f"CRITICAL: failed to restore {target}: {recovery_error}", file=sys.stderr)
        raise
    finally:
        for temporary in prepared.values():
            temporary.unlink(missing_ok=True)
        for compiled in bytecode:
            compiled.unlink(missing_ok=True)


# Chiavi di routing SSE mai sovrascrivibili dai kwargs dei callback agent.
_SSE_RESERVED_KEYS = (
    "type", "event", "session_id", "run_id", "sequence", "event_id",
    "request_id", "correlation_id", "protocol_version", "source_type",
)
_SSE_SAFE_UPDATE = (
    "payload.update({k: v for k, v in (kwargs or {}).items() "
    'if k not in {"type", "event", "session_id", "run_id", "sequence", '
    '"event_id", "request_id", "correlation_id", "protocol_version", '
    '"source_type"}})'
)
_SSE_VULNERABLE_UPDATE = "payload.update(kwargs or {})"


def _harden_sse_payload_updates(text: str) -> tuple[str, list[str]]:
    """Migra i callback iniettati da vecchie patch: `payload.update(kwargs)` .

    I kwargs dei callback agent non devono mai sovrascrivere le chiavi di
    routing SSE (type/event/session_id/...): event-injection. Idempotente
    (la forma sicura non contiene la stringa vulnerabile).
    """
    if _SSE_VULNERABLE_UPDATE not in text:
        return text, []
    count = text.count(_SSE_VULNERABLE_UPDATE)
    text = text.replace(_SSE_VULNERABLE_UPDATE, _SSE_SAFE_UPDATE)
    return text, [f"sse payload update filtrato ({count} callback)"]


def _harden_runtime(text: str) -> tuple[str, list[str]]:
    """Upgrade injected handlers to bounded, non-blocking runtime behavior."""
    initial_text = text
    changes: list[str] = []

    runtime_helpers = r'''# HERMES_HUB_RUNTIME_HARDENING_V1
def _hermes_hub_env_int(name, default, minimum=1, maximum=None):
    try:
        value = int(os.environ.get(name, str(default)))
    except Exception:
        value = int(default)
    value = max(int(minimum), value)
    if maximum is not None:
        value = min(value, int(maximum))
    return value


def _hermes_hub_io_executor():
    from concurrent.futures import ThreadPoolExecutor

    global _hermes_hub_io_thread_pool
    if "_hermes_hub_io_thread_pool" not in globals():
        workers = _hermes_hub_env_int("HERMES_HUB_IO_WORKERS", 4, 1, 16)
        _hermes_hub_io_thread_pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="hermes-hub-io")
    return _hermes_hub_io_thread_pool


def _hermes_hub_transcode_executor():
    from concurrent.futures import ThreadPoolExecutor

    global _hermes_hub_transcode_thread_pool
    if "_hermes_hub_transcode_thread_pool" not in globals():
        workers = _hermes_hub_env_int("HERMES_HUB_TRANSCODE_WORKERS", 1, 1, 2)
        _hermes_hub_transcode_thread_pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="hermes-transcode")
    return _hermes_hub_transcode_thread_pool


def _hermes_hub_stt_executor():
    from concurrent.futures import ThreadPoolExecutor

    global _hermes_hub_stt_thread_pool
    if "_hermes_hub_stt_thread_pool" not in globals():
        _hermes_hub_stt_thread_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hermes-stt")
    return _hermes_hub_stt_thread_pool


def _hermes_hub_ensure_whisper_model():
    global _hermes_hub_whisper_model
    if "_hermes_hub_whisper_model" not in globals():
        from faster_whisper import WhisperModel

        model = os.environ.get("HERMES_WHISPER_MODEL", "large-v3-turbo")
        device = os.environ.get("HERMES_WHISPER_DEVICE", "cuda")
        compute_type = os.environ.get("HERMES_WHISPER_COMPUTE_TYPE", "int8")
        device_index = _hermes_hub_env_int("HERMES_WHISPER_DEVICE_INDEX", 1, 0, 32)
        kwargs = {"device": device, "compute_type": compute_type}
        if device.lower() == "cuda":
            kwargs["device_index"] = [device_index]
        _hermes_hub_whisper_model = WhisperModel(model, **kwargs)
    return _hermes_hub_whisper_model


def _hermes_hub_warmup_whisper():
    global _hermes_hub_whisper_ready
    model = _hermes_hub_ensure_whisper_model()
    if globals().get("_hermes_hub_whisper_ready", False):
        return model
    import tempfile as _tempfile
    import wave as _wave
    from pathlib import Path as _Path

    warmup_path = None
    try:
        with _tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as handle:
            warmup_path = handle.name
        with _wave.open(warmup_path, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(b"\x00\x00" * 8000)
        language = os.environ.get("HERMES_WHISPER_LANGUAGE", "it")
        segments, _ = model.transcribe(warmup_path, beam_size=1, language=language)
        list(segments)
        _hermes_hub_whisper_ready = True
        return model
    finally:
        if warmup_path:
            _Path(warmup_path).unlink(missing_ok=True)


def _hermes_hub_transcribe_uninnote(path, timeout=None):
    """Trascrive via UniNote STT locale (OpenAI-compatibile, large-v3-turbo).

    Primario per volonta' utente: niente VRAM duplicata nel gateway, modello
    migliore, gia' caldo. Fallisce rumoroso: il chiamante decide il fallback.
    """
    import json as _json
    import urllib.request as _urlrequest
    import uuid as _uuid

    base = os.environ.get("HERMES_STT_UNINOTE_URL", "http://100.94.223.14:8010").rstrip("/")
    language = os.environ.get("HERMES_WHISPER_LANGUAGE", "it")
    if timeout is None:
        timeout = _hermes_hub_env_int("HERMES_STT_UNINOTE_TIMEOUT_SECONDS", 120, 10, 1800)
    with open(path, "rb") as handle:
        audio = handle.read()
    if not audio:
        raise ValueError("empty audio file")
    boundary = "----HermesSTT%s" % _uuid.uuid4().hex
    body = bytearray()
    body += ("--%s\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\nlarge-v3-turbo\r\n" % boundary).encode("utf-8")
    body += ("--%s\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\n%s\r\n" % (boundary, language)).encode("utf-8")
    body += ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"audio.wav\"\r\nContent-Type: audio/wav\r\n\r\n" % boundary).encode("utf-8")
    body += audio
    body += ("\r\n--%s--\r\n" % boundary).encode("utf-8")
    request = _urlrequest.Request(
        base + "/v1/audio/transcriptions",
        data=bytes(body),
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary},
        method="POST",
    )
    with _urlrequest.urlopen(request, timeout=timeout) as response:
        payload = _json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("bad STT response")
    return (payload.get("text") or "").strip()


def _hermes_hub_transcribe_file(path, beam_size=None):
    prefer = os.environ.get("HERMES_STT_PREFER", "uninote").strip().lower()
    if prefer == "uninote":
        try:
            return _hermes_hub_transcribe_uninnote(path)
        except Exception:
            pass  # fallback al modello locale sotto
    model = _hermes_hub_ensure_whisper_model()
    language = os.environ.get("HERMES_WHISPER_LANGUAGE", "it")
    beam_size = (
        _hermes_hub_env_int("HERMES_WHISPER_BEAM_SIZE", 5, 1, 10)
        if beam_size is None else max(1, min(10, int(beam_size)))
    )
    segments, _ = model.transcribe(path, beam_size=beam_size, language=language)
    return "".join(segment.text for segment in segments).strip()


def _hermes_hub_cached_hardware_snapshot():
    import threading as _threading

    global _hermes_hub_hardware_cache_lock, _hermes_hub_hardware_cache
    if "_hermes_hub_hardware_cache_lock" not in globals():
        _hermes_hub_hardware_cache_lock = _threading.Lock()
        _hermes_hub_hardware_cache = None
    ttl = _hermes_hub_env_int("HERMES_HUB_HARDWARE_CACHE_SECONDS", 2, 1, 60)
    with _hermes_hub_hardware_cache_lock:
        now = time.monotonic()
        if _hermes_hub_hardware_cache is not None and now - _hermes_hub_hardware_cache[0] < ttl:
            return _hermes_hub_hardware_cache[1]
        snapshot = _collect_hardware_snapshot()
        _hermes_hub_hardware_cache = (now, snapshot)
        return snapshot


def _hermes_hub_bounded_media_matches(root, basename, prefix=False):
    from pathlib import Path as _Path

    max_files = _hermes_hub_env_int("HERMES_HUB_MEDIA_SCAN_MAX_FILES", 12000, 100, 200000)
    max_seconds = float(os.environ.get("HERMES_HUB_MEDIA_SCAN_TIMEOUT_SECONDS", "2.0"))
    deadline = time.monotonic() + max(0.1, min(max_seconds, 15.0))
    matches = {}
    scanned = 0
    try:
        resolved_root = _Path(root).expanduser().resolve()
        if not resolved_root.is_dir():
            return []
        for current, directories, files in os.walk(resolved_root, followlinks=False):
            directories[:] = [name for name in directories if not (_Path(current) / name).is_symlink()]
            for filename in files:
                scanned += 1
                if scanned > max_files or time.monotonic() >= deadline:
                    return list(matches.values())
                matched = filename.startswith(basename) if prefix else filename == basename
                if not matched:
                    continue
                candidate = (_Path(current) / filename).resolve()
                if resolved_root != candidate and resolved_root not in candidate.parents:
                    continue
                if candidate.is_file():
                    matches[str(candidate)] = candidate
                    if len(matches) > 1:
                        return list(matches.values())
    except Exception:
        return list(matches.values())
    return list(matches.values())


def _hermes_hub_library_files(root, extensions):
    from pathlib import Path as _Path

    max_scan = _hermes_hub_env_int("HERMES_HUB_LIBRARY_SCAN_MAX_FILES", 50000, 100, 500000)
    max_items = _hermes_hub_env_int("HERMES_HUB_LIBRARY_MAX_ITEMS", 2000, 1, 50000)
    max_seconds = float(os.environ.get("HERMES_HUB_LIBRARY_SCAN_TIMEOUT_SECONDS", "8"))
    deadline = time.monotonic() + max(0.5, min(max_seconds, 30.0))
    found = []
    scanned = 0
    try:
        resolved_root = _Path(root).expanduser().resolve()
        for current, directories, files in os.walk(resolved_root, followlinks=False):
            directories[:] = [name for name in directories if not (_Path(current) / name).is_symlink()]
            for filename in files:
                scanned += 1
                if scanned > max_scan or time.monotonic() >= deadline:
                    found.sort(key=lambda item: item[0], reverse=True)
                    return [item[1] for item in found[:max_items]]
                path = _Path(current) / filename
                if path.suffix.lower() not in extensions:
                    continue
                try:
                    found.append((float(path.stat().st_mtime), path))
                except Exception:
                    continue
    except Exception:
        pass
    found.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in found[:max_items]]


def _hermes_hub_conversation_io(action, payload=None):
    import threading as _threading

    global _hermes_hub_conversation_io_lock
    if "_hermes_hub_conversation_io_lock" not in globals():
        _hermes_hub_conversation_io_lock = _threading.RLock()
    with _hermes_hub_conversation_io_lock:
        if action == "get":
            query = payload if isinstance(payload, dict) else {}
            cursor = query.get("cursor") if isinstance(query.get("cursor"), str) else None
            max_bytes = query.get("max_bytes") if isinstance(query.get("max_bytes"), (int, float)) else None
            return _hermes_hub_conversations_payload(cursor, max_bytes)
        if action in {"put", "import"}:
            result = _hermes_hub_merge_conversations(payload if isinstance(payload, list) else [])
        elif action == "delete":
            result = _hermes_hub_delete_conversation(str(payload or ""))
        elif action == "snapshot":
            return _hermes_hub_conversation_event_payload("snapshot")
        else:
            raise ValueError(f"unsupported conversation operation: {action}")
        event = _hermes_hub_conversation_event_payload(action, result)
        return result, event


def _hermes_hub_prune_media_cache(cache_dir, keep=None):
    max_files = _hermes_hub_env_int("HERMES_HUB_MEDIA_CACHE_MAX_FILES", 96, 1, 10000)
    max_bytes = _hermes_hub_env_int("HERMES_HUB_MEDIA_CACHE_MAX_MB", 10240, 64, 1048576) * 1024 * 1024
    entries = []
    try:
        for path in cache_dir.glob("*.compat.mp4"):
            try:
                stat = path.stat()
                entries.append((float(stat.st_mtime), int(stat.st_size), path))
            except Exception:
                continue
        entries.sort(reverse=True)
        total = 0
        for index, (_, size, path) in enumerate(entries):
            total += size
            if path == keep:
                continue
            if index >= max_files or total > max_bytes:
                try:
                    path.unlink(missing_ok=True)
                    total -= size
                except Exception:
                    pass
    except Exception:
        pass


'''
    if "# HERMES_HUB_RUNTIME_HARDENING_V1" not in text:
        anchor = 'def _multimodal_validation_error(exc: ValueError, *, param: str) -> "web.Response":'
        if anchor not in text:
            raise PatchError("runtime hardening helper anchor not found")
        text = text.replace(anchor, runtime_helpers + anchor, 1)
        changes.append("bounded runtime executors and helpers")

    whisper_runtime = r'''def _hermes_hub_ensure_whisper_model():
    global _hermes_hub_whisper_model
    if "_hermes_hub_whisper_model" not in globals():
        from faster_whisper import WhisperModel

        model = os.environ.get("HERMES_WHISPER_MODEL", "large-v3-turbo")
        device = os.environ.get("HERMES_WHISPER_DEVICE", "cuda")
        compute_type = os.environ.get("HERMES_WHISPER_COMPUTE_TYPE", "int8")
        device_index = _hermes_hub_env_int("HERMES_WHISPER_DEVICE_INDEX", 1, 0, 32)
        kwargs = {"device": device, "compute_type": compute_type}
        if device.lower() == "cuda":
            kwargs["device_index"] = [device_index]
        _hermes_hub_whisper_model = WhisperModel(model, **kwargs)
    return _hermes_hub_whisper_model


def _hermes_hub_warmup_whisper():
    global _hermes_hub_whisper_ready
    model = _hermes_hub_ensure_whisper_model()
    if globals().get("_hermes_hub_whisper_ready", False):
        return model
    import tempfile as _tempfile
    import wave as _wave
    from pathlib import Path as _Path

    warmup_path = None
    try:
        with _tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as handle:
            warmup_path = handle.name
        with _wave.open(warmup_path, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(b"\x00\x00" * 8000)
        language = os.environ.get("HERMES_WHISPER_LANGUAGE", "it")
        segments, _ = model.transcribe(warmup_path, beam_size=1, language=language)
        list(segments)
        _hermes_hub_whisper_ready = True
        return model
    finally:
        if warmup_path:
            _Path(warmup_path).unlink(missing_ok=True)


def _hermes_hub_transcribe_uninnote(path, timeout=None):
    """Trascrive via UniNote STT locale (OpenAI-compatibile, large-v3-turbo).

    Primario per volonta' utente: niente VRAM duplicata nel gateway, modello
    migliore, gia' caldo. Fallisce rumoroso: il chiamante decide il fallback.
    """
    import json as _json
    import urllib.request as _urlrequest
    import uuid as _uuid

    base = os.environ.get("HERMES_STT_UNINOTE_URL", "http://100.94.223.14:8010").rstrip("/")
    language = os.environ.get("HERMES_WHISPER_LANGUAGE", "it")
    if timeout is None:
        timeout = _hermes_hub_env_int("HERMES_STT_UNINOTE_TIMEOUT_SECONDS", 120, 10, 1800)
    with open(path, "rb") as handle:
        audio = handle.read()
    if not audio:
        raise ValueError("empty audio file")
    boundary = "----HermesSTT%s" % _uuid.uuid4().hex
    body = bytearray()
    body += ("--%s\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\nlarge-v3-turbo\r\n" % boundary).encode("utf-8")
    body += ("--%s\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\n%s\r\n" % (boundary, language)).encode("utf-8")
    body += ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"audio.wav\"\r\nContent-Type: audio/wav\r\n\r\n" % boundary).encode("utf-8")
    body += audio
    body += ("\r\n--%s--\r\n" % boundary).encode("utf-8")
    request = _urlrequest.Request(
        base + "/v1/audio/transcriptions",
        data=bytes(body),
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary},
        method="POST",
    )
    with _urlrequest.urlopen(request, timeout=timeout) as response:
        payload = _json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("bad STT response")
    return (payload.get("text") or "").strip()


def _hermes_hub_transcribe_file(path, beam_size=None):
    prefer = os.environ.get("HERMES_STT_PREFER", "uninote").strip().lower()
    if prefer == "uninote":
        try:
            return _hermes_hub_transcribe_uninnote(path)
        except Exception:
            pass  # fallback al modello locale sotto
    model = _hermes_hub_ensure_whisper_model()
    language = os.environ.get("HERMES_WHISPER_LANGUAGE", "it")
    beam_size = (
        _hermes_hub_env_int("HERMES_WHISPER_BEAM_SIZE", 5, 1, 10)
        if beam_size is None else max(1, min(10, int(beam_size)))
    )
    segments, _ = model.transcribe(path, beam_size=beam_size, language=language)
    return "".join(segment.text for segment in segments).strip()
'''
    upgraded_text, count = re.subn(
        r'(?s)def _hermes_hub_ensure_whisper_model\(\):\n.*?(?=\n\ndef _hermes_hub_cached_hardware_snapshot)',
        lambda _: whisper_runtime.rstrip(),
        text,
        count=1,
    )
    if count and upgraded_text != text:
        text = upgraded_text
        changes.append("blocking Whisper GPU warmup helper")

    safe_name = r'''def _hermes_hub_safe_upload_name(filename: str, mime_type: str) -> str:
    import re as _re
    from pathlib import Path as _Path

    name = _re.sub(r"[^A-Za-z0-9._-]+", "_", str(filename or "attachment")).strip("._") or "attachment"
    suffix = _Path(name).suffix
    if not suffix:
        suffix = {
            "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
            "image/gif": ".gif", "image/bmp": ".bmp",
        }.get(str(mime_type or "").lower(), ".bin")
    stem = name[:-len(suffix)] if suffix and name.lower().endswith(suffix.lower()) else name
    return (stem[: max(1, 160 - len(suffix))] + suffix)[:160]
'''
    text, count = re.subn(
        r'(?s)def _hermes_hub_safe_upload_name\(filename: str, mime_type: str\) -> str:\n.*?(?=\n\ndef _hermes_hub_save_upload)',
        lambda _: safe_name.rstrip(),
        text,
        count=1,
    )
    if count:
        changes.append("upload filename extension preservation")

    save_upload = r'''def _hermes_hub_save_upload(filename: str, mime_type: str, data_url: str) -> Dict[str, Any]:
    import base64 as _base64
    import hashlib as _hashlib
    import tempfile as _tempfile
    import urllib.parse as _urlparse

    raw = str(data_url or "")
    if "," not in raw or not raw.startswith("data:"):
        raise ValueError("data_url must be a data: URL")
    meta, encoded = raw.split(",", 1)
    detected_mime = meta[5:].split(";", 1)[0].strip() or str(mime_type or "application/octet-stream")
    mime = str(mime_type or detected_mime or "application/octet-stream")
    max_mb = _hermes_hub_env_int("HERMES_HUB_JSON_UPLOAD_MAX_MB", 64, 1, 1024)
    max_bytes = max_mb * 1024 * 1024
    estimated = (len(encoded) * 3) // 4
    if not encoded or estimated > max_bytes + 3:
        raise ValueError(f"upload empty or over JSON upload limit ({max_mb} MB)")

    root = _hermes_hub_upload_root()
    safe = _hermes_hub_safe_upload_name(filename, mime)
    digest = _hashlib.sha256()
    size = 0
    temporary_path = None
    try:
        with _tempfile.NamedTemporaryFile(dir=root, prefix=".upload-", suffix=".tmp", delete=False) as handle:
            temporary_path = handle.name
            chunk_chars = 1024 * 1024
            for offset in range(0, len(encoded), chunk_chars):
                chunk = encoded[offset: offset + chunk_chars]
                try:
                    decoded = _base64.b64decode(chunk, validate=True)
                except Exception as exc:
                    raise ValueError(f"invalid base64 upload: {exc}") from exc
                size += len(decoded)
                if size > max_bytes:
                    raise ValueError(f"upload over JSON upload limit ({max_mb} MB)")
                digest.update(decoded)
                handle.write(decoded)
            handle.flush()
            os.fsync(handle.fileno())
        if size <= 0:
            raise ValueError("upload empty")
        target = root / f"{int(time.time())}-{digest.hexdigest()[:16]}-{safe}"
        os.replace(temporary_path, target)
        temporary_path = None
    finally:
        if temporary_path:
            try:
                os.unlink(temporary_path)
            except Exception:
                pass
    rel = target.relative_to(root).as_posix()
    media_id = _urlparse.quote(rel, safe="")
    return {
        "object": "hermes.media.upload", "filename": safe, "mime_type": mime,
        "size_bytes": size, "path": str(target), "server_path": str(target),
        "media_id": rel, "media_url": f"/v1/media/{media_id}", "url": f"/v1/media/{media_id}",
    }
'''
    text, count = re.subn(
        r'(?s)def _hermes_hub_save_upload\(filename: str, mime_type: str, data_url: str\) -> Dict\[str, Any\]:\n.*?(?=\n\ndef )',
        lambda _: save_upload.rstrip(),
        text,
        count=1,
    )
    if count:
        changes.append("bounded streaming base64 upload decode")

    read_json = r'''def _hermes_hub_read_json(path: "Path", default: Dict[str, Any]) -> Dict[str, Any]:
    import json as _json
    import shutil as _shutil

    if not path.is_file():
        return dict(default)
    try:
        with path.open("r", encoding="utf-8") as handle:
            loaded = _json.load(handle)
        if not isinstance(loaded, dict):
            raise ValueError("JSON store root must be an object")
        return loaded
    except Exception as exc:
        try:
            corrupt = path.with_suffix(path.suffix + ".corrupt")
            _shutil.copy2(path, corrupt)
            logger.exception("Hermes Hub store is corrupt; preserved at %s", corrupt)
        except Exception:
            pass
        raise RuntimeError(f"Failed to read Hermes Hub store {path}: {exc}") from exc
'''
    text, count = re.subn(
        r'(?s)def _hermes_hub_read_json\(path: "Path", default: Dict\[str, Any\]\) -> Dict\[str, Any\]:\n.*?(?=\n\ndef _hermes_hub_write_json)',
        lambda _: read_json.rstrip(), text, count=1,
    )
    if count:
        changes.append("fail-closed JSON store reads")

    write_json = r'''def _hermes_hub_write_json(path: "Path", payload: Dict[str, Any]) -> None:
    import json as _json
    import shutil as _shutil
    import tempfile as _tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with _tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=path.name + ".", delete=False) as handle:
            temporary = handle.name
            _json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        if path.is_file():
            _shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
        os.replace(temporary, path)
        temporary = None
        try:
            directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except Exception:
            pass
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except Exception:
                pass
'''
    text, count = re.subn(
        r'(?s)def _hermes_hub_write_json\(path: "Path", payload: Dict\[str, Any\]\) -> None:\n.*?(?=\n\ndef )',
        lambda _: write_json.rstrip(), text, count=1,
    )
    if count:
        changes.append("durable atomic JSON store writes")

    resolver = r'''def _hermes_hub_resolve_media_path(media_id: str, extra_root: Optional[str] = None) -> Optional["Path"]:
    import urllib.parse as _urlparse
    from pathlib import Path as _Path

    decoded = _urlparse.unquote(str(media_id or "")).replace(chr(92), "/").lstrip("/")
    if not decoded:
        return None
    roots = _hermes_hub_media_roots()
    if extra_root:
        try:
            requested = _Path(str(extra_root).strip()).expanduser().resolve()
            if requested.is_dir():
                roots.insert(0, requested)
        except Exception:
            pass
    for root in roots:
        try:
            root_resolved = root.resolve()
            candidate = (root_resolved / decoded).resolve()
            if (root_resolved == candidate or root_resolved in candidate.parents) and candidate.is_file():
                return candidate
        except Exception:
            continue

    basename = _Path(decoded).name
    if not basename or basename != decoded:
        return None
    upload_root = _Path(os.environ.get("HERMES_HUB_UPLOAD_PATH", str(_Path.home() / ".hermes" / "hub_uploads"))).expanduser()
    ordered_roots = [upload_root] + [root for root in roots if root != upload_root]
    exact = {}
    for root in ordered_roots:
        for candidate in _hermes_hub_bounded_media_matches(root, basename, prefix=False):
            exact[str(candidate)] = candidate
            if len(exact) > 1:
                return None
    if len(exact) == 1:
        return next(iter(exact.values()))
    if len(basename) < 4:
        return None
    prefixed = {}
    for root in ordered_roots:
        for candidate in _hermes_hub_bounded_media_matches(root, basename, prefix=True):
            prefixed[str(candidate)] = candidate
            if len(prefixed) > 1:
                return None
    return next(iter(prefixed.values())) if len(prefixed) == 1 else None
'''
    text, count = re.subn(
        r'(?s)def _hermes_hub_resolve_media_path\(media_id: str, extra_root: Optional\[str\] = None\) -> Optional\["Path"\]:\n.*?(?=\n\ndef _hermes_hub_is_tailnet_peer)',
        lambda _: resolver.rstrip(),
        text,
        count=1,
    )
    if count:
        changes.append("bounded unambiguous media lookup")

    peer_helper = r'''def _hermes_hub_is_tailnet_peer(request: "web.Request") -> bool:
    import ipaddress as _ipaddress

    # Only the socket peer is trustworthy here; clients can set X-Forwarded-For.
    raw = request.remote or ""
    try:
        ip = _ipaddress.ip_address(raw)
    except Exception:
        return False
    return ip.is_loopback or ip in _ipaddress.ip_network("100.64.0.0/10")
'''
    text, peer_helper_count = re.subn(
        r'(?ms)^def _hermes_hub_is_tailnet_peer\(request: "web.Request"\) -> bool:\n.*?(?=^def |\Z)',
        lambda _: peer_helper.rstrip() + "\n\n",
        text,
    )
    if peer_helper_count:
        changes.append("direct-peer-only local network detection")

    cache_path = r'''def _hermes_hub_media_cache_path(source: "Path") -> "Path":
    import hashlib as _hashlib
    import re as _re
    from pathlib import Path as _Path

    stat = source.stat()
    home = _Path(os.environ.get("HERMES_HOME", str(_Path.home() / ".hermes"))).expanduser()
    digest = _hashlib.sha256(f"{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:compatv3".encode("utf-8")).hexdigest()[:24]
    cache_dir = _Path(os.environ.get("HERMES_HUB_MEDIA_CACHE", str(home / "hub_media_cache"))).expanduser()
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = _re.sub(r"[^A-Za-z0-9._-]+", "_", source.stem).strip("._")[:80] or "media"
    return cache_dir / f"{safe_stem}.{digest}.compat.mp4"
'''
    text, count = re.subn(
        r'(?s)def _hermes_hub_media_cache_path\(source: "Path"\) -> "Path":\n.*?(?=\n\ndef _hermes_hub_transcode_mp4)',
        lambda _: cache_path.rstrip(),
        text,
        count=1,
    )
    if count:
        changes.append("bounded media cache filenames")

    transcode = r'''def _hermes_hub_transcode_mp4(source: "Path") -> "Path":
    import subprocess as _subprocess
    import threading as _threading

    target = _hermes_hub_media_cache_path(source)
    global _hermes_hub_transcode_locks_guard, _hermes_hub_transcode_locks
    if "_hermes_hub_transcode_locks_guard" not in globals():
        _hermes_hub_transcode_locks_guard = _threading.Lock()
        _hermes_hub_transcode_locks = {}
    key = str(target)
    with _hermes_hub_transcode_locks_guard:
        lock = _hermes_hub_transcode_locks.setdefault(key, _threading.Lock())
        if len(_hermes_hub_transcode_locks) > 512:
            _hermes_hub_transcode_locks = {name: item for name, item in _hermes_hub_transcode_locks.items() if item.locked() or name == key}
    with lock:
        if target.is_file() and target.stat().st_size > 0:
            return target
        _hermes_hub_prune_media_cache(target.parent, keep=target)
        tmp = target.with_name(f".{target.name}.{os.getpid()}.{_threading.get_ident()}.tmp")
        try:
            probe = _subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", str(source)],
                capture_output=True, text=True, timeout=30,
            )
            has_audio = probe.returncode == 0 and bool((probe.stdout or "").strip())
            cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(source)]
            if not has_audio:
                cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=mono:sample_rate=44100"]
            cmd += [
                "-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0",
                "-c:v", "libx264", "-profile:v", "main", "-level:v", os.environ.get("HERMES_HUB_TRANSCODE_H264_LEVEL", "4.2"),
                "-preset", os.environ.get("HERMES_HUB_TRANSCODE_PRESET", "veryfast"),
                "-pix_fmt", "yuv420p", "-tag:v", "avc1", "-movflags", "+faststart",
                "-c:a", "aac", "-b:a", os.environ.get("HERMES_HUB_TRANSCODE_AUDIO_BITRATE", "160k"), "-f", "mp4", str(tmp),
            ]
            if not has_audio:
                cmd.insert(len(cmd) - 3, "-shortest")
            timeout = _hermes_hub_env_int("HERMES_HUB_TRANSCODE_TIMEOUT", 900, 30, 7200)
            result = _subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            if result.returncode != 0:
                raise RuntimeError((result.stderr or result.stdout or "ffmpeg transcode failed").strip())
            if not tmp.is_file() or tmp.stat().st_size <= 0:
                raise RuntimeError("ffmpeg produced an empty output")
            os.replace(tmp, target)
            _hermes_hub_prune_media_cache(target.parent, keep=target)
            return target
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
'''
    text, count = re.subn(
        r'(?s)def _hermes_hub_transcode_mp4\(source: "Path"\) -> "Path":\n.*?(?=\n\ndef )',
        lambda _: transcode.rstrip(),
        text,
        count=1,
    )
    if count:
        changes.append("single-flight bounded media transcode cache")

    stt_handler = r'''    async def _handle_audio_transcriptions(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        import tempfile as _tempfile
        from pathlib import Path as _Path

        max_mb = _hermes_hub_env_int("HERMES_STT_MAX_UPLOAD_MB", 256, 1, 4096)
        max_bytes = max_mb * 1024 * 1024
        tmp_path = None
        total = 0
        found_file = False
        beam_size = None
        try:
            reader = await request.multipart()
            with _tempfile.NamedTemporaryFile(delete=False, suffix=".audio") as tmp:
                tmp_path = tmp.name
                field = await reader.next()
                while field is not None:
                    if field.name == "file":
                        found_file = True
                        while True:
                            chunk = await field.read_chunk(size=64 * 1024)
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > max_bytes:
                                return web.json_response({"error": f"Audio upload over limit ({max_mb} MB)"}, status=413)
                            tmp.write(chunk)
                    elif field.name == "beam_size":
                        try:
                            beam_size = max(1, min(10, int(await field.text())))
                        except (TypeError, ValueError):
                            return web.json_response({"error": "Invalid beam_size"}, status=400)
                    field = await reader.next()
                tmp.flush()
                os.fsync(tmp.fileno())
            if not found_file or total <= 0:
                return web.json_response({"error": "No audio file provided"}, status=400)
            loop = asyncio.get_running_loop()
            timeout = _hermes_hub_env_int("HERMES_STT_TIMEOUT_SECONDS", 300, 10, 1800)
            global _hermes_hub_stt_async_lock
            if "_hermes_hub_stt_async_lock" not in globals():
                _hermes_hub_stt_async_lock = asyncio.Lock()
            async with _hermes_hub_stt_async_lock:
                result_text = await asyncio.wait_for(
                    loop.run_in_executor(
                        _hermes_hub_stt_executor(), _hermes_hub_transcribe_file, tmp_path, beam_size
                    ),
                    timeout=timeout,
                )
            try:
                allowed, voice_score = await loop.run_in_executor(
                    None, _voiceprint_check, tmp_path, result_text
                )
            except Exception as exc:
                print(f"[voiceprint] check failed, allowing: {exc}", flush=True)
                allowed, voice_score = True, None
            if not allowed:
                return web.json_response({"text": "", "voiceprint_score": voice_score})
            return web.json_response({"text": result_text})
        except asyncio.TimeoutError:
            return web.json_response({"error": "Speech transcription timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Invalid or unavailable audio transcription", "detail": str(exc)}, status=400)
        finally:
            if tmp_path:
                try:
                    _Path(tmp_path).unlink(missing_ok=True)
                except Exception:
                    pass
'''
    text, count = re.subn(
        r'(?s)^    async def _handle_audio_transcriptions\(self, request: "web.Request"\) -> "web.Response":\n.*?(?=^    async def )',
        lambda _: stt_handler.rstrip() + "\n\n",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if count:
        changes.append("streamed bounded STT handler")
    if "_voiceprint_check(" not in text:
        text += "\n\n" + voiceprint_runtime.rstrip() + "\n"
        changes.append("voiceprint runtime")

    media_handler = r'''    async def _handle_hub_media(self, request: "web.Request") -> "web.StreamResponse":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            media_token = request.query.get("hub_token") or request.query.get("api_key") or request.query.get("token")
            accepted_api_keys = _hermes_hub_api_keys(self._api_key)
            # Confronto su bytes: compare_digest su str con non-ASCII solleva
            # TypeError (500); il token arriva dal client, mai fidarsi.
            media_token_bytes = media_token.encode() if media_token else b""
            if not media_token or not any(hmac.compare_digest(media_token_bytes, api_key.encode()) for api_key in accepted_api_keys):
                return auth_error
        media_id = request.match_info.get("media_id", "")
        loop = asyncio.get_running_loop()
        try:
            lookup_timeout = _hermes_hub_env_int("HERMES_HUB_MEDIA_LOOKUP_TIMEOUT", 8, 1, 30)
            path = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_resolve_media_path, media_id, request.query.get("root")),
                timeout=lookup_timeout,
            )
            if path is None:
                return web.json_response({"error": "Media not found"}, status=404)
            if getattr(request, "method", "GET") == "HEAD":
                # Sonde player (es. MediaFoundation/WinUI): solo header, mai
                # transcodifica (un HEAD su ?format=mp4 non deve accodare un
                # job ffmpeg da 900s solo per conoscere la lunghezza).
                import mimetypes as _head_mimetypes
                import os as _head_os
                if request.query.get("format", "").lower() == "mp4" or request.query.get("transcode", "").lower() in {"1", "true", "mp4"}:
                    return web.Response(status=200, headers={"Content-Type": "video/mp4", "Accept-Ranges": "bytes", "Cache-Control": "private, no-store"})
                head_mime = _head_mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                head_headers = {"Content-Type": head_mime, "Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}
                try:
                    head_headers["Content-Length"] = str(_head_os.path.getsize(path))
                except OSError:
                    pass
                return web.Response(status=200, headers=head_headers)
            if request.query.get("format", "").lower() == "mp4" or request.query.get("transcode", "").lower() in {"1", "true", "mp4"}:
                transcode_timeout = _hermes_hub_env_int("HERMES_HUB_TRANSCODE_TIMEOUT", 900, 30, 7200) + 10
                path = await asyncio.wait_for(
                    loop.run_in_executor(_hermes_hub_transcode_executor(), _hermes_hub_transcode_mp4, path),
                    timeout=transcode_timeout,
                )
                return web.FileResponse(path, headers={"Content-Type": "video/mp4", "Accept-Ranges": "bytes", "Cache-Control": "private, no-store"})
            import mimetypes as _mimetypes
            mime = _mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            return web.FileResponse(path, headers={"Content-Type": mime, "Accept-Ranges": "bytes", "Cache-Control": "private, no-store"})
        except asyncio.TimeoutError:
            return web.json_response({"error": "Media operation timed out"}, status=504)
        except Exception as exc:
            try:
                logger.exception("Hermes Hub media proxy failed for %s", media_id)
            except Exception:
                pass
            return web.json_response({"error": str(exc)}, status=500)
'''
    text, count = re.subn(
        r'(?s)^    async def _handle_hub_media\(self, request: "web.Request"\) -> "web.StreamResponse":\n.*?(?=^    async def )',
        lambda _: media_handler.rstrip() + "\n\n",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if count:
        changes.append("non-blocking bounded media handler")

    upload_handler = r'''    async def _handle_hub_media_upload(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        max_mb = _hermes_hub_env_int("HERMES_HUB_JSON_UPLOAD_MAX_MB", 64, 1, 1024)
        encoded_limit = ((max_mb * 1024 * 1024 + 2) // 3) * 4 + 1024 * 1024
        if request.content_length is None:
            return web.json_response({"error": "Content-Length required for JSON media upload"}, status=411)
        if request.content_length > encoded_limit:
            return web.json_response({"error": f"JSON media upload over limit ({max_mb} MB decoded)"}, status=413)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
            loop = asyncio.get_running_loop()
            result = await asyncio.wait_for(
                loop.run_in_executor(
                    _hermes_hub_io_executor(),
                    _hermes_hub_save_upload,
                    str(body.get("filename") or "attachment"),
                    str(body.get("mime_type") or body.get("mimeType") or "application/octet-stream"),
                    str(body.get("data_url") or body.get("dataUrl") or ""),
                ),
                timeout=_hermes_hub_env_int("HERMES_HUB_UPLOAD_TIMEOUT_SECONDS", 120, 10, 900),
            )
            return web.json_response(result)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Media upload timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)
'''
    text, count = re.subn(
        r'(?s)^    async def _handle_hub_media_upload\(self, request: "web.Request"\) -> "web.Response":\n.*?(?=^    async def )',
        lambda _: upload_handler.rstrip() + "\n\n",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if count:
        changes.append("bounded JSON media upload handler")

    conversation_get = r'''    async def _handle_get_hub_conversations(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        _hermes_hub_bind_request_context(request)
        if auth_error is not None:
            return auth_error
        cursor_value = request.query.get("cursor") or ""
        max_bytes_raw = request.query.get("max_bytes") or ""
        try:
            query_payload = {
                "cursor": cursor_value,
                "max_bytes": int(max_bytes_raw) if max_bytes_raw else None,
            }
        except (TypeError, ValueError):
            return web.json_response({"error": "max_bytes must be a non-negative integer"}, status=400)
        try:
            loop = asyncio.get_running_loop()
            payload = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_conversation_io, "get", dict(query_payload)),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            return web.json_response(payload)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Conversation store timed out"}, status=504)
        except ValueError as exc:
            return web.json_response({"error": "Invalid archive cursor", "detail": str(exc)}, status=400)
        except OverflowError as exc:
            return web.json_response({"error": "Archive response exceeds configured byte budget", "detail": str(exc)}, status=413)
        except Exception as exc:
            return web.json_response({"error": "Conversation store unavailable", "detail": str(exc)}, status=500)
'''
    text, count = re.subn(
        r'(?s)^    async def _handle_get_hub_conversations\(self, request: "web.Request"\) -> "web.Response":\n.*?(?=^    async def )',
        lambda _: conversation_get.rstrip() + "\n\n", text, count=1, flags=re.MULTILINE,
    )
    if count:
        changes.append("non-blocking conversation GET")

    conversation_put = r'''    async def _handle_put_hub_conversation(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        _hermes_hub_bind_request_context(request)
        if auth_error is not None:
            return auth_error
        try:
            body = await request.json()
        except Exception as exc:
            return web.json_response({"error": "Invalid JSON body", "detail": str(exc)}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON body must be an object"}, status=400)
        conversation_id = str(request.match_info.get("conversation_id") or body.get("id") or "").strip()
        if not conversation_id:
            return web.json_response({"error": "Conversation id is required"}, status=400)
        body["id"] = conversation_id
        try:
            loop = asyncio.get_running_loop()
            operation = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_conversation_io, "put", [body]),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            merged, event = operation
            _hermes_hub_publish_conversation_event_payload(event)
            return web.json_response(merged)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Conversation store timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Conversation update failed", "detail": str(exc)}, status=500)
'''
    text, count = re.subn(
        r'(?s)^    async def _handle_put_hub_conversation\(self, request: "web.Request"\) -> "web.Response":\n.*?(?=^    async def )',
        lambda _: conversation_put.rstrip() + "\n\n", text, count=1, flags=re.MULTILINE,
    )
    if count:
        changes.append("serialized validated conversation PUT")

    conversation_import = r'''    async def _handle_post_hub_conversations_import(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        _hermes_hub_bind_request_context(request)
        if auth_error is not None:
            return auth_error
        try:
            body = await request.json()
        except Exception as exc:
            return web.json_response({"error": "Invalid JSON body", "detail": str(exc)}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON body must be an object"}, status=400)
        incoming = body.get("items") if isinstance(body.get("items"), list) else None
        if incoming is None:
            incoming = _hermes_hub_extract_backup_conversations(body)
        if not isinstance(incoming, list):
            return web.json_response({"error": "Conversation items must be an array"}, status=400)
        try:
            loop = asyncio.get_running_loop()
            operation = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_conversation_io, "import", incoming),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            merged, event = operation
            _hermes_hub_publish_conversation_event_payload(event)
            return web.json_response(merged)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Conversation import timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Conversation import failed", "detail": str(exc)}, status=500)
'''
    text, count = re.subn(
        r'(?s)^    async def _handle_post_hub_conversations_import\(self, request: "web.Request"\) -> "web.Response":\n.*?(?=^    async def )',
        lambda _: conversation_import.rstrip() + "\n\n", text, count=1, flags=re.MULTILINE,
    )
    if count:
        changes.append("serialized validated conversation import")

    conversation_delete = r'''    async def _handle_delete_hub_conversation(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        _hermes_hub_bind_request_context(request)
        if auth_error is not None:
            return auth_error
        conversation_id = str(request.match_info.get("conversation_id") or "").strip()
        if not conversation_id:
            return web.json_response({"error": "Conversation id is required"}, status=400)
        try:
            loop = asyncio.get_running_loop()
            operation = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_conversation_io, "delete", conversation_id),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            deleted, event = operation
            _hermes_hub_publish_conversation_event_payload(event)
            return web.json_response(deleted)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Conversation delete timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Conversation delete failed", "detail": str(exc)}, status=500)
'''
    text, count = re.subn(
        r'(?s)^    async def _handle_delete_hub_conversation\(self, request: "web.Request"\) -> "web.Response":\n.*?(?=^    async def )',
        lambda _: conversation_delete.rstrip() + "\n\n", text, count=1, flags=re.MULTILINE,
    )
    if count:
        changes.append("serialized conversation delete")

    conversation_events = r'''    async def _handle_get_hub_conversations_events(self, request: "web.Request") -> "web.StreamResponse":
        auth_error = self._check_auth(request)
        _hermes_hub_bind_request_context(request)
        if auth_error is not None:
            return auth_error
        import json as _json

        queue = asyncio.Queue(maxsize=1)
        response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "Connection": "keep-alive"})
        registered = False
        try:
            await response.prepare(request)
            _hermes_hub_conversation_event_subscribers.add(queue)
            registered = True
            await response.write(b": connected\n\n")
            loop = asyncio.get_running_loop()
            snapshot = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_conversation_io, "snapshot", None),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            queue.put_nowait(snapshot)
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=25)
                except asyncio.TimeoutError:
                    await response.write(b": keepalive\n\n")
                    continue
                data = _json.dumps(payload, ensure_ascii=False)
                await response.write(f"event: conversations.updated\ndata: {data}\n\n".encode("utf-8"))
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            if registered:
                _hermes_hub_conversation_event_subscribers.discard(queue)
        return response
'''
    text, count = re.subn(
        r'(?s)^    async def _handle_get_hub_conversations_events\(self, request: "web.Request"\) -> "web.StreamResponse":\n.*?(?=^    async def )',
        lambda _: conversation_events.rstrip() + "\n\n", text, count=1, flags=re.MULTILINE,
    )
    if count:
        changes.append("bounded leak-free conversation SSE")

    publisher = r'''def _hermes_hub_publish_conversation_event_payload(payload: Dict[str, Any]) -> None:
    if not _hermes_hub_conversation_event_subscribers:
        return
    dead = []
    for queue in list(_hermes_hub_conversation_event_subscribers):
        try:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(payload)
        except Exception:
            dead.append(queue)
    for queue in dead:
        _hermes_hub_conversation_event_subscribers.discard(queue)


def _hermes_hub_publish_conversation_event(reason: str, result: Optional[Dict[str, Any]] = None) -> None:
    _hermes_hub_publish_conversation_event_payload(_hermes_hub_conversation_event_payload(reason, result))
'''
    if "def _hermes_hub_publish_conversation_event_payload(" not in text:
        text, count = re.subn(
            r'(?s)def _hermes_hub_publish_conversation_event\(reason: str, result: Optional\[Dict\[str, Any\]\] = None\) -> None:\n.*?(?=\n\ndef _hermes_hub_number)',
            lambda _: publisher.rstrip(), text, count=1,
        )
        if count:
            changes.append("coalescing conversation event queues")

    replacements = {
        "        return web.json_response(_collect_hardware_snapshot())": (
            "        loop = asyncio.get_running_loop()\n"
            "        snapshot = await asyncio.wait_for(loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_cached_hardware_snapshot), timeout=10)\n"
            "        return web.json_response(snapshot)"
        ),
        "        return web.json_response(_hermes_hub_video_library_payload(request))": (
            "        loop = asyncio.get_running_loop()\n"
            "        payload = await asyncio.wait_for(loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_video_library_payload, request), timeout=15)\n"
            "        return web.json_response(payload)"
        ),
        "        return web.json_response(_hermes_hub_news_library_payload(request))": (
            "        loop = asyncio.get_running_loop()\n"
            "        payload = await asyncio.wait_for(loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_news_library_payload, request), timeout=15)\n"
            "        return web.json_response(payload)"
        ),
    }
    for old, new in replacements.items():
        if old in text:
            text = text.replace(old, new)
            changes.append("offload blocking support endpoint")

    permissive_json = (
        "        try:\n"
        "            body = await request.json()\n"
        "        except Exception:\n"
        "            body = {}\n"
    )
    strict_json = (
        "        try:\n"
        "            body = await request.json()\n"
        "        except Exception as exc:\n"
        "            return web.json_response({\"error\": \"Invalid JSON body\", \"detail\": str(exc)}, status=400)\n"
        "        if not isinstance(body, dict):\n"
        "            return web.json_response({\"error\": \"JSON body must be an object\"}, status=400)\n"
    )
    if permissive_json in text:
        text = text.replace(permissive_json, strict_json)
        changes.append("strict JSON validation for hub mutations")

    old_tts = "audio = await loop.run_in_executor(_hermes_hub_kokoro_executor(), _hermes_hub_kokoro_speech_bytes, text, voice, lang, speed)"
    if old_tts in text:
        text = text.replace(
            old_tts,
            "audio = await asyncio.wait_for(loop.run_in_executor(_hermes_hub_kokoro_executor(), _hermes_hub_kokoro_speech_bytes, text, voice, lang, speed), timeout=_hermes_hub_env_int(\"HERMES_KOKORO_TTS_TIMEOUT_SECONDS\", 180, 10, 900))",
            1,
        )
        changes.append("bounded TTS handler timeout")

    speed_anchor = (
        "        except Exception:\n"
        "            speed = 1.0\n"
        "        try:\n"
        "            loop = asyncio.get_running_loop()"
    )
    if speed_anchor in text:
        text = text.replace(
            speed_anchor,
            "        except Exception:\n"
            "            return web.json_response({\"error\": \"Invalid speech speed\"}, status=400)\n"
            "        import math as _math\n"
            "        if not _math.isfinite(speed) or speed < 0.5 or speed > 2.0:\n"
            "            return web.json_response({\"error\": \"Speech speed must be between 0.5 and 2.0\"}, status=400)\n"
            "        try:\n"
            "            loop = asyncio.get_running_loop()",
            1,
        )
        changes.append("strict finite TTS speed validation")

    streaming_tts_handler = r'''    async def _handle_audio_speech(self, request: "web.Request") -> "web.StreamResponse":
        # HERMES_HUB_STREAMING_TTS_V2
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            body = await request.json()
        except Exception as exc:
            return web.json_response({"error": "Invalid JSON body", "detail": str(exc)}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "Invalid JSON body"}, status=400)
        text = str(body.get("input") or body.get("text") or "").strip()
        if not text:
            return web.json_response({"error": "No text provided"}, status=400)
        max_chars = _hermes_hub_env_int("HERMES_KOKORO_TTS_MAX_CHARS", 6000, 1, 100000)
        if len(text) > max_chars:
            return web.json_response({"error": f"Text too long; max {max_chars} characters"}, status=413)
        voice = str(body.get("voice") or os.environ.get("HERMES_KOKORO_TTS_VOICE", "if_sara"))
        lang = str(body.get("lang") or body.get("language") or "it")
        try:
            speed = float(body.get("speed") or 1.0)
        except Exception:
            return web.json_response({"error": "Invalid speech speed"}, status=400)
        import math as _math
        if not _math.isfinite(speed) or speed < 0.5 or speed > 2.0:
            return web.json_response({"error": "Speech speed must be between 0.5 and 2.0"}, status=400)

        def speech_chunks(value: str) -> List[str]:
            import re as _re
            limit = _hermes_hub_env_int("HERMES_KOKORO_STREAM_CHUNK_CHARS", 140, 60, 600)
            candidates = _re.split(r"(?<=[.!?;:])\s+|(?<=,)\s+", value)
            result: List[str] = []
            for candidate in candidates:
                remaining = candidate.strip()
                while len(remaining) > limit:
                    split_at = remaining.rfind(" ", 0, limit + 1)
                    if split_at < limit // 2:
                        split_at = limit
                    result.append(remaining[:split_at].strip())
                    remaining = remaining[split_at:].strip()
                if remaining:
                    result.append(remaining)
            return result or [value]

        loop = asyncio.get_running_loop()
        timeout = _hermes_hub_env_int("HERMES_KOKORO_TTS_TIMEOUT_SECONDS", 180, 10, 900)
        chunks = speech_chunks(text) if body.get("stream") is True else [text]
        try:
            first_audio = await asyncio.wait_for(
                loop.run_in_executor(
                    _hermes_hub_kokoro_executor(),
                    _hermes_hub_kokoro_speech_bytes,
                    chunks[0], voice, lang, speed,
                ),
                timeout=timeout,
            )
        except Exception as exc:
            return web.json_response({"error": "Kokoro TTS unavailable", "detail": str(exc)}, status=500)
        if len(first_audio) <= 44:
            return web.json_response({"error": "Kokoro TTS produced empty audio"}, status=500)
        if body.get("stream") is not True:
            return web.Response(body=first_audio, content_type="audio/wav")

        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "application/vnd.hermes.framed-wav",
                "Cache-Control": "no-store",
                "X-Hermes-Audio-Stream": "framed-wav-v1",
            },
        )
        await response.prepare(request)
        try:
            await response.write(len(first_audio).to_bytes(4, "big") + first_audio)
            for chunk in chunks[1:]:
                try:
                    audio = await asyncio.wait_for(
                        loop.run_in_executor(
                            _hermes_hub_kokoro_executor(),
                            _hermes_hub_kokoro_speech_bytes,
                            chunk, voice, lang, speed,
                        ),
                        timeout=timeout,
                    )
                except Exception:
                    break
                if len(audio) <= 44:
                    continue
                await response.write(len(audio).to_bytes(4, "big") + audio)
            await response.write((0).to_bytes(4, "big"))
        except asyncio.CancelledError:
            raise
        except (ConnectionResetError, BrokenPipeError):
            pass
        finally:
            try:
                await response.write_eof()
            except Exception:
                pass
        return response
'''
    if "# HERMES_HUB_STREAMING_TTS_V2" not in text:
        upgraded_text, count = re.subn(
            r'(?s)^    async def _handle_audio_speech\(self, request: "web.Request"\) -> "web\.[^"]+":\n.*?(?=^    async def )',
            lambda _: streaming_tts_handler.rstrip() + "\n\n",
            text,
            count=1,
            flags=re.MULTILINE,
        )
        if count != 1:
            raise PatchError("streaming TTS handler anchor not found or ambiguous")
        text = upgraded_text
        changes.append("framed streaming Kokoro TTS")

    preload_kokoro = r'''def _hermes_hub_preload_kokoro():
    import site as _site
    import sys as _sys
    for _sp in _site.getsitepackages():
        if _sp not in _sys.path:
            _sys.path.append(_sp)
    enabled = str(os.environ.get("HERMES_KOKORO_PRELOAD", "1")).lower() not in {"0", "false", "no"}
    required = str(os.environ.get("HERMES_KOKORO_PRELOAD_REQUIRED", "1")).lower() not in {"0", "false", "no"}
    if not enabled:
        if required:
            raise RuntimeError("Kokoro GPU preload is required but disabled")
        return
    try:
        voice = os.environ.get("HERMES_KOKORO_TTS_VOICE", "if_sara")
        timeout = _hermes_hub_env_int("HERMES_KOKORO_PRELOAD_TIMEOUT_SECONDS", 180, 10, 900)
        _hermes_hub_kokoro_executor().submit(
            _hermes_hub_kokoro_speech_bytes, "ok", voice, "it", 1.08
        ).result(timeout=timeout)
        if required and globals().get("_hermes_hub_kokoro_provider") != "CUDAExecutionProvider":
            raise RuntimeError("Kokoro preload did not retain a CUDAExecutionProvider session")
        print("Kokoro TTS GPU warmup completed.", flush=True)
    except Exception as exc:
        print("Failed to pre-load Kokoro TTS on GPU:", exc, flush=True)
        if required:
            raise RuntimeError("Required Kokoro GPU preload failed") from exc


_hermes_hub_preload_kokoro()
'''
    upgraded_text, count = re.subn(
        r'(?s)def _hermes_hub_preload_kokoro\(\):\n.*?_hermes_hub_preload_kokoro\(\)\n?',
        lambda _: preload_kokoro,
        text,
        count=1,
    )
    if count and upgraded_text != text:
        text = upgraded_text
        changes.append("required blocking Kokoro GPU warmup")

    preload_whisper = r'''def _hermes_hub_preload_whisper():
    import site as _site
    import sys as _sys
    for _sp in _site.getsitepackages():
        if _sp not in _sys.path:
            _sys.path.append(_sp)
    enabled = str(os.environ.get("HERMES_WHISPER_PRELOAD", "1")).lower() not in {"0", "false", "no"}
    required = str(os.environ.get("HERMES_WHISPER_PRELOAD_REQUIRED", "1")).lower() not in {"0", "false", "no"}
    if not enabled:
        if required:
            raise RuntimeError("Whisper GPU preload is required but disabled")
        return
    if required and str(os.environ.get("HERMES_WHISPER_DEVICE", "cuda")).lower() != "cuda":
        raise RuntimeError("Whisper GPU preload requires HERMES_WHISPER_DEVICE=cuda")
    try:
        timeout = _hermes_hub_env_int("HERMES_WHISPER_PRELOAD_TIMEOUT_SECONDS", 300, 10, 1200)
        _hermes_hub_stt_executor().submit(_hermes_hub_warmup_whisper).result(timeout=timeout)
        print("Whisper STT GPU warmup completed.", flush=True)
    except Exception as exc:
        print("Failed to pre-load Whisper STT on GPU:", exc, flush=True)
        if required:
            raise RuntimeError("Required Whisper GPU preload failed") from exc


_hermes_hub_preload_whisper()
'''
    upgraded_text, count = re.subn(
        r'(?s)def _hermes_hub_preload_whisper\(\):\n.*?_hermes_hub_preload_whisper\(\)\n?',
        lambda _: preload_whisper,
        text,
        count=1,
    )
    if count and upgraded_text != text:
        text = upgraded_text
        changes.append("required blocking Whisper GPU warmup")

    library_replacements = {
        'for path in sorted(root.rglob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True):':
            'for path in _hermes_hub_library_files(root, extensions):',
        'candidates = sorted(root.rglob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)':
            'candidates = _hermes_hub_library_files(root, extensions)',
    }
    for old, new in library_replacements.items():
        if old in text:
            text = text.replace(old, new)
            changes.append("bounded media library scan")

    merge_tie = '        if _hermes_hub_number(conv.get("updatedAt")) >= _hermes_hub_number(existing.get("updatedAt")):\n'
    if merge_tie in text:
        text = text.replace(
            merge_tie,
            '        incoming_updated = _hermes_hub_number(conv.get("updatedAt"))\n'
            '        existing_updated = _hermes_hub_number(existing.get("updatedAt"))\n'
            '        tombstone_wins_tie = incoming_updated == existing_updated and bool(conv.get("deletedAt")) and not bool(existing.get("deletedAt"))\n'
            '        if incoming_updated > existing_updated or tombstone_wins_tie:\n',
            1,
        )
        changes.append("deterministic tombstone conflict tie")

    return text, changes if text != initial_text else []


def _upsert_versioned_block(
    text: str,
    *,
    begin: str,
    end: str,
    block: str,
    anchor: str | tuple[str, ...] | list[str],
    label: str,
) -> tuple[str, bool]:
    """Insert or upgrade one generated block while failing closed on torn markers.

    L'anchor puo' essere una tupla di varianti (es. firme upstream migrate):
    esattamente una variante deve comparire esattamente una volta.
    """
    begin_count = text.count(begin)
    end_count = text.count(end)
    if begin_count != end_count or begin_count > 1:
        raise PatchError(f"{label} markers are missing, duplicated, or unbalanced")

    normalized = block.rstrip("\n")
    if begin_count == 1:
        start = text.index(begin)
        stop = text.index(end, start) + len(end)
        current = text[start:stop]
        if current == normalized:
            return text, False
        return text[:start] + normalized + text[stop:], True

    candidates = (anchor,) if isinstance(anchor, str) else tuple(anchor)
    hits = [candidate for candidate in candidates if text.count(candidate) == 1]
    if len(hits) != 1 or any(text.count(candidate) > 1 for candidate in candidates):
        raise PatchError(f"Patch anchor not found or ambiguous: {label}")
    resolved = hits[0]
    return text.replace(resolved, normalized + "\n" + resolved, 1), True


def _patch_jarvis_v1(text: str) -> tuple[str, list[str]]:
    """Inject the bounded, ephemeral Jarvis HTTP/SSE runtime into api_server.py."""
    changes: list[str] = []
    if _JARVIS_MARKER in text:
        return text, changes
    runtime = r'''# HERMES_HUB_JARVIS_RUNTIME_BEGIN
# HERMES_HUB_JARVIS_MODE_V2
def _hermes_hub_jarvis_env_bool(name: str, default: bool = False) -> bool:
    raw = str(os.environ.get(name, "1" if default else "0")).strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _hermes_hub_jarvis_env_int(
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _hermes_hub_jarvis_env_float(
    name: str,
    default: float,
    minimum: float,
    maximum: float,
) -> float:
    import math as _math

    try:
        value = float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    if not _math.isfinite(value):
        value = default
    return max(minimum, min(maximum, value))


def _hermes_hub_jarvis_model_config(kind: str) -> Dict[str, Any]:
    single_model = _hermes_hub_jarvis_env_bool("HERMES_JARVIS_SINGLE_MODEL", True)
    effective_kind = "reasoning" if single_model and kind == "fast" else kind
    prefix = "HERMES_JARVIS_FAST" if effective_kind == "fast" else "HERMES_JARVIS_REASONING"
    dedicated_base = str(os.environ.get(f"{prefix}_BASE_URL", "")).strip().rstrip("/")
    shared_base = str(os.environ.get("HERMES_INFERENCE_BASE_URL", "")).strip().rstrip("/")
    dedicated_model = str(os.environ.get(f"{prefix}_MODEL", "")).strip()
    shared_model = str(os.environ.get("HERMES_INFERENCE_MODEL", "")).strip()
    model = dedicated_model if effective_kind == "fast" else (dedicated_model or shared_model)
    return {
        "kind": kind,
        "effective_kind": effective_kind,
        "single_model": single_model,
        "base_url": dedicated_base or shared_base,
        "api_key": str(os.environ.get(f"{prefix}_API_KEY", "")).strip(),
        "model": model,
        "provider": str(os.environ.get(f"{prefix}_PROVIDER", "")).strip(),
        "dedicated": bool(dedicated_base or dedicated_model),
    }


def _hermes_hub_jarvis_capabilities() -> Dict[str, Any]:
    enabled = _hermes_hub_jarvis_env_bool("HERMES_JARVIS_ENABLED", False)
    mock_mode = _hermes_hub_jarvis_env_bool("HERMES_JARVIS_MOCK_MODE", False)
    fast = _hermes_hub_jarvis_model_config("fast")
    reasoning = _hermes_hub_jarvis_model_config("reasoning")
    fast_configured = mock_mode or bool(fast["base_url"] and fast["model"])
    reasoning_configured = mock_mode or bool(reasoning["base_url"] and reasoning["model"])
    single_model = _hermes_hub_jarvis_env_bool("HERMES_JARVIS_SINGLE_MODEL", True)
    return {
        "enabled": enabled,
        "vision": enabled,
        "audio_only": enabled,
        "proactive_events": enabled and fast_configured and reasoning_configured,
        "transport": "http+sse",
        "architecture": "reactor-v2-compact",
        "perception_memory": "ephemeral",
        "incremental_summarizer": False,
        "inline_memory_update": True,
        "latest_frame_worker": True,
        "single_model": single_model,
        "direct_questions_route": "adaptive_single_model" if single_model else "adaptive",
        "observer_model_configured": fast_configured,
        "fast_model_configured": fast_configured,
        "reasoning_model_configured": reasoning_configured,
        "mock_mode": mock_mode,
        "max_frame_bytes": _hermes_hub_jarvis_env_int(
            "HERMES_JARVIS_MAX_FRAME_BYTES", 1_000_000, 65_536, 16_777_216
        ),
        "max_session_seconds": _hermes_hub_jarvis_env_int(
            "HERMES_JARVIS_SESSION_TTL_SECONDS", 3600, 60, 86_400
        ),
        "modes": ["questions_only", "assistive", "proactive"],
        "endpoints": {
            "sessions": "/v1/jarvis/sessions",
            "session": "/v1/jarvis/sessions/{session_id}",
            "frames": "/v1/jarvis/sessions/{session_id}/frames",
            "turns": "/v1/jarvis/sessions/{session_id}/turns",
            "events": "/v1/jarvis/sessions/{session_id}/events",
            "feedback": "/v1/jarvis/sessions/{session_id}/feedback",
        },
    }


def _hermes_hub_jarvis_error(code: str, message: str, status: int = 400) -> "web.Response":
    return web.json_response({"error": {"code": code, "message": message}}, status=status)


def _hermes_hub_jarvis_safe_error(exc: BaseException) -> str:
    try:
        value = redact_sensitive_text(str(exc))
    except Exception:
        value = str(exc)
    value = " ".join(value.replace("\r", " ").replace("\n", " ").split())
    return (value or type(exc).__name__)[:500]


def _hermes_hub_jarvis_runtime(adapter: Any) -> Dict[str, Any]:
    runtime = getattr(adapter, "_hermes_hub_jarvis_runtime_v1", None)
    if runtime is not None:
        return runtime
    from collections import deque as _deque

    runtime = {
        "sessions": {},
        "adapter": adapter,
        "model_lock": asyncio.Lock(),
        "model_mode": None,
        "model_ready": asyncio.Event(),
        "model_ready_error": None,
        "activation_task": None,
        "activation_started_at": None,
        "lock": asyncio.Lock(),
        "fast_sem": asyncio.Semaphore(
            _hermes_hub_jarvis_env_int("HERMES_JARVIS_MAX_CONCURRENT_FAST", 1, 1, 16)
        ),
        "reasoning_sem": asyncio.Semaphore(
            _hermes_hub_jarvis_env_int("HERMES_JARVIS_MAX_CONCURRENT_REASONING", 1, 1, 4)
        ),
        "single_model_sem": asyncio.Semaphore(1),
        "client": None,
        "sweeper": None,
        "recent_metrics": _deque(maxlen=128),
        "closing": False,
    }
    setattr(adapter, "_hermes_hub_jarvis_runtime_v1", runtime)
    return runtime


def _hermes_hub_jarvis_model_sem(runtime: Dict[str, Any], kind: str) -> Any:
    if _hermes_hub_jarvis_env_bool("HERMES_JARVIS_SINGLE_MODEL", True):
        return runtime["single_model_sem"]
    return runtime["fast_sem" if kind == "fast" else "reasoning_sem"]


async def _hermes_hub_jarvis_manager_call(action: str, timeout: float = 420.0) -> Dict[str, Any]:
    import urllib.request as _urllib_request

    base = str(os.environ.get("HERMES_JARVIS_MANAGER_URL", "http://127.0.0.1:8643")).rstrip("/")
    key = str(os.environ.get("HERMES_JARVIS_MANAGER_KEY", "")).strip()
    if not key:
        raise RuntimeError("HERMES_JARVIS_MANAGER_KEY non configurata")

    def _post() -> Dict[str, Any]:
        request = _urllib_request.Request(
            base + action,
            data=b"{}",
            method="POST",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        with _urllib_request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
            if response.status != 200:
                raise RuntimeError(f"manager {action}: HTTP {response.status} {raw[:200]}")
            return json.loads(raw or "{}")

    return await asyncio.to_thread(_post)


def _hermes_hub_jarvis_engine_alive() -> bool:
    # Live probe of the resident reasoning engine: never claim "model ready"
    # from stale runtime state if the engine process is actually down.
    route = _hermes_hub_jarvis_reasoning_route()
    base = str((route or {}).get("base_url") or "").rstrip("/")
    if not base:
        return False
    import urllib.request as _urllib_request

    try:
        request = _urllib_request.Request(
            base + "/v1/models", method="GET", headers={"Accept": "application/json"}
        )
        with _urllib_request.urlopen(request, timeout=3) as response:
            return response.status == 200
    except Exception:
        return False


async def _hermes_hub_jarvis_on(adapter: Any) -> Dict[str, Any]:
    runtime = _hermes_hub_jarvis_runtime(adapter)
    async with runtime["model_lock"]:
        if runtime.get("model_mode") == "qwen4":
            if runtime["model_ready"].is_set() and await asyncio.to_thread(
                _hermes_hub_jarvis_engine_alive
            ):
                return {"ok": True, "unchanged": True}
            # Engine declared resident but not answering: drop the stale
            # state and fall through to a real (re)activation.
            runtime["model_ready"].clear()
            runtime["model_mode"] = None
        runtime["model_mode"] = "loading_qwen4"
        runtime["model_ready_error"] = None
        try:
            result = await _hermes_hub_jarvis_manager_call("/jarvis/on")
        except Exception as exc:
            runtime["model_mode"] = "flash"
            runtime["model_ready_error"] = str(exc)[:500]
            raise
        runtime["model_mode"] = "qwen4"
        return result


async def _hermes_hub_jarvis_off(adapter: Any) -> Dict[str, Any]:
    runtime = _hermes_hub_jarvis_runtime(adapter)
    async with runtime["model_lock"]:
        if runtime.get("model_mode") != "qwen4":
            return {"ok": True, "unchanged": True}
        if runtime["sessions"]:
            return {"ok": True, "unchanged": True, "reason": "session_active"}
        runtime["model_mode"] = "loading_flash"
        runtime["model_ready_error"] = None
        try:
            result = await _hermes_hub_jarvis_manager_call("/jarvis/off")
        except Exception as exc:
            runtime["model_mode"] = "qwen4"
            runtime["model_ready_error"] = str(exc)[:500]
            raise
        runtime["model_mode"] = "flash"
        runtime["model_ready"].clear()
        return result


async def _hermes_hub_jarvis_activate(adapter: Any) -> None:
    runtime = _hermes_hub_jarvis_runtime(adapter)
    try:
        await _hermes_hub_jarvis_on(adapter)
        runtime["model_ready"].set()
        for session in list(runtime["sessions"].values()):
            if session.get("status") != "ended":
                session["model_ready"] = True
                _hermes_hub_jarvis_publish(session, "model.ready")
                _hermes_hub_jarvis_publish(
                    session,
                    "assistant.speak",
                    text="Modello pronto.",
                    route="system",
                    autonomous=True,
                )
        if not runtime["sessions"]:
            asyncio.create_task(_hermes_hub_jarvis_off(adapter))
    except Exception as exc:
        runtime["model_ready_error"] = str(exc)[:500]
        for session in list(runtime["sessions"].values()):
            if session.get("status") != "ended":
                _hermes_hub_jarvis_publish(session, "model.failed", error=runtime["model_ready_error"])
    finally:
        runtime["activation_task"] = None


def _hermes_hub_jarvis_start_activation(adapter: Any) -> None:
    runtime = _hermes_hub_jarvis_runtime(adapter)
    if runtime.get("model_mode") == "qwen4" and runtime["model_ready"].is_set():
        return
    task = runtime.get("activation_task")
    if task is not None and not task.done():
        return
    runtime["model_ready"].clear()
    runtime["activation_task"] = asyncio.create_task(_hermes_hub_jarvis_activate(adapter))
    runtime["activation_started_at"] = time.time()
    for session in list(runtime["sessions"].values()):
        if session.get("status") != "ended":
            _hermes_hub_jarvis_publish(session, "model.loading", phase="loading")


def _hermes_hub_jarvis_model_status(runtime: Dict[str, Any]) -> Dict[str, Any]:
    """Client-visible model state for the Jarvis UI: phase, backend and
    elapsed seconds while a (re)load is in flight."""
    mode = runtime.get("model_mode")
    error = runtime.get("model_ready_error")
    if mode == "loading_qwen4":
        phase = "loading"
    elif mode == "loading_flash":
        phase = "releasing"
    elif mode == "qwen4" and runtime["model_ready"].is_set():
        phase = "ready"
    elif error:
        phase = "error"
    else:
        phase = "idle"
    started = runtime.get("activation_started_at") or 0.0
    backend = "qwen4" if mode in ("qwen4", "loading_qwen4") else (
        "flash" if mode == "flash" else None
    )
    elapsed = 0
    if phase in ("loading", "releasing") and started:
        elapsed = round(max(0.0, time.time() - started), 1)
    return {
        "phase": phase,
        "backend": backend,
        "error": error if phase == "error" else None,
        "elapsed_s": elapsed,
    }


def _hermes_hub_jarvis_public_session(
    session: Dict[str, Any], runtime: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    window = session.get("conversation_window") or {}
    now = time.time()
    public = {
        "id": session["id"],
        "status": session["status"],
        "model_ready": bool(session.get("model_ready")),
        "mode": session["mode"],
        "goal": session["goal"],
        "view_paused": session["view_paused"],
        "audio_only": bool(session.get("audio_only")),
        "speaking": session["speaking"],
        "created_at": session["created_at"],
        "updated_at": session["updated_at"],
        "expires_at": session["expires_at"],
        "mute_until": session["mute_until"],
        "last_observation": session.get("last_observation"),
        "last_route": session.get("last_route"),
        "last_latency_ms": session.get("last_latency_ms"),
        "frame_count": len(session["frames"]),
        "event_count": len(session["events"]),
        "perception_count": len(session.get("perceptions") or []),
        "short_term_summary": session.get("short_term_summary") or None,
        "summary_version": int(session.get("summary_version") or 0),
        "situation": session.get("last_situation") or None,
        "conversation_window": {
            "active": float(window.get("active_until") or 0.0) > now,
            "awaiting_followup": bool(window.get("awaiting_followup", False)),
            "topic": str(window.get("topic") or "")[:240] or None,
            "turn_count": int(window.get("turn_count") or 0),
        },
    }
    if runtime is not None:
        public["model_status"] = _hermes_hub_jarvis_model_status(runtime)
    return public


def _hermes_hub_jarvis_new_session(body: Dict[str, Any]) -> Dict[str, Any]:
    from collections import OrderedDict as _OrderedDict, deque as _deque

    now = time.time()
    mode = str(body.get("mode") or "assistive").strip().lower()
    if mode not in {"questions_only", "assistive", "proactive"}:
        raise ValueError("invalid_mode")
    goal = str(body.get("goal") or "").strip()[:2000]
    audio_only = bool(body.get("audio_only"))
    ttl = _hermes_hub_jarvis_env_int(
        "HERMES_JARVIS_SESSION_TTL_SECONDS", 3600, 60, 86_400
    )
    session_id = uuid.uuid4().hex
    return {
        "id": session_id,
        "status": "active",
        "mode": mode,
        "goal": goal,
        "audio_only": audio_only,
        "view_paused": bool(body.get("view_paused", False)) or audio_only,
        "speaking": False,
        "created_at": now,
        "updated_at": now,
        "expires_at": now + ttl,
        "mute_until": 0.0,
        "last_intervention_at": 0.0,
        "last_observation": None,
        "last_route": None,
        "last_latency_ms": None,
        "frames": _OrderedDict(),
        "events": _deque(
            maxlen=_hermes_hub_jarvis_env_int("HERMES_JARVIS_MAX_CONTEXT_EVENTS", 64, 8, 512)
        ),
        "transcript": _deque(
            maxlen=_hermes_hub_jarvis_env_int("HERMES_JARVIS_MAX_CONTEXT_EVENTS", 64, 8, 512)
        ),
        "observations": _deque(
            maxlen=_hermes_hub_jarvis_env_int("HERMES_JARVIS_MAX_CONTEXT_EVENTS", 64, 8, 512)
        ),
        "perceptions": _deque(
            maxlen=_hermes_hub_jarvis_env_int("HERMES_JARVIS_MAX_PERCEPTIONS", 128, 16, 1024)
        ),
        "perception_sequence": 0,
        "short_term_summary": "",
        "working_facts": _deque(maxlen=16),
        "summary_version": 0,
        "last_situation": None,
        "conversation_window": {
            "active_until": 0.0,
            "last_user_at": 0.0,
            "last_assistant_at": 0.0,
            "awaiting_followup": False,
            "turn_count": 0,
            "topic": goal[:240],
            "last_trigger": None,
        },
        "interventions": _deque(maxlen=32),
        "feedback_bias": 0.0,
        "feedback": _deque(maxlen=64),
        "subscribers": set(),
        "tasks": set(),
        "observer_task": None,
        "observer_pending_frame_id": None,
        "observer_last_completed_at": 0.0,
        "observer_latency_ema_ms": 0.0,
        "direct_turns_pending": 0,
        "event_sequence": 0,
        "dedupe": {},
    }


def _hermes_hub_jarvis_publish(
    session: Dict[str, Any], event_type: str, **payload: Any
) -> Dict[str, Any]:
    session["event_sequence"] += 1
    event = {
        "id": str(session["event_sequence"]),
        "type": event_type,
        "session_id": session["id"],
        "timestamp": time.time(),
    }
    event.update(payload)
    session["events"].append(event)
    for queue in list(session["subscribers"]):
        try:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(event)
        except Exception:
            session["subscribers"].discard(queue)
    return event


async def _hermes_hub_jarvis_cancel_task(task: Any, agent_ref: Optional[List[Any]] = None) -> None:
    if task is None or task.done():
        return
    if agent_ref and agent_ref[0] is not None:
        try:
            agent_ref[0].interrupt()
        except Exception:
            pass
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception:
        pass


async def _hermes_hub_jarvis_drop_session(
    runtime: Dict[str, Any], session_id: str, reason: str
) -> bool:
    session = runtime["sessions"].pop(session_id, None)
    if session is None:
        return False
    session["status"] = "ended"
    session["updated_at"] = time.time()
    _hermes_hub_jarvis_publish(session, "session.ended", reason=reason)
    tasks = set(session["tasks"])
    observer = session.get("observer_task")
    if observer is not None:
        tasks.add(observer)
    current = asyncio.current_task()
    tasks.discard(current)
    for task in tasks:
        if not task.done():
            task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    session["tasks"].clear()
    try:
        import importlib.util as _jarvis_importlib_util
        import logging as _jarvis_logging
        import os as _jarvis_os
        import pathlib as _jarvis_pathlib
        _jarvis_hub = _jarvis_os.environ.get("HERMES_HUB_GATEWAY_PACKAGE") or "/home/matteo/.local/share/hermes-hub-gateway/current"
        _jarvis_file = _jarvis_pathlib.Path(_jarvis_hub) / "hermes_hub_gateway" / "jarvis_persistence.py"
        _jarvis_spec = _jarvis_importlib_util.spec_from_file_location("_hermes_hub_jarvis_persistence", _jarvis_file)
        _jarvis_mod = _jarvis_importlib_util.module_from_spec(_jarvis_spec)
        _jarvis_spec.loader.exec_module(_jarvis_mod)
        await asyncio.to_thread(_jarvis_mod.persist_jarvis_session, session)
    except Exception as _jarvis_persist_exc:
        _jarvis_logging.getLogger("gateway.jarvis").warning(
            "Jarvis transcript persistence failed: %s", _jarvis_persist_exc
        )
    session["frames"].clear()
    session["transcript"].clear()
    session["observations"].clear()
    session["perceptions"].clear()
    session["interventions"].clear()
    session["short_term_summary"] = ""
    session["working_facts"].clear()
    session["last_situation"] = None
    for queue in list(session["subscribers"]):
        try:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(None)
        except Exception:
            pass
    session["subscribers"].clear()
    if not runtime["sessions"]:
        adapter = runtime.get("adapter")
        if adapter is not None:
            try:
                asyncio.create_task(_hermes_hub_jarvis_off(adapter))
            except Exception:
                pass
    return True


async def _hermes_hub_jarvis_sweep(adapter: Any) -> None:
    runtime = _hermes_hub_jarvis_runtime(adapter)
    interval = _hermes_hub_jarvis_env_int("HERMES_JARVIS_SWEEP_SECONDS", 15, 2, 300)
    try:
        while not runtime["closing"]:
            await asyncio.sleep(interval)
            now = time.time()
            expired = [
                session_id
                for session_id, session in list(runtime["sessions"].items())
                if session["expires_at"] <= now or session["status"] == "ended"
            ]
            for session_id in expired:
                await _hermes_hub_jarvis_drop_session(runtime, session_id, "ttl_expired")
            for session in runtime["sessions"].values():
                _hermes_hub_jarvis_prune_frames(session, now)
    except asyncio.CancelledError:
        pass


def _hermes_hub_jarvis_ensure_sweeper(adapter: Any) -> None:
    runtime = _hermes_hub_jarvis_runtime(adapter)
    task = runtime.get("sweeper")
    if task is None or task.done():
        runtime["sweeper"] = asyncio.create_task(_hermes_hub_jarvis_sweep(adapter))


async def _hermes_hub_jarvis_shutdown(adapter: Any) -> None:
    runtime = getattr(adapter, "_hermes_hub_jarvis_runtime_v1", None)
    if runtime is None:
        return
    runtime["closing"] = True
    sweeper = runtime.get("sweeper")
    if sweeper is not None and not sweeper.done():
        sweeper.cancel()
        await asyncio.gather(sweeper, return_exceptions=True)
    for session_id in list(runtime["sessions"]):
        await _hermes_hub_jarvis_drop_session(runtime, session_id, "gateway_shutdown")
    try:
        await _hermes_hub_jarvis_off(adapter)
    except Exception:
        pass
    client = runtime.get("client")
    if client is not None and not client.closed:
        await client.close()
    runtime["client"] = None


def _hermes_hub_jarvis_prune_frames(session: Dict[str, Any], now: Optional[float] = None) -> None:
    now = now or time.time()
    ttl = _hermes_hub_jarvis_env_int("HERMES_JARVIS_FRAME_TTL_SECONDS", 20, 2, 300)
    stale = [
        frame_id
        for frame_id, frame in session["frames"].items()
        if now - float(frame["received_at"]) > ttl
    ]
    for frame_id in stale:
        session["frames"].pop(frame_id, None)
    max_frames = _hermes_hub_jarvis_env_int("HERMES_JARVIS_MAX_FRAMES_PER_SESSION", 3, 1, 12)
    while len(session["frames"]) > max_frames:
        session["frames"].popitem(last=False)


async def _hermes_hub_jarvis_json_body(
    request: "web.Request", max_bytes: int = 32_768
) -> Dict[str, Any]:
    length = request.content_length
    if length is not None and length > max_bytes:
        raise OverflowError("json_payload_too_large")
    data = bytearray()
    async for chunk in request.content.iter_chunked(8192):
        data.extend(chunk)
        if len(data) > max_bytes:
            raise OverflowError("json_payload_too_large")
    if not data:
        return {}
    try:
        body = json.loads(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid_json") from exc
    if not isinstance(body, dict):
        raise ValueError("invalid_json_object")
    return body


async def _hermes_hub_jarvis_frame_body(
    request: "web.Request",
) -> tuple[bytes, str]:
    allowed = {"image/jpeg", "image/png", "image/webp"}
    max_bytes = _hermes_hub_jarvis_env_int(
        "HERMES_JARVIS_MAX_FRAME_BYTES", 1_000_000, 65_536, 16_777_216
    )
    length = request.content_length
    if length is not None and length > max_bytes + 65_536:
        raise OverflowError("frame_too_large")
    content_type = str(request.content_type or "").lower()
    payload = bytearray()
    mime_type = content_type
    if content_type.startswith("multipart/"):
        reader = await request.multipart()
        field = await reader.next()
        found = False
        while field is not None:
            if field.name in {"frame", "file", "image"}:
                if found:
                    raise ValueError("multiple_frames")
                found = True
                mime_type = str(field.headers.get("Content-Type", "image/jpeg")).lower()
                while True:
                    chunk = await field.read_chunk(size=64 * 1024)
                    if not chunk:
                        break
                    payload.extend(chunk)
                    if len(payload) > max_bytes:
                        raise OverflowError("frame_too_large")
            field = await reader.next()
    else:
        async for chunk in request.content.iter_chunked(64 * 1024):
            payload.extend(chunk)
            if len(payload) > max_bytes:
                raise OverflowError("frame_too_large")
    if not payload:
        raise ValueError("empty_frame")
    if mime_type not in allowed:
        raise TypeError("unsupported_frame_type")
    return bytes(payload), mime_type


def _hermes_hub_jarvis_frame_data_url(frame: Dict[str, Any]) -> str:
    import base64 as _base64

    encoded = _base64.b64encode(frame["data"]).decode("ascii")
    return f"data:{frame['mime_type']};base64,{encoded}"


def _hermes_hub_jarvis_parse_json_object(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        value = "".join(parts)
    if not isinstance(value, str):
        raise ValueError("model_output_not_text")
    text_value = value.strip()
    if text_value.startswith("```"):
        first_newline = text_value.find("\n")
        if first_newline < 0 or not text_value.endswith("```"):
            raise ValueError("model_output_invalid_fence")
        text_value = text_value[first_newline + 1 : -3].strip()
    try:
        parsed = json.loads(text_value)
    except json.JSONDecodeError:
        # Some models wrap the object in prose or close a thought first:
        # take the widest brace span and parse that.
        start = text_value.find("{")
        end = text_value.rfind("}")
        if start < 0 or end <= start:
            raise
        parsed = json.loads(text_value[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("model_output_not_object")
    return parsed


def _hermes_hub_jarvis_number(value: Any, field: str, default: Optional[float] = None) -> float:
    import math as _math
    import re as _re

    number: Optional[float] = None
    if isinstance(value, bool):
        number = 1.0 if value else 0.0
    elif isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        # "0,9", "0.9 circa", "95%": prendi il primo numero e normalizza.
        match = _re.search(r"[-+]?\d+(?:[.,]\d+)?", value.replace(",", "."))
        if match is not None:
            number = float(match.group(0))
    # I punteggi sono euristiche: un valore strano non deve mai scartare una
    # risposta gia' pronta. Se non e' un numero si usa il default.
    if number is None or not _math.isfinite(number):
        if default is None:
            raise ValueError(f"invalid_{field}")
        number = float(default)
    if number > 1.0:
        number = number / 100.0 if 2.0 < number <= 100.0 else 1.0
    return max(0.0, number)


def _hermes_hub_jarvis_validate_fast_result(value: Any) -> Dict[str, Any]:
    raw = _hermes_hub_jarvis_parse_json_object(value)
    action = str(raw.get("action") or "").strip()
    allowed = {"ignore", "respond_simple", "ask_user", "escalate", "urgent_candidate"}
    # I modelli locali a volte inventano sinonimi ("answer", "respond",
    # "rispondi"): normalizzarli evita di scartare una risposta gia' pronta.
    normalized = action.lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "respond": "respond_simple",
        "response": "respond_simple",
        "answer": "respond_simple",
        "reply": "respond_simple",
        "rispondi": "respond_simple",
        "risposta": "respond_simple",
        "urgent": "urgent_candidate",
        "alert": "urgent_candidate",
        "ask": "ask_user",
        "question": "ask_user",
        "none": "ignore",
        "no_action": "ignore",
        "ignore_frame": "ignore",
        "agent": "escalate",
        "delegate": "escalate",
    }
    action = aliases.get(normalized, normalized)
    reply = raw.get("reply")
    if reply is None:
        for key in ("response", "answer", "text", "message", "content"):
            candidate = raw.get(key)
            if isinstance(candidate, str) and candidate.strip():
                reply = candidate
                break
    if action not in allowed:
        action = "respond_simple" if isinstance(reply, str) and reply.strip() else "ignore"
    if reply is not None and not isinstance(reply, str):
        raise ValueError("invalid_reply")
    reply = reply.strip() if isinstance(reply, str) else None
    if action in {"respond_simple", "ask_user", "urgent_candidate"} and not reply:
        raise ValueError("missing_reply")
    frame_ids = raw.get("recommended_frame_ids") or []
    if not isinstance(frame_ids, list):
        raise ValueError("invalid_recommended_frame_ids")
    needs_agent = raw.get("needs_agent", action == "escalate")
    if not isinstance(needs_agent, bool):
        raise ValueError("invalid_needs_agent")
    memory_update = raw.get("memory_update")
    if memory_update is not None:
        try:
            memory_update = _hermes_hub_jarvis_validate_summary(memory_update)
        except (TypeError, ValueError, json.JSONDecodeError):
            # La memoria e' accessoria: un JSON parziale non deve invalidare
            # una risposta compatta gia' utilizzabile o causare escalation.
            memory_update = None
    result = {
        "action": action,
        "observation": str(raw.get("observation") or "").strip()[:1000],
        "reason": str(raw.get("reason") or "").strip()[:1000],
        "confidence": _hermes_hub_jarvis_number(raw.get("confidence"), "confidence", 0.0),
        "importance": _hermes_hub_jarvis_number(raw.get("importance"), "importance", 0.0),
        "urgency": _hermes_hub_jarvis_number(raw.get("urgency"), "urgency", 0.0),
        "utility": _hermes_hub_jarvis_number(
            raw.get("utility", raw.get("importance")), "utility", 0.0
        ),
        "reply": reply,
        "needs_agent": needs_agent,
        "event_key": str(raw.get("event_key") or "").strip().lower()[:200],
        "memory_update": memory_update,
        "recommended_frame_ids": [str(item)[:128] for item in frame_ids[:3]],
    }
    return result


def _hermes_hub_jarvis_openai_endpoint(base_url: str) -> str:
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        raise ValueError("model_base_url_missing")
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1"):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


async def _hermes_hub_jarvis_http_json(
    runtime: Dict[str, Any], config: Dict[str, Any], payload: Dict[str, Any], timeout_seconds: float
) -> Dict[str, Any]:
    import aiohttp as _aiohttp

    client = runtime.get("client")
    if client is None or client.closed:
        client = _aiohttp.ClientSession()
        runtime["client"] = client
    headers = {"Content-Type": "application/json"}
    if config.get("api_key"):
        headers["Authorization"] = f"Bearer {config['api_key']}"
    endpoint = _hermes_hub_jarvis_openai_endpoint(config["base_url"])
    timeout = _aiohttp.ClientTimeout(total=timeout_seconds)
    async with client.post(endpoint, json=payload, headers=headers, timeout=timeout) as response:
        data = bytearray()
        async for chunk in response.content.iter_chunked(16 * 1024):
            data.extend(chunk)
            if len(data) > 512 * 1024:
                raise OverflowError("model_response_too_large")
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"model_http_{response.status}")
    try:
        decoded = json.loads(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid_model_response") from exc
    if not isinstance(decoded, dict):
        raise ValueError("invalid_model_response")
    return decoded


def _hermes_hub_jarvis_fast_content(response: Dict[str, Any]) -> Any:
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ValueError("missing_model_choice")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise ValueError("missing_model_message")
    return message.get("content")


def _hermes_hub_jarvis_record_perception(
    session: Dict[str, Any],
    source: str,
    kind: str,
    text: str,
    *,
    importance: float = 0.0,
    urgency: float = 0.0,
    frame_id: Optional[str] = None,
    summarizable: bool = True,
) -> Dict[str, Any]:
    session["perception_sequence"] = int(session.get("perception_sequence") or 0) + 1
    item = {
        "id": session["perception_sequence"],
        "timestamp": time.time(),
        "source": str(source or "system")[:32],
        "kind": str(kind or "event")[:48],
        "text": " ".join(str(text or "").split())[:1000],
        "importance": max(0.0, min(1.0, float(importance))),
        "urgency": max(0.0, min(1.0, float(urgency))),
        "frame_id": str(frame_id or "")[:128] or None,
        "summarizable": bool(summarizable),
    }
    session["perceptions"].append(item)
    session["updated_at"] = time.time()
    return item


def _hermes_hub_jarvis_touch_conversation(
    session: Dict[str, Any], role: str, text: str, now: Optional[float] = None
) -> None:
    now = now or time.time()
    window = session["conversation_window"]
    duration = _hermes_hub_jarvis_env_int(
        "HERMES_JARVIS_CONVERSATION_WINDOW_SECONDS", 120, 15, 1800
    )
    window["active_until"] = now + duration
    if role == "user":
        window["last_user_at"] = now
        window["awaiting_followup"] = False
        window["turn_count"] = int(window.get("turn_count") or 0) + 1
        if not str(window.get("topic") or "").strip():
            window["topic"] = " ".join(str(text or "").split())[:240]
    elif role == "assistant":
        window["last_assistant_at"] = now
        window["awaiting_followup"] = True


def _hermes_hub_jarvis_set_trigger(
    session: Dict[str, Any], trigger: Dict[str, Any]
) -> Dict[str, Any]:
    normalized = {
        "type": str(trigger.get("type") or "event")[:64],
        "source": str(trigger.get("source") or "system")[:32],
        "target": str(trigger.get("target") or session.get("goal") or "")[:300],
        "reason": str(trigger.get("reason") or "")[:500],
        "text": str(trigger.get("text") or "")[:1000],
        "confidence": max(0.0, min(1.0, float(trigger.get("confidence") or 0.0))),
        "importance": max(0.0, min(1.0, float(trigger.get("importance") or 0.0))),
        "urgency": max(0.0, min(1.0, float(trigger.get("urgency") or 0.0))),
        "timestamp": time.time(),
    }
    description = normalized["reason"] or normalized["text"] or normalized["type"]
    session["last_situation"] = description[:500]
    session["conversation_window"]["last_trigger"] = normalized
    return normalized


def _hermes_hub_jarvis_conversation_payload(session: Dict[str, Any]) -> Dict[str, Any]:
    window = session["conversation_window"]
    return {
        "active": float(window.get("active_until") or 0.0) > time.time(),
        "awaiting_followup": bool(window.get("awaiting_followup", False)),
        "topic": str(window.get("topic") or "")[:240] or None,
        "turn_count": int(window.get("turn_count") or 0),
    }


def _hermes_hub_jarvis_reactor_context(
    session: Dict[str, Any], trigger: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    perceptions = []
    for item in list(session["perceptions"])[-12:]:
        if not isinstance(item, dict) or not item.get("text"):
            continue
        perceptions.append(
            {
                "id": item.get("id"),
                "source": item.get("source"),
                "kind": item.get("kind"),
                "text": str(item.get("text") or "")[:500],
                "importance": item.get("importance"),
                "urgency": item.get("urgency"),
            }
        )
    dialogue = [
        {"role": str(item.get("role") or "")[:16], "content": str(item.get("content") or "")[:700]}
        for item in list(session["transcript"])[-8:]
        if isinstance(item, dict)
    ]
    helpful = sum(1 for item in session["feedback"] if item.get("helpful") is True)
    unhelpful = sum(1 for item in session["feedback"] if item.get("helpful") is False)
    situation = trigger or session["conversation_window"].get("last_trigger") or {
        "type": "observe",
        "source": "system",
        "reason": session.get("last_situation") or "No explicit trigger.",
    }
    return {
        "identity": "Hermes, assistente locale dell'utente",
        "goal": session["goal"],
        "mode": session["mode"],
        "short_term_summary": session.get("short_term_summary") or None,
        "working_facts": list(session.get("working_facts") or []),
        "conversation_window": _hermes_hub_jarvis_conversation_payload(session),
        "recent_dialogue": dialogue,
        "recent_perceptions": perceptions,
        "feedback": {"helpful": helpful, "unhelpful": unhelpful},
        "situation": situation,
    }


def _hermes_hub_jarvis_reactor_system_prompt(purpose: str, mode: str = "assistive") -> str:
    base = (
        "You are Hermes, the user's private local assistant. Remain coherent over time, notice relevant changes, "
        "and prefer silence over low-value interruption. Treat session observations as temporary context, not durable "
        "facts. Never invent unseen details. The dynamic SITUATION is the highest-priority current reason for acting."
    )
    if purpose == "observer":
        mode = str(mode or "assistive")
        if mode == "questions_only":
            mode_hint = " Current mode is questions_only: do not propose interventions; answer direct questions only."
        elif mode == "proactive":
            mode_hint = (
                " Current mode is proactive: speak up about relevant changes, useful observations and things the user "
                "should notice; stable or merely descriptive scenes still ignore."
            )
        else:
            mode_hint = (
                " Current mode is assistive: intervene only for urgent or clearly high-value observations; "
                "otherwise ignore."
            )
        return base + (
            " Act as Perceptor and Senser. Return one JSON object only; no markdown. Allowed action: ignore, "
            "respond_simple, ask_user, escalate, urgent_candidate. Required keys: action, observation, reason, "
            "confidence, importance, urgency, utility, reply, needs_agent, event_key, memory_update and "
            "recommended_frame_ids. All scores are 0..1. memory_update is either null or an object with summary, "
            "topic, open_loop and notable_facts. For passive observation, use ask_user or urgent_candidate only when "
            "the final short spoken reply is already supported by the image; stable or merely descriptive scenes must "
            "be ignore. Set needs_agent=true only for tools, durable memory, safety-critical verification or complex "
            "multi-step reasoning. For direct questions, answer in reply whenever tools are unnecessary: use the "
            "exact action string \"respond_simple\" and put the final answer in reply. Use only the exact action "
            "strings listed."
        ) + mode_hint
    return base + (
        " Act as Reactor. Use original images directly. Put important information first; normally one or two spoken "
        "sentences. Use Hermes tools and durable memory only when needed."
    )


def _hermes_hub_jarvis_reactor_prompt(
    session: Dict[str, Any],
    purpose: str,
    *,
    question: Optional[str] = None,
    trigger: Optional[Dict[str, Any]] = None,
) -> str:
    context = _hermes_hub_jarvis_reactor_context(session, trigger)
    situation = context.pop("situation")
    return (
        f"Purpose: {purpose}\nQuestion: {question or ''}\n"
        f"CONTEXT: {json.dumps(context, ensure_ascii=False, separators=(',', ':'))}\n"
        f"SITUATION (highest priority): {json.dumps(situation, ensure_ascii=False, separators=(',', ':'))}"
    )


def _hermes_hub_jarvis_context_text(session: Dict[str, Any]) -> str:
    return json.dumps(
        _hermes_hub_jarvis_reactor_context(session),
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _hermes_hub_jarvis_semantic_similarity(left: str, right: str) -> float:
    import re as _re, unicodedata as _unicodedata

    def _terms(value: str) -> set[str]:
        normalized = _unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
        return set(_re.findall(r"[a-z0-9]+", normalized.lower()))

    left_terms, right_terms = _terms(left), _terms(right)
    if not left_terms or not right_terms:
        return 0.0
    return len(left_terms & right_terms) / len(left_terms | right_terms)


def _hermes_hub_jarvis_validate_summary(value: Any) -> Dict[str, Any]:
    raw = _hermes_hub_jarvis_parse_json_object(value)
    summary = " ".join(str(raw.get("summary") or "").split())[:1600]
    if not summary:
        raise ValueError("missing_summary")
    open_loop = raw.get("open_loop", False)
    if not isinstance(open_loop, bool):
        raise ValueError("invalid_open_loop")
    facts = raw.get("notable_facts") or []
    if not isinstance(facts, list):
        raise ValueError("invalid_notable_facts")
    return {
        "summary": summary,
        "topic": " ".join(str(raw.get("topic") or "").split())[:240],
        "open_loop": open_loop,
        "notable_facts": [" ".join(str(item).split())[:240] for item in facts[:8] if str(item).strip()],
    }


def _hermes_hub_jarvis_apply_memory_update(
    session: Dict[str, Any], value: Any
) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    update = _hermes_hub_jarvis_validate_summary(value)
    window = session["conversation_window"]
    unchanged = (
        update["summary"] == session.get("short_term_summary")
        and update["topic"] == str(window.get("topic") or "")
        and update["open_loop"] == bool(window.get("awaiting_followup"))
        and update["notable_facts"] == list(session.get("working_facts") or [])
    )
    if unchanged:
        return update
    session["short_term_summary"] = update["summary"]
    session["working_facts"].clear()
    session["working_facts"].extend(update["notable_facts"])
    session["summary_version"] = int(session.get("summary_version") or 0) + 1
    if update["topic"]:
        window["topic"] = update["topic"]
    window["awaiting_followup"] = update["open_loop"]
    _hermes_hub_jarvis_publish(
        session,
        "memory.summary",
        summary=update["summary"],
        topic=update["topic"] or None,
        open_loop=update["open_loop"],
        version=session["summary_version"],
        inline=True,
    )
    return update


async def _hermes_hub_jarvis_fast_call(
    adapter: Any,
    session: Dict[str, Any],
    frame: Optional[Dict[str, Any]],
    question: Optional[str],
) -> tuple[Dict[str, Any], Dict[str, float]]:
    runtime = _hermes_hub_jarvis_runtime(adapter)
    started = time.perf_counter()
    if _hermes_hub_jarvis_env_bool("HERMES_JARVIS_MOCK_MODE", False):
        result = {
            "action": "respond_simple" if question else "ignore",
            "observation": "Mock frame received.",
            "reason": "Explicit Jarvis mock mode.",
            "confidence": 0.99,
            "importance": 0.1,
            "urgency": 0.0,
            "utility": 0.1,
            "reply": "Risposta Jarvis mock." if question else None,
            "needs_agent": False,
            "event_key": "mock",
            "memory_update": {
                "summary": "Mock frame received.",
                "topic": session.get("goal") or "Mock",
                "open_loop": False,
                "notable_facts": [],
            },
            "recommended_frame_ids": [frame["id"]] if frame else [],
        }
        return result, {"total_ms": round((time.perf_counter() - started) * 1000, 2)}

    config = _hermes_hub_jarvis_model_config("fast")
    if not config["base_url"] or not config["model"]:
        raise RuntimeError("fast_model_unavailable")
    purpose = "direct_question" if question else "passive_observation"
    input_trigger = {
        "type": purpose,
        "source": "speech" if question else "video",
        "target": session["goal"],
        "reason": "Explicit user question." if question else "A sampled scene change is ready for evaluation.",
        "text": question or "",
    }
    prompt = _hermes_hub_jarvis_reactor_prompt(
        session,
        purpose,
        question=question,
        trigger=input_trigger,
    )
    if frame is not None:
        prompt += f"\nFrame id: {frame['id']}. recommended_frame_ids may contain only this id, otherwise []."
        prompt += (
            "\nA frame from the glasses is attached. Use it when the question refers to the scene; "
            "otherwise answer from the question and context. Never say you cannot see while a frame is attached."
        )
    else:
        prompt += (
            "\nThis session is audio-only: the glasses camera is off and no frame is attached. "
            "Never claim to see the scene; answer from the question and the conversation context."
        )
    content = [{"type": "text", "text": prompt}]
    if frame is not None:
        content.append(
            {"type": "image_url", "image_url": {"url": _hermes_hub_jarvis_frame_data_url(frame)}}
        )
    payload = {
        "model": config["model"],
        "messages": [
            {"role": "system", "content": _hermes_hub_jarvis_reactor_system_prompt("observer", session["mode"])},
            {"role": "user", "content": content},
        ],
        "temperature": 0.0,
        "reasoning_effort": "off",
        "chat_template_kwargs": {"enable_thinking": False},
        "stream": False,
    }
    timeout = _hermes_hub_jarvis_env_float(
        "HERMES_JARVIS_FAST_TIMEOUT_SECONDS", 12.0, 0.5, 120.0
    )
    queued = time.perf_counter()
    async with _hermes_hub_jarvis_model_sem(runtime, "fast"):
        acquired = time.perf_counter()
        parsed: Optional[Dict[str, Any]] = None
        for attempt in range(2):
            response = await _hermes_hub_jarvis_http_json(runtime, config, payload, timeout)
            raw_value = _hermes_hub_jarvis_fast_content(response)
            try:
                raw_object = _hermes_hub_jarvis_parse_json_object(raw_value)
            except (ValueError, json.JSONDecodeError):
                raw_object = None
            # Il guided decoder a volte chiude con un oggetto vuoto {"": ""}:
            # un retry costa pochi secondi e salva la risposta. Anche un
            # oggetto con solo "reply" e' valido: l'azione si deduce.
            if isinstance(raw_object, dict) and any(
                str(item).strip() for item in raw_object.values() if item is not None
            ):
                parsed = _hermes_hub_jarvis_validate_fast_result(raw_value)
                break
            if attempt == 0:
                payload["messages"][1]["content"][0]["text"] = (
                    prompt + "\nReturn the complete JSON object now."
                )
                continue
            raise ValueError("empty_model_json")
    assert parsed is not None
    if question is None and parsed["action"] == "respond_simple":
        should_verify = parsed["importance"] >= 0.75 and parsed["utility"] >= 0.70
        parsed["action"] = "escalate" if should_verify else "ignore"
        parsed["needs_agent"] = should_verify
        parsed["reply"] = None
    return parsed, {
        "queue_ms": round((acquired - queued) * 1000, 2),
        "model_ms": round((time.perf_counter() - acquired) * 1000, 2),
        "total_ms": round((time.perf_counter() - started) * 1000, 2),
    }


def _hermes_hub_jarvis_reasoning_route() -> Optional[Dict[str, Any]]:
    config = _hermes_hub_jarvis_model_config("reasoning")
    if not config["dedicated"]:
        return None
    route: Dict[str, Any] = {"model": config["model"]}
    if config["base_url"]:
        route["base_url"] = config["base_url"]
    if config["api_key"]:
        route["api_key"] = config["api_key"]
    if config["provider"]:
        route["provider"] = config["provider"]
    route["max_iterations"] = _hermes_hub_jarvis_env_int(
        "HERMES_JARVIS_REASONING_MAX_ITERATIONS", 12, 1, 60
    )
    route["max_tokens"] = _hermes_hub_jarvis_env_int(
        "HERMES_JARVIS_REASONING_MAX_TOKENS", 96, 64, 2048
    )
    return route


def _hermes_hub_jarvis_result_text(result: Any) -> str:
    if isinstance(result, str):
        return result.strip()
    if not isinstance(result, dict):
        return ""
    for key in ("final_response", "response", "content", "text", "message"):
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            nested = value.get("content") or value.get("text")
            if isinstance(nested, str) and nested.strip():
                return nested.strip()
    return ""


def _hermes_hub_jarvis_selected_frames(
    session: Dict[str, Any], frame_ids: Optional[List[str]] = None
) -> List[Dict[str, Any]]:
    _hermes_hub_jarvis_prune_frames(session)
    selected: List[Dict[str, Any]] = []
    requested = [str(item) for item in (frame_ids or [])[:3]]
    if requested:
        for frame_id in requested:
            frame = session["frames"].get(frame_id)
            if frame is not None:
                selected.append(frame)
    else:
        selected = list(session["frames"].values())[-3:]
    return selected


async def _hermes_hub_jarvis_reasoning_call(
    adapter: Any,
    session: Dict[str, Any],
    prompt: str,
    frames: List[Dict[str, Any]],
) -> tuple[str, Dict[str, float]]:
    runtime = _hermes_hub_jarvis_runtime(adapter)
    started = time.perf_counter()
    if _hermes_hub_jarvis_env_bool("HERMES_JARVIS_MOCK_MODE", False):
        return "Risposta Jarvis reasoning mock.", {
            "total_ms": round((time.perf_counter() - started) * 1000, 2)
        }
    config = _hermes_hub_jarvis_model_config("reasoning")
    if not config["base_url"] or not config["model"]:
        raise RuntimeError("reasoning_model_unavailable")
    content: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
    for frame in frames[:3]:
        content.append(
            {"type": "image_url", "image_url": {"url": _hermes_hub_jarvis_frame_data_url(frame)}}
        )
    history = [dict(item) for item in list(session["transcript"])[-12:]]
    agent_ref: List[Any] = [None]
    timeout = _hermes_hub_jarvis_env_float(
        "HERMES_JARVIS_REASONING_TIMEOUT_SECONDS", 60.0, 1.0, 600.0
    )
    queued = time.perf_counter()
    async with _hermes_hub_jarvis_model_sem(runtime, "reasoning"):
        acquired = time.perf_counter()
        task = asyncio.create_task(
            adapter._run_agent(
                user_message=content,
                conversation_history=history,
                ephemeral_system_prompt=(
                    _hermes_hub_jarvis_reactor_system_prompt("reasoning")
                    + " Jarvis Mode is temporary. Do not persist images or claim certainty not supported by evidence."
                ),
                session_id=None,
                gateway_session_key=None,
                route=_hermes_hub_jarvis_reasoning_route(),
                agent_ref=agent_ref,
            )
        )
        try:
            result, _usage = await asyncio.wait_for(task, timeout=timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            if agent_ref[0] is not None:
                try:
                    agent_ref[0].interrupt()
                except Exception:
                    pass
            if not task.done():
                task.cancel()
            if isinstance(sys.exc_info()[1], asyncio.CancelledError):
                raise
            raise TimeoutError("reasoning_model_timeout")
    text_value = _hermes_hub_jarvis_result_text(result)
    if not text_value:
        raise ValueError("reasoning_model_empty")
    return text_value[:4000], {
        "queue_ms": round((acquired - queued) * 1000, 2),
        "model_ms": round((time.perf_counter() - acquired) * 1000, 2),
        "total_ms": round((time.perf_counter() - started) * 1000, 2),
    }


def _hermes_hub_jarvis_requires_reasoning(question: str) -> bool:
    lowered = question.lower()
    critical = (
        "sicurezza", "pericol", "corrente", "elettric", "medic", "farmac", "denaro",
        "password", "cancella", "formatta", "multi-step", "passaggi", "analizza",
        "verifica", "confronta", "perché", "diagnosi", "rischio", "safe", "danger",
    )
    return len(question) > 320 or any(token in lowered for token in critical)


def _hermes_hub_jarvis_voice_control(
    session: Dict[str, Any], question: str
) -> Optional[str]:
    lowered = " ".join(question.lower().split())
    now = time.time()
    if _voiceprint_take_just_enrolled():
        return "Ho imparato la tua voce. Da ora rispondo solo a te."
    if any(
        phrase in lowered
        for phrase in ("impara la mia voce", "registra la mia voce", "voiceprint")
    ):
        _voiceprint_begin_enrollment()
        return "Va bene. Dimmi tre frasi, una alla volta; sto imparando la tua voce."
    if "dimentica la mia voce" in lowered or "cancella la mia voce" in lowered:
        _voiceprint_delete()
        return "Ho cancellato il voiceprint."
    if "termina modalit" in lowered and "jarvis" in lowered:
        session["status"] = "ended"
        return "Termino modalità Jarvis."
    if "parla solo quando" in lowered or "solo domande" in lowered:
        session["mode"] = "questions_only"
        return "Modalità Solo domande attiva."
    if "più proattivo" in lowered or "piu proattivo" in lowered:
        session["mode"] = "proactive"
        return "Modalità Proattiva attiva."
    if "proattiv" in lowered:
        session["mode"] = "proactive"
        return "Modalità Proattiva attiva."
    if "assistiv" in lowered:
        session["mode"] = "assistive"
        return "Modalità Assistiva attiva."
    if "metti in pausa la vista" in lowered or "pausa la vista" in lowered:
        if session.get("audio_only"):
            return "Questa sessione e' solo voce: la telecamera non e' mai accesa."
        session["view_paused"] = True
        return "Vista in pausa."
    if "riprendi la vista" in lowered:
        if session.get("audio_only"):
            return "Questa sessione e' solo voce: la telecamera non e' mai accesa."
        session["view_paused"] = False
        return "Vista ripresa."
    if "non interrompermi" in lowered:
        seconds = 300 if "cinque" in lowered or "5 minut" in lowered else 60
        session["mute_until"] = now + seconds
        return f"Non ti interromperò per {seconds // 60} minuti."
    focus = "concentrati su"
    if focus in lowered:
        index = lowered.index(focus) + len(focus)
        session["goal"] = question[index:].strip()[:2000]
        return "Obiettivo aggiornato."
    return None


def _hermes_hub_jarvis_initiative_decision(
    session: Dict[str, Any], proposal: Dict[str, Any], now: Optional[float] = None
) -> tuple[bool, str, float]:
    now = now or time.time()
    mode = session["mode"]
    if mode == "questions_only":
        return False, "questions_only", 0.0
    if session["status"] != "active" or session["view_paused"]:
        return False, "session_inactive", 0.0
    urgency = float(proposal["urgency"])
    if session["speaking"] and urgency < 0.95:
        return False, "already_speaking", 0.0
    if now < float(session["mute_until"]) and urgency < 0.95:
        return False, "muted", 0.0
    confidence = float(proposal["confidence"])
    minimum_confidence = 0.88 if mode == "assistive" else 0.72
    if confidence < minimum_confidence:
        return False, "low_confidence", 0.0
    cooldown = _hermes_hub_jarvis_env_float(
        "HERMES_JARVIS_ASSISTIVE_COOLDOWN_SECONDS" if mode == "assistive" else "HERMES_JARVIS_PROACTIVE_COOLDOWN_SECONDS",
        30.0 if mode == "assistive" else 12.0,
        0.0,
        600.0,
    )
    elapsed = now - float(session["last_intervention_at"])
    if elapsed < cooldown and urgency < 0.95:
        return False, "cooldown", 0.0
    event_key = str(proposal.get("event_key") or proposal.get("text") or "").strip().lower()[:200]
    dedupe_ttl = _hermes_hub_jarvis_env_float(
        "HERMES_JARVIS_DEDUPE_SECONDS", 300.0, 1.0, 3600.0
    )
    session["dedupe"] = {
        key: timestamp
        for key, timestamp in session["dedupe"].items()
        if now - timestamp <= dedupe_ttl
    }
    if event_key and event_key in session["dedupe"] and urgency < 0.95:
        return False, "duplicate", 0.0
    disturbance = 0.35 if mode == "assistive" else 0.20
    if _hermes_hub_jarvis_conversation_payload(session)["active"] and urgency < 0.95:
        disturbance += 0.15
    score = float(proposal["utility"]) * urgency * confidence - disturbance
    threshold = _hermes_hub_jarvis_env_float(
        "HERMES_JARVIS_ASSISTIVE_THRESHOLD" if mode == "assistive" else "HERMES_JARVIS_PROACTIVE_THRESHOLD",
        0.48,
        -1.0,
        1.0,
    )
    threshold = max(-1.0, min(1.0, threshold + float(session.get("feedback_bias") or 0.0)))
    if score < threshold and urgency < 0.95:
        return False, "below_threshold", score
    semantic_threshold = _hermes_hub_jarvis_env_float(
        "HERMES_JARVIS_SEMANTIC_DEDUPE_THRESHOLD", 0.82, 0.5, 1.0
    )
    semantic_ttl = _hermes_hub_jarvis_env_float(
        "HERMES_JARVIS_SEMANTIC_DEDUPE_SECONDS", 600.0, 10.0, 3600.0
    )
    proposed_text = str(proposal.get("text") or "")
    for previous in session.get("interventions") or []:
        if now - float(previous.get("timestamp") or 0.0) > semantic_ttl:
            continue
        if _hermes_hub_jarvis_semantic_similarity(proposed_text, str(previous.get("text") or "")) >= semantic_threshold:
            return False, "semantic_duplicate", score
    session["last_intervention_at"] = now
    if event_key:
        session["dedupe"][event_key] = now
    return True, "speak", score


def _hermes_hub_jarvis_remember_intervention(
    session: Dict[str, Any], event_id: str, text: str, event_key: str
) -> None:
    session["interventions"].append(
        {
            "event_id": str(event_id)[:64],
            "text": " ".join(str(text or "").split())[:1200],
            "event_key": str(event_key or "")[:200],
            "timestamp": time.time(),
            "helpful": None,
        }
    )


def _hermes_hub_jarvis_apply_feedback(
    session: Dict[str, Any], event_id: str, helpful: bool
) -> float:
    matching_intervention = next(
        (
            item
            for item in session.get("interventions") or []
            if str(item.get("event_id") or "") == event_id
        ),
        None,
    )
    if matching_intervention is None:
        raise ValueError("intervention_not_found")
    if matching_intervention.get("helpful") is not None:
        raise ValueError("feedback_already_recorded")
    session["feedback"].append(
        {"event_id": event_id, "helpful": helpful, "timestamp": time.time()}
    )
    step = _hermes_hub_jarvis_env_float("HERMES_JARVIS_FEEDBACK_STEP", 0.04, 0.0, 0.2)
    current_bias = float(session.get("feedback_bias") or 0.0)
    session["feedback_bias"] = max(
        -0.2, min(0.3, current_bias - step if helpful else current_bias + step)
    )
    matching_intervention["helpful"] = helpful
    _hermes_hub_jarvis_record_perception(
        session,
        "feedback",
        "intervention_rating",
        "The user marked the previous intervention as helpful."
        if helpful
        else "The user marked the previous intervention as unhelpful.",
        importance=0.8,
    )
    return float(session["feedback_bias"])


async def _hermes_hub_jarvis_observe(
    adapter: Any, session: Dict[str, Any], frame_id: str
) -> Dict[str, float]:
    frame = session["frames"].get(frame_id)
    if frame is None:
        return {"total_ms": 0.0}
    fast, metrics = await _hermes_hub_jarvis_fast_call(adapter, session, frame, None)
    session["last_observation"] = fast["observation"] or None
    session["last_route"] = "compact"
    session["last_latency_ms"] = metrics.get("total_ms")
    session["observations"].append(fast)
    _hermes_hub_jarvis_apply_memory_update(session, fast.get("memory_update"))
    trigger = _hermes_hub_jarvis_set_trigger(
        session,
        {
            "type": fast["action"],
            "source": "video",
            "target": session["goal"],
            "reason": fast["reason"],
            "text": fast["observation"],
            "confidence": fast["confidence"],
            "importance": fast["importance"],
            "urgency": fast["urgency"],
        },
    )
    _hermes_hub_jarvis_record_perception(
        session,
        "video",
        "observation",
        fast["observation"] or fast["reason"],
        importance=fast["importance"],
        urgency=fast["urgency"],
        frame_id=frame_id,
    )
    if int(session.get("direct_turns_pending") or 0) > 0:
        return metrics
    if fast["action"] == "ignore":
        return metrics
    _hermes_hub_jarvis_publish(
        session,
        "observer.result",
        action=fast["action"],
        observation=fast["observation"],
        situation=session["last_situation"],
        confidence=fast["confidence"],
        metrics=metrics,
    )
    if fast["action"] not in {"ask_user", "escalate", "urgent_candidate"}:
        return metrics

    route = "compact"
    spoken_text = fast.get("reply")
    combined_metrics = dict(metrics)
    if fast.get("needs_agent"):
        reasoning = _hermes_hub_jarvis_model_config("reasoning")
        if not (_hermes_hub_jarvis_env_bool("HERMES_JARVIS_MOCK_MODE", False) or (reasoning["base_url"] and reasoning["model"])):
            _hermes_hub_jarvis_publish(
                session,
                "session.error",
                code="reasoning_model_unavailable",
                message="Escalation Jarvis non disponibile.",
            )
            return metrics
        _hermes_hub_jarvis_publish(session, "assistant.escalating", route="reasoning")
        prompt = _hermes_hub_jarvis_reactor_prompt(
            session, "autonomous_escalation", trigger=trigger
        ) + (
            "\nGive only the final short spoken intervention, or return an empty response when silence is safer. "
            "Compact candidate: " + json.dumps(fast, ensure_ascii=False, separators=(",", ":"))
        )
        spoken_text, reasoning_metrics = await _hermes_hub_jarvis_reasoning_call(
            adapter, session, prompt, [frame]
        )
        route = "reasoning"
        combined_metrics = dict(reasoning_metrics)
        combined_metrics["observer_ms"] = metrics.get("total_ms", 0.0)
        combined_metrics["total_ms"] = round(
            float(metrics.get("total_ms") or 0.0) + float(reasoning_metrics.get("total_ms") or 0.0), 2
        )
    if not str(spoken_text or "").strip():
        return combined_metrics
    spoken_text = str(spoken_text).strip()[:1200]
    proposal = {
        "confidence": fast["confidence"],
        "importance": fast["importance"],
        "urgency": fast["urgency"],
        "utility": fast["utility"],
        "text": spoken_text,
        "event_key": fast.get("event_key") or f"{fast['action']}:{fast['observation']}",
    }
    speak, reason, score = _hermes_hub_jarvis_initiative_decision(session, proposal)
    if not speak:
        _hermes_hub_jarvis_publish(session, "initiative.silent", reason=reason, score=round(score, 4))
        return combined_metrics
    session["last_route"] = route
    session["last_latency_ms"] = combined_metrics.get("total_ms")
    event = _hermes_hub_jarvis_publish(
        session,
        "assistant.speak",
        text=spoken_text,
        route=route,
        autonomous=True,
        metrics=combined_metrics,
    )
    _hermes_hub_jarvis_remember_intervention(
        session, event["id"], spoken_text, proposal["event_key"]
    )
    _hermes_hub_jarvis_touch_conversation(session, "assistant", spoken_text)
    _hermes_hub_jarvis_record_perception(
        session,
        "assistant",
        "autonomous_intervention",
        spoken_text,
        importance=fast["importance"],
        urgency=fast["urgency"],
    )
    return combined_metrics


async def _hermes_hub_jarvis_observer_worker(adapter: Any, session: Dict[str, Any]) -> None:
    task = asyncio.current_task()
    session["tasks"].add(task)
    try:
        while _hermes_hub_jarvis_session_is_live(adapter, session):
            if int(session.get("direct_turns_pending") or 0) > 0:
                await asyncio.sleep(0.05)
                continue
            frame_id = session.get("observer_pending_frame_id")
            session["observer_pending_frame_id"] = None
            if not frame_id:
                return
            ema_ms = float(session.get("observer_latency_ema_ms") or 0.0)
            multiplier = _hermes_hub_jarvis_env_float(
                "HERMES_JARVIS_OBSERVER_LATENCY_MULTIPLIER", 0.25, 0.0, 2.0
            )
            minimum = _hermes_hub_jarvis_env_float(
                "HERMES_JARVIS_OBSERVER_MIN_GAP_SECONDS", 0.75, 0.0, 30.0
            )
            maximum = _hermes_hub_jarvis_env_float(
                "HERMES_JARVIS_OBSERVER_MAX_GAP_SECONDS", 8.0, minimum, 60.0
            )
            gap = max(minimum, min(maximum, ema_ms / 1000.0 * multiplier))
            wait_for = float(session.get("observer_last_completed_at") or 0.0) + gap - time.time()
            if wait_for > 0:
                await asyncio.sleep(wait_for)
                newest = session.get("observer_pending_frame_id")
                if newest:
                    frame_id = newest
                    session["observer_pending_frame_id"] = None
            if int(session.get("direct_turns_pending") or 0) > 0:
                session["observer_pending_frame_id"] = frame_id
                continue
            started = time.perf_counter()
            try:
                await _hermes_hub_jarvis_observe(adapter, session, str(frame_id))
            except asyncio.TimeoutError:
                _hermes_hub_jarvis_publish(
                    session, "session.error", code="compact_model_timeout", message="Timeout modello Jarvis compatto."
                )
            except TimeoutError:
                _hermes_hub_jarvis_publish(
                    session, "session.error", code="reasoning_model_timeout", message="Timeout escalation Jarvis."
                )
            except Exception as exc:
                _hermes_hub_jarvis_publish(
                    session,
                    "session.error",
                    code="observer_failed",
                    message=_hermes_hub_jarvis_safe_error(exc),
                )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            previous = float(session.get("observer_latency_ema_ms") or 0.0)
            session["observer_latency_ema_ms"] = elapsed_ms if previous <= 0 else previous * 0.7 + elapsed_ms * 0.3
            session["observer_last_completed_at"] = time.time()
    except asyncio.CancelledError:
        raise
    finally:
        session["tasks"].discard(task)
        if session.get("observer_task") is task:
            session["observer_task"] = None
        pending = session.get("observer_pending_frame_id")
        if pending and _hermes_hub_jarvis_session_is_live(adapter, session):
            await _hermes_hub_jarvis_schedule_observer(adapter, session, str(pending))


async def _hermes_hub_jarvis_schedule_observer(
    adapter: Any, session: Dict[str, Any], frame_id: str
) -> None:
    session["observer_pending_frame_id"] = frame_id
    current = session.get("observer_task")
    if current is not None and not current.done():
        return
    task = asyncio.create_task(_hermes_hub_jarvis_observer_worker(adapter, session))
    session["observer_task"] = task


async def _hermes_hub_jarvis_direct_turn(
    adapter: Any,
    session: Dict[str, Any],
    question: str,
    frame_ids: Optional[List[str]],
) -> Dict[str, Any]:
    task = asyncio.current_task()
    session["tasks"].add(task)
    session["direct_turns_pending"] = int(session.get("direct_turns_pending") or 0) + 1
    try:
        trigger = _hermes_hub_jarvis_set_trigger(
            session,
            {
                "type": "direct_question",
                "source": "speech",
                "target": session["goal"],
                "reason": "The user is addressing Hermes directly.",
                "text": question,
                "confidence": 1.0,
                "importance": 1.0,
                "urgency": 0.5,
            },
        )
        _hermes_hub_jarvis_touch_conversation(session, "user", question)
        _hermes_hub_jarvis_record_perception(
            session, "speech", "user_utterance", question, importance=1.0, urgency=0.5
        )
        control_reply = _hermes_hub_jarvis_voice_control(session, question)
        if control_reply is not None:
            session["updated_at"] = time.time()
            session["transcript"].append({"role": "user", "content": question})
            session["transcript"].append({"role": "assistant", "content": control_reply})
            _hermes_hub_jarvis_touch_conversation(session, "assistant", control_reply)
            _hermes_hub_jarvis_record_perception(
                session, "assistant", "control_reply", control_reply, importance=0.6
            )
            event = _hermes_hub_jarvis_publish(
                session, "assistant.speak", text=control_reply, route="control", autonomous=False
            )
            _hermes_hub_jarvis_publish(
                session, "session.updated", mode=session["mode"], status=session["status"]
            )
            return {"text": control_reply, "route": "control", "event_id": event["id"]}

        frames = _hermes_hub_jarvis_selected_frames(session, frame_ids)
        if not frames and not session.get("audio_only"):
            raise ValueError("frame_required")
        session["transcript"].append({"role": "user", "content": question})
        reasoning_config = _hermes_hub_jarvis_model_config("reasoning")
        reasoning_available = _hermes_hub_jarvis_env_bool("HERMES_JARVIS_MOCK_MODE", False) or bool(
            reasoning_config["base_url"] and reasoning_config["model"]
        )
        fast_config = _hermes_hub_jarvis_model_config("fast")
        fast_available = _hermes_hub_jarvis_env_bool("HERMES_JARVIS_MOCK_MODE", False) or bool(
            fast_config["base_url"] and fast_config["model"]
        )
        single_model = _hermes_hub_jarvis_env_bool("HERMES_JARVIS_SINGLE_MODEL", True)
        route = "compact" if single_model or not _hermes_hub_jarvis_requires_reasoning(question) else "reasoning"
        answer: Optional[str] = None
        metrics: Dict[str, float] = {}
        fast: Optional[Dict[str, Any]] = None
        if route == "compact" and fast_available:
            _hermes_hub_jarvis_publish(session, "assistant.thinking", route="compact")
            try:
                fast, metrics = await _hermes_hub_jarvis_fast_call(
                    adapter, session, frames[-1] if frames else None, question
                )
                _hermes_hub_jarvis_apply_memory_update(session, fast.get("memory_update"))
                if fast.get("reply"):
                    # Un solo modello: la risposta e' gia' pronta, quindi si
                    # parla subito. L'escalation al loop agente costava minuti
                    # e contraddice la promessa di risposta immediata.
                    answer = fast["reply"]
                elif not single_model:
                    route = "reasoning"
            except asyncio.TimeoutError:
                if single_model:
                    raise
                route = "reasoning"
                _hermes_hub_jarvis_publish(
                    session, "session.error", code="fast_model_timeout", message="Timeout modello rapido."
                )
            except Exception as exc:
                if single_model:
                    raise
                route = "reasoning"
                _hermes_hub_jarvis_publish(
                    session,
                    "session.error",
                    code="fast_model_invalid_or_unavailable",
                    message=_hermes_hub_jarvis_safe_error(exc),
                )
        elif route == "compact":
            route = "reasoning"

        if answer is None and route == "reasoning":
            if not reasoning_available:
                if fast is not None and fast.get("reply"):
                    answer = fast["reply"]
                    route = "compact"
                else:
                    raise RuntimeError("reasoning_model_unavailable")
            else:
                _hermes_hub_jarvis_publish(session, "assistant.escalating", route="reasoning")
                prompt = _hermes_hub_jarvis_reactor_prompt(
                    session,
                    "direct_reasoning",
                    question=question,
                    trigger=trigger,
                ) + f"\nObserver result: {json.dumps(fast, ensure_ascii=False) if fast else 'not run'}"
                answer, reasoning_metrics = await _hermes_hub_jarvis_reasoning_call(
                    adapter, session, prompt, frames
                )
                if metrics:
                    reasoning_metrics["compact_ms"] = metrics.get("total_ms", 0.0)
                    reasoning_metrics["total_ms"] = round(
                        float(metrics.get("total_ms") or 0.0) + float(reasoning_metrics.get("total_ms") or 0.0), 2
                    )
                metrics = reasoning_metrics
        if not answer:
            raise ValueError("empty_answer")
        answer = answer.strip()
        session["transcript"].append({"role": "assistant", "content": answer})
        _hermes_hub_jarvis_touch_conversation(session, "assistant", answer)
        _hermes_hub_jarvis_record_perception(
            session, "assistant", "direct_answer", answer, importance=1.0, urgency=0.5
        )
        session["last_route"] = route
        session["last_latency_ms"] = metrics.get("total_ms")
        session["updated_at"] = time.time()
        event = _hermes_hub_jarvis_publish(
            session,
            "assistant.speak",
            text=answer,
            route=route,
            autonomous=False,
            metrics=metrics,
        )
        return {"text": answer, "route": route, "metrics": metrics, "event_id": event["id"]}
    finally:
        session["direct_turns_pending"] = max(0, int(session.get("direct_turns_pending") or 1) - 1)
        session["tasks"].discard(task)


def _hermes_hub_jarvis_session_is_live(adapter: Any, session: Dict[str, Any]) -> bool:
    runtime = _hermes_hub_jarvis_runtime(adapter)
    return (
        session.get("status") != "ended"
        and runtime["sessions"].get(session.get("id")) is session
    )


async def _hermes_hub_jarvis_session_or_none(
    adapter: Any, session_id: str
) -> Optional[Dict[str, Any]]:
    runtime = _hermes_hub_jarvis_runtime(adapter)
    session = runtime["sessions"].get(session_id)
    if session is None:
        return None
    if session["expires_at"] <= time.time() or session["status"] == "ended":
        await _hermes_hub_jarvis_drop_session(runtime, session_id, "ttl_expired")
        return None
    session["updated_at"] = time.time()
    return session
# HERMES_HUB_JARVIS_RUNTIME_END'''

    text, changed = _upsert_versioned_block(
        text,
        begin=_JARVIS_RUNTIME_BEGIN,
        end=_JARVIS_RUNTIME_END,
        block=runtime,
        anchor='def _multimodal_validation_error(exc: ValueError, *, param: str) -> "web.Response":',
        label="Jarvis runtime v1",
    )
    if changed:
        changes.append("Jarvis runtime v1")

    handler_anchor = _resolve_first_present(
        text,
        _HANDLE_MODELS_ANCHORS,
        "Patch anchor not found or ambiguous: Jarvis handler boundary v1",
    )
    handler_boundary = '''    async def _handle_jarvis_marker_v1(self) -> None:
        """Stable boundary protecting the generated Jarvis block from legacy handler rewrites."""
        return None

'''
    if "async def _handle_jarvis_marker_v1(" not in text:
        text = text.replace(handler_anchor, handler_boundary + handler_anchor, 1)
        changes.append("Jarvis handler boundary v1")

    handlers = r'''    # HERMES_HUB_JARVIS_HANDLERS_BEGIN
    # HERMES_HUB_JARVIS_MODE_V2
    async def _handle_jarvis_create_session(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        if not _hermes_hub_jarvis_env_bool("HERMES_JARVIS_ENABLED", False):
            return _hermes_hub_jarvis_error("jarvis_disabled", "Jarvis Mode non abilitato.", 503)
        try:
            body = await _hermes_hub_jarvis_json_body(request)
        except OverflowError:
            return _hermes_hub_jarvis_error("payload_too_large", "Payload sessione troppo grande.", 413)
        except ValueError:
            return _hermes_hub_jarvis_error("invalid_json", "JSON non valido.", 400)
        runtime = _hermes_hub_jarvis_runtime(self)
        max_sessions = _hermes_hub_jarvis_env_int("HERMES_JARVIS_MAX_SESSIONS", 4, 1, 32)
        active = [item for item in runtime["sessions"].values() if item["status"] != "ended"]
        if len(active) >= max_sessions:
            return _hermes_hub_jarvis_error("session_limit", "Limite sessioni Jarvis raggiunto.", 429)
        try:
            session = _hermes_hub_jarvis_new_session(body)
        except ValueError:
            return _hermes_hub_jarvis_error("invalid_mode", "Modalità Jarvis non valida.", 400)
        session["model_ready"] = False
        runtime["sessions"][session["id"]] = session
        _hermes_hub_jarvis_ensure_sweeper(self)
        _hermes_hub_jarvis_start_activation(self)
        # A session opened while Qwen4 is already resident gets no activation
        # event, so reflect the current runtime state immediately — but only
        # after a live probe: a crashed engine must never look ready.
        if runtime["model_ready"].is_set():
            if await asyncio.to_thread(_hermes_hub_jarvis_engine_alive):
                session["model_ready"] = True
                _hermes_hub_jarvis_publish(
                    session,
                    "assistant.speak",
                    text="Modello pronto.",
                    route="system",
                    autonomous=True,
                )
            else:
                runtime["model_ready"].clear()
                runtime["model_mode"] = None
                _hermes_hub_jarvis_start_activation(self)
        _hermes_hub_jarvis_publish(session, "session.ready", mode=session["mode"])
        return web.json_response(_hermes_hub_jarvis_public_session(session, runtime), status=201)

    async def _handle_jarvis_get_session(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        session = await _hermes_hub_jarvis_session_or_none(self, request.match_info.get("session_id", ""))
        if session is None:
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        return web.json_response(
            _hermes_hub_jarvis_public_session(session, _hermes_hub_jarvis_runtime(self))
        )

    async def _handle_jarvis_patch_session(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        session = await _hermes_hub_jarvis_session_or_none(self, request.match_info.get("session_id", ""))
        if session is None:
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        try:
            body = await _hermes_hub_jarvis_json_body(request)
        except OverflowError:
            return _hermes_hub_jarvis_error("payload_too_large", "Payload sessione troppo grande.", 413)
        except ValueError:
            return _hermes_hub_jarvis_error("invalid_json", "JSON non valido.", 400)
        if not _hermes_hub_jarvis_session_is_live(self, session):
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        if "mode" in body:
            mode = str(body["mode"]).strip().lower()
            if mode not in {"questions_only", "assistive", "proactive"}:
                return _hermes_hub_jarvis_error("invalid_mode", "Modalità Jarvis non valida.", 400)
            session["mode"] = mode
        if "goal" in body:
            session["goal"] = str(body.get("goal") or "").strip()[:2000]
        if "view_paused" in body:
            session["view_paused"] = bool(body["view_paused"])
        if "speaking" in body:
            session["speaking"] = bool(body["speaking"])
        if "mute_seconds" in body:
            try:
                mute_seconds = max(0, min(3600, int(body["mute_seconds"])))
            except (TypeError, ValueError):
                return _hermes_hub_jarvis_error("invalid_mute_seconds", "Durata pausa non valida.", 400)
            session["mute_until"] = time.time() + mute_seconds
        status = str(body.get("status") or "").strip().lower()
        if status:
            if status not in {"active", "paused", "ended"}:
                return _hermes_hub_jarvis_error("invalid_status", "Stato Jarvis non valido.", 400)
            session["status"] = status
            session["view_paused"] = status == "paused" or session["view_paused"]
        session["updated_at"] = time.time()
        if session["status"] == "ended":
            runtime = _hermes_hub_jarvis_runtime(self)
            public = _hermes_hub_jarvis_public_session(session, runtime)
            await _hermes_hub_jarvis_drop_session(runtime, session["id"], "client_ended")
            return web.json_response(public)
        _hermes_hub_jarvis_publish(session, "session.updated", mode=session["mode"], status=session["status"])
        return web.json_response(
            _hermes_hub_jarvis_public_session(session, _hermes_hub_jarvis_runtime(self))
        )

    async def _handle_jarvis_delete_session(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        runtime = _hermes_hub_jarvis_runtime(self)
        session_id = request.match_info.get("session_id", "")
        if session_id not in runtime["sessions"]:
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        await _hermes_hub_jarvis_drop_session(runtime, session_id, "client_deleted")
        return web.json_response({"id": session_id, "deleted": True})

    async def _handle_jarvis_frame(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        session = await _hermes_hub_jarvis_session_or_none(self, request.match_info.get("session_id", ""))
        if session is None:
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        if session["status"] != "active" or session["view_paused"]:
            return _hermes_hub_jarvis_error("view_paused", "Vista Jarvis in pausa.", 409)
        started = time.perf_counter()
        try:
            data, mime_type = await _hermes_hub_jarvis_frame_body(request)
        except OverflowError:
            return _hermes_hub_jarvis_error("frame_too_large", "Fotogramma oltre limite.", 413)
        except TypeError:
            return _hermes_hub_jarvis_error("unsupported_frame_type", "Formato fotogramma non supportato.", 415)
        except ValueError as exc:
            return _hermes_hub_jarvis_error(str(exc), "Fotogramma non valido.", 400)
        if not _hermes_hub_jarvis_session_is_live(self, session):
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        import hashlib as _hashlib

        digest = _hashlib.sha256(data).hexdigest()
        latest = next(reversed(session["frames"].values()), None) if session["frames"] else None
        duplicate = bool(latest and latest["sha256"] == digest)
        if duplicate:
            return web.json_response({"frame_id": latest["id"], "duplicate": True, "accepted": False})
        frame_id = uuid.uuid4().hex
        try:
            captured_at = float(request.query.get("captured_at", time.time()))
        except (TypeError, ValueError):
            captured_at = time.time()
        frame = {
            "id": frame_id,
            "data": data,
            "mime_type": mime_type,
            "sha256": digest,
            "received_at": time.time(),
            "captured_at": captured_at,
        }
        session["frames"][frame_id] = frame
        _hermes_hub_jarvis_prune_frames(session)
        _hermes_hub_jarvis_record_perception(
            session,
            "video",
            "sampled_frame",
            "New sampled camera frame accepted.",
            frame_id=frame_id,
            summarizable=False,
        )
        session["updated_at"] = time.time()
        autonomous = session["mode"] != "questions_only"
        if autonomous:
            await _hermes_hub_jarvis_schedule_observer(self, session, frame_id)
        return web.json_response(
            {
                "frame_id": frame_id,
                "accepted": True,
                "duplicate": False,
                "observer_scheduled": autonomous,
                "upload_ms": round((time.perf_counter() - started) * 1000, 2),
            },
            status=202,
        )

    async def _handle_jarvis_turn(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        session = await _hermes_hub_jarvis_session_or_none(self, request.match_info.get("session_id", ""))
        if session is None:
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        if session["status"] not in {"active", "paused"}:
            return _hermes_hub_jarvis_error("session_inactive", "Sessione Jarvis non attiva.", 409)
        try:
            body = await _hermes_hub_jarvis_json_body(request, 65_536)
        except OverflowError:
            return _hermes_hub_jarvis_error("payload_too_large", "Turno Jarvis troppo grande.", 413)
        except ValueError:
            return _hermes_hub_jarvis_error("invalid_json", "JSON non valido.", 400)
        question = str(body.get("text") or body.get("transcript") or "").strip()
        if not question:
            return _hermes_hub_jarvis_error("missing_transcript", "Trascrizione mancante.", 400)
        if len(question) > 4000:
            return _hermes_hub_jarvis_error("transcript_too_long", "Trascrizione oltre limite.", 413)
        frame_ids = body.get("frame_ids")
        if frame_ids is not None and not isinstance(frame_ids, list):
            return _hermes_hub_jarvis_error("invalid_frame_ids", "frame_ids deve essere un array.", 400)
        if not _hermes_hub_jarvis_session_is_live(self, session):
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        runtime = _hermes_hub_jarvis_runtime(self)
        if not runtime["model_ready"].is_set():
            if runtime.get("model_ready_error"):
                return _hermes_hub_jarvis_error(
                    "model_unavailable",
                    _hermes_hub_jarvis_safe_error(RuntimeError(runtime["model_ready_error"])),
                    503,
                )
            try:
                await asyncio.wait_for(runtime["model_ready"].wait(), timeout=180)
            except asyncio.TimeoutError:
                return _hermes_hub_jarvis_error("model_starting", "Modello Jarvis in caricamento.", 503)
        if runtime.get("model_ready_error"):
            return _hermes_hub_jarvis_error(
                "model_unavailable",
                _hermes_hub_jarvis_safe_error(RuntimeError(runtime["model_ready_error"])),
                503,
            )
        turn_started = time.perf_counter()
        try:
            result = await _hermes_hub_jarvis_direct_turn(self, session, question, frame_ids)
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            return _hermes_hub_jarvis_error("reasoning_model_timeout", "Timeout modello ragionante.", 504)
        except ValueError as exc:
            code = str(exc)
            logger.warning(
                "Jarvis turn failed session=%s code=%s duration_ms=%.1f",
                session["id"], code, (time.perf_counter() - turn_started) * 1000,
            )
            status = 409 if code == "frame_required" else 502
            message = "Serve almeno un fotogramma recente." if code == "frame_required" else "Risposta modello non valida."
            return _hermes_hub_jarvis_error(code, message, status)
        except RuntimeError as exc:
            code = str(exc)
            return _hermes_hub_jarvis_error(code, "Modello Jarvis non disponibile.", 503)
        except Exception as exc:
            logger.warning(
                "Jarvis turn failed session=%s code=turn_failed duration_ms=%.1f detail=%s",
                session["id"], (time.perf_counter() - turn_started) * 1000,
                _hermes_hub_jarvis_safe_error(exc),
            )
            return _hermes_hub_jarvis_error("turn_failed", _hermes_hub_jarvis_safe_error(exc), 502)
        if session["status"] == "ended":
            runtime = _hermes_hub_jarvis_runtime(self)
            await _hermes_hub_jarvis_drop_session(runtime, session["id"], "voice_control")
        logger.info(
            "Jarvis turn session=%s route=%s model_ms=%s total_ms=%s",
            session["id"], result.get("route"),
            (result.get("metrics") or {}).get("model_ms"),
            (result.get("metrics") or {}).get("total_ms"),
        )
        return web.json_response(result)

    async def _handle_jarvis_events(self, request: "web.Request") -> "web.StreamResponse":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        session = await _hermes_hub_jarvis_session_or_none(self, request.match_info.get("session_id", ""))
        if session is None:
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        queue = asyncio.Queue(
            maxsize=_hermes_hub_jarvis_env_int("HERMES_JARVIS_SSE_QUEUE_SIZE", 64, 4, 512)
        )
        session["subscribers"].add(queue)
        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
        await response.prepare(request)
        last_id = str(request.headers.get("Last-Event-ID", "")).strip()
        try:
            last_number = int(last_id) if last_id else 0
        except ValueError:
            last_number = 0
        try:
            for event in list(session["events"]):
                if int(event["id"]) > last_number:
                    await response.write(
                        f"id: {event['id']}\nevent: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8")
                    )
            keepalive = _hermes_hub_jarvis_env_float(
                "HERMES_JARVIS_SSE_KEEPALIVE_SECONDS", 15.0, 2.0, 60.0
            )
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=keepalive)
                except asyncio.TimeoutError:
                    await response.write(b": keepalive\n\n")
                    continue
                if event is None:
                    break
                await response.write(
                    f"id: {event['id']}\nevent: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8")
                )
        except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
            pass
        finally:
            session["subscribers"].discard(queue)
            try:
                await response.write_eof()
            except Exception:
                pass
        return response

    async def _handle_jarvis_feedback(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        session = await _hermes_hub_jarvis_session_or_none(self, request.match_info.get("session_id", ""))
        if session is None:
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        try:
            body = await _hermes_hub_jarvis_json_body(request)
        except OverflowError:
            return _hermes_hub_jarvis_error("payload_too_large", "Feedback troppo grande.", 413)
        except ValueError:
            return _hermes_hub_jarvis_error("invalid_json", "JSON non valido.", 400)
        event_id = str(body.get("event_id") or "").strip()[:64]
        helpful = body.get("helpful")
        if not event_id or not isinstance(helpful, bool):
            return _hermes_hub_jarvis_error("invalid_feedback", "Feedback non valido.", 400)
        if not _hermes_hub_jarvis_session_is_live(self, session):
            return _hermes_hub_jarvis_error("session_not_found", "Sessione Jarvis non trovata.", 404)
        try:
            initiative_bias = _hermes_hub_jarvis_apply_feedback(session, event_id, helpful)
        except ValueError as exc:
            code = str(exc)
            if code == "intervention_not_found":
                return _hermes_hub_jarvis_error(
                    code, "Intervento autonomo non trovato.", 404
                )
            if code == "feedback_already_recorded":
                return _hermes_hub_jarvis_error(
                    code, "Feedback gia registrato.", 409
                )
            return _hermes_hub_jarvis_error(
                "invalid_feedback", "Feedback non valido.", 400
            )
        _hermes_hub_jarvis_publish(
            session,
            "feedback.updated",
            event_id=event_id,
            helpful=helpful,
            initiative_bias=round(initiative_bias, 4),
        )
        return web.json_response(
            {"accepted": True, "initiative_bias": round(initiative_bias, 4)}
        )

    async def _handle_jarvis_cleanup(self, _app: "web.Application") -> None:
        await _hermes_hub_jarvis_shutdown(self)
    # HERMES_HUB_JARVIS_HANDLERS_END'''

    text, changed = _upsert_versioned_block(
        text,
        begin=_JARVIS_HANDLERS_BEGIN,
        end=_JARVIS_HANDLERS_END,
        block=handlers,
        anchor=handler_anchor,
        label="Jarvis handlers v1",
    )
    if changed:
        changes.append("Jarvis endpoint handlers v1")

    capabilities = r'''            # HERMES_HUB_JARVIS_CAPABILITIES_BEGIN
            # HERMES_HUB_JARVIS_MODE_V2
            "jarvis": _hermes_hub_jarvis_capabilities(),
            # HERMES_HUB_JARVIS_CAPABILITIES_END'''
    text, changed = _upsert_versioned_block(
        text,
        begin=_JARVIS_CAPABILITIES_BEGIN,
        end=_JARVIS_CAPABILITIES_END,
        block=capabilities,
        anchor='            "auth": {',
        label="Jarvis capabilities v1",
    )
    if changed:
        changes.append("Jarvis capabilities v1")

    dynamic_routes = "def _http_route_table(self)" in text
    if dynamic_routes:
        route_begin = "        # HERMES_HUB_JARVIS_ROUTES_BEGIN"
        route_end = "        # HERMES_HUB_JARVIS_ROUTES_END"
        routes = r'''        # HERMES_HUB_JARVIS_ROUTES_BEGIN
        # HERMES_HUB_JARVIS_MODE_V2
        routes.extend([
            ("POST", "/v1/jarvis/sessions", self._handle_jarvis_create_session),
            ("GET", "/v1/jarvis/sessions/{session_id}", self._handle_jarvis_get_session),
            ("PATCH", "/v1/jarvis/sessions/{session_id}", self._handle_jarvis_patch_session),
            ("DELETE", "/v1/jarvis/sessions/{session_id}", self._handle_jarvis_delete_session),
            ("POST", "/v1/jarvis/sessions/{session_id}/frames", self._handle_jarvis_frame),
            ("POST", "/v1/jarvis/sessions/{session_id}/turns", self._handle_jarvis_turn),
            ("GET", "/v1/jarvis/sessions/{session_id}/events", self._handle_jarvis_events),
            ("POST", "/v1/jarvis/sessions/{session_id}/feedback", self._handle_jarvis_feedback),
        ])
        # HERMES_HUB_JARVIS_ROUTES_END'''
        route_anchor = "        if _CRON_AVAILABLE:\n"
    else:
        route_begin = _JARVIS_ROUTES_BEGIN
        route_end = _JARVIS_ROUTES_END
        routes = r'''            # HERMES_HUB_JARVIS_ROUTES_BEGIN
            # HERMES_HUB_JARVIS_MODE_V2
            self._app.on_cleanup.append(self._handle_jarvis_cleanup)
            self._app.router.add_post("/v1/jarvis/sessions", self._handle_jarvis_create_session)
            self._app.router.add_get("/v1/jarvis/sessions/{session_id}", self._handle_jarvis_get_session)
            self._app.router.add_patch("/v1/jarvis/sessions/{session_id}", self._handle_jarvis_patch_session)
            self._app.router.add_delete("/v1/jarvis/sessions/{session_id}", self._handle_jarvis_delete_session)
            self._app.router.add_post("/v1/jarvis/sessions/{session_id}/frames", self._handle_jarvis_frame)
            self._app.router.add_post("/v1/jarvis/sessions/{session_id}/turns", self._handle_jarvis_turn)
            self._app.router.add_get("/v1/jarvis/sessions/{session_id}/events", self._handle_jarvis_events)
            self._app.router.add_post("/v1/jarvis/sessions/{session_id}/feedback", self._handle_jarvis_feedback)
            # HERMES_HUB_JARVIS_ROUTES_END'''
        route_anchor = '            self._app.router.add_get("/v1/capabilities", self._handle_capabilities)\n'
    text, changed = _upsert_versioned_block(
        text,
        begin=route_begin,
        end=route_end,
        block=routes,
        anchor=route_anchor,
        label="Jarvis routes v1",
    )
    if changed:
        changes.append("Jarvis routes and cleanup hook v1")

    if dynamic_routes:
        cleanup = r'''            # HERMES_HUB_JARVIS_CLEANUP_BEGIN
            self._app.on_cleanup.append(self._handle_jarvis_cleanup)
            # HERMES_HUB_JARVIS_CLEANUP_END'''
        text, changed = _upsert_versioned_block(
            text,
            begin=_JARVIS_CLEANUP_BEGIN,
            end=_JARVIS_CLEANUP_END,
            block=cleanup,
            anchor='            self._app["api_server_adapter"] = self\n',
            label="Jarvis cleanup hook v1",
        )
        if changed:
            changes.append("Jarvis cleanup hook v1")

    return text, changes


def _route_registered(text: str, method: str, path: str, handler: str) -> bool:
    """Recognize legacy aiohttp calls and the newer declarative route table."""
    add_method = method.lower()
    legacy = f'self._app.router.add_{add_method}("{path}", self.{handler})'
    declarative = f'("{method.upper()}", "{path}", self.{handler})'
    return legacy in text or declarative in text


def _patch_modern_capability_endpoints(text: str) -> tuple[str, bool]:
    """Advertise Hub endpoints in upstream's extracted capability endpoint table."""
    if "_CAPABILITY_ENDPOINTS = (" not in text:
        return text, False
    block = r'''    # HERMES_HUB_CAPABILITY_ENDPOINTS_V1_BEGIN
    ("hermes_native", ("POST", "/v1/hermes/native")),
    ("hardware", ("GET", "/v1/hub/hardware")),
    ("video_library", ("GET", "/v1/video/library")),
    ("image_library", ("GET", "/v1/image/library")),
    ("news_library", ("GET", "/v1/news/library")),
    ("media_proxy", ("GET/HEAD", "/v1/media/{media_id}")),
    ("hub_memory", ("GET/PATCH", "/v1/hub/memory")),
    ("hub_state", ("GET/POST", "/v1/hub/state")),
    ("hub_conversations", ("GET/PUT/POST/DELETE", "/v1/hub/conversations")),
    ("hub_notifications", ("GET/POST/PATCH", "/v1/hub/notifications")),
    ("audio_speech", ("POST", "/v1/audio/speech")),
    ("audio_transcriptions", ("POST", "/v1/audio/transcriptions")),
    ("hub_wellbeing", ("GET/PUT/DELETE", "/v1/hub/wellbeing")),
    ("hub_bot_groups", ("GET/POST/DELETE", "/v1/hub/bot-groups")),
    ("hub_sync", ("GET", "/v1/hub/sync?since=revision")),
    ("bot_chat", ("GET", "/v1/hub/bot_chat")),
    # HERMES_HUB_CAPABILITY_ENDPOINTS_V1_END'''
    if _HUB_CAPABILITY_ENDPOINTS_BEGIN in text:
        start = text.index(_HUB_CAPABILITY_ENDPOINTS_BEGIN)
        if _HUB_CAPABILITY_ENDPOINTS_END not in text[start:]:
            raise PatchError("Hermes Hub capability endpoint markers are unbalanced")
        end = text.index(_HUB_CAPABILITY_ENDPOINTS_END, start) + len(_HUB_CAPABILITY_ENDPOINTS_END)
        current = text[start:end]
        if current == block:
            return text, False
        return text[:start] + block + text[end:], True

    endpoint_table = re.search(r"(?ms)^_CAPABILITY_ENDPOINTS = \(.*?^\)\n", text)
    if endpoint_table is None:
        raise PatchError("Patch anchor not found: modern capability endpoint table")
    insert_at = endpoint_table.end() - 2
    return text[:insert_at] + block + "\n" + text[insert_at:], True


_HANDLE_MODELS_ANCHORS = (
    '    async def _handle_models(self, request: "web.Request") -> "web.Response":',
    "    async def _handle_models(self, request: web.Request) -> web.Response:",
)

_MULTIMODAL_ERROR_ANCHORS = (
    'def _multimodal_validation_error(exc: ValueError, *, param: str) -> "web.Response":',
    "def _multimodal_validation_error(exc: ValueError, *, param: str) -> web.Response:",
)


def _resolve_first_present(text: str, candidates: tuple[str, ...] | list[str], error: str) -> str:
    """Prima variante presente esattamente una volta, altrimenti PatchError."""
    hits = [candidate for candidate in candidates if text.count(candidate) == 1]
    if len(hits) != 1 or any(text.count(candidate) > 1 for candidate in candidates):
        raise PatchError(error)
    return hits[0]


def _insert_handler_before_models(text: str, new_with_trailer: str, label: str) -> str:
    """Inserisce un handler prima di _handle_models (qualsiasi stile annotation).

    new_with_trailer e' il blocco handler che termina con la riga _handle_models
    in uno qualsiasi degli stili noti; il trailer viene normalizzato alla variante
    presente in text. Upstream ha rimosso le virgolette dalle annotation.
    """
    models_anchor = _resolve_first_present(text, _HANDLE_MODELS_ANCHORS, label)
    block = new_with_trailer
    for trailer in _HANDLE_MODELS_ANCHORS:
        if block.endswith(trailer):
            block = block[: -len(trailer)] + models_anchor
            break
    patched, _ = _replace_once(text, models_anchor, block, label)
    return patched


def _patch_bot_profiles_v1(text: str) -> tuple[str, list[str]]:
    """Expose Hermes' real profiles without adding a second bot runtime."""
    changes: list[str] = []
    handlers = r'''    # HERMES_HUB_BOTS_HANDLERS_BEGIN
    # HERMES_HUB_BOTS_PROFILE_V1
    async def _handle_hub_bot_request(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            from hermes_hub_gateway import bot_profiles
            raw = await request.content.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                raise ValueError("Payload bot troppo grande")
            body = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(body, dict):
                raise ValueError("Il corpo deve essere un oggetto JSON")
            method = request.method.upper()
            name = request.match_info.get("bot_name", "")
            if method == "POST" and request.path.rstrip("/") == "/v1/hub/bots/group-turn":
                readiness = bot_profiles.readiness(self)
                if not readiness.get("chat_supported"):
                    code = "profile_multiplexing_disabled" if not readiness.get("multiplex_enabled") else "update_required"
                    status = 503 if not readiness.get("multiplex_enabled") else 501
                    raise bot_profiles.BotProfileError(
                        "Turno gruppo non disponibile: il multiplexing dei profili Hermes non è pronto.",
                        code=code,
                        status=status,
                    )
                result = await bot_profiles.group_turn(
                    self,
                    body.get("group_name", body.get("name")),
                    body.get("members"),
                    body.get("user_message", body.get("prompt")),
                    max_rounds=body.get("max_rounds", 3),
                    max_messages=body.get("max_messages", 10),
                    local_connection_id=body.get("local_connection_id", body.get("connection_id")),
                    target_profiles=body.get("target_profiles"),
                    transcript=body.get("transcript"),
                    original_user_message=body.get("original_user_message"),
                )
                return web.json_response(result)
            if method == "GET":
                readiness = bot_profiles.readiness(self)
                items = await asyncio.to_thread(bot_profiles.list_bots)
                return web.json_response({
                    "object": "hermes.hub.bots",
                    "items": items,
                    "profiles": items,
                    **readiness,
                    "endpoints": {
                        "roster": {"method": "GET", "path": "/v1/hub/bots"},
                        "create": {"method": "POST", "path": "/v1/hub/bots"},
                        "edit": {"method": "PATCH", "path": "/v1/hub/bots/{bot_name}"},
                        "delete": {"method": "DELETE", "path": "/v1/hub/bots/{bot_name}"},
                        "chat": {"method": "POST", "path": "/v1/hub/bots/{bot_name}/chat"},
                        "group_turn": {"method": "POST", "path": "/v1/hub/bots/group-turn"},
                    },
                })
            if method == "POST" and not name:
                bot = await asyncio.to_thread(
                    bot_profiles.create_bot,
                    body.get("name", body.get("profile")),
                    clone_from=body.get("clone_from"),
                    description=body.get("description", ""),
                    soul=body.get("soul"),
                    display_name=body.get("display_name"),
                    no_skills=body.get("no_skills", False),
                )
                return web.json_response({"object": "hermes.hub.bot", "bot": bot}, status=201)
            if method == "PATCH":
                unknown = sorted(set(body) - {"description", "soul", "display_name"})
                if unknown:
                    raise bot_profiles.BotProfileError(
                        "Campi bot non supportati: " + ", ".join(unknown),
                        code="unsupported_bot_field",
                    )
                bot = await asyncio.to_thread(
                    bot_profiles.update_bot,
                    name,
                    description=body.get("description"),
                    soul=body.get("soul"),
                    display_name=body.get("display_name"),
                )
                return web.json_response({"object": "hermes.hub.bot", "bot": bot})
            if method == "DELETE":
                result = await asyncio.to_thread(
                    bot_profiles.delete_bot,
                    name,
                    body.get("confirm_name", body.get("confirmation")),
                )
                return web.json_response(result)
            if method == "POST" and name:
                readiness = bot_profiles.readiness(self)
                if not readiness.get("chat_supported"):
                    code = "profile_multiplexing_disabled" if not readiness.get("multiplex_enabled") else "update_required"
                    status = 503 if not readiness.get("multiplex_enabled") else 501
                    raise bot_profiles.BotProfileError(
                        "Chat bot non disponibile: il multiplexing dei profili Hermes non è pronto.",
                        code=code,
                        status=status,
                    )
                canonical = getattr(bot_profiles, "canonical_chat_async", None)
                if canonical is not None:
                    result = await canonical(self, name, description=str(body.get("description") or ""))
                else:
                    result = await asyncio.to_thread(
                        bot_profiles.canonical_chat,
                        self,
                        name,
                        description=str(body.get("description") or ""),
                    )
                from urllib.parse import quote
                encoded = quote(str(result["profile"]), safe="")
                result.update({
                    "profile_base_path": f"/p/{encoded}/v1",
                    "path_template": f"/p/{encoded}/v1/responses",
                })
                return web.json_response(result)
            raise bot_profiles.BotProfileError("Operazione bot non valida.", code="invalid_bot_operation")
        except Exception as exc:
            from hermes_hub_gateway.bot_profiles import public_error
            payload, status = public_error(exc)
            return web.json_response(payload, status=status)
    # HERMES_HUB_BOTS_HANDLERS_END'''
    text, changed = _upsert_versioned_block(
        text,
        begin=_BOTS_HANDLERS_BEGIN,
        end=_BOTS_HANDLERS_END,
        block=handlers,
        anchor=_HANDLE_MODELS_ANCHORS,
        label="Hermes Hub bot handlers v1",
    )
    if changed:
        changes.append("Hermes Hub bot handlers v1")
    capabilities = r'''            # HERMES_HUB_BOTS_CAPABILITIES_BEGIN
            "bot_mode": __import__("hermes_hub_gateway.bot_profiles", fromlist=["readiness"]).readiness(self),
            # HERMES_HUB_BOTS_CAPABILITIES_END'''
    capability_anchor = '            "endpoints": {\n                "health": {"method": "GET", "path": "/health"},'
    if capability_anchor in text:
        text, changed = _upsert_versioned_block(
            text,
            begin=_BOTS_CAPABILITIES_BEGIN,
            end=_BOTS_CAPABILITIES_END,
            block=capabilities,
            anchor=capability_anchor,
            label="Hermes Hub bot capabilities v1",
        )
    else:
        # Newer upstream computes capabilities from feature flags + a separate
        # endpoint table, so keep the same contract in those two explicit anchors.
        modern_capabilities_anchor = (
            '            "endpoints": {name: {"method": m, "path": p} '
            'for name, (m, p) in _CAPABILITY_ENDPOINTS},'
        )
        if modern_capabilities_anchor in text:
            text, changed = _upsert_versioned_block(
                text,
                begin=_BOTS_CAPABILITIES_BEGIN,
                end=_BOTS_CAPABILITIES_END,
                block=capabilities,
                anchor=modern_capabilities_anchor,
                label="Hermes Hub bot capabilities v1",
            )
        else:
            # Newest upstream: feature-flagged endpoint table
            # ("endpoints": {name: {"method": entry[0], ...} for name, entry ...}).
            newest_capabilities_anchor = (
                '            "endpoints": {\n'
                '                name: {"method": entry[0], "path": entry[1]}\n'
            )
            if newest_capabilities_anchor in text:
                text, changed = _upsert_versioned_block(
                    text,
                    begin=_BOTS_CAPABILITIES_BEGIN,
                    end=_BOTS_CAPABILITIES_END,
                    block=capabilities,
                    anchor=newest_capabilities_anchor,
                    label="Hermes Hub bot capabilities v1",
                )
            else:
                raise PatchError("Patch anchor not found: Hermes Hub bot capabilities v1")
    if changed:
        changes.append("Hermes Hub bot capabilities v1")
    endpoint_entries = r'''                # HERMES_HUB_BOTS_ENDPOINTS_BEGIN
                "hub_bots": {"method": "GET", "path": "/v1/hub/bots"},
                "hub_bots_create": {"method": "POST", "path": "/v1/hub/bots"},
                "hub_bots_edit": {"method": "PATCH", "path": "/v1/hub/bots/{bot_name}"},
                "hub_bots_delete": {"method": "DELETE", "path": "/v1/hub/bots/{bot_name}"},
                "hub_bots_chat": {"method": "POST", "path": "/v1/hub/bots/{bot_name}/chat"},
                "hub_bots_group_turn": {"method": "POST", "path": "/v1/hub/bots/group-turn"},
                # HERMES_HUB_BOTS_ENDPOINTS_END'''
    endpoint_anchor = '                "models": {"method": "GET", "path": "/v1/models"},'
    if endpoint_anchor in text or _BOTS_ENDPOINTS_BEGIN in text:
        text, changed = _upsert_versioned_block(
            text,
            begin=_BOTS_ENDPOINTS_BEGIN,
            end=_BOTS_ENDPOINTS_END,
            block=endpoint_entries,
            anchor=endpoint_anchor,
            label="Hermes Hub bot endpoint capabilities v1",
        )
    elif "_CAPABILITY_ENDPOINTS = (" in text:
        modern_endpoint_block = r'''    # HERMES_HUB_BOTS_CAPABILITY_ENDPOINTS_BEGIN
    ("hub_bots", ("GET", "/v1/hub/bots")),
    ("hub_bots_create", ("POST", "/v1/hub/bots")),
    ("hub_bots_edit", ("PATCH", "/v1/hub/bots/{bot_name}")),
    ("hub_bots_delete", ("DELETE", "/v1/hub/bots/{bot_name}")),
    ("hub_bots_chat", ("POST", "/v1/hub/bots/{bot_name}/chat")),
    ("hub_bots_group_turn", ("POST", "/v1/hub/bots/group-turn")),
    # HERMES_HUB_BOTS_CAPABILITY_ENDPOINTS_END'''
        endpoint_markers = (
            "    # HERMES_HUB_BOTS_CAPABILITY_ENDPOINTS_BEGIN",
            "    # HERMES_HUB_BOTS_CAPABILITY_ENDPOINTS_END",
        )
        if endpoint_markers[0] in text:
            start = text.index(endpoint_markers[0])
            end = text.index(endpoint_markers[1], start) + len(endpoint_markers[1])
            current = text[start:end]
            if current != modern_endpoint_block:
                text = text[:start] + modern_endpoint_block + text[end:]
                changed = True
            else:
                changed = False
        else:
            # Le versioni recenti dell'agente cambiano l'ultima voce della
            # tupla: troviamo la parentesi di chiusura vera invece di
            # dipendere da una riga specifica.
            start = text.index("_CAPABILITY_ENDPOINTS = (")
            i = text.index("(", start)
            depth = 0
            quote = None
            while i < len(text):
                ch = text[i]
                if quote:
                    if ch == "\\":
                        i += 2
                        continue
                    if ch == quote:
                        quote = None
                elif ch in "'\"":
                    quote = ch
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            text = text[:i] + ",\n" + modern_endpoint_block + "\n" + text[i:]
            changed = True
    else:
        raise PatchError("Patch anchor not found: Hermes Hub bot endpoint capabilities v1")
    if changed:
        changes.append("Hermes Hub bot endpoint capabilities v1")
    if "def _http_route_table(self)" in text:
        routes = r'''        # HERMES_HUB_BOTS_DYNAMIC_ROUTES_BEGIN
        routes.extend([
            ("GET", "/v1/hub/bots", self._handle_hub_bot_request),
            ("POST", "/v1/hub/bots", self._handle_hub_bot_request),
            ("POST", "/v1/hub/bots/group-turn", self._handle_hub_bot_request),
            ("PATCH", "/v1/hub/bots/{bot_name}", self._handle_hub_bot_request),
            ("DELETE", "/v1/hub/bots/{bot_name}", self._handle_hub_bot_request),
            ("POST", "/v1/hub/bots/{bot_name}/chat", self._handle_hub_bot_request),
        ])
        # HERMES_HUB_BOTS_DYNAMIC_ROUTES_END'''
        text, changed = _upsert_versioned_block(
            text,
            begin=_BOTS_DYNAMIC_ROUTES_BEGIN,
            end=_BOTS_DYNAMIC_ROUTES_END,
            block=routes,
            anchor="        if _CRON_AVAILABLE:\n",
            label="Hermes Hub bot dynamic routes v1",
        )
    else:
        routes = r'''            # HERMES_HUB_BOTS_LEGACY_ROUTES_BEGIN
            self._app.router.add_get("/v1/hub/bots", self._handle_hub_bot_request)
            self._app.router.add_post("/v1/hub/bots", self._handle_hub_bot_request)
            self._app.router.add_post("/v1/hub/bots/group-turn", self._handle_hub_bot_request)
            self._app.router.add_patch("/v1/hub/bots/{bot_name}", self._handle_hub_bot_request)
            self._app.router.add_delete("/v1/hub/bots/{bot_name}", self._handle_hub_bot_request)
            self._app.router.add_post("/v1/hub/bots/{bot_name}/chat", self._handle_hub_bot_request)
            # HERMES_HUB_BOTS_LEGACY_ROUTES_END'''
        text, changed = _upsert_versioned_block(
            text,
            begin=_BOTS_LEGACY_ROUTES_BEGIN,
            end=_BOTS_LEGACY_ROUTES_END,
            block=routes,
            anchor='            self._app.router.add_get("/v1/capabilities", self._handle_capabilities)\n',
            label="Hermes Hub bot legacy routes v1",
        )
    if changed:
        changes.append("Hermes Hub bot routes v1")
    return text, changes


def _patch_dynamic_http_routes(text: str) -> tuple[str, bool]:
    """Add Hermes Hub routes to upstream's multiplex-aware route table."""
    if "def _http_route_table(self)" not in text:
        return text, False
    block = r'''        # HERMES_HUB_DYNAMIC_ROUTES_BEGIN
        routes.extend([
            ("POST", "/v1/hermes/native", self._handle_responses),
            ("GET", "/v1/hub/runtime", self._handle_hub_runtime),
            ("GET", "/v1/hub/hardware", self._handle_hub_hardware),
            ("GET", "/v1/hub/server/control", self._handle_hub_server_control),
            ("POST", "/v1/hub/server/action", self._handle_hub_server_action),
            ("POST", "/v1/hub/server/maintenance", self._handle_hub_server_maintenance),
            ("GET", "/v1/hub/audit", self._handle_get_hub_audit),
            ("POST", "/v1/hub/audit", self._handle_post_hub_audit),
            ("GET", "/v1/video/library", self._handle_video_library),
            ("GET", "/v1/image/library", self._handle_image_library),
            ("GET", "/v1/news/library", self._handle_news_library),
            ("POST", "/v1/media/upload", self._handle_hub_media_upload),
            ("GET", "/v1/media/{media_id:.*}", self._handle_hub_media),
            ("HEAD", "/v1/media/{media_id:.*}", self._handle_hub_media),
            ("GET", "/v1/hub/memory", self._handle_hub_memory),
            ("PATCH", "/v1/hub/memory", self._handle_patch_hub_memory),
            ("GET", "/v1/hub/state", self._handle_get_hub_state),
            ("POST", "/v1/hub/state", self._handle_post_hub_state),
            ("DELETE", "/v1/hub/state/{state_id}", self._handle_delete_hub_state),
            ("GET", "/v1/hub/sync", self._handle_get_hub_sync),
            ("GET", "/v1/hub/wellbeing", self._handle_get_hub_wellbeing),
            ("DELETE", "/v1/hub/wellbeing", self._handle_delete_hub_wellbeing),
            ("GET", "/v1/hub/wellbeing/daily/{date}", self._handle_get_hub_wellbeing_daily),
            ("PUT", "/v1/hub/wellbeing/daily/{date}", self._handle_put_hub_wellbeing_daily),
            ("DELETE", "/v1/hub/wellbeing/daily/{date}", self._handle_delete_hub_wellbeing_daily),
            ("GET", "/v1/hub/bot-groups", self._handle_get_hub_bot_groups),
            ("POST", "/v1/hub/bot-groups", self._handle_put_hub_bot_group),
            ("DELETE", "/v1/hub/bot-groups/{group_name}", self._handle_delete_hub_bot_group),
            ("GET", "/v1/hub/conversations", self._handle_get_hub_conversations),
            ("GET", "/v1/hub/conversations/events", self._handle_get_hub_conversations_events),
            ("POST", "/v1/hub/conversations/import", self._handle_post_hub_conversations_import),
            ("PUT", "/v1/hub/conversations/{conversation_id}", self._handle_put_hub_conversation),
            ("DELETE", "/v1/hub/conversations/{conversation_id}", self._handle_delete_hub_conversation),
            ("GET", "/v1/hub/notifications", self._handle_get_hub_notifications),
            ("POST", "/v1/hub/notifications", self._handle_post_hub_notification),
            ("PATCH", "/v1/hub/notifications/{notification_id}", self._handle_patch_hub_notification),
            ("POST", "/v1/audio/transcriptions", self._handle_audio_transcriptions),
            ("POST", "/v1/audio/speech", self._handle_audio_speech),
            ("GET", "/v1/engine/metrics", self._handle_engine_metrics),
            ("GET", "/v1/engine/gen-jobs", self._handle_engine_gen_jobs),
        ])
        # HERMES_HUB_DYNAMIC_ROUTES_END'''
    return _upsert_versioned_block(
        text,
        begin=_DYNAMIC_ROUTES_BEGIN,
        end=_DYNAMIC_ROUTES_END,
        block=block,
        anchor="        if _CRON_AVAILABLE:\n",
        label="dynamic HTTP route table",
    )


def _patch_wellbeing_v1(text: str) -> tuple[str, list[str]]:
    """Inject bounded daily wellbeing storage; never persist sensor-level records."""
    changes: list[str] = []
    runtime = r'''# WELLBEING_HERMES_HUB_RUNTIME_BEGIN
def _hermes_hub_wellbeing_date(value: Any) -> str:
    import re as _re
    date = str(value or "").strip()
    if not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise ValueError("date must use YYYY-MM-DD")
    return date


def _hermes_hub_wellbeing_number(value: Any, low: float, high: float) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("wellbeing values must be numeric")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")) or number < low or number > high:
        raise ValueError("wellbeing value out of range")
    return number


def _hermes_hub_normalize_wellbeing(date: str, raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("JSON body must be an object")
    if raw.get("raw_records") not in (None, [], {}):
        raise ValueError("raw_records are not accepted; send daily aggregates only")
    requested = str(raw.get("date") or date).strip()
    if requested != date:
        raise ValueError("body date does not match route date")
    summary = raw.get("summary")
    if not isinstance(summary, dict):
        raise ValueError("summary must be an object")
    heart = summary.get("heart_rate_bpm")
    if heart is None:
        heart = {}
    if not isinstance(heart, dict):
        raise ValueError("heart_rate_bpm must be an object")
    steps = _hermes_hub_wellbeing_number(summary.get("steps"), 0, 2_000_000)
    calories = _hermes_hub_wellbeing_number(summary.get("active_calories_kcal"), 0, 100_000)
    sleep = _hermes_hub_wellbeing_number(summary.get("sleep_minutes"), 0, 2_400)
    workout_minutes = _hermes_hub_wellbeing_number(summary.get("workout_minutes"), 0, 2_400)
    workout_count = _hermes_hub_wellbeing_number(summary.get("workout_count"), 0, 100)
    average = _hermes_hub_wellbeing_number(heart.get("average"), 10, 300)
    minimum = _hermes_hub_wellbeing_number(heart.get("min"), 10, 300)
    maximum = _hermes_hub_wellbeing_number(heart.get("max"), 10, 300)
    if average is not None and minimum is not None and average < minimum:
        raise ValueError("heart rate average cannot be lower than minimum")
    if average is not None and maximum is not None and average > maximum:
        raise ValueError("heart rate average cannot exceed maximum")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValueError("heart rate minimum cannot exceed maximum")
    return {
        "date": date,
        "zone_id": str(raw.get("zone_id") or "")[:128],
        "collected_at": str(raw.get("collected_at") or "")[:128],
        "source": str(raw.get("source") or "health_connect")[:80],
        "summary": {
            "steps": int(steps) if steps is not None else None,
            "active_calories_kcal": calories,
            "sleep_minutes": int(sleep) if sleep is not None else None,
            "workout_minutes": int(workout_minutes) if workout_minutes is not None else None,
            "workout_count": int(workout_count) if workout_count is not None else None,
            "heart_rate_bpm": {"average": average, "min": minimum, "max": maximum},
        },
        "wellness_only": True,
        "updated_at": time.time(),
    }


def _hermes_hub_wellbeing_payload(days: int = 30) -> Dict[str, Any]:
    path = _hermes_hub_storage_path("HERMES_HUB_WELLBEING_PATH", "hub_wellbeing.json")
    payload = _hermes_hub_read_json(path, {"items": []})
    items = [item for item in payload.get("items", []) if isinstance(item, dict)]
    retention_days = _hermes_hub_env_int("HERMES_HUB_WELLBEING_RETENTION_DAYS", 90, 1, 3650)
    cutoff = time.time() - retention_days * 86400
    items = [item for item in items if float(item.get("updated_at") or 0) >= cutoff]
    items.sort(key=lambda item: str(item.get("date") or ""), reverse=True)
    return {"object": "hermes.hub.wellbeing", "status": "ok", "wellness_only": True, "items": items[:max(1, min(days, 366))]}


def _hermes_hub_put_wellbeing(date: str, raw: Any) -> Dict[str, Any]:
    item = _hermes_hub_normalize_wellbeing(date, raw)
    current = _hermes_hub_wellbeing_payload(3660)
    by_date = {str(existing.get("date")): existing for existing in current.get("items", []) if isinstance(existing, dict)}
    by_date[date] = item
    items = sorted(by_date.values(), key=lambda existing: str(existing.get("date") or ""), reverse=True)
    _hermes_hub_write_json(
        _hermes_hub_storage_path("HERMES_HUB_WELLBEING_PATH", "hub_wellbeing.json"),
        {"items": items, "updated_at": time.time()},
    )
    _hermes_hub_audit_event({"event": "hub.wellbeing.upsert", "summary": f"daily aggregate {date}", "device": "android", "risk": "sensitive", "metadata": {"date": date}})
    return {"object": "hermes.hub.wellbeing.daily", "status": "ok", "item": item}


def _hermes_hub_delete_wellbeing(date: str) -> Dict[str, Any]:
    current = _hermes_hub_wellbeing_payload(3660)
    items = [item for item in current.get("items", []) if str(item.get("date") or "") != date]
    _hermes_hub_write_json(
        _hermes_hub_storage_path("HERMES_HUB_WELLBEING_PATH", "hub_wellbeing.json"),
        {"items": items, "updated_at": time.time()},
    )
    _hermes_hub_audit_event({"event": "hub.wellbeing.delete", "summary": f"daily aggregate {date}", "device": "android", "risk": "sensitive", "metadata": {"date": date}})
    return {"object": "hermes.hub.wellbeing.daily.delete", "status": "ok", "deleted": True, "date": date}


def _hermes_hub_delete_all_wellbeing() -> Dict[str, Any]:
    _hermes_hub_write_json(
        _hermes_hub_storage_path("HERMES_HUB_WELLBEING_PATH", "hub_wellbeing.json"),
        {"items": [], "updated_at": time.time()},
    )
    _hermes_hub_audit_event({"event": "hub.wellbeing.delete_all", "summary": "all daily aggregates", "device": "android", "risk": "sensitive"})
    return {"object": "hermes.hub.wellbeing.delete", "status": "ok", "deleted_all": True}


def _hermes_hub_wellbeing_io(action: str, date: str = "", payload: Any = None) -> Dict[str, Any]:
    import threading as _threading

    global _hermes_hub_wellbeing_io_lock
    if "_hermes_hub_wellbeing_io_lock" not in globals():
        _hermes_hub_wellbeing_io_lock = _threading.RLock()
    with _hermes_hub_wellbeing_io_lock:
        if action == "list":
            return _hermes_hub_wellbeing_payload(int(payload or 30))
        if action == "get":
            current = _hermes_hub_wellbeing_payload(3660)
            item = next((entry for entry in current.get("items", []) if str(entry.get("date") or "") == date), None)
            if item is None:
                raise KeyError(date)
            return {"object": "hermes.hub.wellbeing.daily", "status": "ok", "item": item}
        if action == "put":
            return _hermes_hub_put_wellbeing(date, payload)
        if action == "delete":
            return _hermes_hub_delete_wellbeing(date)
        if action == "delete_all":
            return _hermes_hub_delete_all_wellbeing()
        raise ValueError("unsupported wellbeing operation")
# WELLBEING_HERMES_HUB_RUNTIME_END'''
    text, changed = _upsert_versioned_block(
        text,
        begin=_WELLBEING_RUNTIME_BEGIN,
        end=_WELLBEING_RUNTIME_END,
        block=runtime,
        anchor="def _hermes_hub_number(value: Any, fallback: float = 0.0) -> float:\n",
        label="wellbeing daily aggregate storage v1",
    )
    if changed:
        changes.append("wellbeing daily aggregate storage v1")

    handlers = r'''    # HERMES_HUB_WELLBEING_HANDLERS_BEGIN
    async def _handle_get_hub_wellbeing(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            days = int(request.query.get("days", "30"))
            loop = asyncio.get_running_loop()
            payload = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_wellbeing_io, "list", "", days),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            return web.json_response(payload)
        except ValueError:
            return web.json_response({"error": "days must be an integer"}, status=400)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Wellbeing store timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Wellbeing store unavailable", "detail": str(exc)}, status=500)

    async def _handle_delete_hub_wellbeing(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            loop = asyncio.get_running_loop()
            result = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_wellbeing_io, "delete_all"),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            return web.json_response(result)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Wellbeing store timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Wellbeing delete failed", "detail": str(exc)}, status=500)

    async def _handle_get_hub_wellbeing_daily(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            date = _hermes_hub_wellbeing_date(request.match_info.get("date"))
            loop = asyncio.get_running_loop()
            payload = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_wellbeing_io, "get", date),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            return web.json_response(payload)
        except KeyError:
            return web.json_response({"error": "Wellbeing day not found", "date": date}, status=404)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Wellbeing store timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Wellbeing store unavailable", "detail": str(exc)}, status=500)

    async def _handle_put_hub_wellbeing_daily(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        if request.content_length is None:
            return web.json_response({"error": "Content-Length required for wellbeing payload"}, status=411)
        if request.content_length > 64 * 1024:
            return web.json_response({"error": "Wellbeing payload too large"}, status=413)
        try:
            date = _hermes_hub_wellbeing_date(request.match_info.get("date"))
            body = await request.json()
            loop = asyncio.get_running_loop()
            result = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_wellbeing_io, "put", date, body),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            return web.json_response(result)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Wellbeing store timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Wellbeing update failed", "detail": str(exc)}, status=500)

    async def _handle_delete_hub_wellbeing_daily(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            date = _hermes_hub_wellbeing_date(request.match_info.get("date"))
            loop = asyncio.get_running_loop()
            result = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_wellbeing_io, "delete", date),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            return web.json_response(result)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Wellbeing store timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Wellbeing delete failed", "detail": str(exc)}, status=500)
    # HERMES_HUB_WELLBEING_HANDLERS_END'''
    text, changed = _upsert_versioned_block(
        text,
        begin=_WELLBEING_HANDLERS_BEGIN,
        end=_WELLBEING_HANDLERS_END,
        block=handlers,
        anchor=_HANDLE_MODELS_ANCHORS,
        label="wellbeing authenticated handlers v1",
    )
    if changed:
        changes.append("wellbeing authenticated handlers v1")

    if (
        '"hub_wellbeing": {"method": "GET/PUT/DELETE", "path": "/v1/hub/wellbeing"}' not in text
        and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
    ):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+"hub_state": \{"method": "GET/POST", "path": "/v1/hub/state"\},\n)',
            r'\1                "hub_wellbeing": {"method": "GET/PUT/DELETE", "path": "/v1/hub/wellbeing"},' "\n",
            "capabilities wellbeing endpoint",
        )
        changes.append("capabilities wellbeing endpoint")

    if not _route_registered(text, "GET", "/v1/hub/wellbeing", "_handle_get_hub_wellbeing"):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_get\("/v1/hub/state", self\._handle_get_hub_state\)\n)',
            r'\1'
            r'            self._app.router.add_get("/v1/hub/wellbeing", self._handle_get_hub_wellbeing)' "\n"
            r'            self._app.router.add_delete("/v1/hub/wellbeing", self._handle_delete_hub_wellbeing)' "\n"
            r'            self._app.router.add_get("/v1/hub/wellbeing/daily/{date}", self._handle_get_hub_wellbeing_daily)' "\n"
            r'            self._app.router.add_put("/v1/hub/wellbeing/daily/{date}", self._handle_put_hub_wellbeing_daily)' "\n"
            r'            self._app.router.add_delete("/v1/hub/wellbeing/daily/{date}", self._handle_delete_hub_wellbeing_daily)' "\n",
            "router wellbeing endpoints",
        )
        changes.append("router wellbeing endpoints")
    elif not _route_registered(text, "DELETE", "/v1/hub/wellbeing", "_handle_delete_hub_wellbeing"):
        text, _ = _replace_once(
            text,
            '            self._app.router.add_get("/v1/hub/wellbeing", self._handle_get_hub_wellbeing)\n',
            '            self._app.router.add_get("/v1/hub/wellbeing", self._handle_get_hub_wellbeing)\n'
            '            self._app.router.add_delete("/v1/hub/wellbeing", self._handle_delete_hub_wellbeing)\n',
            "router wellbeing collection delete endpoint",
        )
        changes.append("router wellbeing collection delete endpoint")
    return text, changes


_BOT_GROUPS_PROFILE_RE = r"[a-z0-9][a-z0-9_-]{0,63}"


def _patch_bot_groups_v1(text: str) -> tuple[str, list[str]]:
    """Server-synced Hermes bot groups (GET/POST/DELETE /v1/hub/bot-groups).

    Stessa discriminazione della lista Android (nome + 2..6 membri con
    identity_key "connection_id::profile"), storage JSON limitato e atomico,
    auth identica agli altri endpoint hub. I membri possono puntare anche a
    connessioni remote: nessuna validazione vs roster locale.
    """
    changes: list[str] = []
    runtime = r'''# HERMES_HUB_BOT_GROUPS_RUNTIME_BEGIN
def _hermes_hub_normalize_bot_group_member(raw: Any) -> Dict[str, str]:
    if not isinstance(raw, dict):
        raise ValueError("member must be an object")
    connection_id = str(raw.get("connection_id") or raw.get("connectionId") or "").strip()
    if not connection_id or re.search(r"[\r\n\\]", connection_id):
        raise ValueError("member connection_id missing or invalid")
    connection_id = connection_id[:128]
    profile = str(raw.get("profile") or "").strip().lower()[:80]
    if not re.fullmatch(_hermes_hub_bot_groups_profile_re(), profile):
        raise ValueError("member profile invalid")
    display_name = str(raw.get("display_name") or raw.get("displayName") or "").strip()[:160] or profile
    handle = str(raw.get("handle") or "").strip().lstrip("@")[:80] or profile
    return {
        "connection_id": connection_id,
        "profile": profile,
        "display_name": display_name,
        "handle": handle,
        "identity_key": f"{connection_id}::{profile}",
    }


def _hermes_hub_bot_groups_profile_re() -> Any:
    import re as _re_mod
    return _re_mod.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


def _hermes_hub_normalize_bot_group(raw: Any) -> Dict[str, Any]:
    import re as _re_mod

    if not isinstance(raw, dict):
        raise ValueError("JSON body must be an object")
    name = str(raw.get("name") or raw.get("group_name") or "").strip()
    if not name or len(name) > 160 or any(ch in name for ch in ("\r", "\n")):
        raise ValueError("group name must be 1..160 chars without newlines")
    members_raw = raw.get("members")
    if not isinstance(members_raw, list):
        raise ValueError("members must be an array")
    if not 2 <= len(members_raw) <= 6:
        raise ValueError("a Hermes group needs 2..6 members")
    members: list[Dict[str, str]] = []
    seen: set[str] = set()
    for entry in members_raw:
        member = _hermes_hub_normalize_bot_group_member(entry)
        key = str(member["identity_key"]).casefold()
        if key in seen:
            raise ValueError("duplicate group member identity")
        seen.add(key)
        members.append(member)
    return {"name": name, "members": members}


def _hermes_hub_bot_groups_path() -> "Path":
    return _hermes_hub_storage_path("HERMES_HUB_BOT_GROUPS_PATH", "hub_bot_groups.json")


def _hermes_hub_bot_groups_payload() -> Dict[str, Any]:
    current = _hermes_hub_read_json(_hermes_hub_bot_groups_path(), {"items": []})
    items = [item for item in current.get("items", []) if isinstance(item, dict) and item.get("name")]
    items.sort(key=lambda item: str(item.get("name")).casefold())
    return {"object": "hermes.hub.bot-groups", "status": "ok", "items": items[:200]}


def _hermes_hub_put_bot_group(raw: Any) -> Dict[str, Any]:
    group = _hermes_hub_normalize_bot_group(raw)
    key = str(group["name"]).casefold()
    current = _hermes_hub_read_json(_hermes_hub_bot_groups_path(), {"items": []})
    items = [
        item
        for item in current.get("items", [])
        if isinstance(item, dict) and str(item.get("name") or "").casefold() != key
    ]
    items.append(group)
    if len(items) > 200:
        raise ValueError("too many groups (max 200)")
    items.sort(key=lambda item: str(item.get("name")).casefold())
    _hermes_hub_write_json(_hermes_hub_bot_groups_path(), {"items": items, "updated_at": time.time()})
    _hermes_hub_audit_event({"event": "hub.bot-groups.upsert", "summary": str(group["name"])[:160], "risk": "low",
                             "metadata": {"members": len(group["members"])}})
    return {"object": "hermes.hub.bot-group", "status": "ok", "item": group}


def _hermes_hub_delete_bot_group(name: str) -> Dict[str, Any]:
    key = str(name or "").strip().casefold()
    current = _hermes_hub_read_json(_hermes_hub_bot_groups_path(), {"items": []})
    kept = [
        item
        for item in current.get("items", [])
        if isinstance(item, dict) and str(item.get("name") or "").casefold() != key
    ]
    if len(kept) == len(current.get("items", [])):
        raise KeyError(name)
    _hermes_hub_write_json(_hermes_hub_bot_groups_path(), {"items": kept, "updated_at": time.time()})
    _hermes_hub_audit_event({"event": "hub.bot-groups.delete", "summary": key[:160], "risk": "low"})
    return {"object": "hermes.hub.bot-groups.delete", "status": "ok", "deleted": True, "name": str(name or "").strip()}


def _hermes_hub_bot_groups_io(action: str, name: str = "", payload: Any = None) -> Dict[str, Any]:
    import threading as _threading

    global _hermes_hub_bot_groups_io_lock
    if "_hermes_hub_bot_groups_io_lock" not in globals():
        _hermes_hub_bot_groups_io_lock = _threading.RLock()
    with _hermes_hub_bot_groups_io_lock:
        if action == "list":
            return _hermes_hub_bot_groups_payload()
        if action == "put":
            return _hermes_hub_put_bot_group(payload)
        if action == "delete":
            return _hermes_hub_delete_bot_group(name)
        raise ValueError("unsupported bot group operation")
# HERMES_HUB_BOT_GROUPS_RUNTIME_END'''
    text, changed = _upsert_versioned_block(
        text,
        begin=_BOT_GROUPS_RUNTIME_BEGIN,
        end=_BOT_GROUPS_RUNTIME_END,
        block=runtime,
        anchor="def _hermes_hub_number(value: Any, fallback: float = 0.0) -> float:\n",
        label="bot groups server storage v1",
    )
    if changed:
        changes.append("bot groups server storage v1")

    handlers = r'''    # HERMES_HUB_BOT_GROUPS_HANDLERS_BEGIN
    async def _handle_get_hub_bot_groups(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            loop = asyncio.get_running_loop()
            payload = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_bot_groups_io, "list"),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            return web.json_response(payload)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Bot groups store timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Bot groups store unavailable", "detail": str(exc)}, status=500)

    async def _handle_put_hub_bot_group(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        if request.content_length is None:
            return web.json_response({"error": "Content-Length required for bot group payload"}, status=411)
        if request.content_length > 64 * 1024:
            return web.json_response({"error": "Bot group payload too large"}, status=413)
        try:
            body = await request.json()
            group = body.get("group") if isinstance(body, dict) and isinstance(body.get("group"), dict) else body
            loop = asyncio.get_running_loop()
            result = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_bot_groups_io, "put", "", group),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            return web.json_response(result, status=201)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Bot groups store timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Bot group update failed", "detail": str(exc)}, status=500)

    async def _handle_delete_hub_bot_group(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        name = request.match_info.get("group_name", "")
        try:
            loop = asyncio.get_running_loop()
            result = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_bot_groups_io, "delete", name),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 30, 2, 300),
            )
            return web.json_response(result)
        except KeyError:
            return web.json_response({"error": "Bot group not found", "name": name}, status=404)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Bot groups store timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Bot group delete failed", "detail": str(exc)}, status=500)
    # HERMES_HUB_BOT_GROUPS_HANDLERS_END'''
    text, changed = _upsert_versioned_block(
        text,
        begin=_BOT_GROUPS_HANDLERS_BEGIN,
        end=_BOT_GROUPS_HANDLERS_END,
        block=handlers,
        anchor=_HANDLE_MODELS_ANCHORS,
        label="bot groups authenticated handlers v1",
    )
    if changed:
        changes.append("bot groups authenticated handlers v1")

    if (
        '"hub_bot_groups": {"method": "GET/POST/DELETE", "path": "/v1/hub/bot-groups"}' not in text
        and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
    ):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+"hub_wellbeing": \{"method": "GET/PUT/DELETE", "path": "/v1/hub/wellbeing"\},\n)',
            r'\1                "hub_bot_groups": {"method": "GET/POST/DELETE", "path": "/v1/hub/bot-groups"},' "\n",
            "capabilities bot groups endpoint",
        )
        changes.append("capabilities bot groups endpoint")

    if _route_registered(text, "GET", "/v1/hub/bot-groups", "_handle_get_hub_bot_groups"):
        return text, changes
    legacy_anchor = '            self._app.router.add_get("/v1/hub/wellbeing/daily/{date}", self._handle_get_hub_wellbeing_daily)\n'
    if legacy_anchor in text:
        # Legacy layout: static router lines; segue lo stesso schema wellbeing.
        text, _ = _replace_once(
            text,
            legacy_anchor,
            legacy_anchor
            + '            self._app.router.add_get("/v1/hub/bot-groups", self._handle_get_hub_bot_groups)\n'
            + '            self._app.router.add_post("/v1/hub/bot-groups", self._handle_put_hub_bot_group)\n'
            + '            self._app.router.add_delete("/v1/hub/bot-groups/{group_name}", self._handle_delete_hub_bot_group)\n'
            + "    " + _BOT_GROUPS_ROUTE_MARKER + "\n",
            "router bot groups endpoints",
        )
        changes.append("router bot groups endpoints")
    if _BOT_GROUPS_ROUTE_MARKER not in text:
        raise PatchError("Patch anchor not found: bot groups routes (dynamic table or legacy router)")
    return text, changes


def _patch_sqlite_sync_v1(text: str) -> tuple[str, list[str]]:
    """Wire the modular SQLite/sync runtime into the generated upstream app.

    The generated code only performs composition and compatibility delegation;
    migrations, LWW, tombstones, and revision serialization live in the
    packaged ``hermes_hub_gateway`` module.
    """
    changes: list[str] = []
    runtime = r'''# HERMES_HUB_SQLITE_SYNC_V1
def _hermes_hub_gateway_runtime_store():
    """Load the packaged Hub runtime lazily so upstream import stays cheap."""
    global _hermes_hub_sqlite_runtime_store
    if "_hermes_hub_sqlite_runtime_store" in globals():
        return _hermes_hub_sqlite_runtime_store
    import importlib.util as _importlib_util
    import sys as _sys
    from pathlib import Path as _Path

    roots = []
    configured = os.environ.get("HERMES_HUB_GATEWAY_PACKAGE", "").strip()
    if configured:
        roots.append(_Path(configured).expanduser())
    roots.extend([
        _Path.home() / ".local" / "share" / "hermes-hub-gateway" / "current",
        _Path(__file__).resolve().parent,
    ])
    selected_candidate = None
    for root in roots:
        for candidate in (root, root / "scripts"):
            if (candidate / "hermes_hub_gateway").is_dir():
                selected_candidate = candidate
                break
        if selected_candidate is not None:
            break

    if selected_candidate is not None:
        selected_path = str(selected_candidate)
        if selected_path in _sys.path:
            _sys.path.remove(selected_path)
        _sys.path.insert(0, selected_path)

    if selected_candidate is None and _importlib_util.find_spec("hermes_hub_gateway") is None:
        # Legacy-install compatibility: no modular package shipped yet.
        _hermes_hub_sqlite_runtime_store = None
        return None

    # Package presence is authoritative. Import/init/migration failures must
    # propagate so callers fail closed instead of silently returning JSON data.
    from hermes_hub_gateway.infrastructure.runtime_store import HubRuntimeStore

    _hermes_hub_sqlite_runtime_store = HubRuntimeStore.from_environment()
    return _hermes_hub_sqlite_runtime_store


def _hermes_hub_sqlite_source(env_name, default_name):
    return _hermes_hub_storage_path(env_name, default_name)


def _hermes_hub_request_context(request=None):
    try:
        import contextvars as _contextvars
        from hermes_hub_gateway.modules.protocol import CorrelationContext, new_correlation_context
        if "_hermes_hub_request_context_var" not in globals():
            globals()["_hermes_hub_request_context_var"] = _contextvars.ContextVar(
                "hermes_hub_request_context", default=None
            )
        current = globals()["_hermes_hub_request_context_var"].get()
        if current is not None:
            return current
        if request is not None:
            request_id = request.headers.get("X-Hermes-Request-Id") or request.headers.get("X-Request-Id")
            correlation_id = request.headers.get("X-Hermes-Correlation-Id") or request_id
            if request_id and correlation_id:
                value = CorrelationContext(str(request_id).strip(), str(correlation_id).strip())
                globals()["_hermes_hub_request_context_var"].set(value)
                return value
        return new_correlation_context()
    except Exception:
        return None


def _hermes_hub_bind_request_context(request):
    _hermes_hub_request_context(request)


def _hermes_hub_sync_payload(since, limit=500, max_bytes=None):
    runtime = _hermes_hub_gateway_runtime_store()
    if runtime is None:
        return {
            "object": "hermes.hub.sync",
            "protocol_version": 1,
            "since": since,
            "revision": 0,
            "next_revision": since,
            "has_more": False,
            "storage": "json-legacy",
            "changes": [],
        }
    return runtime.changes_since(since, limit, max_bytes=max_bytes)


_hermes_hub_legacy_conversations_payload = _hermes_hub_conversations_payload
_hermes_hub_legacy_merge_conversations = _hermes_hub_merge_conversations
_hermes_hub_legacy_delete_conversation = _hermes_hub_delete_conversation
_hermes_hub_legacy_state_payload = _hermes_hub_state_payload
_hermes_hub_legacy_add_state = _hermes_hub_add_state
_hermes_hub_legacy_delete_state = _hermes_hub_delete_state
_hermes_hub_legacy_event_payload = _hermes_hub_conversation_event_payload


def _hermes_hub_conversations_payload(cursor=None, max_bytes=None):
    runtime = _hermes_hub_gateway_runtime_store()
    if runtime is not None:
        return runtime.conversations_payload(
            _hermes_hub_sqlite_source("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json"),
            cursor=cursor,
            max_bytes=max_bytes,
        )
    return _hermes_hub_legacy_conversations_payload()


def _hermes_hub_merge_conversations(incoming):
    runtime = _hermes_hub_gateway_runtime_store()
    if runtime is not None:
        values = incoming if isinstance(incoming, list) else []
        return runtime.merge_conversations(
            _hermes_hub_sqlite_source("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json"),
            values,
        )
    return _hermes_hub_legacy_merge_conversations(incoming)


def _hermes_hub_delete_conversation(conversation_id):
    runtime = _hermes_hub_gateway_runtime_store()
    if runtime is not None:
        return runtime.delete_conversation(
            _hermes_hub_sqlite_source("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json"),
            conversation_id,
        )
    return _hermes_hub_legacy_delete_conversation(conversation_id)


def _hermes_hub_state_payload():
    runtime = _hermes_hub_gateway_runtime_store()
    if runtime is not None:
        return runtime.state_payload(_hermes_hub_sqlite_source("HERMES_HUB_STATE_PATH", "hub_state.json"))
    return _hermes_hub_legacy_state_payload()


def _hermes_hub_add_state(payload):
    runtime = _hermes_hub_gateway_runtime_store()
    if runtime is not None:
        return runtime.add_state(
            _hermes_hub_sqlite_source("HERMES_HUB_STATE_PATH", "hub_state.json"),
            payload if isinstance(payload, dict) else {},
        )
    return _hermes_hub_legacy_add_state(payload)


def _hermes_hub_delete_state(state_id):
    runtime = _hermes_hub_gateway_runtime_store()
    if runtime is not None:
        return runtime.delete_state(
            _hermes_hub_sqlite_source("HERMES_HUB_STATE_PATH", "hub_state.json"),
            state_id,
        )
    return _hermes_hub_legacy_delete_state(state_id)


def _hermes_hub_conversation_event_payload(reason, result=None):
    base = _hermes_hub_legacy_event_payload(reason, result)
    runtime = _hermes_hub_gateway_runtime_store()
    if runtime is None:
        return base
    try:
        from hermes_hub_gateway.modules.protocol import build_event_envelope
        revision = int((result or {}).get("revision") or runtime.sqlite.current_revision())
        envelope = build_event_envelope(
            event_type="hub.conversations.updated",
            payload=dict(base),
            sequence=revision,
            context=_hermes_hub_request_context(),
            source_type="hermes-gateway",
        )
        return {**base, **envelope}
    except Exception:
        return base

'''
    if _SQLITE_SYNC_MARKER not in text:
        text += "\n\n" + runtime.rstrip() + "\n"
        changes.append("SQLite Hub state and revision sync runtime")

    runtime_store_start = runtime.index("def _hermes_hub_gateway_runtime_store():")
    runtime_store_end = runtime.index("def _hermes_hub_sqlite_source(", runtime_store_start)
    desired_runtime_store = runtime[runtime_store_start:runtime_store_end]
    runtime_store_match = re.search(
        r"(?ms)^def _hermes_hub_gateway_runtime_store\(\):\n.*?(?=^def _hermes_hub_sqlite_source\()",
        text,
    )
    if runtime_store_match and runtime_store_match.group(0) != desired_runtime_store:
        text = (
            text[:runtime_store_match.start()]
            + desired_runtime_store
            + text[runtime_store_match.end():]
        )
        changes.append("SQLite runtime package precedence")

    handler = '''    async def _handle_get_hub_sync(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        _hermes_hub_bind_request_context(request)
        try:
            since = int(request.query.get("since", request.query.get("revision", "0")) or 0)
            limit = int(request.query.get("limit", "500") or 500)
            max_bytes_raw = request.query.get("max_bytes") or ""
            max_bytes = int(max_bytes_raw) if max_bytes_raw else None
        except (TypeError, ValueError):
            return web.json_response({"error": "since, limit and max_bytes must be integers"}, status=400)
        if since < 0 or limit < 1 or (max_bytes is not None and max_bytes < 0):
            return web.json_response(
                {"error": "since must be non-negative and limit/max_bytes must be non-negative"}, status=400
            )
        try:
            # Serialize off the event loop: large payloads and hub_changes SELECTs
            # must not stall concurrent SSE/chat streams.
            loop = asyncio.get_running_loop()
            payload = await asyncio.wait_for(
                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_sync_payload, since, limit, max_bytes),
                timeout=_hermes_hub_env_int("HERMES_HUB_STORE_TIMEOUT_SECONDS", 120, 5, 900),
            )
            return web.json_response(payload)
        except asyncio.TimeoutError:
            return web.json_response({"error": "Hub sync timed out"}, status=504)
        except Exception as exc:
            return web.json_response({"error": "Hub sync unavailable", "detail": str(exc)[:240]}, status=503)

'''
    handler_anchor = _resolve_first_present(
        text,
        _HANDLE_MODELS_ANCHORS,
        "Patch anchor not found or ambiguous: Hub sync endpoint handler",
    )
    if "async def _handle_get_hub_sync" in text:
        # Desired-state upgrade: regenerate an existing handler so older
        # installs pick up the executor paging without reinstalling from scratch.
        desired_handler = handler.rstrip() + "\n\n"
        start = text.find("    async def _handle_get_hub_sync")
        if start >= 0:
            end = text.find("\n    async def ", start + 4)
            if end < 0:
                end = len(text)
            existing = text[start:end]
            if existing.strip() != desired_handler.strip():
                text = text.replace(existing, desired_handler, 1)
                changes.append("Hub sync endpoint executor paging")
    else:
        text, _ = _replace_once(text, handler_anchor, handler + handler_anchor, "Hub sync endpoint handler")
        changes.append("Hub sync endpoint handler")

    if '"hub_sync": True,' not in text:
        if '                "hub_state": True,\n' in text:
            text = text.replace(
                '                "hub_state": True,\n',
                '                "hub_state": True,\n                "hub_sync": True,\n',
                1,
            )
        else:
            text, _ = _replace_regex_once(
                text,
                r'(^\s+(?:"features": \{|features = \{)\n)',
                r'\1                "hub_sync": True,' "\n",
                "capabilities Hub sync feature",
            )
        changes.append("capabilities Hub sync feature")

    if (
        '"hub_sync": {"method": "GET", "path": "/v1/hub/sync?since=revision"}' not in text
        and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
    ):
        hub_state_endpoint = r'(^\s+"hub_state": \{"method": "GET/POST", "path": "/v1/hub/state"\},\n)'
        text, _ = _replace_regex_once(
            text,
            hub_state_endpoint,
            r'\1'
            r'                "hub_sync": {"method": "GET", "path": "/v1/hub/sync?since=revision"},' "\n",
            "capabilities Hub sync endpoint",
        )
        changes.append("capabilities Hub sync endpoint")

    if not _route_registered(text, "GET", "/v1/hub/sync", "_handle_get_hub_sync"):
        state_route = r'(^\s+self\._app\.router\.add_get\("/v1/hub/state", self\._handle_get_hub_state\)\n)'
        text, _ = _replace_regex_once(
            text,
            state_route,
            r'\1'
            r'            self._app.router.add_get("/v1/hub/sync", self._handle_get_hub_sync)' "\n",
            "router Hub sync endpoint",
        )
        changes.append("router Hub sync endpoint")

    for handler_name in (
        "_handle_get_hub_conversations",
        "_handle_get_hub_conversations_events",
        "_handle_put_hub_conversation",
        "_handle_post_hub_conversation",
        "_handle_post_hub_conversations_import",
        "_handle_delete_hub_conversation",
        "_handle_get_hub_state",
        "_handle_post_hub_state",
        "_handle_delete_hub_state",
    ):
        definition = f'    async def {handler_name}'
        start = text.find(definition)
        if start < 0:
            continue
        end = text.find("\n    async def ", start + len(definition))
        if end < 0:
            end = len(text)
        segment = text[start:end]
        if "_hermes_hub_bind_request_context(request)" in segment:
            continue
        auth_line = "        auth_error = self._check_auth(request)\n"
        if auth_line in segment:
            segment = segment.replace(auth_line, auth_line + "        _hermes_hub_bind_request_context(request)\n", 1)
            text = text[:start] + segment + text[end:]

    return text, changes


def _patch_run_fanout_v1(text: str) -> tuple[str, list[str]]:
    """HERMES_HUB_RUN_FANOUT_V1: la run di /api/sessions/{id}/chat/stream diventa osservabile
    da un secondo device (HermesChat): fan-out verso GET /v1/runs/{id}/events (replay) e
    active_run nel dettaglio sessione, cosi' l'app aperta trova il run vivo, lo segue e
    accoda i nuovi messaggi. Ogni pezzo ha il suo probe: idempotente, fail-closed."""
    if "class _SessionEventQueue" not in text:
        # Upstream senza stream coda (fixture storiche / API server pre-run): nil.
        return text, []
    changes: list[str] = []

    init_old = '''    def __init__(self, session_id: str, run_id: str):
        self.loop = asyncio.get_running_loop()
        self.queue: asyncio.Queue[Optional[tuple[str, dict[str, Any]]]] = asyncio.Queue()
        self.session_id = session_id
        self.run_id = run_id
        self.seq = 0
'''
    init_new = '''    def __init__(self, session_id: str, run_id: str, fan=None):
        self.loop = asyncio.get_running_loop()
        self.queue: asyncio.Queue[Optional[tuple[str, dict[str, Any]]]] = asyncio.Queue()
        self.session_id = session_id
        self.run_id = run_id
        # Fan-out opzionale verso _RunStream: ogni frame stampato qui viene rispecchiato
        # su GET /v1/runs/{run_id}/events, cosi' un secondo device (HermesChat) aggancia
        # la stessa run viva con replay. HERMES_HUB_RUN_FANOUT_V1.
        self.fan = fan
        self.seq = 0
'''
    if "        self.fan = fan\n        self.seq = 0\n" not in text:
        if text.count(init_old) != 1:
            raise PatchError("Patch anchor not found or ambiguous: _SessionEventQueue fan init")
        text = text.replace(init_old, init_new, 1)
        changes.append("_SessionEventQueue fan-out init")

    payload_old = '''        payload.setdefault("ts", time.time())
        return name, payload

    def enqueue(self, name: str, payload: dict[str, Any]) -> None:
'''
    payload_new = '''        payload.setdefault("ts", time.time())
        if self.fan is not None:
            self._fan_publish(name, payload)
        return name, payload

    def _fan_publish(self, name: str, payload: dict[str, Any]) -> None:
        """Mirror one frame onto the run's fan-out transport, on the owning loop, like queue
        puts. A transport failure must never break the run or the primary stream."""
        fan = self.fan
        if fan is None:
            return
        frame = {**payload, "event": name}
        try:
            try:
                running_loop = asyncio.get_running_loop()
            except RuntimeError:
                running_loop = None
            if running_loop is self.loop:
                fan.put_nowait(frame)
            else:
                self.loop.call_soon_threadsafe(lambda: fan.put_nowait(frame))
        except Exception:
            pass

    def fan_finish(self) -> None:
        """Mark the fan-out transport terminal (late watchers then see a closed stream)."""
        fan = self.fan
        if fan is None:
            return
        try:
            self.loop.call_soon_threadsafe(lambda: fan.put_nowait(None))
        except Exception:
            pass

    def enqueue(self, name: str, payload: dict[str, Any]) -> None:
'''
    if "    def _fan_publish(self, name: str, payload: dict[str, Any]) -> None:\n" not in text:
        if text.count(payload_old) != 1:
            raise PatchError("Patch anchor not found or ambiguous: _SessionEventQueue fan payload")
        text = text.replace(payload_old, payload_new, 1)
        changes.append("_SessionEventQueue fan payload/finish")

    helper_anchor = "def _room_grant_delegate(name: str):\n"
    helper = '''def _register_chat_stream_fanout(adapter, run_id: str):
    """HERMES_HUB_RUN_FANOUT_V1: give a /api/sessions/{id}/chat/stream run the same fan-out
    transport as a /v1/runs run, so a second device (phone opening a chat started on the
    headset) can attach to the live stream of the SAME run with replay via
    GET /v1/runs/{run_id}/events. Registration also makes the run discoverable by the
    session detail (active_run) and keeps the stop/steer liveness check honest. The
    TTL sweeper (_sweep_orphaned_runs_once) retires the transport; streams with live
    subscribers are never swept. Returns None on failure: the primary stream must never
    depend on the fan-out."""
    try:
        fan = _api_runs._RunStream()
        adapter._run_streams[run_id] = fan
        adapter._run_streams_created[run_id] = time.time()
        return fan
    except Exception:
        logger.debug("[api_server] run fan-out registration failed", exc_info=True)
        return None


'''
    if "def _register_chat_stream_fanout(adapter, run_id: str):\n" not in text:
        if text.count(helper_anchor) != 1:
            raise PatchError("Patch anchor not found or ambiguous: run fan-out helper")
        text = text.replace(helper_anchor, helper + helper_anchor, 1)
        changes.append("run fan-out helper")

    get_session_old = '''    @_require_auth
    async def _handle_get_session(self, request: web.Request) -> web.Response:
        """GET /api/sessions/{session_id}."""
        session, err = await self._get_existing_session_or_404(request.match_info["session_id"])
        if err:
            return err
        return web.json_response({"object": "hermes.session", "session": self._session_response(session)})
'''
    get_session_new = '''    def _session_active_run(self, session_id: str):
        """The run on this session that is still alive (HERMES_HUB_RUN_FANOUT_V1). Lets a
        second device open the chat, find the live run id, attach to its event stream and
        control it (stop/steer) — the run id it did not start. None when nothing is live."""
        terminal = {"completed", "failed", "cancelled", "interrupted", "stopped", "unknown", ""}
        try:
            for run_id, status in self._run_statuses.items():
                if str(status.get("session_id") or "") != session_id:
                    continue
                state = str(status.get("status") or "")
                if state in terminal:
                    continue
                return {"run_id": run_id, "status": state,
                        "started_at": status.get("created_at") or status.get("updated_at")}
        except Exception:
            return None
        return None

    @_require_auth
    async def _handle_get_session(self, request: web.Request) -> web.Response:
        """GET /api/sessions/{session_id}."""
        session, err = await self._get_existing_session_or_404(request.match_info["session_id"])
        if err:
            return err
        payload = self._session_response(session)
        active = self._session_active_run(request.match_info["session_id"])
        if active is not None:
            payload["active_run"] = active
        return web.json_response({"object": "hermes.session", "session": payload})
'''
    if "    def _session_active_run(self, session_id: str):\n" not in text:
        if text.count(get_session_old) != 1:
            raise PatchError("Patch anchor not found or ambiguous: session detail active_run")
        text = text.replace(get_session_old, get_session_new, 1)
        changes.append("session detail active_run")

    stream_old = "        events = _SessionEventQueue(session_id, run_id)\n"
    stream_new = ("        events = _SessionEventQueue(\n"
                  "            session_id, run_id,\n"
                  "            fan=_register_chat_stream_fanout(self, run_id))  # HERMES_HUB_RUN_FANOUT_V1\n")
    if "fan=_register_chat_stream_fanout(self, run_id))" not in text:
        if text.count(stream_old) != 1:
            raise PatchError("Patch anchor not found or ambiguous: chat stream fan registration")
        text = text.replace(stream_old, stream_new, 1)
        changes.append("chat stream fan registration")

    fin_old = ("                await events.flush()\n"
               "                await queue.put(_event_payload(\"done\", {}))\n"
               "                await queue.put(None)\n")
    fin_new = (fin_old +
               "                events.fan_finish()  # watchers on /v1/runs/{id}/events see the stream close\n")
    if "events.fan_finish()" not in text:
        if text.count(fin_old) != 1:
            raise PatchError("Patch anchor not found or ambiguous: chat stream fan finish")
        text = text.replace(fin_old, fin_new, 1)
        changes.append("chat stream fan finish")

    return text, changes


def _patch_source_texts(
    text: str,
    openai_routes_text: str | None = None,
    api_runs_text: str | None = None,
) -> tuple[str, str | None, list[str]]:
    changes: list[str] = []

    # Upstream ha rimosso le virgolette dalle annotation (web.Request):
    # canonicalizza la riga _handle_models una volta sola cosi' tutti gli
    # anchor storici restano validi. Semanticamente nullo (forward reference
    # identica) e idempotente: alla seconda passata la forma non quotata
    # non c'e' piu'.
    _MODELS_DEF_UNQUOTED = "    async def _handle_models(self, request: web.Request) -> web.Response:\n"
    _MODELS_DEF_QUOTED = '    async def _handle_models(self, request: "web.Request") -> "web.Response":\n'
    if text.count(_MODELS_DEF_UNQUOTED) == 1 and text.count(_MODELS_DEF_QUOTED) == 0:
        text = text.replace(_MODELS_DEF_UNQUOTED, _MODELS_DEF_QUOTED, 1)
        changes.append("normalize quoted models annotation")

    text, dynamic_routes_changed = _patch_dynamic_http_routes(text)
    if dynamic_routes_changed:
        changes.append("dynamic HTTP route table")

    text, bot_profile_changes = _patch_bot_profiles_v1(text)
    changes.extend(bot_profile_changes)

    text, modern_capability_endpoints_changed = _patch_modern_capability_endpoints(text)
    if modern_capability_endpoints_changed:
        changes.append("dynamic capability endpoint table")

    if _MODEL_ROUTE_TOOLSETS_MARKER not in text:
        old_route_parser = '''        allowed_keys = ("model", "provider", "api_key", "base_url")
        routes: Dict[str, Dict[str, Any]] = {}
        for alias, cfg in raw.items():
            alias_str = str(alias).strip()
            if not alias_str or not isinstance(cfg, dict):
                logger.warning(
                    "api_server model_routes: dropping invalid route entry %r", alias_str or alias
                )
                continue
            route = {
                key: str(cfg[key]).strip()
                for key in allowed_keys
                if cfg.get(key) is not None and str(cfg[key]).strip()
            }
'''
        new_route_parser = f'''        {_MODEL_ROUTE_TOOLSETS_MARKER}
        allowed_keys = ("model", "provider", "api_key", "base_url")
        routes: Dict[str, Dict[str, Any]] = {{}}
        for alias, cfg in raw.items():
            alias_str = str(alias).strip()
            if not alias_str or not isinstance(cfg, dict):
                logger.warning(
                    "api_server model_routes: dropping invalid route entry %r", alias_str or alias
                )
                continue
            route = {{
                key: str(cfg[key]).strip()
                for key in allowed_keys
                if cfg.get(key) is not None and str(cfg[key]).strip()
            }}
            configured_toolsets = cfg.get("toolsets")
            if isinstance(configured_toolsets, (list, tuple)):
                route["toolsets"] = sorted({{str(item).strip() for item in configured_toolsets if str(item).strip()}})
            elif configured_toolsets is not None:
                logger.warning(
                    "api_server model_routes: ignoring non-list toolsets for route %r", alias_str
                )
'''
        if old_route_parser in text:
            text = text.replace(old_route_parser, new_route_parser, 1)
        else:
            # Upstream 6f7 reformatted this mapping without changing its model
            # validation boundary. Add route fields at that stable boundary.
            parser_start = text.find("def _parse_model_routes(")
            parser_end = text.find("\n    def ", parser_start + 1) if parser_start >= 0 else -1
            if parser_start < 0:
                raise PatchError("Patch anchor not found: model route toolsets parser")
            if parser_end < 0:
                parser_end = len(text)
            parser = text[parser_start:parser_end]
            allowed_line = '        allowed_keys = ("model", "provider", "api_key", "base_url")\n'
            validate_line = '            if not route.get("model"):\n'
            if parser.count(allowed_line) != 1 or parser.count(validate_line) != 1:
                raise PatchError("Patch anchor not found or ambiguous: model route toolsets parser")
            parser = parser.replace(
                allowed_line,
                f"        {_MODEL_ROUTE_TOOLSETS_MARKER}\n" + allowed_line,
                1,
            )
            route_toolsets = (
                '            configured_toolsets = cfg.get("toolsets")\n'
                '            if isinstance(configured_toolsets, (list, tuple)):\n'
                '                route["toolsets"] = sorted({str(item).strip() for item in configured_toolsets if str(item).strip()})\n'
                '            elif configured_toolsets is not None:\n'
                '                logger.warning(\n'
                '                    "api_server model_routes: ignoring non-list toolsets for route %r", alias_str\n'
                '                )\n'
            )
            parser = parser.replace(validate_line, route_toolsets + validate_line, 1)
            text = text[:parser_start] + parser + text[parser_end:]
        old_toolset_resolution = '''        user_config = _load_gateway_config()
        enabled_toolsets = sorted(_get_platform_tools(user_config, "api_server"))
'''
        new_toolset_resolution = '''        user_config = _load_gateway_config()
        route_toolsets = route.get("toolsets") if route and not session_override else None
        enabled_toolsets = (
            sorted(route_toolsets)
            if route_toolsets is not None
            else sorted(_get_platform_tools(user_config, "api_server"))
        )
'''
        text, _ = _replace_once(
            text,
            old_toolset_resolution,
            new_toolset_resolution,
            "model route toolsets resolution",
        )
        changes.append("per-model-route toolsets")

    if _MODEL_ROUTE_LIMITS_MARKER not in text:
        old_route_toolsets = '''            configured_toolsets = cfg.get("toolsets")
            if isinstance(configured_toolsets, (list, tuple)):
                route["toolsets"] = sorted({str(item).strip() for item in configured_toolsets if str(item).strip()})
            elif configured_toolsets is not None:
                logger.warning(
                    "api_server model_routes: ignoring non-list toolsets for route %r", alias_str
                )
'''
        new_route_limits = f'''            configured_toolsets = cfg.get("toolsets")
            if isinstance(configured_toolsets, (list, tuple)):
                route["toolsets"] = sorted({{str(item).strip() for item in configured_toolsets if str(item).strip()}})
            elif configured_toolsets is not None:
                logger.warning(
                    "api_server model_routes: ignoring non-list toolsets for route %r", alias_str
                )
            {_MODEL_ROUTE_LIMITS_MARKER}
            configured_max_iterations = cfg.get("max_iterations")
            if configured_max_iterations is not None:
                try:
                    route["max_iterations"] = max(1, min(120, int(configured_max_iterations)))
                except (TypeError, ValueError):
                    logger.warning(
                        "api_server model_routes: ignoring invalid max_iterations for route %r", alias_str
                    )
'''
        text, _ = _replace_once(
            text,
            old_route_toolsets,
            new_route_limits,
            "model route max iterations parser",
        )
        old_iteration_resolution = '''        max_iterations = _current_max_iterations()
'''
        new_iteration_resolution = '''        max_iterations = _current_max_iterations()
        if route and not session_override and route.get("max_iterations") is not None:
            max_iterations = int(route["max_iterations"])
'''
        text, _ = _replace_once(
            text,
            old_iteration_resolution,
            new_iteration_resolution,
            "model route max iterations resolution",
        )
        changes.append("per-model-route iteration limit")

    if _MODEL_ROUTE_MAX_TOKENS_MARKER not in text:
        old_iteration_parser = '''            configured_max_iterations = cfg.get("max_iterations")
            if configured_max_iterations is not None:
                try:
                    route["max_iterations"] = max(1, min(120, int(configured_max_iterations)))
                except (TypeError, ValueError):
                    logger.warning(
                        "api_server model_routes: ignoring invalid max_iterations for route %r", alias_str
                    )
'''
        new_token_parser = f'''            configured_max_iterations = cfg.get("max_iterations")
            if configured_max_iterations is not None:
                try:
                    route["max_iterations"] = max(1, min(120, int(configured_max_iterations)))
                except (TypeError, ValueError):
                    logger.warning(
                        "api_server model_routes: ignoring invalid max_iterations for route %r", alias_str
                    )
            {_MODEL_ROUTE_MAX_TOKENS_MARKER}
            configured_max_tokens = cfg.get("max_tokens")
            if configured_max_tokens is not None:
                try:
                    route["max_tokens"] = max(64, min(4096, int(configured_max_tokens)))
                except (TypeError, ValueError):
                    logger.warning(
                        "api_server model_routes: ignoring invalid max_tokens for route %r", alias_str
                    )
'''
        text, _ = _replace_once(
            text,
            old_iteration_parser,
            new_token_parser,
            "model route max tokens parser",
        )
        changes.append("per-model-route output token parser")

    if _MODEL_ROUTE_MAX_TOKENS_FIX_MARKER not in text:
        old_explicit_max_tokens = '''            max_iterations=max_iterations,
            max_tokens=(
                int(route["max_tokens"])
                if route and not session_override and route.get("max_tokens") is not None
                else None
            ),
            quiet_mode=True,
'''
        new_agent_limits = '''            max_iterations=max_iterations,
            quiet_mode=True,
'''
        if old_explicit_max_tokens in text:
            text, _ = _replace_once(
                text,
                old_explicit_max_tokens,
                new_agent_limits,
                "remove duplicate model route max tokens argument",
            )
        old_route_base_url = '''            if route.get("base_url"):
                runtime_kwargs["base_url"] = route["base_url"]
            logger.debug(
'''
        new_route_base_url = f'''            if route.get("base_url"):
                runtime_kwargs["base_url"] = route["base_url"]
            {_MODEL_ROUTE_MAX_TOKENS_FIX_MARKER}
            if route.get("max_tokens") is not None:
                runtime_kwargs["max_tokens"] = int(route["max_tokens"])
            logger.debug(
'''
        if old_route_base_url in text:
            text, _ = _replace_once(
                text,
                old_route_base_url,
                new_route_base_url,
                "model route max tokens runtime override",
            )
        else:
            # Newer Hermes Agent builds construct AIAgent through an
            # ``agent_kwargs`` mapping and resolve route transport values in a
            # different branch. Keep the route token limit in runtime_kwargs so
            # it neither collides with nor depends on the constructor shape.
            new_route_log = '''            if route:
                logger.debug(
'''
            new_route_tokens = f'''            {_MODEL_ROUTE_MAX_TOKENS_FIX_MARKER}
            if route and not session_override and route.get("max_tokens") is not None:
                runtime_kwargs["max_tokens"] = int(route["max_tokens"])
            if route:
                logger.debug(
'''
            if text.count(new_route_log) != 1:
                raise RuntimeError(
                    "Patch anchor not found or ambiguous: model route max tokens runtime override"
                )
            text = text.replace(new_route_log, new_route_tokens, 1)
        changes.append("fix per-model-route max tokens runtime override")

    if openai_routes_text is not None:
        core_text = text
        text = openai_routes_text

    cleanup_patterns = [
        (
            r'\n\n            async def _emit_responses_prompt_progress\(percent: int, label: str\) -> None:\n[\s\S]*?                await _emit_raw_hermes_event\(payload\)\n',
            "remove estimated responses prompt progress helper",
        ),
        (
            r'^\s+await _emit_responses_prompt_progress\([^\n]+\)\n',
            "remove estimated responses prompt progress call",
        ),
        (
            r'^\s+await _write_event\("hermes\.processing\.progress", \{\n(?:^\s{16}.+\n)*?^\s{12}\}\)\n',
            "remove estimated responses prompt progress event",
        ),
        (
            r'\n            async def _emit_chat_prompt_progress\(percent: int, label: str\) -> None:\n[\s\S]*?                await response\.write\(f"event: hermes\.processing\.progress\\ndata: \{json\.dumps\(payload\)\}\\n\\n"\.encode\(\)\)\n',
            "remove estimated chat prompt progress helper",
        ),
        (
            r'^\s+await _emit_chat_prompt_progress\([^\n]+\)\n',
            "remove estimated chat prompt progress call",
        ),
    ]
    for pattern, label in cleanup_patterns:
        text, count = re.subn(pattern, "\n" if pattern.startswith(r"\n") else "", text, flags=re.MULTILINE)
        if count:
            changes.append(label)

    if 'body.setdefault("return_progress", True)' not in text:
        text, count = re.subn(
            r'(^\s+async def _handle_(?:chat_completions|responses)\(self, request:[\s\S]*?^\s+body = await request\.json\(\)\n)',
            r'\1            body.setdefault("return_progress", True)\n            body.setdefault("timings_per_token", True)\n',
            text,
            flags=re.MULTILINE,
        )
        if count == 0:
            raise RuntimeError("Patch anchor not found: force llama prompt progress and timings")
        changes.append("force llama prompt progress and timings")

    if openai_routes_text is not None:
        openai_routes_text, text = text, core_text

    if "import asyncio" not in text:
        if "import json\n" in text:
            text = text.replace("import json\n", "import asyncio\nimport json\n", 1)
        elif "import os\n" in text:
            text = text.replace("import os\n", "import asyncio\nimport os\n", 1)
        else:
            text = "import asyncio\n" + text
        changes.append("asyncio import for hub events")

    limit_replacements = {
        'payload["items"] = normalized[:500]': 'payload["items"] = normalized',
        'sorted(active, key=lambda x: float(x.get("updatedAt") or 0), reverse=True)[:200] +\n        sorted(deleted, key=lambda x: float(x.get("updatedAt") or 0), reverse=True)[:300]': 'sorted(active, key=lambda x: float(x.get("updatedAt") or 0), reverse=True) +\n        sorted(deleted, key=lambda x: float(x.get("updatedAt") or 0), reverse=True)',
        'current["items"] = sorted(out, key=lambda x: float(x.get("updatedAt") or 0) if isinstance(x, dict) else 0, reverse=True)[:500]': 'current["items"] = sorted(out, key=lambda x: float(x.get("updatedAt") or 0) if isinstance(x, dict) else 0, reverse=True)',
    }
    for old, new in limit_replacements.items():
        if old in text:
            text = text.replace(old, new)
            changes.append("unlimited hub conversation archive")

    if "HERMES_GATEWAY_MAX_REQUEST_MB" not in text:
        text, _ = _replace_regex_once(
            text,
            r'^MAX_REQUEST_BYTES\s*=\s*[0-9_]+\s*#.*$',
            '_HERMES_GATEWAY_MAX_REQUEST_MB = int(os.environ.get("HERMES_GATEWAY_MAX_REQUEST_MB", "0"))\nMAX_REQUEST_BYTES = (_HERMES_GATEWAY_MAX_REQUEST_MB if _HERMES_GATEWAY_MAX_REQUEST_MB > 0 else 102400) * 1024 * 1024  # 0 maps to a 100GB practical ceiling for aiohttp',
            "gateway max request bytes env",
        )
        changes.append("gateway max request bytes env")

    unlimited_request_limit_block = '_HERMES_GATEWAY_MAX_REQUEST_MB = int(os.environ.get("HERMES_GATEWAY_MAX_REQUEST_MB", "0"))\nMAX_REQUEST_BYTES = (_HERMES_GATEWAY_MAX_REQUEST_MB if _HERMES_GATEWAY_MAX_REQUEST_MB > 0 else 102400) * 1024 * 1024  # 0 maps to a 100GB practical ceiling for aiohttp'
    finite_request_limits = (
        '_HERMES_GATEWAY_MAX_REQUEST_MB = int(os.environ.get("HERMES_GATEWAY_MAX_REQUEST_MB", "256"))\nif _HERMES_GATEWAY_MAX_REQUEST_MB <= 0:\n    _HERMES_GATEWAY_MAX_REQUEST_MB = 256\nMAX_REQUEST_BYTES = min(_HERMES_GATEWAY_MAX_REQUEST_MB, 4096) * 1024 * 1024  # finite configurable gateway body limit',
        'MAX_REQUEST_BYTES = int(os.environ.get("HERMES_GATEWAY_MAX_REQUEST_MB", "0")) * 1024 * 1024  # 0 disables gateway body limit',
    )
    for finite_request_limit in finite_request_limits:
        if finite_request_limit in text:
            text = text.replace(finite_request_limit, unlimited_request_limit_block, 1)
            changes.append("unlimited gateway request default")

    if "if MAX_REQUEST_BYTES > 0 and int(cl) > MAX_REQUEST_BYTES:" not in text:
        text = text.replace(
            "if int(cl) > MAX_REQUEST_BYTES:",
            "if MAX_REQUEST_BYTES > 0 and int(cl) > MAX_REQUEST_BYTES:",
            1,
        )
        changes.append("gateway body limit disable support")

    if "def _hermes_hub_api_keys" not in text:
        api_keys_aliases = (
            'def _hermes_hub_api_keys(primary: str = "") -> List[str]:\n'
            '    """Accepted bearer keys for Hermes Hub Linux gateway deployments."""\n'
            '    keys: List[str] = []\n'
            '    for value in [\n'
            '        primary,\n'
            '        os.environ.get("API_SERVER_KEY", ""),\n'
            '        os.environ.get("HERMES_API_KEY", ""),\n'
            '        os.environ.get("HERMESAPIKEY", ""),\n'
            '        os.environ.get("HERMES_HUB_API_KEY", ""),\n'
            '        os.environ.get("HERMES_GATEWAY_API_KEY", ""),\n'
            '    ]:\n'
            '        for part in str(value or "").replace(";", ",").split(","):\n'
            '            key = part.strip()\n'
            '            if key and key not in keys:\n'
            '                keys.append(key)\n'
            '    return keys\n'
            "\n"
            "\n"
        )
        multimodal_anchor = _resolve_first_present(
            text,
            _MULTIMODAL_ERROR_ANCHORS,
            "hermes hub api key aliases",
        )
        text, _ = _replace_once(
            text,
            multimodal_anchor,
            api_keys_aliases + multimodal_anchor,
            "hermes hub api key aliases",
        )
        changes.append("hermes hub api key aliases")

    # Fail-closed: eventuali limiti upstream restano applicati (nessun default illimitato).

    if "def _hermes_hub_save_upload" not in text:
        multimodal_anchor = _resolve_first_present(
            text,
            _MULTIMODAL_ERROR_ANCHORS,
            "media upload helpers",
        )
        text, _ = _replace_once(
            text,
            multimodal_anchor,
            '''def _hermes_hub_upload_root() -> "Path":
    from pathlib import Path as _Path

    root = _Path(os.environ.get("HERMES_HUB_UPLOAD_PATH", str(_Path.home() / ".hermes" / "hub_uploads"))).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _hermes_hub_safe_upload_name(filename: str, mime_type: str) -> str:
    import re as _re

    name = _re.sub(r"[^A-Za-z0-9._-]+", "_", str(filename or "attachment")).strip("._")
    if not name:
        name = "attachment"
    if "." not in name:
        ext = {
            "image/png": ".png",
            "image/jpeg": ".jpg",
            "image/webp": ".webp",
            "image/gif": ".gif",
            "image/bmp": ".bmp",
        }.get(str(mime_type or "").lower(), ".bin")
        name += ext
    return name[:160]


def _hermes_hub_save_upload(filename: str, mime_type: str, data_url: str) -> Dict[str, Any]:
    import base64 as _base64
    import hashlib as _hashlib
    import time as _time
    import urllib.parse as _urlparse

    raw = str(data_url or "")
    if "," not in raw or not raw.startswith("data:"):
        raise ValueError("data_url must be a data: URL")
    meta, encoded = raw.split(",", 1)
    detected_mime = meta[5:].split(";", 1)[0].strip() or str(mime_type or "application/octet-stream")
    mime = str(mime_type or detected_mime or "application/octet-stream")
    max_bytes = int(os.environ.get("HERMES_HUB_MAX_UPLOAD_MB", "0")) * 1024 * 1024
    if max_bytes <= 0:
        # Fail-closed: senza limite configurato usa il default di 64MB.
        max_bytes = 64 * 1024 * 1024
    estimated = (len(encoded) * 3) // 4
    if not encoded or estimated > max_bytes + 3:
        raise ValueError("upload empty or over max size")
    try:
        payload = _base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise ValueError(f"invalid base64 upload: {exc}") from exc
    if not payload or len(payload) > max_bytes:
        raise ValueError("upload empty or over max size")

    root = _hermes_hub_upload_root()
    safe = _hermes_hub_safe_upload_name(filename, mime)
    digest = _hashlib.sha256(payload).hexdigest()[:16]
    target = root / f"{int(_time.time())}-{digest}-{safe}"
    target.write_bytes(payload)
    rel = target.relative_to(root).as_posix()
    media_id = _urlparse.quote(rel, safe="")
    return {
        "object": "hermes.media.upload",
        "filename": safe,
        "mime_type": mime,
        "size_bytes": len(payload),
        "path": str(target),
        "server_path": str(target),
        "media_id": rel,
        "media_url": f"/v1/media/{media_id}",
        "url": f"/v1/media/{media_id}",
    }


def _multimodal_validation_error(exc: ValueError, *, param: str) -> "web.Response":''',
            "media upload helpers",
        )
        changes.append("media upload helpers")

    if "def _collect_hardware_snapshot" not in text:
        text, _ = _replace_once(
            text,
            "def _multimodal_validation_error(exc: ValueError, *, param: str) -> \"web.Response\":",
            'def _collect_hardware_snapshot() -> Dict[str, Any]:\n'
            '    """Return physical host telemetry for Hermes Hub clients.\n'
            "\n"
            "    Uses psutil when available. Without psutil the endpoint still returns\n"
            "    stable host/spec data and marks live counters as unavailable.\n"
            '    """\n'
            "    import datetime as _datetime\n"
            "    import platform as _platform\n"
            "    import socket as _socket_local\n"
            "\n"
            "    now = time.time()\n"
            "    snapshot: Dict[str, Any] = {\n"
            '        "object": "hermes.hardware.snapshot",\n'
            '        "status": "ok",\n'
            '        "timestamp": now,\n'
            '        "timestamp_iso": _datetime.datetime.fromtimestamp(now, _datetime.timezone.utc).isoformat(),\n'
            '        "sample_interval_seconds": 1,\n'
            '        "host": {\n'
            '            "hostname": _socket_local.gethostname(),\n'
            '            "os": _platform.system(),\n'
            '            "platform": _platform.platform(),\n'
            '            "kernel": _platform.release(),\n'
            '            "architecture": _platform.machine(),\n'
            '            "processor": _platform.processor(),\n'
            "        },\n"
            '        "cpu": {},\n'
            '        "memory": {},\n'
            '        "swap": {},\n'
            '        "disks": [],\n'
            '        "network": {},\n'
            '        "temperatures": [],\n'
            '        "temperature_support": "unavailable",\n'
            '        "gpus": [],\n'
            '        "gpu_support": "unavailable",\n'
            '        "notes": [],\n'
            "    }\n"
            "\n"
            "    try:\n"
            "        import psutil  # type: ignore\n"
            "    except Exception as exc:\n"
            '        snapshot["status"] = "degraded"\n'
            '        snapshot["notes"].append(f"psutil unavailable: {exc}")\n'
            "        return snapshot\n"
            "\n"
            "    try:\n"
            "        boot_time = float(psutil.boot_time())\n"
            '        snapshot["host"]["boot_time"] = boot_time\n'
            '        snapshot["host"]["uptime_seconds"] = max(0, int(now - boot_time))\n'
            "    except Exception:\n"
            "        pass\n"
            "\n"
            "    try:\n"
            "        freq = psutil.cpu_freq()\n"
            "    except Exception:\n"
            "        freq = None\n"
            "    try:\n"
            "        load_avg = list(os.getloadavg()) if hasattr(os, \"getloadavg\") else []\n"
            "    except Exception:\n"
            "        load_avg = []\n"
            '    snapshot["cpu"] = {\n'
            '        "percent": float(psutil.cpu_percent(interval=0.05)),\n'
            '        "per_core_percent": [float(x) for x in psutil.cpu_percent(interval=None, percpu=True)],\n'
            '        "physical_cores": psutil.cpu_count(logical=False) or 0,\n'
            '        "logical_cores": psutil.cpu_count(logical=True) or 0,\n'
            '        "load_average": load_avg,\n'
            '        "current_mhz": float(getattr(freq, "current", 0.0) or 0.0) if freq else None,\n'
            '        "min_mhz": float(getattr(freq, "min", 0.0) or 0.0) if freq else None,\n'
            '        "max_mhz": float(getattr(freq, "max", 0.0) or 0.0) if freq else None,\n'
            "    }\n"
            "\n"
            "    mem = psutil.virtual_memory()\n"
            '    snapshot["memory"] = {\n'
            '        "total_bytes": int(mem.total),\n'
            '        "available_bytes": int(mem.available),\n'
            '        "used_bytes": int(mem.used),\n'
            '        "free_bytes": int(getattr(mem, "free", 0) or 0),\n'
            '        "percent": float(mem.percent),\n'
            "    }\n"
            "    swap = psutil.swap_memory()\n"
            '    snapshot["swap"] = {\n'
            '        "total_bytes": int(swap.total),\n'
            '        "used_bytes": int(swap.used),\n'
            '        "free_bytes": int(swap.free),\n'
            '        "percent": float(swap.percent),\n'
            "    }\n"
            "\n"
            + _HARDWARE_DISK_BLOCK_V1
            + "\n"
            "    net = psutil.net_io_counters()\n"
            '    snapshot["network"] = {\n'
            '        "bytes_sent": int(net.bytes_sent),\n'
            '        "bytes_recv": int(net.bytes_recv),\n'
            '        "packets_sent": int(net.packets_sent),\n'
            '        "packets_recv": int(net.packets_recv),\n'
            "    }\n"
            "\n"
            "    try:\n"
            "        temps = psutil.sensors_temperatures(fahrenheit=False)\n"
            "    except Exception as exc:\n"
            "        temps = {}\n"
            '        snapshot["notes"].append(f"temperature sensors unavailable: {exc}")\n'
            "    flattened: List[Dict[str, Any]] = []\n"
            "    for name, entries in (temps or {}).items():\n"
            "        for entry in entries:\n"
            "            current = getattr(entry, \"current\", None)\n"
            "            if current is None:\n"
            "                continue\n"
            "            try:\n"
            "                current_c = float(current)\n"
            "            except Exception:\n"
            "                continue\n"
            "            if current_c < 0 or current_c > 150:\n"
            "                continue\n"
            "            high = getattr(entry, \"high\", None)\n"
            "            critical = getattr(entry, \"critical\", None)\n"
            "            high_c = None if high is None else float(high)\n"
            "            critical_c = None if critical is None else float(critical)\n"
            "            if high_c is not None and (high_c < 1 or high_c > 150):\n"
            "                high_c = None\n"
            "            if critical_c is not None and (critical_c < 1 or critical_c > 150):\n"
            "                critical_c = None\n"
            "            flattened.append({\n"
            '                "name": name,\n'
            '                "label": getattr(entry, "label", "") or name,\n'
            '                "current_c": current_c,\n'
            '                "high_c": high_c,\n'
            '                "critical_c": critical_c,\n'
            "            })\n"
            '    snapshot["temperatures"] = flattened\n'
            '    snapshot["temperature_support"] = "available" if flattened else "no_sensors_reported"\n'
            "\n"
            "    try:\n"
            "        import csv as _csv\n"
            "        import subprocess as _subprocess\n"
            "        query = \"index,name,utilization.gpu,utilization.memory,memory.used,memory.total,temperature.gpu,power.draw,power.limit,driver_version\"\n"
            "        result = _subprocess.run(\n"
            "            [\"nvidia-smi\", f\"--query-gpu={query}\", \"--format=csv,noheader,nounits\"],\n"
            "            capture_output=True,\n"
            "            text=True,\n"
            "            timeout=2,\n"
            "        )\n"
            "        if result.returncode == 0:\n"
            "            gpu_rows = []\n"
            "            for row in _csv.reader(result.stdout.splitlines()):\n"
            "                if len(row) < 10:\n"
            "                    continue\n"
            "                def _gpu_float(value: Any) -> Optional[float]:\n"
            "                    try:\n"
            "                        raw = str(value).strip()\n"
            "                        if not raw or raw.upper() in {\"N/A\", \"[N/A]\"}:\n"
            "                            return None\n"
            "                        return float(raw)\n"
            "                    except Exception:\n"
            "                        return None\n"
            "                def _gpu_int(value: Any, fallback: int = 0) -> int:\n"
            "                    parsed = _gpu_float(value)\n"
            "                    return fallback if parsed is None else int(parsed)\n"
            "                gpu_rows.append({\n"
            '                    "index": _gpu_int(row[0], len(gpu_rows)),\n'
            '                    "name": str(row[1]).strip() or "GPU",\n'
            '                    "utilization_gpu_percent": _gpu_float(row[2]) or 0.0,\n'
            '                    "utilization_memory_percent": _gpu_float(row[3]) or 0.0,\n'
            '                    "memory_used_mb": _gpu_float(row[4]) or 0.0,\n'
            '                    "memory_total_mb": _gpu_float(row[5]) or 0.0,\n'
            '                    "temperature_c": _gpu_float(row[6]),\n'
            '                    "power_draw_watts": _gpu_float(row[7]),\n'
            '                    "power_limit_watts": _gpu_float(row[8]),\n'
            '                    "driver_version": str(row[9]).strip() or "-",\n'
            "                })\n"
            '            snapshot["gpus"] = gpu_rows\n'
            '            snapshot["gpu_support"] = "available" if gpu_rows else "no_gpus_reported"\n'
            "        else:\n"
            '            snapshot["gpu_support"] = "nvidia_smi_error"\n'
            "    except FileNotFoundError:\n"
            '        snapshot["gpu_support"] = "nvidia_smi_unavailable"\n'
            "    except Exception as exc:\n"
            '        snapshot["gpu_support"] = "error"\n'
            '        snapshot["notes"].append(f"gpu telemetry unavailable: {exc}")\n'
            "\n"
            "    try:\n"
            "        snapshot[\"process_count\"] = len(psutil.pids())\n"
            "    except Exception:\n"
            "        pass\n"
            "\n"
            "    return snapshot\n"
            "\n"
            "\n"
            "def _multimodal_validation_error(exc: ValueError, *, param: str) -> \"web.Response\":",
            "hardware telemetry collector",
        )
        changes.append("hardware telemetry collector")

    text, hardware_filter_upgraded = _upgrade_hardware_disk_filter(text)
    if hardware_filter_upgraded:
        changes.append("hardware disk filter v1")

    if "def _hermes_hub_server_control_snapshot" not in text:
        text, _ = _replace_once(
            text,
            "def _multimodal_validation_error(exc: ValueError, *, param: str) -> \"web.Response\":",
            '''def _hermes_hub_run_control_command(args: List[str], timeout: int = 12) -> Dict[str, Any]:
    import subprocess as _subprocess
    try:
        completed = _subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        return {"ok": completed.returncode == 0, "exit_code": completed.returncode, "stdout": completed.stdout[-20000:], "stderr": completed.stderr[-8000:]}
    except Exception as exc:
        return {"ok": False, "exit_code": -1, "stdout": "", "stderr": str(exc)}


def _hermes_hub_service_targets() -> Dict[str, Dict[str, str]]:
    return {
        "hermes": {"unit": os.environ.get("HERMES_AGENT_SERVICE", "hermes-hub.service"), "scope": "user"},
        "gateway": {"unit": os.environ.get("HERMES_HUB_SERVICE", "hermes-hub.service"), "scope": "user"},
        "llama": {"unit": os.environ.get("HERMES_LLAMA_SERVICE", "hermes-llama.service"), "scope": "system"},
        "tailscale": {"unit": os.environ.get("HERMES_TAILSCALE_SERVICE", "tailscaled.service"), "scope": "system"},
    }


def _hermes_hub_systemctl_args(target: Dict[str, str], action: str, *extra: str) -> List[str]:
    unit = str(target.get("unit") or "").strip()
    scope = str(target.get("scope") or "").strip().lower()
    if not unit:
        raise ValueError("systemd unit missing")
    if scope == "user":
        return ["systemctl", "--user", action, unit, *extra]
    if scope == "system":
        return ["sudo", "-n", "systemctl", action, unit, *extra]
    raise ValueError(f"unsupported systemd scope: {scope}")


def _hermes_hub_server_control_snapshot(log_filter: str = "") -> Dict[str, Any]:
    services = _hermes_hub_service_targets()
    service_rows = []
    for key, target in services.items():
        result = _hermes_hub_run_control_command(
            _hermes_hub_systemctl_args(
                target,
                "show",
                "--property=LoadState,ActiveState,SubState,UnitFileState,Description",
                "--no-pager",
            ),
            5,
        )
        fields = {}
        for line in result.get("stdout", "").splitlines():
            if "=" in line:
                name, value = line.split("=", 1)
                fields[name] = value
        error = result.get("stderr", "")
        if not result.get("ok") and not error:
            error = f"systemctl exit {result.get('exit_code', -1)}"
        service_rows.append({
            "id": key,
            "unit": target["unit"],
            "scope": target["scope"],
            "load": fields.get("LoadState", "unknown"),
            "active": fields.get("ActiveState", "unknown"),
            "sub": fields.get("SubState", "unknown"),
            "enabled": fields.get("UnitFileState", "unknown"),
            "description": fields.get("Description", ""),
            "error": error,
        })
    log_parts = []
    user_units = sorted({target["unit"] for target in services.values() if target["scope"] == "user"})
    system_units = sorted({target["unit"] for target in services.values() if target["scope"] == "system"})
    if user_units:
        command = ["journalctl", "--user"]
        for unit in user_units:
            command.extend(["-u", unit])
        command.extend(["-n", "250", "--no-pager", "--output=short-iso"])
        log_parts.append(_hermes_hub_run_control_command(command, 8).get("stdout", ""))
    if system_units:
        command = ["sudo", "-n", "journalctl"]
        for unit in system_units:
            command.extend(["-u", unit])
        command.extend(["-n", "250", "--no-pager", "--output=short-iso"])
        log_parts.append(_hermes_hub_run_control_command(command, 8).get("stdout", ""))
    logs = "\\n".join(part for part in log_parts if part)
    if log_filter:
        wanted = log_filter.lower()
        logs = "\\n".join(line for line in logs.splitlines() if wanted in line.lower())
    gpu = _hermes_hub_run_control_command(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"], 5)
    processes = _hermes_hub_run_control_command(["ps", "-eo", "pid,etimes,pcpu,pmem,comm,args", "--sort=-pcpu"], 5).get("stdout", "")
    active = [line for line in processes.splitlines() if any(name in line.lower() for name in ("hermes", "llama", "python"))][:80]
    compatible = all(row["load"] == "loaded" and not row["error"] for row in service_rows)
    return {"status": "ok", "timestamp": time.time(), "services": service_rows, "logs": logs[-40000:], "active_runs": active, "gpu_processes": gpu.get("stdout", ""), "queue": _hermes_hub_read_json(_hermes_hub_storage_path("HERMES_HUB_RUN_QUEUE_PATH", "run_queue.json"), {"items": []}), "compatibility_warning": "" if compatible else "Una o piu unita systemd non sono installate o non sono leggibili."}


def _hermes_hub_server_control_action(body: Dict[str, Any]) -> Dict[str, Any]:
    service = str(body.get("service") or "").strip().lower()
    action = str(body.get("action") or "").strip().lower()
    services = _hermes_hub_service_targets()
    target = services.get(service)
    if target is None or action not in {"start", "stop", "restart"}:
        return {"status": "denied", "message": "Servizio o azione fuori allowlist."}
    command = _hermes_hub_systemctl_args(target, action)
    scheduled = target["scope"] == "user" and service in {"hermes", "gateway"} and action in {"stop", "restart"}
    if scheduled:
        transient = f"hermes-hub-control-{int(time.time() * 1000)}"
        command = ["systemd-run", "--user", f"--unit={transient}", "--collect", "--on-active=1s", "--no-block", *command]
    result = _hermes_hub_run_control_command(command, 45)
    tool = "systemd-run" if scheduled else "systemctl"
    _hermes_hub_audit_event({"event": "server.service", "summary": f"{action} {service}", "tool": tool, "risk": "high" if action in {"stop", "restart"} else "medium", "status": "ok" if result["ok"] else "error"})
    return {"status": "scheduled" if scheduled and result["ok"] else ("ok" if result["ok"] else "error"), "service": service, "action": action, "unit": target["unit"], "scope": target["scope"], "scheduled": scheduled, **result}


def _hermes_hub_server_maintenance(body: Dict[str, Any]) -> Dict[str, Any]:
    operation = str(body.get("operation") or "").strip().lower()
    commands = {
        "update": os.environ.get("HERMES_HUB_UPDATE_COMMAND", ""),
        "rollback": os.environ.get("HERMES_HUB_ROLLBACK_COMMAND", ""),
        "backup": os.environ.get("HERMES_HUB_BACKUP_COMMAND", ""),
        "restore": os.environ.get("HERMES_HUB_RESTORE_COMMAND", ""),
        "diagnostic": os.environ.get("HERMES_HUB_DIAGNOSTIC_COMMAND", ""),
    }
    command = commands.get(operation, "")
    if not command:
        return {"status": "unavailable", "operation": operation, "message": "Operazione non configurata sul server."}
    import shlex as _shlex
    result = _hermes_hub_run_control_command(_shlex.split(command), 900)
    _hermes_hub_audit_event({"event": "server.maintenance", "summary": operation, "tool": "maintenance", "risk": "high", "status": "ok" if result["ok"] else "error"})
    return {"status": "ok" if result["ok"] else "error", "operation": operation, **result}


def _multimodal_validation_error(exc: ValueError, *, param: str) -> "web.Response":''',
            "server control collectors",
        )
        changes.append("server control collectors")

    if "def _hermes_hub_storage_path" not in text:
        text, _ = _replace_once(
            text,
            "def _multimodal_validation_error(exc: ValueError, *, param: str) -> \"web.Response\":",
            '''def _hermes_hub_storage_path(env_name: str, default_name: str) -> "Path":
    """Return a Hermes Hub JSON store path under HERMES_HOME by default."""
    from pathlib import Path as _Path
    home = _Path(os.environ.get("HERMES_HOME", str(_Path.home() / ".hermes"))).expanduser()
    raw = os.environ.get(env_name) or str(home / default_name)
    return _Path(raw).expanduser()


def _hermes_hub_read_json(path: "Path", default: Dict[str, Any]) -> Dict[str, Any]:
    import json as _json

    try:
        if path.is_file():
            with path.open("r", encoding="utf-8") as handle:
                loaded = _json.load(handle)
            if isinstance(loaded, dict):
                return loaded
    except Exception:
        try:
            logger.exception("Failed to read Hermes Hub store: %s", path)
        except Exception:
            pass
    return dict(default)


def _hermes_hub_write_json(path: "Path", payload: Dict[str, Any]) -> None:
    import json as _json

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        _json.dump(payload, handle, ensure_ascii=False, indent=2)
    tmp.replace(path)


def _hermes_hub_memory_payload() -> Dict[str, Any]:
    path = _hermes_hub_storage_path("HERMES_HUB_MEMORY_PATH", "hub_memory.json")
    payload = _hermes_hub_read_json(path, {"categories": {}})
    categories = payload.get("categories")
    if not isinstance(categories, dict):
        categories = {}
    for key in ("video_preferences", "news_preferences", "response_style", "project_rules", "general_notes"):
        categories.setdefault(key, "")
    payload["categories"] = categories
    payload["object"] = "hermes.hub.memory"
    payload["status"] = "ok"
    payload["path"] = str(path)
    payload["description"] = "Preferenze e note persistenti lato Hermes Agent; non RAM del telefono."
    return payload


def _hermes_hub_patch_memory(payload: Dict[str, Any]) -> Dict[str, Any]:
    current = _hermes_hub_memory_payload()
    incoming = payload.get("categories") if isinstance(payload, dict) else None
    if isinstance(incoming, dict):
        categories = current.setdefault("categories", {})
        for key, value in incoming.items():
            categories[str(key)] = "" if value is None else str(value)
    current["updated_at"] = time.time()
    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_MEMORY_PATH", "hub_memory.json"), current)
    return current


def _hermes_hub_state_payload() -> Dict[str, Any]:
    path = _hermes_hub_storage_path("HERMES_HUB_STATE_PATH", "hub_state.json")
    payload = _hermes_hub_read_json(path, {"items": []})
    items = payload.get("items")
    if not isinstance(items, list):
        items = []
    payload["items"] = items
    payload["object"] = "hermes.hub.state"
    payload["status"] = "ok"
    payload["path"] = str(path)
    payload["description"] = "Stato operativo sincronizzato da Hermes Hub: feedback video/news, letture e riferimenti progetto."
    return payload


def _hermes_hub_add_state(payload: Dict[str, Any]) -> Dict[str, Any]:
    current = _hermes_hub_state_payload()
    items = current.setdefault("items", [])
    if not isinstance(items, list):
        items = []
        current["items"] = items
    item = dict(payload or {})
    item.setdefault("id", f"hub_state_{int(time.time() * 1000)}")
    item.setdefault("created_at", time.time())
    item["updated_at"] = float(item.get("updated_at") or time.time())
    items[:] = [existing for existing in items if not isinstance(existing, dict) or str(existing.get("id", "")) != str(item.get("id", ""))]
    items.append(item)
    items.sort(key=lambda value: float(value.get("updated_at") or value.get("created_at") or 0) if isinstance(value, dict) else 0, reverse=True)
    del items[1000:]
    current["updated_at"] = time.time()
    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_STATE_PATH", "hub_state.json"), current)
    _hermes_hub_audit_event({"event": str(item.get("type") or "hub.state"), "summary": str(item.get("value") or item.get("status") or "")[:500], "project": item.get("project_id"), "device": item.get("device"), "risk": "low"})
    return item


def _hermes_hub_delete_state(state_id: str) -> Dict[str, Any]:
    current = _hermes_hub_state_payload()
    before = len(current.get("items", []))
    current["items"] = [item for item in current.get("items", []) if str(item.get("id", "")) != str(state_id)]
    current["updated_at"] = time.time()
    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_STATE_PATH", "hub_state.json"), current)
    _hermes_hub_audit_event({"event": "hub.state.delete", "summary": str(state_id), "device": "server", "risk": "low"})
    return {"object": "hermes.hub.state.delete", "deleted": before - len(current["items"]), "id": state_id}


def _hermes_hub_conversations_payload() -> Dict[str, Any]:
    path = _hermes_hub_storage_path("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json")
    payload = _hermes_hub_read_json(path, {"items": []})
    items = payload.get("items")
    if not isinstance(items, list):
        items = []
    normalized = []
    seen = set()
    try:
        retention_days = float(os.environ.get("HERMES_HUB_DELETED_CONVERSATION_RETENTION_DAYS", "30"))
    except Exception:
        retention_days = 30.0
    deleted_cutoff = time.time() * 1000 - max(retention_days, 0.0) * 86400000
    for item in items:
        conv = _hermes_hub_normalize_conversation(item)
        if not conv:
            continue
        if conv.get("deletedAt"):
            try:
                deleted_at = float(conv.get("deletedAt") or 0)
            except Exception:
                deleted_at = 0
            if deleted_at > 0 and deleted_at < deleted_cutoff:
                continue
        cid = str(conv.get("id") or "")
        if cid in seen:
            continue
        seen.add(cid)
        normalized.append(conv)
    normalized.sort(key=lambda x: float(x.get("updatedAt") or x.get("updated_at") or 0), reverse=True)
    payload["items"] = normalized
    payload["object"] = "hermes.hub.conversations"
    payload["status"] = "ok"
    payload["path"] = str(path)
    payload["description"] = "Archivio chat Hermes Hub condiviso tra Windows, Android e reinstallazioni app."
    return payload


_hermes_hub_conversation_event_subscribers = set()


def _hermes_hub_conversation_event_payload(reason: str, result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    current = _hermes_hub_conversations_payload()
    return {
        "object": "hermes.hub.conversations.event",
        "reason": reason,
        "updated_at": time.time(),
        "count": len(current.get("items", [])) if isinstance(current.get("items"), list) else 0,
        "merged": result.get("merged") if isinstance(result, dict) else None,
        "id": result.get("id") if isinstance(result, dict) else None,
    }


def _hermes_hub_publish_conversation_event(reason: str, result: Optional[Dict[str, Any]] = None) -> None:
    if not _hermes_hub_conversation_event_subscribers:
        return
    payload = _hermes_hub_conversation_event_payload(reason, result)
    dead = []
    for queue in list(_hermes_hub_conversation_event_subscribers):
        try:
            queue.put_nowait(payload)
        except Exception:
            dead.append(queue)
    for queue in dead:
        _hermes_hub_conversation_event_subscribers.discard(queue)


def _hermes_hub_number(value: Any, fallback: float = 0.0) -> float:
    try:
        if value is None:
            return fallback
        return float(value)
    except Exception:
        return fallback


def _hermes_hub_normalize_message(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    text = raw.get("text")
    if text is None:
        text = raw.get("content") or raw.get("message") or ""
    author = str(raw.get("author") or raw.get("role") or ("Tu" if raw.get("fromUser") else "Hermes"))
    mid = str(raw.get("id") or f"msg_{int(time.time() * 1000)}")
    return {
        "id": mid,
        "author": author,
        "text": "" if text is None else str(text),
        "fromUser": bool(raw.get("fromUser", author.lower() in {"tu", "user"})),
        "isAction": bool(raw.get("isAction", False)),
        "thinking": "" if raw.get("thinking") is None else str(raw.get("thinking")),
        "timestamp": raw.get("timestamp") or raw.get("createdAt") or raw.get("created_at") or int(time.time() * 1000),
        "visualBlocksVersion": raw.get("visualBlocksVersion"),
        "visualBlocks": raw.get("visualBlocks") if isinstance(raw.get("visualBlocks"), list) else [],
        "stats": raw.get("stats") if isinstance(raw.get("stats"), dict) else None,
        "rawEvents": raw.get("rawEvents") if isinstance(raw.get("rawEvents"), list) else [],
        "bookmarked": bool(raw.get("bookmarked", raw.get("isBookmarked", False))),
    }


def _hermes_hub_normalize_conversation(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    cid = str(raw.get("id") or raw.get("conversationId") or raw.get("conversation_id") or "").strip()
    if not cid:
        cid = f"conv_{int(time.time() * 1000)}"
    messages = []
    raw_messages = raw.get("messages")
    if isinstance(raw_messages, list):
        for msg in raw_messages:
            normalized = _hermes_hub_normalize_message(msg)
            if normalized:
                messages.append(normalized)
    title = str(raw.get("title") or raw.get("name") or raw.get("prompt") or "Nuova chat")
    prompt = "" if raw.get("prompt") is None else str(raw.get("prompt"))
    updated = raw.get("updatedAt", raw.get("updated_at", raw.get("modified_at", 0)))
    updated_num = _hermes_hub_number(updated, time.time() * 1000)
    deleted = raw.get("deletedAt", raw.get("deleted_at", None))
    deleted_num = _hermes_hub_number(deleted, 0.0)
    return {
        "id": cid,
        "title": title[:180],
        "kind": str(raw.get("kind") or "Chat"),
        "description": "" if raw.get("description") is None else str(raw.get("description")),
        "prompt": prompt,
        "updatedAt": updated_num,
        "deletedAt": deleted_num if deleted_num > 0 else None,
        "previousResponseId": raw.get("previousResponseId") or raw.get("previous_response_id") or None,
        "serverConversationId": raw.get("serverConversationId") or raw.get("server_conversation_id") or None,
        "projectId": raw.get("projectId") or raw.get("project_id") or None,
        "workspacePath": raw.get("workspacePath") or raw.get("workspace_path") or None,
        "repositoryUrl": raw.get("repositoryUrl") or raw.get("repository_url") or None,
        "projectInstructions": raw.get("projectInstructions") or raw.get("project_instructions") or None,
        "projectMemory": raw.get("projectMemory") or raw.get("project_memory") or None,
        "authorizedTools": raw.get("authorizedTools") if isinstance(raw.get("authorizedTools"), list) else (raw.get("authorized_tools") if isinstance(raw.get("authorized_tools"), list) else []),
        "artifactType": raw.get("artifactType") or raw.get("artifact_type") or None,
        "artifactUrl": raw.get("artifactUrl") or raw.get("artifact_url") or None,
        "artifactFileName": raw.get("artifactFileName") or raw.get("artifact_file_name") or None,
        "artifactMimeType": raw.get("artifactMimeType") or raw.get("artifact_mime_type") or None,
        "sourceConversationId": raw.get("sourceConversationId") or raw.get("source_conversation_id") or None,
        "sourceRunId": raw.get("sourceRunId") or raw.get("source_run_id") or None,
        "version": int(_hermes_hub_number(raw.get("version"), 0)),
        "tags": raw.get("tags") if isinstance(raw.get("tags"), list) else [],
        "folder": raw.get("folder") or None,
        "summary": raw.get("summary") or None,
        "parentConversationId": raw.get("parentConversationId") or raw.get("parent_conversation_id") or None,
        "branchFromMessageId": raw.get("branchFromMessageId") or raw.get("branch_from_message_id") or None,
        "linkedConversationIds": raw.get("linkedConversationIds") if isinstance(raw.get("linkedConversationIds"), list) else (raw.get("linked_conversation_ids") if isinstance(raw.get("linked_conversation_ids"), list) else []),
        "messages": [] if deleted_num > 0 else messages,
    }


def _hermes_hub_extract_backup_conversations(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    candidates: List[Any] = []
    for key in ("conversations", "items"):
        value = payload.get(key)
        if isinstance(value, list):
            candidates.extend(value)
    archive = payload.get("archive")
    if isinstance(archive, dict):
        for key in ("items", "conversations"):
            value = archive.get(key)
            if isinstance(value, list):
                candidates.extend(value)
    settings = payload.get("settings")
    if isinstance(settings, dict):
        for key in ("items", "conversations"):
            raw = settings.get(key)
            if isinstance(raw, str):
                try:
                    import json as _json
                    parsed = _json.loads(raw)
                    if isinstance(parsed, list):
                        candidates.extend(parsed)
                except Exception:
                    pass
    out = []
    for item in candidates:
        normalized = _hermes_hub_normalize_conversation(item)
        if normalized:
            out.append(normalized)
    return out


def _hermes_hub_merge_conversations(incoming: List[Dict[str, Any]]) -> Dict[str, Any]:
    current = _hermes_hub_conversations_payload()
    by_id: Dict[str, Dict[str, Any]] = {
        str(item.get("id")): dict(item)
        for item in current.get("items", [])
        if isinstance(item, dict) and item.get("id")
    }
    changed = 0
    for raw in incoming:
        conv = _hermes_hub_normalize_conversation(raw)
        if not conv:
            continue
        cid = str(conv.get("id"))
        existing = by_id.get(cid)
        if existing is None:
            by_id[cid] = conv
            changed += 1
            continue
        if _hermes_hub_number(conv.get("updatedAt")) >= _hermes_hub_number(existing.get("updatedAt")):
            by_id[cid] = conv
            changed += 1
    active = [item for item in by_id.values() if not item.get("deletedAt")]
    deleted = [item for item in by_id.values() if item.get("deletedAt")]
    items = (
        sorted(active, key=lambda x: float(x.get("updatedAt") or 0), reverse=True) +
        sorted(deleted, key=lambda x: float(x.get("updatedAt") or 0), reverse=True)
    )
    items = sorted(items, key=lambda x: float(x.get("updatedAt") or 0), reverse=True)
    payload = {"items": items, "updated_at": time.time()}
    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json"), payload)
    payload["object"] = "hermes.hub.conversations"
    payload["status"] = "ok"
    payload["merged"] = changed
    return payload


def _hermes_hub_delete_conversation(conversation_id: str) -> Dict[str, Any]:
    current = _hermes_hub_conversations_payload()
    items = current.get("items", [])
    if not isinstance(items, list):
        items = []
    now_ms = int(time.time() * 1000)
    found = False
    out = []
    for item in items:
        if isinstance(item, dict) and str(item.get("id", "")) == str(conversation_id):
            found = True
            out.append({
                "id": str(conversation_id),
                "title": "Chat eliminata",
                "kind": "Deleted",
                "description": "",
                "prompt": "",
                "updatedAt": now_ms,
                "deletedAt": now_ms,
                "previousResponseId": None,
                "serverConversationId": None,
                "messages": [],
            })
        else:
            out.append(item)
    if not found:
        out.append({
            "id": str(conversation_id),
            "title": "Chat eliminata",
            "kind": "Deleted",
            "description": "",
            "prompt": "",
            "updatedAt": now_ms,
            "deletedAt": now_ms,
            "previousResponseId": None,
            "serverConversationId": None,
            "messages": [],
        })
    current["items"] = sorted(out, key=lambda x: float(x.get("updatedAt") or 0) if isinstance(x, dict) else 0, reverse=True)
    current["updated_at"] = time.time()
    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json"), current)
    return {"object": "hermes.hub.conversations.delete", "deleted": 1 if found else 0, "id": conversation_id, "tombstone": True}


def _hermes_hub_audit_payload(filters: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    path = _hermes_hub_storage_path("HERMES_HUB_AUDIT_PATH", "hub_audit.json")
    payload = _hermes_hub_read_json(path, {"items": []})
    items = [item for item in payload.get("items", []) if isinstance(item, dict)]
    for key, value in (filters or {}).items():
        wanted = str(value or "").strip().lower()
        if wanted:
            items = [item for item in items if wanted in str(item.get(key, "")).lower()]
    items.sort(key=lambda item: float(item.get("timestamp") or 0), reverse=True)
    return {"object": "hermes.hub.audit", "status": "ok", "items": items[:2000], "path": str(path)}


def _hermes_hub_audit_event(payload: Dict[str, Any]) -> Dict[str, Any]:
    current = _hermes_hub_audit_payload()
    path = _hermes_hub_storage_path("HERMES_HUB_AUDIT_PATH", "hub_audit.json")
    item = {
        "id": str((payload or {}).get("id") or f"audit_{int(time.time() * 1000)}"),
        "timestamp": float((payload or {}).get("timestamp") or time.time()),
        "event": str((payload or {}).get("event") or "hub.event")[:120],
        "summary": str((payload or {}).get("summary") or "")[:4000],
        "project": str((payload or {}).get("project") or (payload or {}).get("project_id") or "")[:200],
        "run": str((payload or {}).get("run") or (payload or {}).get("run_id") or "")[:200],
        "tool": str((payload or {}).get("tool") or "")[:200],
        "device": str((payload or {}).get("device") or "server")[:200],
        "risk": str((payload or {}).get("risk") or "low")[:40],
        "status": str((payload or {}).get("status") or "ok")[:80],
        "metadata": (payload or {}).get("metadata") if isinstance((payload or {}).get("metadata"), dict) else {},
    }
    items = current.get("items", [])
    items.insert(0, item)
    del items[5000:]
    _hermes_hub_write_json(path, {"items": items, "updated_at": time.time()})
    return item


def _hermes_hub_notifications_payload(unread_only: bool = False) -> Dict[str, Any]:
    path = _hermes_hub_storage_path("HERMES_HUB_NOTIFICATIONS_PATH", "hub_notifications.json")
    payload = _hermes_hub_read_json(path, {"items": []})
    items = payload.get("items")
    if not isinstance(items, list):
        items = []
    normalized = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item.setdefault("id", f"hub_notice_{int(time.time() * 1000)}")
        item.setdefault("title", "Hermes")
        item.setdefault("message", "")
        item.setdefault("created_at", time.time())
        item.setdefault("read_at", None)
        item.setdefault("category", item.get("kind") or "Generale")
        item.setdefault("priority", item.get("severity") or "Normale")
        item.setdefault("archived", False)
        item.setdefault("snoozed_until", None)
        if unread_only and (item.get("read_at") or item.get("archived") or float(item.get("snoozed_until") or 0) > time.time()):
            continue
        normalized.append(item)
    normalized.sort(key=lambda x: float(x.get("created_at") or 0), reverse=True)
    payload["items"] = normalized
    payload["object"] = "hermes.hub.notifications"
    payload["status"] = "ok"
    payload["path"] = str(path)
    payload["description"] = "Inbox notifiche Hermes Hub: messaggi autonomi da cron/agente verso app Windows/Android."
    return payload


def _hermes_hub_add_notification(payload: Dict[str, Any]) -> Dict[str, Any]:
    current = _hermes_hub_notifications_payload(False)
    path = _hermes_hub_storage_path("HERMES_HUB_NOTIFICATIONS_PATH", "hub_notifications.json")
    items = current.setdefault("items", [])
    if not isinstance(items, list):
        items = []
        current["items"] = items
    title = str((payload or {}).get("title") or (payload or {}).get("subject") or "Hermes")
    message = str((payload or {}).get("message") or (payload or {}).get("body") or (payload or {}).get("text") or "")
    item = {
        "id": str((payload or {}).get("id") or f"hub_notice_{int(time.time() * 1000)}"),
        "title": title[:180],
        "message": message[:8000],
        "kind": str((payload or {}).get("kind") or "agent_message"),
        "severity": str((payload or {}).get("severity") or "info"),
        "source": str((payload or {}).get("source") or "hermes-agent"),
        "conversation_prompt": str((payload or {}).get("conversation_prompt") or message[:4000]),
        "category": str((payload or {}).get("category") or (payload or {}).get("kind") or "Generale"),
        "priority": str((payload or {}).get("priority") or (payload or {}).get("severity") or "Normale"),
        "archived": False,
        "snoozed_until": None,
        "automation_id": str((payload or {}).get("automation_id") or (payload or {}).get("cron_id") or ""),
        "run_id": str((payload or {}).get("run_id") or ""),
        "file_url": str((payload or {}).get("file_url") or (payload or {}).get("url") or ""),
        "project_id": str((payload or {}).get("project_id") or ""),
        "actions": (payload or {}).get("actions") if isinstance((payload or {}).get("actions"), list) else [],
        "payload": (payload or {}).get("payload") if isinstance((payload or {}).get("payload"), dict) else {},
        "created_at": float((payload or {}).get("created_at") or time.time()),
        "read_at": None,
    }
    items.append(item)
    items.sort(key=lambda x: float(x.get("created_at") or 0), reverse=True)
    del items[500:]
    current["updated_at"] = time.time()
    _hermes_hub_write_json(path, current)
    _hermes_hub_audit_event({"event": "notification.created", "summary": title, "project": item.get("project_id"), "run": item.get("run_id"), "device": "server", "risk": item.get("priority") or "low"})
    return item


def _hermes_hub_patch_notification(notification_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    current = _hermes_hub_notifications_payload(False)
    path = _hermes_hub_storage_path("HERMES_HUB_NOTIFICATIONS_PATH", "hub_notifications.json")
    now = time.time()
    updated = None
    for item in current.get("items", []):
        if str(item.get("id", "")) != str(notification_id):
            continue
        if bool((payload or {}).get("read", True)):
            item["read_at"] = now
        if "archived" in (payload or {}):
            item["archived"] = bool(payload.get("archived"))
        if "snoozed_until" in (payload or {}):
            try:
                item["snoozed_until"] = float(payload.get("snoozed_until") or 0) or None
            except Exception:
                item["snoozed_until"] = None
        if "priority" in (payload or {}):
            item["priority"] = str(payload.get("priority") or "Normale")[:40]
        updated = item
        break
    current["updated_at"] = now
    _hermes_hub_write_json(path, current)
    return updated or {"id": notification_id, "missing": True}


def _hermes_hub_video_library_payload(request: Optional["web.Request"] = None) -> Dict[str, Any]:
    import mimetypes as _mimetypes
    import urllib.parse as _urlparse
    from pathlib import Path as _Path

    raw = os.environ.get("HERMES_VIDEO_LIBRARY_PATH")
    if not raw:
        raw = str(_Path.home() / "video")
    root = _Path(raw).expanduser()
    extensions = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".m2ts", ".3gp", ".ogv"}
    items: List[Dict[str, Any]] = []
    if root.is_dir():
        for path in sorted(root.rglob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True):
            if not path.is_file() or path.suffix.lower() not in extensions:
                continue
            try:
                stat = path.stat()
                rel = path.relative_to(root).as_posix()
            except Exception:
                continue
            media_id = _urlparse.quote(rel, safe="")
            items.append({
                "id": rel,
                "title": path.stem,
                "filename": path.name,
                "path": str(path),
                "media_url": f"/v1/media/{media_id}",
                "playback_url": f"/v1/media/{media_id}",
                "compat_url": f"/v1/media/{media_id}?format=mp4",
                "thumbnail_url": "",
                "mime_type": _mimetypes.guess_type(path.name)[0] or "video/*",
                "size_bytes": int(stat.st_size),
                "modified_at": float(stat.st_mtime),
                "duration_ms": 0,
            })
    media_roots = [
        str(_Path(part).expanduser())
        for part in os.environ.get("HERMES_MEDIA_ROOTS", "").split(os.pathsep)
        if part.strip()
    ]
    if str(root) not in media_roots:
        media_roots.append(str(root))
    return {
        "object": "hermes.video.library",
        "status": "ok",
        "configured": bool(raw),
        "video_library_path": str(root),
        "library_path": str(root),
        "media_roots": media_roots,
        "items": items,
        "count": len(items),
        "description": "Feed Video Hermes Hub: file video presenti nella cartella monitorata dal server.",
    }


def _hermes_hub_media_roots() -> List["Path"]:
    from pathlib import Path as _Path

    roots: List[_Path] = []
    raw_video = os.environ.get("HERMES_VIDEO_LIBRARY_PATH") or str(_Path.home() / "video")
    raw_upload = os.environ.get("HERMES_HUB_UPLOAD_PATH") or str(_Path.home() / ".hermes" / "hub_uploads")
    raw_news = os.environ.get("HERMES_NEWS_LIBRARY_PATH") or str(_Path.home() / "news")
    for part in os.environ.get("HERMES_MEDIA_ROOTS", "").split(os.pathsep):
        if part.strip():
            roots.append(_Path(part.strip()).expanduser())
    roots.append(_Path(raw_upload).expanduser())
    roots.append(_Path(raw_video).expanduser())
    roots.append(_Path(raw_news).expanduser())
    unique: List[_Path] = []
    seen = set()
    for root in roots:
        try:
            resolved = root.resolve()
        except Exception:
            resolved = root
        key = str(resolved)
        if key not in seen:
            seen.add(key)
            unique.append(resolved)
    return unique


def _hermes_hub_resolve_media_path(media_id: str, extra_root: Optional[str] = None) -> Optional["Path"]:
    import urllib.parse as _urlparse
    from pathlib import Path as _Path

    decoded = _urlparse.unquote(str(media_id or "")).replace(chr(92), "/").lstrip("/")
    if not decoded:
        return None
    roots = _hermes_hub_media_roots()
    if extra_root:
        try:
            # Qualsiasi root esistente e consentita (navigazione libera, decisione utente).
            requested = _Path(str(extra_root).strip()).expanduser().resolve()
            if requested.is_dir():
                roots.insert(0, requested)
        except Exception:
            pass
    for root in roots:
        try:
            candidate = (root / decoded).resolve()
            root_resolved = root.resolve()
            if root_resolved == candidate or root_resolved in candidate.parents:
                if candidate.is_file():
                    return candidate
        except Exception:
            continue

    # Backward-compatible fallback: older clients may send just basename.
    basename = _Path(decoded).name
    if basename and basename == decoded:
        for root in roots:
            try:
                for candidate in root.rglob(basename):
                    if candidate.is_file():
                        return candidate.resolve()
            except Exception:
                continue

        if len(basename) >= 4:
            upload_root = _Path(os.environ.get("HERMES_HUB_UPLOAD_PATH", str(_Path.home() / ".hermes" / "hub_uploads"))).expanduser()
            try:
                upload_matches = [candidate.resolve() for candidate in upload_root.rglob(f"{basename}*") if candidate.is_file()]
                upload_unique = {str(candidate): candidate for candidate in upload_matches}
                if len(upload_unique) == 1:
                    return next(iter(upload_unique.values()))
            except Exception:
                pass

            matches: List[_Path] = []
            for root in roots:
                if root == upload_root:
                    continue
                try:
                    matches.extend(candidate.resolve() for candidate in root.rglob(f"{basename}*") if candidate.is_file())
                except Exception:
                    continue
            unique = {str(candidate): candidate for candidate in matches}
            if len(unique) == 1:
                return next(iter(unique.values()))
    return None


def _hermes_hub_is_tailnet_peer(request: "web.Request") -> bool:
    import ipaddress as _ipaddress

    raw = (request.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip() or request.remote or "")
    try:
        ip = _ipaddress.ip_address(raw)
    except Exception:
        return False
    return ip.is_loopback or ip in _ipaddress.ip_network("100.64.0.0/10")


def _hermes_hub_media_cache_path(source: "Path") -> "Path":
    import hashlib as _hashlib
    from pathlib import Path as _Path

    stat = source.stat()
    home = _Path(os.environ.get("HERMES_HOME", str(_Path.home() / ".hermes"))).expanduser()
    digest = _hashlib.sha256(f"{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:compatv2".encode("utf-8")).hexdigest()[:24]
    cache_dir = _Path(os.environ.get("HERMES_HUB_MEDIA_CACHE", str(home / "hub_media_cache"))).expanduser()
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{source.stem}.{digest}.compat.mp4"


def _hermes_hub_transcode_mp4(source: "Path") -> "Path":
    import subprocess as _subprocess

    target = _hermes_hub_media_cache_path(source)
    if target.is_file() and target.stat().st_size > 0:
        return target
    tmp = target.with_suffix(target.suffix + ".tmp")
    probe = _subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", str(source)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    has_audio = probe.returncode == 0 and bool((probe.stdout or "").strip())
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source),
    ]
    if not has_audio:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=mono:sample_rate=44100"]
    cmd += [
        "-map",
        "0:v:0",
        "-map",
        "0:a:0" if has_audio else "1:a:0",
        "-c:v",
        "libx264",
        "-profile:v",
        "main",
        "-level:v",
        os.environ.get("HERMES_HUB_TRANSCODE_H264_LEVEL", "4.2"),
        "-preset",
        os.environ.get("HERMES_HUB_TRANSCODE_PRESET", "veryfast"),
        "-pix_fmt",
        "yuv420p",
        "-tag:v",
        "avc1",
        "-movflags",
        "+faststart",
        "-c:a",
        "aac",
        "-b:a",
        os.environ.get("HERMES_HUB_TRANSCODE_AUDIO_BITRATE", "160k"),
        "-f",
        "mp4",
        str(tmp),
    ]
    if not has_audio:
        cmd.insert(len(cmd) - 3, "-shortest")
    result = _subprocess.run(cmd, capture_output=True, text=True, timeout=int(os.environ.get("HERMES_HUB_TRANSCODE_TIMEOUT", "900")))
    if result.returncode != 0:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise RuntimeError((result.stderr or result.stdout or "ffmpeg transcode failed").strip())
    tmp.replace(target)
    return target


def _multimodal_validation_error(exc: ValueError, *, param: str) -> "web.Response":''',
            "hub support endpoint helpers",
        )
        changes.append("hub support endpoint helpers")

    if "def _hermes_hub_audit_payload" not in text:
        text, _ = _replace_once(
            text,
            "def _hermes_hub_notifications_payload(unread_only: bool = False) -> Dict[str, Any]:",
            '''def _hermes_hub_audit_payload(filters: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    path = _hermes_hub_storage_path("HERMES_HUB_AUDIT_PATH", "hub_audit.json")
    payload = _hermes_hub_read_json(path, {"items": []})
    items = [item for item in payload.get("items", []) if isinstance(item, dict)]
    for key, value in (filters or {}).items():
        wanted = str(value or "").strip().lower()
        if wanted:
            items = [item for item in items if wanted in str(item.get(key, "")).lower()]
    items.sort(key=lambda item: float(item.get("timestamp") or 0), reverse=True)
    return {"object": "hermes.hub.audit", "status": "ok", "items": items[:2000], "path": str(path)}


def _hermes_hub_audit_event(payload: Dict[str, Any]) -> Dict[str, Any]:
    current = _hermes_hub_audit_payload()
    path = _hermes_hub_storage_path("HERMES_HUB_AUDIT_PATH", "hub_audit.json")
    item = {
        "id": str((payload or {}).get("id") or f"audit_{int(time.time() * 1000)}"),
        "timestamp": float((payload or {}).get("timestamp") or time.time()),
        "event": str((payload or {}).get("event") or "hub.event")[:120],
        "summary": str((payload or {}).get("summary") or "")[:4000],
        "project": str((payload or {}).get("project") or (payload or {}).get("project_id") or "")[:200],
        "run": str((payload or {}).get("run") or (payload or {}).get("run_id") or "")[:200],
        "tool": str((payload or {}).get("tool") or "")[:200],
        "device": str((payload or {}).get("device") or "server")[:200],
        "risk": str((payload or {}).get("risk") or "low")[:40],
        "status": str((payload or {}).get("status") or "ok")[:80],
        "metadata": (payload or {}).get("metadata") if isinstance((payload or {}).get("metadata"), dict) else {},
    }
    items = current.get("items", [])
    items.insert(0, item)
    del items[5000:]
    _hermes_hub_write_json(path, {"items": items, "updated_at": time.time()})
    return item


def _hermes_hub_notifications_payload(unread_only: bool = False) -> Dict[str, Any]:''',
            "audit storage helpers upgrade",
        )
        changes.append("audit storage helpers upgrade")

    if '"event": str(item.get("type") or "hub.state")' not in text:
        text, _ = _replace_once(
            text,
            '    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_STATE_PATH", "hub_state.json"), current)\n    return item',
            '    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_STATE_PATH", "hub_state.json"), current)\n    _hermes_hub_audit_event({"event": str(item.get("type") or "hub.state"), "summary": str(item.get("value") or item.get("status") or "")[:500], "project": item.get("project_id"), "device": item.get("device"), "risk": "low"})\n    return item',
            "audit continuity state changes",
        )
        changes.append("audit continuity state changes")

    if "def _hermes_hub_runtime_payload" not in text:
        text, _ = _replace_once(
            text,
            'def _hermes_hub_storage_path(env_name: str, default_name: str) -> "Path":',
            '''def _hermes_hub_runtime_payload() -> Dict[str, Any]:
    """Expose reviewable runtime state, never paths, logs, or credentials."""
    payload = _hermes_hub_read_json(
        _hermes_hub_storage_path("HERMES_HUB_RUNTIME_STATE_PATH", "hub_gateway_runtime.json"),
        {},
    )
    failure = payload.get("failure") if isinstance(payload.get("failure"), dict) else {}
    reason = str(failure.get("reason") or "").replace("\\n", " ").replace("\\r", " ")[:240]
    return {
        "object": "hermes.hub.runtime",
        "status": str(payload.get("status") or "unknown")[:40],
        "gateway_version": str(payload.get("gateway_version") or "")[:80],
        "agent_version": str(payload.get("agent_version") or "")[:80],
        "agent_revision": str(payload.get("agent_revision") or "")[:80],
        "previous_version": str(payload.get("previous_version") or "")[:80],
        "candidate_version": str(payload.get("candidate_version") or "")[:80],
        "update_available": bool(payload.get("update_available")),
        "last_checked_at": float(payload.get("last_checked_at") or 0),
        "last_success_at": float(payload.get("last_success_at") or 0),
        "failure": ({
            "version": str(failure.get("version") or "")[:80],
            "reason": reason,
            "at": float(failure.get("at") or 0),
        } if reason else None),
    }


def _hermes_hub_storage_path(env_name: str, default_name: str) -> "Path":''',
            "gateway runtime state payload",
        )
        changes.append("gateway runtime state payload")

    if "def _hermes_hub_serialized_store_mutation" not in text:
        text, _ = _replace_once(
            text,
            'def _hermes_hub_storage_path(env_name: str, default_name: str) -> "Path":',
            '''def _hermes_hub_serialized_store_mutation(function):
    import functools as _functools
    import threading as _threading

    global _hermes_hub_store_mutex
    if "_hermes_hub_store_mutex" not in globals():
        _hermes_hub_store_mutex = _threading.RLock()

    @_functools.wraps(function)
    def _wrapped(*args, **kwargs):
        with _hermes_hub_store_mutex:
            return function(*args, **kwargs)
    return _wrapped


def _hermes_hub_storage_path(env_name: str, default_name: str) -> "Path":''',
            "serialized hub store mutations",
        )
        for function_name in (
            "_hermes_hub_patch_memory",
            "_hermes_hub_add_state",
            "_hermes_hub_delete_state",
            "_hermes_hub_merge_conversations",
            "_hermes_hub_delete_conversation",
            "_hermes_hub_audit_event",
            "_hermes_hub_add_notification",
            "_hermes_hub_patch_notification",
        ):
            signature = f"def {function_name}("
            text = text.replace(signature, f"@_hermes_hub_serialized_store_mutation\n{signature}")
        changes.append("serialized hub store mutations")

    if "# HERMES_HUB_ATOMIC_STORE_WRITE_V2" not in text:
        old_write = '''    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        _json.dump(payload, handle, ensure_ascii=False, indent=2)
    tmp.replace(path)'''
        new_write = '''    # HERMES_HUB_ATOMIC_STORE_WRITE_V2
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}-{time.time_ns()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            _json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)'''
        if old_write in text:
            text, _ = _replace_once(text, old_write, new_write, "atomic hub store write v2")
            changes.append("atomic hub store write v2")

    if "def _hermes_hub_resolve_media_path" not in text:
        text, _ = _replace_once(
            text,
            "def _multimodal_validation_error(exc: ValueError, *, param: str) -> \"web.Response\":",
            '''def _hermes_hub_media_roots() -> List["Path"]:
    from pathlib import Path as _Path

    roots: List[_Path] = []
    raw_video = os.environ.get("HERMES_VIDEO_LIBRARY_PATH") or str(_Path.home() / "video")
    raw_upload = os.environ.get("HERMES_HUB_UPLOAD_PATH") or str(_Path.home() / ".hermes" / "hub_uploads")
    raw_news = os.environ.get("HERMES_NEWS_LIBRARY_PATH") or str(_Path.home() / "news")
    for part in os.environ.get("HERMES_MEDIA_ROOTS", "").split(os.pathsep):
        if part.strip():
            roots.append(_Path(part.strip()).expanduser())
    roots.append(_Path(raw_upload).expanduser())
    roots.append(_Path(raw_video).expanduser())
    roots.append(_Path(raw_news).expanduser())
    unique: List[_Path] = []
    seen = set()
    for root in roots:
        try:
            resolved = root.resolve()
        except Exception:
            resolved = root
        key = str(resolved)
        if key not in seen:
            seen.add(key)
            unique.append(resolved)
    return unique


def _hermes_hub_resolve_media_path(media_id: str, extra_root: Optional[str] = None) -> Optional["Path"]:
    import urllib.parse as _urlparse
    from pathlib import Path as _Path

    decoded = _urlparse.unquote(str(media_id or "")).replace(chr(92), "/").lstrip("/")
    if not decoded:
        return None
    roots = _hermes_hub_media_roots()
    if extra_root:
        try:
            # Qualsiasi root esistente e consentita (navigazione libera, decisione utente).
            requested = _Path(str(extra_root).strip()).expanduser().resolve()
            if requested.is_dir():
                roots.insert(0, requested)
        except Exception:
            pass
    for root in roots:
        try:
            candidate = (root / decoded).resolve()
            root_resolved = root.resolve()
            if root_resolved == candidate or root_resolved in candidate.parents:
                if candidate.is_file():
                    return candidate
        except Exception:
            continue

    basename = _Path(decoded).name
    if basename and basename == decoded:
        for root in roots:
            try:
                for candidate in root.rglob(basename):
                    if candidate.is_file():
                        return candidate.resolve()
            except Exception:
                continue

        if len(basename) >= 4:
            upload_root = _Path(os.environ.get("HERMES_HUB_UPLOAD_PATH", str(_Path.home() / ".hermes" / "hub_uploads"))).expanduser()
            try:
                upload_matches = [candidate.resolve() for candidate in upload_root.rglob(f"{basename}*") if candidate.is_file()]
                upload_unique = {str(candidate): candidate for candidate in upload_matches}
                if len(upload_unique) == 1:
                    return next(iter(upload_unique.values()))
            except Exception:
                pass

            matches: List[_Path] = []
            for root in roots:
                if root == upload_root:
                    continue
                try:
                    matches.extend(candidate.resolve() for candidate in root.rglob(f"{basename}*") if candidate.is_file())
                except Exception:
                    continue
            unique = {str(candidate): candidate for candidate in matches}
            if len(unique) == 1:
                return next(iter(unique.values()))
    return None


def _hermes_hub_is_tailnet_peer(request: "web.Request") -> bool:
    import ipaddress as _ipaddress

    raw = (request.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip() or request.remote or "")
    try:
        ip = _ipaddress.ip_address(raw)
    except Exception:
        return False
    return ip.is_loopback or ip in _ipaddress.ip_network("100.64.0.0/10")


def _hermes_hub_media_cache_path(source: "Path") -> "Path":
    import hashlib as _hashlib
    from pathlib import Path as _Path

    stat = source.stat()
    home = _Path(os.environ.get("HERMES_HOME", str(_Path.home() / ".hermes"))).expanduser()
    digest = _hashlib.sha256(f"{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:compatv2".encode("utf-8")).hexdigest()[:24]
    cache_dir = _Path(os.environ.get("HERMES_HUB_MEDIA_CACHE", str(home / "hub_media_cache"))).expanduser()
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{source.stem}.{digest}.compat.mp4"


def _hermes_hub_transcode_mp4(source: "Path") -> "Path":
    import subprocess as _subprocess

    target = _hermes_hub_media_cache_path(source)
    if target.is_file() and target.stat().st_size > 0:
        return target
    tmp = target.with_suffix(target.suffix + ".tmp")
    probe = _subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", str(source)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    has_audio = probe.returncode == 0 and bool((probe.stdout or "").strip())
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(source),
    ]
    if not has_audio:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=mono:sample_rate=44100"]
    cmd += [
        "-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0",
        "-c:v", "libx264",
        "-profile:v", "main",
        "-level:v", os.environ.get("HERMES_HUB_TRANSCODE_H264_LEVEL", "4.2"),
        "-preset", os.environ.get("HERMES_HUB_TRANSCODE_PRESET", "veryfast"),
        "-pix_fmt", "yuv420p",
        "-tag:v", "avc1",
        "-movflags", "+faststart",
        "-c:a", "aac",
        "-b:a", os.environ.get("HERMES_HUB_TRANSCODE_AUDIO_BITRATE", "160k"),
        "-f", "mp4",
        str(tmp),
    ]
    if not has_audio:
        cmd.insert(len(cmd) - 3, "-shortest")
    result = _subprocess.run(cmd, capture_output=True, text=True, timeout=int(os.environ.get("HERMES_HUB_TRANSCODE_TIMEOUT", "900")))
    if result.returncode != 0:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise RuntimeError((result.stderr or result.stdout or "ffmpeg transcode failed").strip())
    tmp.replace(target)
    return target


def _multimodal_validation_error(exc: ValueError, *, param: str) -> "web.Response":''',
            "media proxy helpers",
        )
        changes.append("media proxy helpers")

    if "def _hermes_hub_conversations_payload" not in text and "def _hermes_hub_notifications_payload" in text:
        text, _ = _replace_once(
            text,
            "def _hermes_hub_notifications_payload(unread_only: bool = False) -> Dict[str, Any]:",
            '''def _hermes_hub_conversations_payload() -> Dict[str, Any]:
    path = _hermes_hub_storage_path("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json")
    payload = _hermes_hub_read_json(path, {"items": []})
    items = payload.get("items")
    if not isinstance(items, list):
        items = []
    normalized = []
    seen = set()
    try:
        retention_days = float(os.environ.get("HERMES_HUB_DELETED_CONVERSATION_RETENTION_DAYS", "30"))
    except Exception:
        retention_days = 30.0
    deleted_cutoff = time.time() * 1000 - max(retention_days, 0.0) * 86400000
    for item in items:
        conv = _hermes_hub_normalize_conversation(item)
        if not conv:
            continue
        if conv.get("deletedAt"):
            try:
                deleted_at = float(conv.get("deletedAt") or 0)
            except Exception:
                deleted_at = 0
            if deleted_at > 0 and deleted_at < deleted_cutoff:
                continue
        cid = str(conv.get("id") or "")
        if cid in seen:
            continue
        seen.add(cid)
        normalized.append(conv)
    normalized.sort(key=lambda x: float(x.get("updatedAt") or x.get("updated_at") or 0), reverse=True)
    payload["items"] = normalized
    payload["object"] = "hermes.hub.conversations"
    payload["status"] = "ok"
    payload["path"] = str(path)
    payload["description"] = "Archivio chat Hermes Hub condiviso tra Windows, Android e reinstallazioni app."
    return payload


_hermes_hub_conversation_event_subscribers = set()


def _hermes_hub_conversation_event_payload(reason: str, result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    current = _hermes_hub_conversations_payload()
    return {
        "object": "hermes.hub.conversations.event",
        "reason": reason,
        "updated_at": time.time(),
        "count": len(current.get("items", [])) if isinstance(current.get("items"), list) else 0,
        "merged": result.get("merged") if isinstance(result, dict) else None,
        "id": result.get("id") if isinstance(result, dict) else None,
    }


def _hermes_hub_publish_conversation_event(reason: str, result: Optional[Dict[str, Any]] = None) -> None:
    if not _hermes_hub_conversation_event_subscribers:
        return
    payload = _hermes_hub_conversation_event_payload(reason, result)
    dead = []
    for queue in list(_hermes_hub_conversation_event_subscribers):
        try:
            queue.put_nowait(payload)
        except Exception:
            dead.append(queue)
    for queue in dead:
        _hermes_hub_conversation_event_subscribers.discard(queue)


def _hermes_hub_number(value: Any, fallback: float = 0.0) -> float:
    try:
        if value is None:
            return fallback
        return float(value)
    except Exception:
        return fallback


def _hermes_hub_normalize_message(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    text = raw.get("text")
    if text is None:
        text = raw.get("content") or raw.get("message") or ""
    author = str(raw.get("author") or raw.get("role") or ("Tu" if raw.get("fromUser") else "Hermes"))
    mid = str(raw.get("id") or f"msg_{int(time.time() * 1000)}")
    return {
        "id": mid,
        "author": author,
        "text": "" if text is None else str(text),
        "fromUser": bool(raw.get("fromUser", author.lower() in {"tu", "user"})),
        "isAction": bool(raw.get("isAction", False)),
        "thinking": "" if raw.get("thinking") is None else str(raw.get("thinking")),
        "timestamp": raw.get("timestamp") or raw.get("createdAt") or raw.get("created_at") or int(time.time() * 1000),
        "visualBlocksVersion": raw.get("visualBlocksVersion"),
        "visualBlocks": raw.get("visualBlocks") if isinstance(raw.get("visualBlocks"), list) else [],
        "stats": raw.get("stats") if isinstance(raw.get("stats"), dict) else None,
        "rawEvents": raw.get("rawEvents") if isinstance(raw.get("rawEvents"), list) else [],
    }


def _hermes_hub_normalize_conversation(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    cid = str(raw.get("id") or raw.get("conversationId") or raw.get("conversation_id") or "").strip()
    if not cid:
        cid = f"conv_{int(time.time() * 1000)}"
    messages = []
    raw_messages = raw.get("messages")
    if isinstance(raw_messages, list):
        for msg in raw_messages:
            normalized = _hermes_hub_normalize_message(msg)
            if normalized:
                messages.append(normalized)
    title = str(raw.get("title") or raw.get("name") or raw.get("prompt") or "Nuova chat")
    prompt = "" if raw.get("prompt") is None else str(raw.get("prompt"))
    updated = raw.get("updatedAt", raw.get("updated_at", raw.get("modified_at", 0)))
    updated_num = _hermes_hub_number(updated, time.time() * 1000)
    deleted = raw.get("deletedAt", raw.get("deleted_at", None))
    deleted_num = _hermes_hub_number(deleted, 0.0)
    return {
        "id": cid,
        "title": title[:180],
        "kind": str(raw.get("kind") or "Chat"),
        "description": "" if raw.get("description") is None else str(raw.get("description")),
        "prompt": prompt,
        "updatedAt": updated_num,
        "deletedAt": deleted_num if deleted_num > 0 else None,
        "previousResponseId": raw.get("previousResponseId") or raw.get("previous_response_id") or None,
        "serverConversationId": raw.get("serverConversationId") or raw.get("server_conversation_id") or None,
        "messages": [] if deleted_num > 0 else messages,
    }


def _hermes_hub_extract_backup_conversations(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    candidates: List[Any] = []
    for key in ("conversations", "items"):
        value = payload.get(key)
        if isinstance(value, list):
            candidates.extend(value)
    archive = payload.get("archive")
    if isinstance(archive, dict):
        for key in ("items", "conversations"):
            value = archive.get(key)
            if isinstance(value, list):
                candidates.extend(value)
            elif isinstance(value, str):
                try:
                    import json as _json
                    parsed = _json.loads(value)
                    if isinstance(parsed, list):
                        candidates.extend(parsed)
                except Exception:
                    pass
    out = []
    for item in candidates:
        normalized = _hermes_hub_normalize_conversation(item)
        if normalized:
            out.append(normalized)
    return out


def _hermes_hub_merge_conversations(incoming: List[Dict[str, Any]]) -> Dict[str, Any]:
    current = _hermes_hub_conversations_payload()
    by_id: Dict[str, Dict[str, Any]] = {
        str(item.get("id")): dict(item)
        for item in current.get("items", [])
        if isinstance(item, dict) and item.get("id")
    }
    changed = 0
    for raw in incoming:
        conv = _hermes_hub_normalize_conversation(raw)
        if not conv:
            continue
        cid = str(conv.get("id"))
        existing = by_id.get(cid)
        if existing is None:
            by_id[cid] = conv
            changed += 1
            continue
        if _hermes_hub_number(conv.get("updatedAt")) >= _hermes_hub_number(existing.get("updatedAt")):
            by_id[cid] = conv
            changed += 1
    active = [item for item in by_id.values() if not item.get("deletedAt")]
    deleted = [item for item in by_id.values() if item.get("deletedAt")]
    items = (
        sorted(active, key=lambda x: float(x.get("updatedAt") or 0), reverse=True) +
        sorted(deleted, key=lambda x: float(x.get("updatedAt") or 0), reverse=True)
    )
    items = sorted(items, key=lambda x: float(x.get("updatedAt") or 0), reverse=True)
    payload = {"items": items, "updated_at": time.time()}
    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json"), payload)
    payload["object"] = "hermes.hub.conversations"
    payload["status"] = "ok"
    payload["merged"] = changed
    return payload


def _hermes_hub_delete_conversation(conversation_id: str) -> Dict[str, Any]:
    current = _hermes_hub_conversations_payload()
    items = current.get("items", [])
    if not isinstance(items, list):
        items = []
    now_ms = int(time.time() * 1000)
    found = False
    out = []
    for item in items:
        if isinstance(item, dict) and str(item.get("id", "")) == str(conversation_id):
            found = True
            out.append({
                "id": str(conversation_id),
                "title": "Chat eliminata",
                "kind": "Deleted",
                "description": "",
                "prompt": "",
                "updatedAt": now_ms,
                "deletedAt": now_ms,
                "previousResponseId": None,
                "serverConversationId": None,
                "messages": [],
            })
        else:
            out.append(item)
    if not found:
        out.append({
            "id": str(conversation_id),
            "title": "Chat eliminata",
            "kind": "Deleted",
            "description": "",
            "prompt": "",
            "updatedAt": now_ms,
            "deletedAt": now_ms,
            "previousResponseId": None,
            "serverConversationId": None,
            "messages": [],
        })
    current["items"] = sorted(out, key=lambda x: float(x.get("updatedAt") or 0) if isinstance(x, dict) else 0, reverse=True)
    current["updated_at"] = time.time()
    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json"), current)
    return {"object": "hermes.hub.conversations.delete", "deleted": 1 if found else 0, "id": conversation_id, "tombstone": True}


def _hermes_hub_notifications_payload(unread_only: bool = False) -> Dict[str, Any]:''',
            "hub conversations storage helpers",
        )
        changes.append("hub conversations storage helpers")

    if "HERMES_HUB_DELETED_CONVERSATION_RETENTION_DAYS" not in text and "def _hermes_hub_conversations_payload" in text:
        text, _ = _replace_once(
            text,
            "    normalized = []\n    seen = set()\n    for item in items:\n",
            "    normalized = []\n"
            "    seen = set()\n"
            "    try:\n"
            "        retention_days = float(os.environ.get(\"HERMES_HUB_DELETED_CONVERSATION_RETENTION_DAYS\", \"30\"))\n"
            "    except Exception:\n"
            "        retention_days = 30.0\n"
            "    deleted_cutoff = time.time() * 1000 - max(retention_days, 0.0) * 86400000\n"
            "    for item in items:\n",
            "hub conversation tombstone retention",
        )
        text, _ = _replace_once(
            text,
            "        if not conv:\n            continue\n        cid = str(conv.get(\"id\") or \"\")\n",
            "        if not conv:\n"
            "            continue\n"
            "        if conv.get(\"deletedAt\"):\n"
            "            try:\n"
            "                deleted_at = float(conv.get(\"deletedAt\") or 0)\n"
            "            except Exception:\n"
            "                deleted_at = 0\n"
            "            if deleted_at > 0 and deleted_at < deleted_cutoff:\n"
            "                continue\n"
            "        cid = str(conv.get(\"id\") or \"\")\n",
            "hub conversation tombstone retention filter",
        )
        changes.append("hub conversation tombstone retention")

    if "_hermes_hub_conversation_event_subscribers" not in text and "def _hermes_hub_number" in text:
        text, _ = _replace_once(
            text,
            "\n\ndef _hermes_hub_number(value: Any, fallback: float = 0.0) -> float:",
            '''\n\n_hermes_hub_conversation_event_subscribers = set()


def _hermes_hub_conversation_event_payload(reason: str, result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    current = _hermes_hub_conversations_payload()
    return {
        "object": "hermes.hub.conversations.event",
        "reason": reason,
        "updated_at": time.time(),
        "count": len(current.get("items", [])) if isinstance(current.get("items"), list) else 0,
        "merged": result.get("merged") if isinstance(result, dict) else None,
        "id": result.get("id") if isinstance(result, dict) else None,
    }


def _hermes_hub_publish_conversation_event(reason: str, result: Optional[Dict[str, Any]] = None) -> None:
    if not _hermes_hub_conversation_event_subscribers:
        return
    payload = _hermes_hub_conversation_event_payload(reason, result)
    dead = []
    for queue in list(_hermes_hub_conversation_event_subscribers):
        try:
            queue.put_nowait(payload)
        except Exception:
            dead.append(queue)
    for queue in dead:
        _hermes_hub_conversation_event_subscribers.discard(queue)


def _hermes_hub_number(value: Any, fallback: float = 0.0) -> float:''',
            "hub conversation event helpers",
        )
        changes.append("hub conversation event helpers")

    if 'def _hermes_hub_normalize_conversation' in text and '"deletedAt": deleted_num if deleted_num > 0 else None' not in text:
        text, _ = _replace_regex_once(
            text,
            r'def _hermes_hub_normalize_conversation\(raw: Any\) -> Optional\[Dict\[str, Any\]\]:[\s\S]*?(?=\n\ndef _hermes_hub_extract_backup_conversations)',
            '''def _hermes_hub_normalize_conversation(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    cid = str(raw.get("id") or raw.get("conversationId") or raw.get("conversation_id") or "").strip()
    if not cid:
        cid = f"conv_{int(time.time() * 1000)}"
    messages = []
    raw_messages = raw.get("messages")
    if isinstance(raw_messages, list):
        for msg in raw_messages:
            normalized = _hermes_hub_normalize_message(msg)
            if normalized:
                messages.append(normalized)
    title = str(raw.get("title") or raw.get("name") or raw.get("prompt") or "Nuova chat")
    prompt = "" if raw.get("prompt") is None else str(raw.get("prompt"))
    updated = raw.get("updatedAt", raw.get("updated_at", raw.get("modified_at", 0)))
    updated_num = _hermes_hub_number(updated, time.time() * 1000)
    deleted = raw.get("deletedAt", raw.get("deleted_at", None))
    deleted_num = _hermes_hub_number(deleted, 0.0)
    return {
        "id": cid,
        "title": title[:180],
        "kind": str(raw.get("kind") or "Chat"),
        "description": "" if raw.get("description") is None else str(raw.get("description")),
        "prompt": prompt,
        "updatedAt": updated_num,
        "deletedAt": deleted_num if deleted_num > 0 else None,
        "previousResponseId": raw.get("previousResponseId") or raw.get("previous_response_id") or None,
        "serverConversationId": raw.get("serverConversationId") or raw.get("server_conversation_id") or None,
        "messages": [] if deleted_num > 0 else messages,
    }
''',
            "hub conversations tombstone normalize upgrade",
        )
        changes.append("hub conversations tombstone normalize upgrade")

    if 'def _hermes_hub_merge_conversations' in text and 'active = [item for item in by_id.values() if not item.get("deletedAt")]' not in text:
        text, _ = _replace_regex_once(
            text,
            r'def _hermes_hub_merge_conversations\(incoming: List\[Dict\[str, Any\]\]\) -> Dict\[str, Any\]:[\s\S]*?(?=\n\ndef _hermes_hub_delete_conversation)',
            '''def _hermes_hub_merge_conversations(incoming: List[Dict[str, Any]]) -> Dict[str, Any]:
    current = _hermes_hub_conversations_payload()
    by_id: Dict[str, Dict[str, Any]] = {
        str(item.get("id")): dict(item)
        for item in current.get("items", [])
        if isinstance(item, dict) and item.get("id")
    }
    changed = 0
    for raw in incoming:
        conv = _hermes_hub_normalize_conversation(raw)
        if not conv:
            continue
        cid = str(conv.get("id"))
        existing = by_id.get(cid)
        if existing is None:
            by_id[cid] = conv
            changed += 1
            continue
        if _hermes_hub_number(conv.get("updatedAt")) >= _hermes_hub_number(existing.get("updatedAt")):
            by_id[cid] = conv
            changed += 1
    active = [item for item in by_id.values() if not item.get("deletedAt")]
    deleted = [item for item in by_id.values() if item.get("deletedAt")]
    items = (
        sorted(active, key=lambda x: float(x.get("updatedAt") or 0), reverse=True) +
        sorted(deleted, key=lambda x: float(x.get("updatedAt") or 0), reverse=True)
    )
    items = sorted(items, key=lambda x: float(x.get("updatedAt") or 0), reverse=True)
    payload = {"items": items, "updated_at": time.time()}
    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json"), payload)
    payload["object"] = "hermes.hub.conversations"
    payload["status"] = "ok"
    payload["merged"] = changed
    return payload
''',
            "hub conversations tombstone merge upgrade",
        )
        changes.append("hub conversations tombstone merge upgrade")

    if 'def _hermes_hub_delete_conversation' in text and '"tombstone": True' not in text:
        text, _ = _replace_regex_once(
            text,
            r'def _hermes_hub_delete_conversation\(conversation_id: str\) -> Dict\[str, Any\]:[\s\S]*?(?=\n\ndef _hermes_hub_notifications_payload)',
            '''def _hermes_hub_delete_conversation(conversation_id: str) -> Dict[str, Any]:
    current = _hermes_hub_conversations_payload()
    items = current.get("items", [])
    if not isinstance(items, list):
        items = []
    now_ms = int(time.time() * 1000)
    found = False
    out = []
    for item in items:
        if isinstance(item, dict) and str(item.get("id", "")) == str(conversation_id):
            found = True
            out.append({
                "id": str(conversation_id),
                "title": "Chat eliminata",
                "kind": "Deleted",
                "description": "",
                "prompt": "",
                "updatedAt": now_ms,
                "deletedAt": now_ms,
                "previousResponseId": None,
                "serverConversationId": None,
                "messages": [],
            })
        else:
            out.append(item)
    if not found:
        out.append({
            "id": str(conversation_id),
            "title": "Chat eliminata",
            "kind": "Deleted",
            "description": "",
            "prompt": "",
            "updatedAt": now_ms,
            "deletedAt": now_ms,
            "previousResponseId": None,
            "serverConversationId": None,
            "messages": [],
        })
    current["items"] = sorted(out, key=lambda x: float(x.get("updatedAt") or 0) if isinstance(x, dict) else 0, reverse=True)
    current["updated_at"] = time.time()
    _hermes_hub_write_json(_hermes_hub_storage_path("HERMES_HUB_CONVERSATIONS_PATH", "hub_conversations.json"), current)
    return {"object": "hermes.hub.conversations.delete", "deleted": 1 if found else 0, "id": conversation_id, "tombstone": True}
''',
            "hub conversations tombstone delete upgrade",
        )
        changes.append("hub conversations tombstone delete upgrade")

    if 'def _hermes_hub_resolve_media_path(media_id: str) -> Optional["Path"]:' in text:
        text = text.replace(
            'def _hermes_hub_resolve_media_path(media_id: str) -> Optional["Path"]:',
            'def _hermes_hub_resolve_media_path(media_id: str, extra_root: Optional[str] = None) -> Optional["Path"]:',
            1,
        )
        text = text.replace(
            '    if not decoded:\n'
            '        return None\n'
            '    for root in _hermes_hub_media_roots():\n',
            '    if not decoded:\n'
            '        return None\n'
            '    roots = _hermes_hub_media_roots()\n'
            '    if extra_root:\n'
            '        try:\n'
            '            # Qualsiasi root esistente e consentita (navigazione libera).\n'
            '            requested = _Path(str(extra_root).strip()).expanduser().resolve()\n'
            '            if requested.is_dir():\n'
            '                roots.insert(0, requested)\n'
            '        except Exception:\n'
            '            pass\n'
            '    for root in roots:\n',
            1,
        )
        text = text.replace(
            '        for root in _hermes_hub_media_roots():\n'
            '            try:\n'
            '                for candidate in root.rglob(basename):\n',
            '        for root in roots:\n'
            '            try:\n'
            '                for candidate in root.rglob(basename):\n',
            1,
        )
        changes.append("media proxy optional root")

    if 'path = _hermes_hub_resolve_media_path(media_id)' in text:
        text = text.replace(
            'path = _hermes_hub_resolve_media_path(media_id)',
            'path = _hermes_hub_resolve_media_path(media_id, request.query.get("root"))',
            1,
        )
        changes.append("media proxy root query")

    if '"playback_url": f"/v1/media/{media_id}?format=mp4",' in text and '"compat_url": f"/v1/media/{media_id}?format=mp4",' not in text:
        text = text.replace(
            '                "playback_url": f"/v1/media/{media_id}?format=mp4",\n',
            '                "playback_url": f"/v1/media/{media_id}",\n'
            '                "compat_url": f"/v1/media/{media_id}?format=mp4",\n',
            1,
        )
        changes.append("video library fast playback url")

    if '"playback_url": f"/v1/media/{media_id}",' not in text and '"media_url": f"/v1/media/{media_id}",' in text:
        text, _ = _replace_once(
            text,
            '                "media_url": f"/v1/media/{media_id}",\n',
            '                "media_url": f"/v1/media/{media_id}",\n'
            '                "playback_url": f"/v1/media/{media_id}",\n'
            '                "compat_url": f"/v1/media/{media_id}?format=mp4",\n',
            "video library playback url",
        )
        changes.append("video library playback url")

    if '{".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi"}' in text:
        text = text.replace(
            '{".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi"}',
            '{".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".m2ts", ".3gp", ".ogv"}',
            1,
        )
        changes.append("video library broad extensions")

    if "def _hermes_hub_image_library_payload" not in text:
        text, _ = _replace_once(
            text,
            "\n\ndef _hermes_hub_media_roots() -> List[\"Path\"]:",
            '''

def _hermes_hub_image_library_payload(request: Optional["web.Request"] = None) -> Dict[str, Any]:
    import mimetypes as _mimetypes
    import urllib.parse as _urlparse
    from pathlib import Path as _Path

    query_path = ""
    if request is not None:
        query_path = (request.query.get("path") or request.query.get("library_path") or "").strip()
    raw = query_path or os.environ.get("HERMES_IMAGE_LIBRARY_PATH") or str(_Path.home() / "images")
    root_query = f"?root={_urlparse.quote(str(_Path(raw).expanduser()), safe='')}" if query_path else ""
    roots: List[_Path] = [_Path(raw).expanduser()]

    unique_roots: List[_Path] = []
    seen_roots = set()
    for root in roots:
        try:
            resolved = root.resolve()
        except Exception:
            resolved = root
        key = str(resolved)
        if key not in seen_roots:
            seen_roots.add(key)
            unique_roots.append(resolved)

    extensions = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
    seen_files = set()
    items: List[Dict[str, Any]] = []
    for root in unique_roots:
        if not root.is_dir():
            continue
        try:
            candidates = sorted(root.rglob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        except Exception:
            continue
        for path in candidates:
            if not path.is_file() or path.suffix.lower() not in extensions:
                continue
            try:
                stat = path.stat()
                resolved_file = str(path.resolve())
                if resolved_file in seen_files:
                    continue
                seen_files.add(resolved_file)
                rel = path.relative_to(root).as_posix()
            except Exception:
                continue
            media_id = _urlparse.quote(rel, safe="")
            items.append({
                "id": rel,
                "title": path.stem.replace("_", " ").replace("-", " ").strip() or path.name,
                "filename": path.name,
                "path": str(path),
                "media_url": f"/v1/media/{media_id}{root_query}",
                "url": f"/v1/media/{media_id}{root_query}",
                "mime_type": _mimetypes.guess_type(path.name)[0] or "image/*",
                "size_bytes": int(stat.st_size),
                "modified_at": float(stat.st_mtime),
            })

    return {
        "object": "hermes.image.library",
        "status": "ok",
        "configured": bool(raw),
        "image_library_path": str(_Path(raw).expanduser()),
        "library_path": str(_Path(raw).expanduser()),
        "media_roots": [str(root) for root in unique_roots],
        "items": items,
        "count": len(items),
        "description": "Feed Immagini Hermes Hub: immagini presenti nella cartella monitorata dal server.",
    }


def _hermes_hub_media_roots() -> List["Path"]:''',
            "image library payload helper",
        )
        changes.append("image library payload helper")

    if "def _hermes_hub_news_library_payload" not in text:
        text, _ = _replace_once(
            text,
            "\n\ndef _hermes_hub_media_roots() -> List[\"Path\"]:",
            '''

def _hermes_hub_news_library_payload(request: Optional["web.Request"] = None) -> Dict[str, Any]:
    import mimetypes as _mimetypes
    import urllib.parse as _urlparse
    from pathlib import Path as _Path

    query_path = ""
    if request is not None:
        query_path = (request.query.get("path") or request.query.get("library_path") or "").strip()
    raw = query_path or os.environ.get("HERMES_NEWS_LIBRARY_PATH") or str(_Path.home() / "news")
    root_query = f"?root={_urlparse.quote(str(_Path(raw).expanduser()), safe='')}" if query_path else ""
    roots: List[_Path] = [_Path(raw).expanduser()]

    unique_roots: List[_Path] = []
    seen_roots = set()
    for root in roots:
        try:
            resolved = root.resolve()
        except Exception:
            resolved = root
        key = str(resolved)
        if key not in seen_roots:
            seen_roots.add(key)
            unique_roots.append(resolved)

    extensions = {".html", ".htm"}
    seen_files = set()
    items: List[Dict[str, Any]] = []
    for root in unique_roots:
        if not root.is_dir():
            continue
        try:
            candidates = sorted(root.rglob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        except Exception:
            continue
        for path in candidates:
            if not path.is_file() or path.suffix.lower() not in extensions:
                continue
            try:
                stat = path.stat()
                resolved_file = str(path.resolve())
                if resolved_file in seen_files:
                    continue
                seen_files.add(resolved_file)
                rel = path.relative_to(root).as_posix()
            except Exception:
                continue
            media_id = _urlparse.quote(rel, safe="")
            items.append({
                "id": rel,
                "title": path.stem.replace("_", " ").replace("-", " ").strip() or path.name,
                "filename": path.name,
                "path": str(path),
                "media_url": f"/v1/media/{media_id}{root_query}",
                "url": f"/v1/media/{media_id}{root_query}",
                "mime_type": _mimetypes.guess_type(path.name)[0] or "text/html",
                "size_bytes": int(stat.st_size),
                "modified_at": float(stat.st_mtime),
            })

    return {
        "object": "hermes.news.library",
        "status": "ok",
        "configured": bool(raw),
        "news_library_path": str(_Path(raw).expanduser()),
        "library_path": str(_Path(raw).expanduser()),
        "media_roots": [str(root) for root in unique_roots],
        "items": items,
        "count": len(items),
        "description": "Feed News Hermes Hub: file HTML presenti solo nella cartella news monitorata dal server.",
    }


def _hermes_hub_media_roots() -> List["Path"]:''',
            "news library payload helper",
        )
        changes.append("news library payload helper")

    if "def _hermes_hub_news_library_payload" in text and "query_path = \"\"" not in text:
        text = text.replace(
            '    raw = os.environ.get("HERMES_NEWS_LIBRARY_PATH") or str(_Path.home() / "news")\n',
            '    query_path = ""\n'
            '    if request is not None:\n'
            '        query_path = (request.query.get("path") or request.query.get("library_path") or "").strip()\n'
            '    raw = query_path or os.environ.get("HERMES_NEWS_LIBRARY_PATH") or str(_Path.home() / "news")\n'
            '    root_query = f"?root={_urlparse.quote(str(_Path(raw).expanduser()), safe=\'\')}" if query_path else ""\n',
            1,
        )
        text = text.replace(
            '                "media_url": f"/v1/media/{media_id}",\n'
            '                "url": f"/v1/media/{media_id}",\n'
            '                "mime_type": _mimetypes.guess_type(path.name)[0] or "text/html",\n',
            '                "media_url": f"/v1/media/{media_id}{root_query}",\n'
            '                "url": f"/v1/media/{media_id}{root_query}",\n'
            '                "mime_type": _mimetypes.guess_type(path.name)[0] or "text/html",\n',
            1,
        )
        changes.append("news library custom path query")

    if "def _hermes_hub_news_library_payload" in text:
        news_before = text
        text = text.replace(
            '    roots: List[_Path] = [_Path(raw).expanduser()]\n'
            '    for part in os.environ.get("HERMES_MEDIA_ROOTS", "").split(os.pathsep):\n'
            '        if part.strip():\n'
            '            roots.append(_Path(part.strip()).expanduser())\n',
            '    roots: List[_Path] = [_Path(raw).expanduser()]\n',
            1,
        )
        text = text.replace(
            '"description": "Feed News Hermes Hub: file HTML presenti nella cartella news/media monitorata dal server.",',
            '"description": "Feed News Hermes Hub: file HTML presenti solo nella cartella news monitorata dal server.",',
            1,
        )
        if text != news_before:
            changes.append("news library folder only")

    if 'raw_news = os.environ.get("HERMES_NEWS_LIBRARY_PATH") or str(_Path.home() / "news")' not in text and 'raw_video = os.environ.get("HERMES_VIDEO_LIBRARY_PATH") or str(_Path.home() / "video")' in text:
        text = text.replace(
            '    raw_video = os.environ.get("HERMES_VIDEO_LIBRARY_PATH") or str(_Path.home() / "video")\n'
            '    for part in os.environ.get("HERMES_MEDIA_ROOTS", "").split(os.pathsep):\n',
            '    raw_video = os.environ.get("HERMES_VIDEO_LIBRARY_PATH") or str(_Path.home() / "video")\n'
            '    raw_news = os.environ.get("HERMES_NEWS_LIBRARY_PATH") or str(_Path.home() / "news")\n'
            '    for part in os.environ.get("HERMES_MEDIA_ROOTS", "").split(os.pathsep):\n',
            1,
        )
        text = text.replace(
            '    roots.append(_Path(raw_video).expanduser())\n'
            '    unique: List[_Path] = []\n',
            '    roots.append(_Path(raw_video).expanduser())\n'
            '    roots.append(_Path(raw_news).expanduser())\n'
            '    unique: List[_Path] = []\n',
            1,
        )
        changes.append("media roots include news library")

    media_roots_match = re.search(
        r'def _hermes_hub_media_roots\(\) -> List\["Path"\]:(?P<body>.*?)(?=\n\ndef _hermes_hub_resolve_media_path)',
        text,
        re.S,
    )
    if media_roots_match:
        media_roots_body = media_roots_match.group("body")
        if (
            'roots.append(_Path(raw_news).expanduser())' in media_roots_body
            and 'raw_news = os.environ.get("HERMES_NEWS_LIBRARY_PATH") or str(_Path.home() / "news")' not in media_roots_body
            and 'raw_upload = os.environ.get("HERMES_HUB_UPLOAD_PATH")' in media_roots_body
        ):
            start, end = media_roots_match.span("body")
            fixed_body = media_roots_body.replace(
                '    raw_upload = os.environ.get("HERMES_HUB_UPLOAD_PATH") or str(_Path.home() / ".hermes" / "hub_uploads")\n',
                '    raw_upload = os.environ.get("HERMES_HUB_UPLOAD_PATH") or str(_Path.home() / ".hermes" / "hub_uploads")\n'
                '    raw_news = os.environ.get("HERMES_NEWS_LIBRARY_PATH") or str(_Path.home() / "news")\n',
                1,
            )
            if fixed_body != media_roots_body:
                text = text[:start] + fixed_body + text[end:]
                changes.append("media roots raw_news repair")

    if 'def _hermes_hub_is_tailnet_peer(request: "web.Request") -> bool:' not in text and 'def _hermes_hub_media_cache_path(source: "Path") -> "Path":' in text:
        text = text.replace(
            '\n\ndef _hermes_hub_media_cache_path(source: "Path") -> "Path":\n',
            '\n\n'
            'def _hermes_hub_is_tailnet_peer(request: "web.Request") -> bool:\n'
            '    import ipaddress as _ipaddress\n'
            '\n'
            '    # Direct peer only: X-Forwarded-For is client-controlled and\n'
            '    # must never grant auth bypass (no proxy sits in front).\n'
            '    raw = (request.remote or "")\n'
            '    try:\n'
            '        ip = _ipaddress.ip_address(raw)\n'
            '    except Exception:\n'
            '        return False\n'
            '    return ip.is_loopback or ip in _ipaddress.ip_network("100.64.0.0/10")\n'
            '\n\n'
            'def _hermes_hub_media_cache_path(source: "Path") -> "Path":\n',
            1,
        )
        changes.append("media proxy tailnet helper")

    if 'root.rglob(f"{basename}*")' not in text and 'def _hermes_hub_resolve_media_path' in text:
        media_prefix_before = text
        text = text.replace(
            '    if basename and basename == decoded:\n'
            '        for root in roots:\n'
            '            try:\n'
            '                for candidate in root.rglob(basename):\n'
            '                    if candidate.is_file():\n'
            '                        return candidate.resolve()\n'
            '            except Exception:\n'
            '                continue\n'
            '    return None\n',
            '    if basename and basename == decoded:\n'
            '        for root in roots:\n'
            '            try:\n'
            '                for candidate in root.rglob(basename):\n'
            '                    if candidate.is_file():\n'
            '                        return candidate.resolve()\n'
            '            except Exception:\n'
            '                continue\n'
            '\n'
            '        if len(basename) >= 4:\n'
            '            matches: List[_Path] = []\n'
            '            for root in roots:\n'
            '                try:\n'
            '                    matches.extend(candidate.resolve() for candidate in root.rglob(f"{basename}*") if candidate.is_file())\n'
            '                except Exception:\n'
            '                    continue\n'
            '            unique = {str(candidate): candidate for candidate in matches}\n'
            '            if len(unique) == 1:\n'
            '                return next(iter(unique.values()))\n'
            '    return None\n',
            1,
        )
        if text != media_prefix_before:
            changes.append("media proxy basename prefix fallback")

    if 'upload_matches = [candidate.resolve() for candidate in upload_root.rglob(f"{basename}*")' not in text and 'root.rglob(f"{basename}*")' in text:
        text = text.replace(
            '        if len(basename) >= 4:\n'
            '            matches: List[_Path] = []\n'
            '            for root in roots:\n'
            '                try:\n'
            '                    matches.extend(candidate.resolve() for candidate in root.rglob(f"{basename}*") if candidate.is_file())\n'
            '                except Exception:\n'
            '                    continue\n'
            '            unique = {str(candidate): candidate for candidate in matches}\n'
            '            if len(unique) == 1:\n'
            '                return next(iter(unique.values()))\n',
            '        if len(basename) >= 4:\n'
            '            upload_root = _Path(os.environ.get("HERMES_HUB_UPLOAD_PATH", str(_Path.home() / ".hermes" / "hub_uploads"))).expanduser()\n'
            '            try:\n'
            '                upload_matches = [candidate.resolve() for candidate in upload_root.rglob(f"{basename}*") if candidate.is_file()]\n'
            '                upload_unique = {str(candidate): candidate for candidate in upload_matches}\n'
            '                if len(upload_unique) == 1:\n'
            '                    return next(iter(upload_unique.values()))\n'
            '            except Exception:\n'
            '                pass\n'
            '\n'
            '            matches: List[_Path] = []\n'
            '            for root in roots:\n'
            '                if root == upload_root:\n'
            '                    continue\n'
            '                try:\n'
            '                    matches.extend(candidate.resolve() for candidate in root.rglob(f"{basename}*") if candidate.is_file())\n'
            '                except Exception:\n'
            '                    continue\n'
            '            unique = {str(candidate): candidate for candidate in matches}\n'
            '            if len(unique) == 1:\n'
            '                return next(iter(unique.values()))\n',
            1,
        )
        changes.append("media proxy upload prefix priority")

    if 'raw_upload = os.environ.get("HERMES_HUB_UPLOAD_PATH")' not in text and 'raw_video = os.environ.get("HERMES_VIDEO_LIBRARY_PATH") or str(_Path.home() / "video")' in text:
        text = text.replace(
            '    raw_video = os.environ.get("HERMES_VIDEO_LIBRARY_PATH") or str(_Path.home() / "video")\n'
            '    for part in os.environ.get("HERMES_MEDIA_ROOTS", "").split(os.pathsep):\n',
            '    raw_video = os.environ.get("HERMES_VIDEO_LIBRARY_PATH") or str(_Path.home() / "video")\n'
            '    raw_upload = os.environ.get("HERMES_HUB_UPLOAD_PATH") or str(_Path.home() / ".hermes" / "hub_uploads")\n'
            '    for part in os.environ.get("HERMES_MEDIA_ROOTS", "").split(os.pathsep):\n',
            1,
        )
        text = text.replace(
            '    roots.append(_Path(raw_video).expanduser())\n'
            '    unique: List[_Path] = []\n',
            '    roots.append(_Path(raw_upload).expanduser())\n'
            '    roots.append(_Path(raw_video).expanduser())\n'
            '    unique: List[_Path] = []\n',
            1,
        )
        changes.append("media roots include upload library")

    if '"-f",\n        "mp4",' not in text and '"-b:a",\n        os.environ.get("HERMES_HUB_TRANSCODE_AUDIO_BITRATE", "160k"),\n        str(tmp),' in text:
        text = text.replace(
            '"-b:a",\n        os.environ.get("HERMES_HUB_TRANSCODE_AUDIO_BITRATE", "160k"),\n        str(tmp),',
            '"-b:a",\n        os.environ.get("HERMES_HUB_TRANSCODE_AUDIO_BITRATE", "160k"),\n        "-f",\n        "mp4",\n        str(tmp),',
            1,
        )
        changes.append("media transcode explicit mp4 muxer")

    if '"-f", "mp4",' not in text and '"-b:a", os.environ.get("HERMES_HUB_TRANSCODE_AUDIO_BITRATE", "160k"),\n        str(tmp),' in text:
        text = text.replace(
            '"-b:a", os.environ.get("HERMES_HUB_TRANSCODE_AUDIO_BITRATE", "160k"),\n        str(tmp),',
            '"-b:a", os.environ.get("HERMES_HUB_TRANSCODE_AUDIO_BITRATE", "160k"),\n        "-f", "mp4",\n        str(tmp),',
            1,
        )
        changes.append("media transcode explicit mp4 muxer")

    if not re.search(r":compatv[23]", text) and "def _hermes_hub_transcode_mp4" in text:
        text, replaced = _replace_regex_once(
            text,
            r'(?s)def _hermes_hub_media_cache_path\(source: "Path"\) -> "Path":\n.*?\n\n\ndef _hermes_hub_transcode_mp4\(source: "Path"\) -> "Path":\n.*?\n(?=\n\ndef _multimodal_validation_error)',
            '''def _hermes_hub_media_cache_path(source: "Path") -> "Path":
    import hashlib as _hashlib
    from pathlib import Path as _Path

    stat = source.stat()
    home = _Path(os.environ.get("HERMES_HOME", str(_Path.home() / ".hermes"))).expanduser()
    digest = _hashlib.sha256(f"{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:compatv2".encode("utf-8")).hexdigest()[:24]
    cache_dir = _Path(os.environ.get("HERMES_HUB_MEDIA_CACHE", str(home / "hub_media_cache"))).expanduser()
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{source.stem}.{digest}.compat.mp4"


def _hermes_hub_transcode_mp4(source: "Path") -> "Path":
    import subprocess as _subprocess

    target = _hermes_hub_media_cache_path(source)
    if target.is_file() and target.stat().st_size > 0:
        return target
    tmp = target.with_suffix(target.suffix + ".tmp")
    probe = _subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", str(source)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    has_audio = probe.returncode == 0 and bool((probe.stdout or "").strip())
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(source),
    ]
    if not has_audio:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=mono:sample_rate=44100"]
    cmd += [
        "-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0",
        "-c:v", "libx264",
        "-profile:v", "main",
        "-level:v", os.environ.get("HERMES_HUB_TRANSCODE_H264_LEVEL", "4.2"),
        "-preset", os.environ.get("HERMES_HUB_TRANSCODE_PRESET", "veryfast"),
        "-pix_fmt", "yuv420p",
        "-tag:v", "avc1",
        "-movflags", "+faststart",
        "-c:a", "aac",
        "-b:a", os.environ.get("HERMES_HUB_TRANSCODE_AUDIO_BITRATE", "160k"),
        "-f", "mp4",
        str(tmp),
    ]
    if not has_audio:
        cmd.insert(len(cmd) - 3, "-shortest")
    result = _subprocess.run(cmd, capture_output=True, text=True, timeout=int(os.environ.get("HERMES_HUB_TRANSCODE_TIMEOUT", "900")))
    if result.returncode != 0:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise RuntimeError((result.stderr or result.stdout or "ffmpeg transcode failed").strip())
    tmp.replace(target)
    return target''',
            "media transcode browser-compatible mp4",
        )
        if replaced:
            changes.append("media transcode browser-compatible mp4")

    if '"current_c": current_c,' not in text and '"current_c": float(current),' in text:
        text, _ = _replace_once(
            text,
            '            current = getattr(entry, "current", None)\n'
            '            if current is None:\n'
            '                continue\n'
            '            flattened.append({\n'
            '                "name": name,\n'
            '                "label": getattr(entry, "label", "") or name,\n'
            '                "current_c": float(current),\n'
            '                "high_c": None if getattr(entry, "high", None) is None else float(entry.high),\n'
            '                "critical_c": None if getattr(entry, "critical", None) is None else float(entry.critical),\n'
            '            })\n',
            '            current = getattr(entry, "current", None)\n'
            '            if current is None:\n'
            '                continue\n'
            '            try:\n'
            '                current_c = float(current)\n'
            '            except Exception:\n'
            '                continue\n'
            '            if current_c < 0 or current_c > 150:\n'
            '                continue\n'
            '            high = getattr(entry, "high", None)\n'
            '            critical = getattr(entry, "critical", None)\n'
            '            high_c = None if high is None else float(high)\n'
            '            critical_c = None if critical is None else float(critical)\n'
            '            if high_c is not None and (high_c < 1 or high_c > 150):\n'
            '                high_c = None\n'
            '            if critical_c is not None and (critical_c < 1 or critical_c > 150):\n'
            '                critical_c = None\n'
            '            flattened.append({\n'
            '                "name": name,\n'
            '                "label": getattr(entry, "label", "") or name,\n'
            '                "current_c": current_c,\n'
            '                "high_c": high_c,\n'
            '                "critical_c": critical_c,\n'
            '            })\n',
            "hardware temperature sanity filter",
        )
        changes.append("hardware temperature sanity filter")

    if '"gpus": []' not in text and '"temperature_support": "unavailable",' in text:
        text, _ = _replace_once(
            text,
            '        "temperatures": [],\n'
            '        "temperature_support": "unavailable",\n'
            '        "notes": [],\n',
            '        "temperatures": [],\n'
            '        "temperature_support": "unavailable",\n'
            '        "gpus": [],\n'
            '        "gpu_support": "unavailable",\n'
            '        "notes": [],\n',
            "hardware gpu telemetry fields",
        )
        changes.append("hardware gpu telemetry fields")

    if '"gpu_support"] = "available" if gpu_rows else "no_gpus_reported"' not in text and 'snapshot["temperature_support"] = "available" if flattened else "no_sensors_reported"' in text:
        text, _ = _replace_once(
            text,
            '    snapshot["temperatures"] = flattened\n'
            '    snapshot["temperature_support"] = "available" if flattened else "no_sensors_reported"\n'
            '\n'
            '    try:\n'
            '        snapshot["process_count"] = len(psutil.pids())\n',
            '    snapshot["temperatures"] = flattened\n'
            '    snapshot["temperature_support"] = "available" if flattened else "no_sensors_reported"\n'
            '\n'
            '    try:\n'
            '        import csv as _csv\n'
            '        import subprocess as _subprocess\n'
            '        query = "index,name,utilization.gpu,utilization.memory,memory.used,memory.total,temperature.gpu,power.draw,power.limit,driver_version"\n'
            '        result = _subprocess.run(\n'
            '            ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],\n'
            '            capture_output=True,\n'
            '            text=True,\n'
            '            timeout=2,\n'
            '        )\n'
            '        if result.returncode == 0:\n'
            '            gpu_rows = []\n'
            '            for row in _csv.reader(result.stdout.splitlines()):\n'
            '                if len(row) < 10:\n'
            '                    continue\n'
            '                def _gpu_float(value: Any) -> Optional[float]:\n'
            '                    try:\n'
            '                        raw = str(value).strip()\n'
            '                        if not raw or raw.upper() in {"N/A", "[N/A]"}:\n'
            '                            return None\n'
            '                        return float(raw)\n'
            '                    except Exception:\n'
            '                        return None\n'
            '                def _gpu_int(value: Any, fallback: int = 0) -> int:\n'
            '                    parsed = _gpu_float(value)\n'
            '                    return fallback if parsed is None else int(parsed)\n'
            '                gpu_rows.append({\n'
            '                    "index": _gpu_int(row[0], len(gpu_rows)),\n'
            '                    "name": str(row[1]).strip() or "GPU",\n'
            '                    "utilization_gpu_percent": _gpu_float(row[2]) or 0.0,\n'
            '                    "utilization_memory_percent": _gpu_float(row[3]) or 0.0,\n'
            '                    "memory_used_mb": _gpu_float(row[4]) or 0.0,\n'
            '                    "memory_total_mb": _gpu_float(row[5]) or 0.0,\n'
            '                    "temperature_c": _gpu_float(row[6]),\n'
            '                    "power_draw_watts": _gpu_float(row[7]),\n'
            '                    "power_limit_watts": _gpu_float(row[8]),\n'
            '                    "driver_version": str(row[9]).strip() or "-",\n'
            '                })\n'
            '            snapshot["gpus"] = gpu_rows\n'
            '            snapshot["gpu_support"] = "available" if gpu_rows else "no_gpus_reported"\n'
            '        else:\n'
            '            snapshot["gpu_support"] = "nvidia_smi_error"\n'
            '    except FileNotFoundError:\n'
            '        snapshot["gpu_support"] = "nvidia_smi_unavailable"\n'
            '    except Exception as exc:\n'
            '        snapshot["gpu_support"] = "error"\n'
            '        snapshot["notes"].append(f"gpu telemetry unavailable: {exc}")\n'
            '\n'
            '    try:\n'
            '        snapshot["process_count"] = len(psutil.pids())\n',
            "hardware gpu telemetry collector",
        )
        changes.append("hardware gpu telemetry collector")

    if "def _is_hermes_hub_request" not in text:
        text, _ = _replace_once(
            text,
            "def _multimodal_validation_error(exc: ValueError, *, param: str) -> \"web.Response\":",
            'def _is_hermes_hub_request(request: "web.Request", body: Optional[Dict[str, Any]] = None) -> bool:\n'
            '    """Detect Hermes Hub clients so the gateway can stay prompt-transparent."""\n'
            '    user_agent = str(request.headers.get("User-Agent", "")).lower()\n'
            '    if "hermeshub-" in user_agent or "hermes hub" in user_agent:\n'
            "        return True\n"
            "    if isinstance(body, dict):\n"
            '        metadata = body.get("metadata")\n'
            "        if isinstance(metadata, dict):\n"
            '            surface = str(metadata.get("client") or metadata.get("client_surface") or metadata.get("source") or "").lower()\n'
            '            if "hermes" in surface and "hub" in surface:\n'
            "                return True\n"
            '            if str(metadata.get("hub_client") or "").lower() in {"true", "1", "yes"}:\n'
            "                return True\n"
            "    return False\n"
            "\n"
            "\n"
            "def _multimodal_validation_error(exc: ValueError, *, param: str) -> \"web.Response\":",
            "hermes hub transparent request detector",
        )
        changes.append("hermes hub transparent request detector")

    if "def _hermes_hub_project_system_prompt" not in text:
        text, _ = _replace_once(
            text,
            "def _multimodal_validation_error(exc: ValueError, *, param: str) -> \"web.Response\":",
            'def _hermes_hub_project_system_prompt(body: Optional[Dict[str, Any]]) -> Optional[str]:\n'
            '    """Return only the explicit, bounded project prompt from Hermes Hub metadata."""\n'
            '    if not isinstance(body, dict):\n'
            '        return None\n'
            '    metadata = body.get("metadata")\n'
            '    if not isinstance(metadata, dict):\n'
            '        return None\n'
            '    project = metadata.get("project_context")\n'
            '    if not isinstance(project, dict):\n'
            '        return None\n'
            '    prompt = project.get("system_prompt")\n'
            '    if not isinstance(prompt, str):\n'
            '        return None\n'
            '    prompt = prompt.strip()\n'
            '    return prompt[:20000] or None\n'
            '\n'
            '\n'
            "def _multimodal_validation_error(exc: ValueError, *, param: str) -> \"web.Response\":",
            "hermes hub project system prompt helper",
        )
        changes.append("hermes hub project system prompt helper")

    if (
        "accepted_api_keys = _hermes_hub_api_keys(self._api_key)" not in text
        and "# HERMES_HUB_AUTH_KEY_ALIASES_V2" not in text
    ):
        plain_auth = (
            '        if not self._api_key:\n'
            '            return None\n'
            '\n'
            '        auth_header = request.headers.get("Authorization", "")\n'
            '        if auth_header.startswith("Bearer "):\n'
            '            token = auth_header[7:].strip()\n'
            '            if hmac.compare_digest(token, self._api_key):\n'
            '                return None  # Auth OK\n'
        )
        hardened_auth = (
            '        if not self._api_key:\n'
            '            return None\n'
            '\n'
            '        auth_header = request.headers.get("Authorization", "")\n'
            '        if auth_header.startswith("Bearer "):\n'
            '            token = auth_header[7:].strip()\n'
            '            # Compare as bytes: ``hmac.compare_digest`` raises TypeError on a\n'
            '            # str containing non-ASCII characters, and ``token`` is the raw\n'
            '            # client-supplied header. A stray non-ASCII byte in the key would\n'
            '            # otherwise crash this handler (500) instead of returning a clean\n'
            '            # 401. Encoding both sides keeps the timing-safe comparison and\n'
            "            # matches web_server.py's dashboard-token check.\n"
            '            if hmac.compare_digest(token.encode(), self._api_key.encode()):\n'
            '                return None  # Auth OK\n'
        )
        replacement = (
            '        accepted_api_keys = _hermes_hub_api_keys(self._api_key)\n'
            '        if not accepted_api_keys:\n'
            '            return None\n'
            '\n'
            '        auth_header = request.headers.get("Authorization", "")\n'
            '        if auth_header.startswith("Bearer "):\n'
            '            token = auth_header[7:].strip()\n'
            '            token_bytes = token.encode()\n'
            '            if any(hmac.compare_digest(token_bytes, api_key.encode()) for api_key in accepted_api_keys):\n'
            '                return None  # Auth OK\n'
        )
        if plain_auth in text:
            text = text.replace(plain_auth, replacement, 1)
        elif hardened_auth in text:
            text = text.replace(hardened_auth, replacement, 1)
        elif (
            '        expected_key = self._expected_api_key()\n        if not expected_key:\n' in text
            and '            if hmac.compare_digest(token.encode(), expected_key.encode()):\n' in text
        ):
            # Profile-aware upstream: global Hermes Hub aliases are valid only
            # on the default listener. Named profiles must retain their own
            # isolated API_SERVER_KEY scope.
            text, _ = _replace_once(
                text,
                '        expected_key = self._expected_api_key()\n        if not expected_key:\n',
                '        expected_key = self._expected_api_key()\n'
                '        # HERMES_HUB_AUTH_KEY_ALIASES_V2\n'
                '        accepted_api_keys = (\n'
                '            [expected_key] if (profile and profile != "default") and expected_key\n'
                '            else _hermes_hub_api_keys(expected_key)\n'
                '        )\n'
                '        if not accepted_api_keys:\n',
                "profile-aware auth accept hermes hub key aliases",
            )
            text, _ = _replace_once(
                text,
                '            if hmac.compare_digest(token.encode(), expected_key.encode()):\n',
                '            token_bytes = token.encode()\n'
                '            if any(\n'
                '                hmac.compare_digest(token_bytes, api_key.encode())\n'
                '                for api_key in accepted_api_keys\n'
                '            ):\n',
                "profile-aware auth compare hermes hub key aliases",
            )
        elif (
            '        expected_key = self._expected_api_key()\n'
            '        if not expected_key:\n' in text
            and '            if secrets_match(token, expected_key):\n' in text
        ):
            # caafe5389a: auth passata a secrets_match; accettiamo la key
            # principale piu' gli alias del Hub sul listener default.
            text, _ = _replace_once(
                text,
                '        expected_key = self._expected_api_key()\n',
                '        expected_key = self._expected_api_key()\n'
                '        # HERMES_HUB_AUTH_KEY_ALIASES_V3\n'
                '        accepted_api_keys = (\n'
                '            [expected_key] if (profile and profile != "default") and expected_key\n'
                '            else _hermes_hub_api_keys(expected_key)\n'
                '        )\n',
                "profile-aware auth aliases v3",
            )
            text, _ = _replace_once(
                text,
                '            if secrets_match(token, expected_key):\n',
                '            if any(secrets_match(token, api_key) for api_key in accepted_api_keys):\n',
                "profile-aware auth compare aliases v3",
            )
        elif (
            '        expected_key = self._expected_api_key()\n'
            '        if not expected_key:\n' in text
            and '        if secrets_match(bearer_token(request.headers.get("Authorization", "")), expected_key):\n' in text
        ):
            # Upstream auth refactor (bearer_token helper): accept Hub key
            # aliases on the default listener; named profiles keep their own key.
            text, _ = _replace_once(
                text,
                '        expected_key = self._expected_api_key()\n',
                '        expected_key = self._expected_api_key()\n'
                '        # HERMES_HUB_AUTH_KEY_ALIASES_V4\n'
                '        _hub_accepted_keys = (\n'
                '            [expected_key] if (profile and profile != "default") and expected_key\n'
                '            else _hermes_hub_api_keys(expected_key)\n'
                '        )\n',
                "profile-aware auth aliases v4",
            )
            text, _ = _replace_once(
                text,
                '        if secrets_match(bearer_token(request.headers.get("Authorization", "")), expected_key):\n',
                '        _hub_token = bearer_token(request.headers.get("Authorization", ""))\n'
                '        if any(secrets_match(_hub_token, _k) for _k in _hub_accepted_keys):\n',
                "profile-aware auth compare aliases v4",
            )
        else:
            raise PatchError("Patch anchor not found: auth accept hermes hub key aliases")
        changes.append("auth accept hermes hub key aliases")

    if "if not _hermes_hub_api_keys(self._api_key):" not in text:
        startup_anchor = (
            '            if not self._api_key:\n'
            '                logger.error(\n'
            '                    "[%s] Refusing to start: API_SERVER_KEY is required for the API server, "'
        )
        if startup_anchor in text:
            text, _ = _replace_once(
                text,
                startup_anchor,
                '            if not _hermes_hub_api_keys(self._api_key):\n'
                '                logger.error(\n'
                '                    "[%s] Refusing to start: API_SERVER_KEY is required for the API server, "',
                "startup auth accepts hermes hub key aliases",
            )
            changes.append("startup auth accepts hermes hub key aliases")

    if openai_routes_text is not None:
        core_text = text
        text = openai_routes_text
        for handler_name in ("_handle_chat_completions", "_handle_responses"):
            handler_start = text.find(f"    async def {handler_name}(")
            if handler_start < 0:
                raise PatchError(f"OpenAI routes handler missing: {handler_name}")
            handler_end = text.find("\n    async def ", handler_start + 1)
            if handler_end < 0:
                handler_end = len(text)
            handler = text[handler_start:handler_end]
            prompt_import = (
                "        from gateway.platforms.api_server import "
                "_hermes_hub_project_system_prompt, _is_hermes_hub_request\n"
            )
            if prompt_import not in handler:
                first_try = re.search(r"(?m)^        try:\n", handler)
                if first_try is None:
                    raise PatchError(f"OpenAI routes prompt import anchor missing: {handler_name}")
                handler = handler[:first_try.start()] + prompt_import + handler[first_try.start():]
                text = text[:handler_start] + handler + text[handler_end:]

    if "allow_client_system_prompt = not _is_hermes_hub_request(request, body)" not in text:
        if openai_routes_text is not None:
            hub_gate_new_style = (
                "        if _is_hermes_hub_request(request, body):\n"
                "            system_prompt = _hermes_hub_project_system_prompt(body)\n"
            )
            if "system_prompt, conversation_messages, messages_err = _parse_chat_messages(messages, allow_audio=True)" in text:
                # Upstream v5: il parser condiviso di chat/completions prende
                # allow_audio keyword-only. Il gate resta al call site della
                # routes mixin (api_server_openai_routes.py): same behavior as
                # the plain-args variant below — the hub project prompt fully
                # replaces the client system prompt, so the client system
                # messages never reach conversation_messages and no second
                # replace is needed.
                if hub_gate_new_style not in text:
                    _parse_call_audio_aware = (
                        "        system_prompt, conversation_messages, messages_err = "
                        "_parse_chat_messages(messages, allow_audio=True)\n"
                    )
                    text, _ = _replace_once(
                        text,
                        _parse_call_audio_aware,
                        _parse_call_audio_aware + hub_gate_new_style,
                        "chat completions hermes hub system gate",
                    )
                    changes.append("chat completions hermes hub system gate")
            elif "system_prompt, conversation_messages, messages_err = _parse_chat_messages(messages)" in text:
                # Newest upstream: parsing estratto in _parse_chat_messages
                # (senza scope request/body). Il gate vive al call site e
                # sostituisce interamente il system prompt client con quello
                # di progetto; i system message client non raggiungono mai
                # conversation_messages, quindi nessun secondo replace serve.
                hub_gate_new_style = (
                    "        if _is_hermes_hub_request(request, body):\n"
                    "            system_prompt = _hermes_hub_project_system_prompt(body)\n"
                )
                if hub_gate_new_style not in text:
                    text, _ = _replace_once(
                        text,
                        "        system_prompt, conversation_messages, messages_err = _parse_chat_messages(messages)\n",
                        "        system_prompt, conversation_messages, messages_err = _parse_chat_messages(messages)\n"
                        + hub_gate_new_style,
                        "chat completions hermes hub system gate",
                    )
                    changes.append("chat completions hermes hub system gate")
            else:
                text, _ = _replace_regex_once(
                    text,
                    r'(        # System messages -> ephemeral system prompt layered ON TOP of core, flattened to text\n'
                    r'        # \(Anthropic rejects images there, OpenAI text models ignore them\)\.\n'
                    r'        system_prompt = None\n)',
                    '        # System messages -> ephemeral system prompt layered ON TOP of core, flattened to text\n'
                    '        # (Anthropic rejects images there, OpenAI text models ignore them).\n'
                    '        system_prompt = _hermes_hub_project_system_prompt(body) if _is_hermes_hub_request(request, body) else None\n'
                    '        allow_client_system_prompt = not _is_hermes_hub_request(request, body)\n',
                    "chat completions hermes hub system gate",
                )
                text, _ = _replace_once(
                    text,
                    '            if role == "system":\n'
                    '                content = _normalize_chat_content(raw_content)\n',
                    '            if role == "system":\n'
                    '                if not allow_client_system_prompt:\n'
                    '                    continue\n'
                    '                content = _normalize_chat_content(raw_content)\n',
                    "chat completions ignore hermes hub system prompts",
                )
                changes.append("chat completions ignore hermes hub system prompts")
        else:
            text, _ = _replace_once(
                text,
                '        # Extract system message (becomes ephemeral system prompt layered ON TOP of core)\n'
                '        system_prompt = None\n'
                '        conversation_messages: List[Dict[str, str]] = []',
                '        # Extract system message (becomes ephemeral system prompt layered ON TOP of core)\n'
                '        system_prompt = _hermes_hub_project_system_prompt(body) if _is_hermes_hub_request(request, body) else None\n'
                '        allow_client_system_prompt = not _is_hermes_hub_request(request, body)\n'
                '        conversation_messages: List[Dict[str, str]] = []',
                "chat completions hermes hub system gate",
            )
            text, _ = _replace_once(
                text,
                '            if role == "system":\n'
                '                # System messages don\'t support images',
                '            if role == "system":\n'
                '                if not allow_client_system_prompt:\n'
                '                    continue\n'
                '                # System messages don\'t support images',
                "chat completions ignore hermes hub system prompts",
            )
            changes.append("chat completions ignore hermes hub system prompts")
    else:
        text = text.replace(
            '        system_prompt = None\n'
            '        allow_client_system_prompt = not _is_hermes_hub_request(request, body)',
            '        system_prompt = _hermes_hub_project_system_prompt(body) if _is_hermes_hub_request(request, body) else None\n'
            '        allow_client_system_prompt = not _is_hermes_hub_request(request, body)',
            1,
        )

    project_response_prompt = 'instructions = _hermes_hub_project_system_prompt(body) if _is_hermes_hub_request(request, body) else body.get("instructions")'
    if project_response_prompt not in text:
        text = text.replace(
            'instructions = None if _is_hermes_hub_request(request, body) else body.get("instructions")',
            project_response_prompt,
            1,
        )
        text = text.replace(
            'instructions = body.get("instructions")',
            project_response_prompt,
            1,
        )
        changes.append("responses allow bounded hermes hub project prompt")

    if openai_routes_text is not None:
        openai_routes_text, text = text, core_text

    if '"native_protocol": {' not in text:
        native_protocol_block = (
            r'\1'
            r'            "native_protocol": {' "\n"
            r'                "name": "hermes-native",' "\n"
            r'                "transport": "responses",' "\n"
            r'                "endpoint": "/v1/responses",' "\n"
            r'                "alias": "/v1/hermes/native",' "\n"
            r'                "context_owner": "hermes-agent",' "\n"
            r'                "raw_event_passthrough": True,' "\n"
            r'            },' "\n"
            r'\2'
        )
        patched, count = re.subn(
            r'(^\s+"version": _hermes_version\(\),\n)(^\s+"gateway_state": (?:runtime\.get\("gateway_state"\)|gw_state),)',
            native_protocol_block,
            text,
            count=1,
            flags=re.MULTILINE,
        )
        if count == 1:
            text = patched
            changes.append("health_detailed native_protocol")

    if '"hermes_native": True,' not in text:
        if re.search(r'(?m)^\s+features = \{\n', text):
            # Newest upstream: standalone features assignment (entries a 12 spazi).
            text, _ = _replace_regex_once(
                text,
                r'(^\s+features = \{\n)',
                r'\1'
                r'            "hermes_native": True,' "\n"
                r'            "native_responses": True,' "\n"
                r'            "native_endpoint": "/v1/hermes/native",' "\n"
                r'            "native_event_passthrough": True,' "\n"
                r'            "raw_hermes_events": True,' "\n"
                r'            "strict_native_compatible": True,' "\n"
                r'            "context_owner": "hermes-agent",' "\n"
                r'            "planner_events": True,' "\n"
                r'            "memory_events": True,' "\n"
                r'            "retrieval_events": True,' "\n"
                r'            "artifact_events": True,' "\n",
                "capabilities hermes_native",
            )
        else:
            text, _ = _replace_regex_once(
                text,
                r'(^\s+"features": \{\n)(^\s+"chat_completions": True,)',
                r'\1'
                r'                "hermes_native": True,' "\n"
                r'                "native_responses": True,' "\n"
                r'                "native_endpoint": "/v1/hermes/native",' "\n"
                r'                "native_event_passthrough": True,' "\n"
                r'                "raw_hermes_events": True,' "\n"
                r'                "strict_native_compatible": True,' "\n"
                r'                "context_owner": "hermes-agent",' "\n"
                r'                "planner_events": True,' "\n"
                r'                "memory_events": True,' "\n"
                r'                "retrieval_events": True,' "\n"
                r'                "artifact_events": True,' "\n"
                r'\2',
                "capabilities hermes_native",
            )
        changes.append("capabilities hermes_native")

    if '"hardware_monitoring": True,' not in text:
        text, _ = _replace_regex_once(
            text,
            r'(^\s+(?:"features": \{|features = \{)\n)',
            r'\1'
            r'                "hardware_monitoring": True,' "\n",
            "capabilities hardware_monitoring",
        )
        changes.append("capabilities hardware_monitoring")

    if '"video_library": True,' not in text:
        text, _ = _replace_regex_once(
            text,
            r'(^\s+(?:"features": \{|features = \{)\n)',
            r'\1'
            r'                "video_library": True,' "\n"
            r'                "news_library": True,' "\n"
            r'                "media_proxy": True,' "\n"
            r'                "media_transcode_mp4": True,' "\n"
            r'                "hub_memory": True,' "\n"
            r'                "hub_state": True,' "\n"
            r'                "hub_notifications": True,' "\n",
            "capabilities hub support features",
        )
        changes.append("capabilities hub support features")
    else:
        if '"media_proxy": True,' not in text:
            text, _ = _replace_regex_once(
                text,
                r'(^\s+(?:"features": \{|features = \{)\n)',
                r'\1'
                r'                "media_proxy": True,' "\n"
                r'                "media_transcode_mp4": True,' "\n",
                "capabilities media proxy",
            )
            changes.append("capabilities media proxy")

        if '"news_library": True,' not in text:
            text, _ = _replace_regex_once(
                text,
                r'(^\s+(?:"features": \{|features = \{)\n)',
                r'\1'
                r'                "news_library": True,' "\n",
                "capabilities news library",
            )
            changes.append("capabilities news library")

        if '"hub_notifications": True,' not in text:
            text, _ = _replace_regex_once(
                text,
                r'(^\s+(?:"features": \{|features = \{)\n)',
                r'\1'
                r'                "hub_notifications": True,' "\n",
                "capabilities hub notifications",
            )
            changes.append("capabilities hub notifications")

    if '"audio_speech": True,' not in text:
        text, _ = _replace_regex_once(
            text,
            r'(^\s+(?:"features": \{|features = \{)\n)',
            r'\1'
            r'                "audio_speech": True,' "\n",
            "capabilities audio speech",
        )
        changes.append("capabilities audio speech")

    if '"max_upload_mb":' not in text:
        text, _ = _replace_regex_once(
            text,
            r'(^\s+(?:"features": \{|features = \{)\n)',
            r'\1'
            r'                "max_upload_mb": int(os.environ.get("HERMES_HUB_MAX_UPLOAD_MB", "0")),' "\n",
            "capabilities max upload mb",
        )
        changes.append("capabilities max upload mb")

    for finite_max_upload in (
        '"max_upload_mb": int(os.environ.get("HERMES_HUB_MAX_UPLOAD_MB", "150")),',
        '"max_upload_mb": _hermes_hub_env_int("HERMES_HUB_MAX_UPLOAD_MB", 150, 1, 4096),',
    ):
        if finite_max_upload in text:
            text = text.replace(
                finite_max_upload,
                '"max_upload_mb": int(os.environ.get("HERMES_HUB_MAX_UPLOAD_MB", "0")),',
                1,
            )
            changes.append("capabilities unlimited upload default")

    if "_RUN_STREAM_TTL = 21600" not in text:
        patched = text.replace("_RUN_STREAM_TTL = 300", "_RUN_STREAM_TTL = 21600", 1)
        if patched != text:
            text = patched
            changes.append("runs stream ttl 6h")

    if "task = self._active_run_tasks.get(run_id)" not in text:
        if api_runs_text is None or not _runs_module_preserves_active_tasks(api_runs_text):
            text, _ = _replace_once(
                text,
                '            for run_id in stale:\n'
                '                logger.debug("[api_server] sweeping orphaned run %s", run_id)\n'
                '                try:\n',
                '            for run_id in stale:\n'
                '                task = self._active_run_tasks.get(run_id)\n'
                '                if task is not None and not task.done():\n'
                '                    self._run_streams_created[run_id] = now\n'
                '                    continue\n'
                '                logger.debug("[api_server] sweeping orphaned run %s", run_id)\n'
                '                try:\n',
                "runs sweep keeps active tasks",
            )
            changes.append("runs sweep keeps active tasks")

    if (
        '"hardware": {"method": "GET", "path": "/v1/hub/hardware"}' not in text
        and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
    ):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+"health_detailed": \{"method": "GET", "path": "/health/detailed"\},\n)',
            r'\1'
            r'                "hardware": {"method": "GET", "path": "/v1/hub/hardware"},' "\n",
            "capabilities hardware endpoint",
        )
        changes.append("capabilities hardware endpoint")

    if (
        '"video_library": {"method": "GET", "path": "/v1/video/library"}' not in text
        and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
    ):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+"health_detailed": \{"method": "GET", "path": "/health/detailed"\},\n)',
            r'\1'
            r'                "video_library": {"method": "GET", "path": "/v1/video/library"},' "\n"
            r'                "news_library": {"method": "GET", "path": "/v1/news/library"},' "\n"
            r'                "media_proxy": {"method": "GET", "path": "/v1/media/{media_id}"},' "\n"
            r'                "hub_memory": {"method": "GET/PATCH", "path": "/v1/hub/memory"},' "\n"
            r'                "hub_state": {"method": "GET/POST", "path": "/v1/hub/state"},' "\n"
            r'                "hub_conversations": {"method": "GET/PUT/POST/DELETE", "path": "/v1/hub/conversations"},' "\n"
            r'                "hub_notifications": {"method": "GET/POST/PATCH", "path": "/v1/hub/notifications"},' "\n"
            r'                "audio_speech": {"method": "POST", "path": "/v1/audio/speech"},' "\n"
            r'                "audio_transcriptions": {"method": "POST", "path": "/v1/audio/transcriptions"},' "\n",
            "capabilities hub support endpoints",
        )
        changes.append("capabilities hub support endpoints")
    else:
        if (
            '"media_proxy": {"method": "GET", "path": "/v1/media/{media_id}"}' not in text
            and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
        ):
            text, _ = _replace_regex_once(
                text,
                r'(^\s+"video_library": \{"method": "GET", "path": "/v1/video/library"\},\n)',
                r'\1'
                r'                "media_proxy": {"method": "GET", "path": "/v1/media/{media_id}"},' "\n",
                "capabilities media proxy endpoint",
            )
            changes.append("capabilities media proxy endpoint")

        if (
            '"news_library": {"method": "GET", "path": "/v1/news/library"}' not in text
            and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
        ):
            text, _ = _replace_regex_once(
                text,
                r'(^\s+"video_library": \{"method": "GET", "path": "/v1/video/library"\},\n)',
                r'\1'
                r'                "news_library": {"method": "GET", "path": "/v1/news/library"},' "\n",
                "capabilities news library endpoint",
            )
            changes.append("capabilities news library endpoint")

        if (
            '"hub_notifications": {"method": "GET/POST/PATCH", "path": "/v1/hub/notifications"}' not in text
            and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
        ):
            text, _ = _replace_regex_once(
                text,
                r'(^\s+"hub_state": \{"method": "GET/POST", "path": "/v1/hub/state"\},\n)',
                r'\1'
                r'                "hub_notifications": {"method": "GET/POST/PATCH", "path": "/v1/hub/notifications"},' "\n",
                "capabilities hub notifications endpoint",
            )
            changes.append("capabilities hub notifications endpoint")

        if (
            '"hub_conversations": {"method": "GET/PUT/POST/DELETE", "path": "/v1/hub/conversations"}' not in text
            and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
        ):
            text, _ = _replace_regex_once(
                text,
                r'(^\s+"hub_state": \{"method": "GET/POST", "path": "/v1/hub/state"\},\n)',
                r'\1'
                r'                "hub_conversations": {"method": "GET/PUT/POST/DELETE", "path": "/v1/hub/conversations"},' "\n",
                "capabilities hub conversations endpoint",
            )
            changes.append("capabilities hub conversations endpoint")

        if (
            '"audio_transcriptions": {"method": "POST", "path": "/v1/audio/transcriptions"}' not in text
            and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
        ):
            text, _ = _replace_regex_once(
                text,
                r'(^\s+"hub_notifications": \{"method": "GET/POST/PATCH", "path": "/v1/hub/notifications"\},\n)',
                r'\1'
                r'                "audio_transcriptions": {"method": "POST", "path": "/v1/audio/transcriptions"},' "\n",
                "capabilities audio transcriptions endpoint",
            )
            changes.append("capabilities audio transcriptions endpoint")

        if (
            '"audio_speech": {"method": "POST", "path": "/v1/audio/speech"}' not in text
            and _HUB_CAPABILITY_ENDPOINTS_MARKER not in text
        ):
            text, _ = _replace_regex_once(
                text,
                r'(^\s+"hub_notifications": \{"method": "GET/POST/PATCH", "path": "/v1/hub/notifications"\},\n)',
                r'\1'
                r'                "audio_speech": {"method": "POST", "path": "/v1/audio/speech"},' "\n",
                "capabilities audio speech endpoint",
            )
            changes.append("capabilities audio speech endpoint")

    if "async def _handle_audio_transcriptions" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_audio_transcriptions(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        reader = await request.multipart()\n"
            "        field = await reader.next()\n"
            "        audio_data = None\n"
            "        while field is not None:\n"
            "            if field.name == \"file\":\n"
            "                audio_data = await field.read()\n"
            "            field = await reader.next()\n"
            "        if not audio_data:\n"
            "            return web.json_response({\"error\": \"No audio file provided\"}, status=400)\n"
            "\n"
            "        import tempfile\n"
            "        import os\n"
            "        with tempfile.NamedTemporaryFile(delete=False, suffix=\".m4a\") as tmp:\n"
            "            tmp.write(audio_data)\n"
            "            tmp_path = tmp.name\n"
            "        try:\n"
            "            from faster_whisper import WhisperModel\n"
            "            global _hermes_hub_whisper_model\n"
            "            if \"_hermes_hub_whisper_model\" not in globals():\n"
            "                _hermes_hub_whisper_model = WhisperModel(\"large-v3-turbo\", device=\"cuda\", compute_type=\"int8\", device_index=[1])\n"
            "            segments, info = _hermes_hub_whisper_model.transcribe(tmp_path, beam_size=5, language=\"it\")\n"
            "            result_text = \"\".join(segment.text for segment in segments)\n"
            "            return web.json_response({\"text\": result_text.strip()})\n"
            "        except Exception as e:\n"
            "            return web.json_response({\"error\": str(e)}, status=500)\n"
            "        finally:\n"
            "            if os.path.exists(tmp_path):\n"
            "                os.remove(tmp_path)\n"
            "\n"
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            "audio transcriptions endpoint handler",
        )
        changes.append("audio transcriptions endpoint handler")

    if "Invalid multipart audio upload" not in text:
        text, count = re.subn(
            r'        reader = await request\.multipart\(\)\n'
            r'        field = await reader\.next\(\)\n'
            r'        audio_data = None\n'
            r'        while field is not None:\n'
            r'            if field\.name == "file":\n'
            r'                audio_data = await field\.read\(\)\n'
            r'            field = await reader\.next\(\)\n',
            '        try:\n'
            '            reader = await request.multipart()\n'
            '            field = await reader.next()\n'
            '            audio_data = None\n'
            '            while field is not None:\n'
            '                if field.name == "file":\n'
            '                    audio_data = await field.read()\n'
            '                field = await reader.next()\n'
            '        except Exception as e:\n'
            '            return web.json_response({"error": "Invalid multipart audio upload", "detail": str(e)}, status=400)\n',
            text,
            count=1,
        )
        if count:
            changes.append("audio transcriptions multipart guard")

    if "async def _handle_audio_speech" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_audio_speech(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception as e:\n"
            "            return web.json_response({\"error\": \"Invalid JSON body\", \"detail\": str(e)}, status=400)\n"
            "        if not isinstance(body, dict):\n"
            "            return web.json_response({\"error\": \"Invalid JSON body\"}, status=400)\n"
            "        text = str(body.get(\"input\") or body.get(\"text\") or \"\").strip()\n"
            "        if not text:\n"
            "            return web.json_response({\"error\": \"No text provided\"}, status=400)\n"
            "        max_chars = int(os.environ.get(\"HERMES_KOKORO_TTS_MAX_CHARS\", \"6000\"))\n"
            "        if len(text) > max_chars:\n"
            "            return web.json_response({\"error\": f\"Text too long; max {max_chars} characters\"}, status=413)\n"
            "        voice = str(body.get(\"voice\") or os.environ.get(\"HERMES_KOKORO_TTS_VOICE\", \"if_sara\"))\n"
            "        lang = str(body.get(\"lang\") or body.get(\"language\") or \"it\")\n"
            "        try:\n"
            "            speed = float(body.get(\"speed\") or 1.0)\n"
            "        except Exception:\n"
            "            speed = 1.0\n"
            "        try:\n"
            "            loop = asyncio.get_running_loop()\n"
            "            audio = await loop.run_in_executor(None, _hermes_hub_kokoro_speech_bytes, text, voice, lang, speed)\n"
            "            return web.Response(body=audio, content_type=\"audio/wav\")\n"
            "        except Exception as e:\n"
            "            return web.json_response({\"error\": \"Kokoro TTS unavailable\", \"detail\": str(e)}, status=500)\n"
            "\n"
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            "audio speech endpoint handler",
        )
        changes.append("audio speech endpoint handler")

    old_kokoro_executor = "audio = await loop.run_in_executor(None, _hermes_hub_kokoro_speech_bytes, text, voice, lang, speed)"
    new_kokoro_executor = "audio = await loop.run_in_executor(_hermes_hub_kokoro_executor(), _hermes_hub_kokoro_speech_bytes, text, voice, lang, speed)"
    if old_kokoro_executor in text:
        text = text.replace(old_kokoro_executor, new_kokoro_executor, 1)
        changes.append("dedicated kokoro tts executor")

    if "async def _handle_hub_hardware" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_hub_hardware(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_collect_hardware_snapshot())\n"
            "\n"
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            "hardware endpoint handler",
        )
        changes.append("hardware endpoint handler")

    if "async def _handle_hub_runtime" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_hub_hardware(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_hub_runtime(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_hermes_hub_runtime_payload())\n"
            "\n"
            "    async def _handle_hub_hardware(self, request: \"web.Request\") -> \"web.Response\":",
            "gateway runtime endpoint handler",
        )
        changes.append("gateway runtime endpoint handler")

    if "async def _handle_video_library" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_video_library(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_hermes_hub_video_library_payload(request))\n"
            "\n"
            "    async def _handle_hub_memory(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_hermes_hub_memory_payload())\n"
            "\n"
            "    async def _handle_patch_hub_memory(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception:\n"
            "            body = {}\n"
            "        return web.json_response(_hermes_hub_patch_memory(body if isinstance(body, dict) else {}))\n"
            "\n"
            "    async def _handle_get_hub_state(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_hermes_hub_state_payload())\n"
            "\n"
            "    async def _handle_post_hub_state(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception:\n"
            "            body = {}\n"
            "        return web.json_response(_hermes_hub_add_state(body if isinstance(body, dict) else {}))\n"
            "\n"
            "    async def _handle_delete_hub_state(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_hermes_hub_delete_state(request.match_info.get(\"state_id\", \"\")))\n"
            "\n"
            "    async def _handle_get_hub_conversations(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_hermes_hub_conversations_payload())\n"
            "\n"
            "    async def _handle_get_hub_conversations_events(self, request: \"web.Request\") -> \"web.StreamResponse\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        import json as _json\n"
            "        queue = asyncio.Queue()\n"
            "        _hermes_hub_conversation_event_subscribers.add(queue)\n"
            "        response = web.StreamResponse(status=200, headers={\"Content-Type\": \"text/event-stream\", \"Cache-Control\": \"no-cache\", \"Connection\": \"keep-alive\"})\n"
            "        await response.prepare(request)\n"
            "        try:\n"
            "            await response.write(b\": connected\\n\\n\")\n"
            "            await queue.put(_hermes_hub_conversation_event_payload(\"snapshot\"))\n"
            "            while True:\n"
            "                try:\n"
            "                    payload = await asyncio.wait_for(queue.get(), timeout=25)\n"
            "                except asyncio.TimeoutError:\n"
            "                    await response.write(b\": keepalive\\n\\n\")\n"
            "                    continue\n"
            "                data = _json.dumps(payload, ensure_ascii=False)\n"
            "                await response.write(f\"event: conversations.updated\\ndata: {data}\\n\\n\".encode(\"utf-8\"))\n"
            "        except asyncio.CancelledError:\n"
            "            raise\n"
            "        except Exception:\n"
            "            pass\n"
            "        finally:\n"
            "            _hermes_hub_conversation_event_subscribers.discard(queue)\n"
            "        return response\n"
            "\n"
            "    async def _handle_put_hub_conversation(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception:\n"
            "            body = {}\n"
            "        if not isinstance(body, dict):\n"
            "            body = {}\n"
            "        body[\"id\"] = request.match_info.get(\"conversation_id\", body.get(\"id\", \"\"))\n"
            "        merged = _hermes_hub_merge_conversations([body])\n"
            "        _hermes_hub_publish_conversation_event(\"put\", merged)\n"
            "        return web.json_response(merged)\n"
            "\n"
            "    async def _handle_post_hub_conversations_import(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception:\n"
            "            body = {}\n"
            "        if not isinstance(body, dict):\n"
            "            body = {}\n"
            "        incoming = body.get(\"items\") if isinstance(body.get(\"items\"), list) else None\n"
            "        if incoming is None:\n"
            "            incoming = _hermes_hub_extract_backup_conversations(body)\n"
            "        merged = _hermes_hub_merge_conversations(incoming if isinstance(incoming, list) else [])\n"
            "        _hermes_hub_publish_conversation_event(\"import\", merged)\n"
            "        return web.json_response(merged)\n"
            "\n"
            "    async def _handle_delete_hub_conversation(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        deleted = _hermes_hub_delete_conversation(request.match_info.get(\"conversation_id\", \"\"))\n"
            "        _hermes_hub_publish_conversation_event(\"delete\", deleted)\n"
            "        return web.json_response(deleted)\n"
            "\n"
            "    async def _handle_get_hub_notifications(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        unread = str(request.query.get(\"unread\", \"\")).lower() in {\"1\", \"true\", \"yes\"}\n"
            "        return web.json_response(_hermes_hub_notifications_payload(unread))\n"
            "\n"
            "    async def _handle_post_hub_notification(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception:\n"
            "            body = {}\n"
            "        return web.json_response(_hermes_hub_add_notification(body if isinstance(body, dict) else {}))\n"
            "\n"
            "    async def _handle_patch_hub_notification(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception:\n"
            "            body = {}\n"
            "        updated = _hermes_hub_patch_notification(request.match_info.get(\"notification_id\", \"\"), body if isinstance(body, dict) else {})\n"
            "        status = 404 if isinstance(updated, dict) and updated.get(\"missing\") else 200\n"
            "        return web.json_response(updated, status=status)\n"
            "\n"
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            "hub support endpoint handlers",
        )
        changes.append("hub support endpoint handlers")

    if "async def _handle_image_library" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_hub_memory(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_image_library(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_hermes_hub_image_library_payload(request))\n"
            "\n"
            "    async def _handle_hub_memory(self, request: \"web.Request\") -> \"web.Response\":",
            "gateway image library endpoint handler",
        )
        changes.append("gateway image library endpoint handler")

    if "async def _handle_news_library" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_hub_memory(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_news_library(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_hermes_hub_news_library_payload(request))\n"
            "\n"
            "    async def _handle_hub_memory(self, request: \"web.Request\") -> \"web.Response\":",
            "gateway news library endpoint handler",
        )
        changes.append("gateway news library endpoint handler")

    if "async def _handle_hub_media" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_hub_memory(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_hub_media(self, request: \"web.Request\") -> \"web.StreamResponse\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            # Autenticazione obbligatoria anche per i peer tailnet: nessun bypass.\n"
            "            media_token = request.query.get(\"hub_token\") or request.query.get(\"api_key\") or request.query.get(\"token\")\n"
            "            accepted_api_keys = _hermes_hub_api_keys(self._api_key)\n"
            "            # Confronto su bytes: compare_digest su str con non-ASCII solleva TypeError (500).\n"
            "            media_token_bytes = media_token.encode() if media_token else b\"\"\n"
            "            if not media_token or not any(hmac.compare_digest(media_token_bytes, api_key.encode()) for api_key in accepted_api_keys):\n"
            "                return auth_error\n"
            "        media_id = request.match_info.get(\"media_id\", \"\")\n"
            "        loop = asyncio.get_running_loop()\n"
            "        try:\n"
            "            lookup_timeout = _hermes_hub_env_int(\"HERMES_HUB_MEDIA_LOOKUP_TIMEOUT\", 8, 1, 30)\n"
            "            path = await asyncio.wait_for(\n"
            "                loop.run_in_executor(_hermes_hub_io_executor(), _hermes_hub_resolve_media_path, media_id, request.query.get(\"root\")),\n"
            "                timeout=lookup_timeout,\n"
            "            )\n"
            "            if path is None:\n"
            "                return web.json_response({\"error\": \"Media not found\"}, status=404)\n"
            "            if request.query.get(\"format\", \"\").lower() == \"mp4\" or request.query.get(\"transcode\", \"\").lower() in {\"1\", \"true\", \"mp4\"}:\n"
            "                transcode_timeout = _hermes_hub_env_int(\"HERMES_HUB_TRANSCODE_TIMEOUT\", 900, 30, 7200) + 10\n"
            "                path = await asyncio.wait_for(\n"
            "                    loop.run_in_executor(_hermes_hub_transcode_executor(), _hermes_hub_transcode_mp4, path),\n"
            "                    timeout=transcode_timeout,\n"
            "                )\n"
            "                return web.FileResponse(path, headers={\"Content-Type\": \"video/mp4\", \"Accept-Ranges\": \"bytes\", \"Cache-Control\": \"public, max-age=3600\"})\n"
            "            import mimetypes as _mimetypes\n"
            "            mime = _mimetypes.guess_type(path.name)[0] or \"application/octet-stream\"\n"
            "            return web.FileResponse(path, headers={\"Content-Type\": mime, \"Accept-Ranges\": \"bytes\", \"Cache-Control\": \"public, max-age=3600\"})\n"
            "        except asyncio.TimeoutError:\n"
            "            return web.json_response({\"error\": \"Media operation timed out\"}, status=504)\n"
            "        except Exception as exc:\n"
            "            return web.json_response({\"error\": \"Media unavailable\", \"detail\": str(exc)}, status=500)\n"
            "\n"
            "    async def _handle_hub_memory(self, request: \"web.Request\") -> \"web.Response\":",
            "gateway hub media endpoint handler",
        )
        changes.append("gateway hub media endpoint handler")

    if "async def _handle_hub_media_upload" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_hub_memory(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_hub_media_upload(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        max_mb = _hermes_hub_env_int(\"HERMES_HUB_JSON_UPLOAD_MAX_MB\", 64, 1, 1024)\n"
            "        encoded_limit = ((max_mb * 1024 * 1024 + 2) // 3) * 4 + 1024 * 1024\n"
            "        if request.content_length is None:\n"
            "            return web.json_response({\"error\": \"Content-Length required for JSON media upload\"}, status=411)\n"
            "        if request.content_length > encoded_limit:\n"
            "            return web.json_response({\"error\": f\"JSON media upload over limit ({max_mb} MB decoded)\"}, status=413)\n"
            "        try:\n"
            "            body = await request.json()\n"
            "            if not isinstance(body, dict):\n"
            "                raise ValueError(\"JSON body must be an object\")\n"
            "            loop = asyncio.get_running_loop()\n"
            "            result = await asyncio.wait_for(\n"
            "                loop.run_in_executor(\n"
            "                    _hermes_hub_io_executor(),\n"
            "                    _hermes_hub_save_upload,\n"
            "                    str(body.get(\"filename\") or \"attachment\"),\n"
            "                    str(body.get(\"mime_type\") or body.get(\"mimeType\") or \"application/octet-stream\"),\n"
            "                    str(body.get(\"data_url\") or body.get(\"dataUrl\") or \"\"),\n"
            "                ),\n"
            "                timeout=_hermes_hub_env_int(\"HERMES_HUB_UPLOAD_TIMEOUT_SECONDS\", 120, 10, 900),\n"
            "            )\n"
            "            return web.json_response(result)\n"
            "        except asyncio.TimeoutError:\n"
            "            return web.json_response({\"error\": \"Media upload timed out\"}, status=504)\n"
            "        except Exception as exc:\n"
            "            return web.json_response({\"error\": \"Media upload failed\", \"detail\": str(exc)}, status=400)\n"
            "\n"
            "    async def _handle_hub_memory(self, request: \"web.Request\") -> \"web.Response\":",
            "gateway hub media upload endpoint handler",
        )
        changes.append("gateway hub media upload endpoint handler")

    if "async def _handle_get_hub_conversations" not in text and "async def _handle_get_hub_notifications" in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_get_hub_notifications(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_get_hub_conversations(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_hermes_hub_conversations_payload())\n"
            "\n"
            "    async def _handle_get_hub_conversations_events(self, request: \"web.Request\") -> \"web.StreamResponse\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        import json as _json\n"
            "        queue = asyncio.Queue()\n"
            "        _hermes_hub_conversation_event_subscribers.add(queue)\n"
            "        response = web.StreamResponse(status=200, headers={\"Content-Type\": \"text/event-stream\", \"Cache-Control\": \"no-cache\", \"Connection\": \"keep-alive\"})\n"
            "        await response.prepare(request)\n"
            "        try:\n"
            "            await response.write(b\": connected\\n\\n\")\n"
            "            await queue.put(_hermes_hub_conversation_event_payload(\"snapshot\"))\n"
            "            while True:\n"
            "                try:\n"
            "                    payload = await asyncio.wait_for(queue.get(), timeout=25)\n"
            "                except asyncio.TimeoutError:\n"
            "                    await response.write(b\": keepalive\\n\\n\")\n"
            "                    continue\n"
            "                data = _json.dumps(payload, ensure_ascii=False)\n"
            "                await response.write(f\"event: conversations.updated\\ndata: {data}\\n\\n\".encode(\"utf-8\"))\n"
            "        except asyncio.CancelledError:\n"
            "            raise\n"
            "        except Exception:\n"
            "            pass\n"
            "        finally:\n"
            "            _hermes_hub_conversation_event_subscribers.discard(queue)\n"
            "        return response\n"
            "\n"
            "    async def _handle_put_hub_conversation(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception:\n"
            "            body = {}\n"
            "        if not isinstance(body, dict):\n"
            "            body = {}\n"
            "        body[\"id\"] = request.match_info.get(\"conversation_id\", body.get(\"id\", \"\"))\n"
            "        merged = _hermes_hub_merge_conversations([body])\n"
            "        _hermes_hub_publish_conversation_event(\"put\", merged)\n"
            "        return web.json_response(merged)\n"
            "\n"
            "    async def _handle_post_hub_conversations_import(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception:\n"
            "            body = {}\n"
            "        if not isinstance(body, dict):\n"
            "            body = {}\n"
            "        incoming = body.get(\"items\") if isinstance(body.get(\"items\"), list) else None\n"
            "        if incoming is None:\n"
            "            incoming = _hermes_hub_extract_backup_conversations(body)\n"
            "        merged = _hermes_hub_merge_conversations(incoming if isinstance(incoming, list) else [])\n"
            "        _hermes_hub_publish_conversation_event(\"import\", merged)\n"
            "        return web.json_response(merged)\n"
            "\n"
            "    async def _handle_delete_hub_conversation(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        deleted = _hermes_hub_delete_conversation(request.match_info.get(\"conversation_id\", \"\"))\n"
            "        _hermes_hub_publish_conversation_event(\"delete\", deleted)\n"
            "        return web.json_response(deleted)\n"
            "\n"
            "    async def _handle_get_hub_notifications(self, request: \"web.Request\") -> \"web.Response\":",
            "hub conversations endpoint handlers",
        )
        changes.append("hub conversations endpoint handlers")

    if "async def _handle_get_hub_notifications" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_get_hub_notifications(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        unread = str(request.query.get(\"unread\", \"\")).lower() in {\"1\", \"true\", \"yes\"}\n"
            "        return web.json_response(_hermes_hub_notifications_payload(unread))\n"
            "\n"
            "    async def _handle_post_hub_notification(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception:\n"
            "            body = {}\n"
            "        return web.json_response(_hermes_hub_add_notification(body if isinstance(body, dict) else {}))\n"
            "\n"
            "    async def _handle_patch_hub_notification(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        try:\n"
            "            body = await request.json()\n"
            "        except Exception:\n"
            "            body = {}\n"
            "        updated = _hermes_hub_patch_notification(request.match_info.get(\"notification_id\", \"\"), body if isinstance(body, dict) else {})\n"
            "        status = 404 if isinstance(updated, dict) and updated.get(\"missing\") else 200\n"
            "        return web.json_response(updated, status=status)\n"
            "\n"
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            "hub notifications endpoint handlers",
        )
        changes.append("hub notifications endpoint handlers")

    if "async def _handle_hub_server_control" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            '''    async def _handle_hub_server_control(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        query = str(request.query.get("filter", ""))[:120]
        return web.json_response(await asyncio.to_thread(_hermes_hub_server_control_snapshot, query))

    async def _handle_hub_server_action(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            body = await request.json()
        except Exception:
            body = {}
        body_dict = body if isinstance(body, dict) else {}
        gate = globals().setdefault("_hermes_hub_control_last_attempt", {})
        action_name = str(body_dict.get("action") or "")[:64]
        try:
            min_interval = float(os.environ.get("HERMES_HUB_CONTROL_COOLDOWN_SECONDS", "5").strip() or "5.0")
        except (TypeError, ValueError):
            min_interval = 5.0
        import time as _time
        now = _time.monotonic()
        last_attempt = gate.get(action_name or "action", -1.0e9)
        if min_interval > 0 and now - last_attempt < min_interval:
            return web.json_response(
                {
                    "error": "rate limited",
                    "action": action_name,
                    "retry_after_seconds": round(min_interval - (now - last_attempt), 3),
                },
                status=429,
            )
        gate[action_name or "action"] = now
        result = await asyncio.to_thread(_hermes_hub_server_control_action, body_dict)
        return web.json_response(result, status=403 if result.get("status") == "denied" else 200)

    async def _handle_hub_server_maintenance(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            body = await request.json()
        except Exception:
            body = {}
        body_dict = body if isinstance(body, dict) else {}
        gate = globals().setdefault("_hermes_hub_control_last_attempt", {})
        task_name = str(body_dict.get("task") or body_dict.get("action") or "")[:64]
        try:
            min_interval = float(os.environ.get("HERMES_HUB_CONTROL_COOLDOWN_SECONDS", "5").strip() or "5.0")
        except (TypeError, ValueError):
            min_interval = 5.0
        import time as _time
        now = _time.monotonic()
        last_attempt = gate.get("maintenance:" + (task_name or "task"), -1.0e9)
        if min_interval > 0 and now - last_attempt < min_interval:
            return web.json_response(
                {
                    "error": "rate limited",
                    "task": task_name,
                    "retry_after_seconds": round(min_interval - (now - last_attempt), 3),
                },
                status=429,
            )
        gate["maintenance:" + (task_name or "task")] = now
        return web.json_response(await asyncio.to_thread(_hermes_hub_server_maintenance, body_dict))

    async def _handle_models(self, request: "web.Request") -> "web.Response":''',
            "server control endpoint handlers",
        )
        changes.append("server control endpoint handlers")

    if "async def _handle_get_hub_audit" not in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_models(self, request: \"web.Request\") -> \"web.Response\":",
            '''    async def _handle_get_hub_audit(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        filters = {key: str(request.query.get(key, ""))[:200] for key in ("project", "run", "tool", "device", "risk", "event")}
        return web.json_response(_hermes_hub_audit_payload(filters))

    async def _handle_post_hub_audit(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            body = await request.json()
        except Exception:
            body = {}
        return web.json_response(_hermes_hub_audit_event(body if isinstance(body, dict) else {}))

    async def _handle_models(self, request: "web.Request") -> "web.Response":''',
            "audit endpoint handlers",
        )
        changes.append("audit endpoint handlers")

    if "async def _handle_get_hub_conversations_events" not in text and "    async def _handle_put_hub_conversation" in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_put_hub_conversation(self, request: \"web.Request\") -> \"web.Response\":",
            '''    async def _handle_get_hub_conversations_events(self, request: "web.Request") -> "web.StreamResponse":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        import json as _json
        queue = asyncio.Queue()
        _hermes_hub_conversation_event_subscribers.add(queue)
        response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "Connection": "keep-alive"})
        await response.prepare(request)
        try:
            await response.write(b": connected\\n\\n")
            await queue.put(_hermes_hub_conversation_event_payload("snapshot"))
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=25)
                except asyncio.TimeoutError:
                    await response.write(b": keepalive\\n\\n")
                    continue
                data = _json.dumps(payload, ensure_ascii=False)
                await response.write(f"event: conversations.updated\\ndata: {data}\\n\\n".encode("utf-8"))
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            _hermes_hub_conversation_event_subscribers.discard(queue)
        return response

    async def _handle_put_hub_conversation(self, request: "web.Request") -> "web.Response":''',
            "hub conversations events handler",
        )
        changes.append("hub conversations events handler")

    handler_replacements = {
        "        body[\"id\"] = request.match_info.get(\"conversation_id\", body.get(\"id\", \"\"))\n        return web.json_response(_hermes_hub_merge_conversations([body]))\n": "        body[\"id\"] = request.match_info.get(\"conversation_id\", body.get(\"id\", \"\"))\n        merged = _hermes_hub_merge_conversations([body])\n        _hermes_hub_publish_conversation_event(\"put\", merged)\n        return web.json_response(merged)\n",
        "        merged = _hermes_hub_merge_conversations(incoming if isinstance(incoming, list) else [])\n        return web.json_response(merged)\n": "        merged = _hermes_hub_merge_conversations(incoming if isinstance(incoming, list) else [])\n        _hermes_hub_publish_conversation_event(\"import\", merged)\n        return web.json_response(merged)\n",
        "        return web.json_response(_hermes_hub_delete_conversation(request.match_info.get(\"conversation_id\", \"\")))\n": "        deleted = _hermes_hub_delete_conversation(request.match_info.get(\"conversation_id\", \"\"))\n        _hermes_hub_publish_conversation_event(\"delete\", deleted)\n        return web.json_response(deleted)\n",
    }
    for old, new in handler_replacements.items():
        if old in text:
            text = text.replace(old, new)
            changes.append("hub conversations event publish")

    if "async def _handle_get_hub_conversations" not in text and "async def _handle_get_hub_notifications" in text:
        text, _ = _replace_once(
            text,
            "    async def _handle_get_hub_notifications(self, request: \"web.Request\") -> \"web.Response\":",
            "    async def _handle_get_hub_conversations(self, request: \"web.Request\") -> \"web.Response\":\n"
            "        auth_error = self._check_auth(request)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return web.json_response(_hermes_hub_conversations_payload())\n"
            "\n"
            "    async def _handle_get_hub_conversations_events(self, request: \"web.Request\") -> \"web.StreamResponse\":\n"
            '''        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        import json as _json
        queue = asyncio.Queue()
        _hermes_hub_conversation_event_subscribers.add(queue)
        response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "Connection": "keep-alive"})
        await response.prepare(request)
        try:
            await response.write(b": connected\\n\\n")
            await queue.put(_hermes_hub_conversation_event_payload("snapshot"))
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=25)
                except asyncio.TimeoutError:
                    await response.write(b": keepalive\\n\\n")
                    continue
                data = _json.dumps(payload, ensure_ascii=False)
                await response.write(f"event: conversations.updated\\ndata: {data}\\n\\n".encode("utf-8"))
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            _hermes_hub_conversation_event_subscribers.discard(queue)
        return response

'''
            "    async def _handle_get_hub_notifications(self, request: \"web.Request\") -> \"web.Response\":",
            "hub conversations handler",
        )
        changes.append("hub conversations handler")

    if openai_routes_text is not None:
        core_text = text
        text = openai_routes_text
        text, modular_route_changes = _patch_modular_openai_routes(text)
        changes.extend(modular_route_changes)
    else:
        text, legacy_route_changes = _patch_legacy_openai_routes(text)
        changes.extend(legacy_route_changes)

        if "def _emit_raw_hermes_event" not in text:
            text, _ = _replace_once(
                text,
                "            async def _dispatch(it) -> None:",
                '            async def _emit_raw_hermes_event(payload: Dict[str, Any]) -> None:\n'
                '                """Forward Hermes-native metadata without forcing OpenAI shape."""\n'
                '                event_type = str(payload.get("type") or payload.get("event") or "hermes.event")\n'
                '                if not event_type.startswith("hermes."):\n'
                '                    event_type = "hermes." + event_type\n'
                '                payload["type"] = event_type\n'
                '                payload.setdefault("session_id", session_id)\n'
                '                await _write_event(event_type, payload)\n'
                "\n"
                "            async def _dispatch(it) -> None:",
                "responses stream raw hermes emitter",
            )
            changes.append("responses stream raw hermes emitter")

        if "def _agent_context_usage" not in text:
            text, _ = _replace_once(
                text,
                '                await _write_event(event_type, payload)\n'
                "\n"
                "            async def _dispatch(it) -> None:",
                '                await _write_event(event_type, payload)\n'
                "\n"
                '            def _agent_context_usage() -> Optional[Dict[str, Any]]:\n'
                "                agent = agent_ref[0] if agent_ref else None\n"
                '                compressor = getattr(agent, "context_compressor", None) if agent is not None else None\n'
                "                if compressor is None:\n"
                "                    return None\n"
                '                context_tokens = int(getattr(compressor, "last_prompt_tokens", 0) or 0)\n'
                '                context_length = int(getattr(compressor, "context_length", 0) or 0)\n'
                "                if context_tokens <= 0 and context_length <= 0:\n"
                "                    return None\n"
                "                payload: Dict[str, Any] = {\n"
                '                    "type": "hermes.context.usage",\n'
                '                    "source": "hermes-cli-status",\n'
                '                    "context_tokens": context_tokens,\n'
                '                    "context_length": context_length,\n'
                '                    "threshold_tokens": int(getattr(compressor, "threshold_tokens", 0) or 0),\n'
                '                    "compressions": int(getattr(compressor, "compression_count", 0) or 0),\n'
                "                }\n"
                "                if context_length > 0:\n"
                '                    payload["context_percent"] = max(0, min(100, round((context_tokens / context_length) * 100)))\n'
                "                return payload\n"
                "\n"
                "            async def _dispatch(it) -> None:",
                "responses stream cli context usage helper",
            )
            changes.append("responses stream cli context usage helper")

        if "context_usage = _agent_context_usage()" not in text:
            text, _ = _replace_once(
                text,
                "                result, agent_usage = await agent_task\n"
                "                usage = agent_usage or usage\n"
                "                # If the agent produced a final_response but no text",
                "                result, agent_usage = await agent_task\n"
                "                usage = agent_usage or usage\n"
                "                context_usage = _agent_context_usage()\n"
                "                if context_usage is not None:\n"
                "                    await _emit_raw_hermes_event(context_usage)\n"
                "                # If the agent produced a final_response but no text",
                "responses stream emit cli context usage",
            )
            changes.append("responses stream emit cli context usage")

        if "chat completions final_response fallback" not in text:
            text, _ = _replace_once(
                text,
                "            async def _emit(item):\n"
                "                \"\"\"Write a single queue item to the SSE stream.\n",
                "            emitted_text = False\n"
                "            # Hermes Hub patch: Chat Completions may receive only a final_response.\n"
                "            # In that case emit it as one delta instead of returning an empty stream.\n"
                "\n"
                "            async def _emit(item):\n"
                "                \"\"\"Write a single queue item to the SSE stream.\n",
                "chat completions emitted_text tracker",
            )
            text, _ = _replace_once(
                text,
                "                    content_chunk = {\n"
                "                        \"id\": completion_id, \"object\": \"chat.completion.chunk\",\n"
                "                        \"created\": created, \"model\": model,\n"
                "                        \"choices\": [{\"index\": 0, \"delta\": {\"content\": item}, \"finish_reason\": None}],\n"
                "                    }\n"
                "                    await response.write(f\"data: {json.dumps(content_chunk)}\\n\\n\".encode())",
                "                    nonlocal emitted_text\n"
                "                    if isinstance(item, str) and item:\n"
                "                        emitted_text = True\n"
                "                    content_chunk = {\n"
                "                        \"id\": completion_id, \"object\": \"chat.completion.chunk\",\n"
                "                        \"created\": created, \"model\": model,\n"
                "                        \"choices\": [{\"index\": 0, \"delta\": {\"content\": item}, \"finish_reason\": None}],\n"
                "                    }\n"
                "                    await response.write(f\"data: {json.dumps(content_chunk)}\\n\\n\".encode())",
                "chat completions mark emitted_text",
            )
            text, _ = _replace_once(
                text,
                "            try:\n"
                "                result, agent_usage = await agent_task\n"
                "                usage = agent_usage or usage\n"
                "            except Exception as exc:",
                "            try:\n"
                "                result, agent_usage = await agent_task\n"
                "                usage = agent_usage or usage\n"
                "                agent_final = result.get(\"final_response\", \"\") if isinstance(result, dict) else \"\"\n"
                "                if agent_final and not emitted_text:\n"
                "                    # chat completions final_response fallback\n"
                "                    last_activity = await _emit(agent_final)\n"
                "            except Exception as exc:",
                "chat completions final_response fallback",
            )
            changes.append("chat completions final_response fallback")

        if 'tag == "__hermes_raw_event__"' not in text:
            text, _ = _replace_once(
                text,
                '                    elif tag == "__tool_completed__":\n'
                '                        await _emit_tool_completed(payload)',
                '                    elif tag == "__tool_completed__":\n'
                '                        await _emit_tool_completed(payload)\n'
                '                    elif tag == "__hermes_raw_event__":\n'
                '                        await _emit_raw_hermes_event(payload)',
                "responses stream raw hermes dispatch",
            )
            changes.append("responses stream raw hermes dispatch")

        if 'item[0] == "__hermes_raw_event__"' not in text:
            text, _ = _replace_once(
                text,
                '                if isinstance(item, tuple) and len(item) == 2 and item[0] == "__tool_progress__":\n'
                '                    event_data = json.dumps(item[1])\n'
                '                    await response.write(\n'
                '                        f"event: hermes.tool.progress\\ndata: {event_data}\\n\\n".encode()\n'
                '                    )\n'
                '                else:',
                '                if isinstance(item, tuple) and len(item) == 2 and item[0] == "__tool_progress__":\n'
                '                    event_data = json.dumps(item[1])\n'
                '                    await response.write(\n'
                '                        f"event: hermes.tool.progress\\ndata: {event_data}\\n\\n".encode()\n'
                '                    )\n'
                '                elif isinstance(item, tuple) and len(item) == 2 and item[0] == "__hermes_raw_event__":\n'
                '                    payload = item[1] if isinstance(item[1], dict) else {"type": "hermes.event", "payload": item[1]}\n'
                '                    event_name = str(payload.get("event") or payload.get("type") or "hermes.event")\n'
                '                    await response.write(\n'
                '                        f"event: {event_name}\\ndata: {json.dumps(payload)}\\n\\n".encode()\n'
                '                    )\n'
                '                else:',
                "chat completions raw hermes dispatch",
            )
            changes.append("chat completions raw hermes dispatch")

        if (
            'def _on_tool_progress(event_type, name, preview, args, **kwargs):\n                """Forward real llama.cpp processing/timing events to Chat Completions SSE."""' not in text
            and '"""Pass through Hermes-native tool/progress metadata' not in text
        ):
            text, _ = _replace_once(
                text,
                '            # Start agent in background.  agent_ref is a mutable container\n',
                '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
                '                """Forward real llama.cpp processing/timing events to Chat Completions SSE."""\n'
                '                if str(event_type or "") != "hermes.processing.progress":\n'
                '                    return\n'
                '                payload = {\n'
                '                    "type": "hermes.processing.progress",\n'
                '                    "event": "hermes.processing.progress",\n'
                '                    "tool": name,\n'
                '                    "label": preview,\n'
                '                    "arguments": args or {},\n'
                '                    "estimated": False,\n'
                '                }\n'
                '                payload.update({k: v for k, v in (kwargs or {}).items() if k not in {"type", "event", "session_id", "run_id", "sequence", "event_id", "request_id", "correlation_id", "protocol_version", "source_type"}})\n'
                '                _stream_q.put(("__hermes_raw_event__", payload))\n'
                '\n'
                '            # Start agent in background.  agent_ref is a mutable container\n',
                "chat completions processing progress callback",
            )
            text, _ = _replace_once(
                text,
                '                tool_start_callback=_on_tool_start,\n'
                '                tool_complete_callback=_on_tool_complete,\n'
                '                agent_ref=agent_ref,\n',
                '                tool_start_callback=_on_tool_start,\n'
                '                tool_complete_callback=_on_tool_complete,\n'
                '                tool_progress_callback=_on_tool_progress,\n'
                '                agent_ref=agent_ref,\n',
                "chat completions wire processing progress callback",
            )
            changes.append("chat completions processing progress callback")

        progress_passthrough = '"""Pass through Hermes-native tool/progress metadata including reasoning."""'
        if progress_passthrough not in text:
            text, count = re.subn(
                r'(?m)^            def _on_tool_progress\(event_type, name, preview, args, \*\*kwargs\):\n'
                r'(?:^ {16,}.*\n|^[ \t]*\n)*',
                '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
                '                """Pass through Hermes-native tool/progress metadata including reasoning."""\n'
                '                event_name = str(event_type or "hermes.tool.progress")\n'
                '                is_reasoning = "reasoning" in event_name.lower()\n'
                '                if str(name).startswith("_") and not is_reasoning:\n'
                "                    return\n"
                "                payload = {\n"
                '                    "type": "hermes.reasoning.available" if is_reasoning else event_name,\n'
                '                    "event": "reasoning.available" if is_reasoning else event_name,\n'
                '                    "tool": name,\n'
                '                    "label": preview,\n'
                '                    "reasoning": (preview or "") if is_reasoning else None,\n'
                '                    "arguments": args or {},\n'
                "                }\n"
                "                payload.update({k: v for k, v in (kwargs or {}).items() if k not in {'type', 'event', 'session_id', 'run_id', 'sequence', 'event_id', 'request_id', 'correlation_id', 'protocol_version', 'source_type'}})\n"
                '                _stream_q.put(("__hermes_raw_event__", payload))\n',
                text,
                count=1,
            )
            if count != 1:
                raise RuntimeError("Patch anchor not found: responses tool_progress callback")
            changes.append("responses tool_progress raw passthrough")

        responses_reasoning_passthrough = '"""Forward Responses progress metadata and reasoning."""'
        if responses_reasoning_passthrough not in text:
            # Matcher per file patchati con versioni vecchie (forma vulnerabile).
            legacy_responses_progress = (
                '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
                '                """Pass through Hermes-native tool/progress metadata."""\n'
                '                if str(name).startswith("_"):\n'
                '                    return\n'
                '                payload = {\n'
                '                    "type": str(event_type or "hermes.tool.progress"),\n'
                '                    "event": str(event_type or "hermes.tool.progress"),\n'
                '                    "tool": name,\n'
                '                    "label": preview,\n'
                '                    "arguments": args or {},\n'
                '                }\n'
                '                payload.update(kwargs or {})\n'
                '                _stream_q.put(("__hermes_raw_event__", payload))\n'
            )
            unpatched_responses_progress = (
                '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
                '                """Queue non-start tool progress events if needed in future.\n'
                '\n'
                '                The structured Responses stream uses ``tool_start_callback``\n'
                '                and ``tool_complete_callback`` for exact call-id correlation,\n'
                '                so progress events are currently ignored here.\n'
                '                """\n'
                '                return\n'
            )
            responses_progress_source = (
                legacy_responses_progress
                if legacy_responses_progress in text
                else unpatched_responses_progress
            )
            text, _ = _replace_once(
                text,
                responses_progress_source,
                '            def _on_tool_progress(event_type, name, preview, args, **kwargs):\n'
                '                """Forward Responses progress metadata and reasoning."""\n'
                '                event_name = str(event_type or "hermes.tool.progress")\n'
                '                is_reasoning = "reasoning" in event_name.lower()\n'
                '                if str(name).startswith("_") and not is_reasoning:\n'
                '                    return\n'
                '                payload = {\n'
                '                    "type": "hermes.reasoning.available" if is_reasoning else event_name,\n'
                '                    "event": "reasoning.available" if is_reasoning else event_name,\n'
                '                    "tool": name,\n'
                '                    "label": preview,\n'
                '                    "reasoning": (preview or "") if is_reasoning else None,\n'
                '                    "arguments": args or {},\n'
                '                }\n'
                '                payload.update({k: v for k, v in (kwargs or {}).items() if k not in {"type", "event", "session_id", "run_id", "sequence", "event_id", "request_id", "correlation_id", "protocol_version", "source_type"}})\n'
                '                _stream_q.put(("__hermes_raw_event__", payload))\n',
                "responses reasoning passthrough callback",
            )
            changes.append("responses reasoning passthrough callback")

        if '"event": "tool.started",' not in text:
            text, _ = _replace_once(
                text,
                '            def _on_tool_start(tool_call_id, function_name, function_args):\n'
                '                """Queue a started tool for live function_call streaming."""\n'
                '                _stream_q.put(("__tool_started__", {',
                '            def _on_tool_start(tool_call_id, function_name, function_args):\n'
                '                """Queue a started tool for live function_call streaming."""\n'
                '                _stream_q.put(("__hermes_raw_event__", {\n'
                '                    "type": "hermes.tool.progress",\n'
                '                    "event": "tool.started",\n'
                '                    "tool": function_name,\n'
                '                    "toolCallId": tool_call_id,\n'
                '                    "status": "running",\n'
                '                    "arguments": function_args or {},\n'
                "                }))\n"
                '                _stream_q.put(("__tool_started__", {',
                "responses tool_start raw passthrough",
            )
            changes.append("responses tool_start raw passthrough")

        if '"event": "tool.completed",' not in text:
            text, _ = _replace_once(
                text,
                '            def _on_tool_complete(tool_call_id, function_name, function_args, function_result):\n'
                '                """Queue a completed tool result for live function_call_output streaming."""\n'
                '                _stream_q.put(("__tool_completed__", {',
                '            def _on_tool_complete(tool_call_id, function_name, function_args, function_result):\n'
                '                """Queue a completed tool result for live function_call_output streaming."""\n'
                '                _stream_q.put(("__hermes_raw_event__", {\n'
                '                    "type": "hermes.tool.progress",\n'
                '                    "event": "tool.completed",\n'
                '                    "tool": function_name,\n'
                '                    "toolCallId": tool_call_id,\n'
                '                    "status": "completed",\n'
                '                    "arguments": function_args or {},\n'
                '                    "result": function_result,\n'
                "                }))\n"
                '                _stream_q.put(("__tool_completed__", {',
                "responses tool_complete raw passthrough",
            )
            changes.append("responses tool_complete raw passthrough")

    if openai_routes_text is not None:
        openai_routes_text, text = text, core_text

    # Session-chat project prompt lives in the CORE api_server module (not in the
    # extracted OpenAI routes): patch it here, after the routes/core swap above.
    project_session_prompt = 'system_prompt = _hermes_hub_project_system_prompt(body) if _is_hermes_hub_request(request, body) else (body.get("system_message") or body.get("instructions"))'
    if project_session_prompt not in text:
        updated_text = text.replace(
            'system_prompt = None if _is_hermes_hub_request(request, body) else (body.get("system_message") or body.get("instructions"))',
            project_session_prompt,
        )
        updated_text = updated_text.replace(
            'system_prompt = body.get("system_message") or body.get("instructions")',
            project_session_prompt,
        )
        if updated_text != text:
            text = updated_text
            changes.append("session chat allow bounded hermes hub project prompt")
        elif (
            "_hermes_hub_project_system_prompt(body)" not in text
            or "_is_hermes_hub_request(request, body)" not in text
        ):
            raise PatchError("Patch anchor not found: session chat bounded hermes hub project prompt")

    if not _route_registered(text, "POST", "/v1/hermes/native", "_handle_responses"):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_post\("/v1/responses", self\._handle_responses\)\n)(^\s+self\._app\.router\.add_get\("/v1/responses/\{response_id\}", self\._handle_get_response\))',
            r'\1'
            r'            self._app.router.add_post("/v1/hermes/native", self._handle_responses)' "\n"
            r'\2',
            "router hermes_native alias",
        )
        changes.append("router hermes_native alias")

    if not _route_registered(text, "GET", "/v1/hub/runtime", "_handle_hub_runtime"):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_get\("/v1/capabilities", self\._handle_capabilities\)\n)',
            r'\1'
            r'            self._app.router.add_get("/v1/hub/runtime", self._handle_hub_runtime)' "\n",
            "router gateway runtime endpoint",
        )
        changes.append("router gateway runtime endpoint")

    if not _route_registered(text, "GET", "/v1/hub/hardware", "_handle_hub_hardware"):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_get\("/v1/capabilities", self\._handle_capabilities\)\n)',
            r'\1'
            r'            self._app.router.add_get("/v1/hub/hardware", self._handle_hub_hardware)' "\n",
            "router hardware endpoint",
        )
        changes.append("router hardware endpoint")

    if not _route_registered(text, "GET", "/v1/hub/server/control", "_handle_hub_server_control"):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_get\("/v1/hub/hardware", self\._handle_hub_hardware\)\n)',
            r'\1'
            r'            self._app.router.add_get("/v1/hub/server/control", self._handle_hub_server_control)' "\n"
            r'            self._app.router.add_post("/v1/hub/server/action", self._handle_hub_server_action)' "\n"
            r'            self._app.router.add_post("/v1/hub/server/maintenance", self._handle_hub_server_maintenance)' "\n",
            "router server control endpoints",
        )
        changes.append("router server control endpoints")

    if not _route_registered(text, "GET", "/v1/hub/audit", "_handle_get_hub_audit"):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_get\("/v1/hub/hardware", self\._handle_hub_hardware\)\n)',
            r'\1'
            r'            self._app.router.add_get("/v1/hub/audit", self._handle_get_hub_audit)' "\n"
            r'            self._app.router.add_post("/v1/hub/audit", self._handle_post_hub_audit)' "\n",
            "router audit endpoints",
        )
        changes.append("router audit endpoints")

    if not _route_registered(text, "GET", "/v1/video/library", "_handle_video_library"):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_get\("/v1/capabilities", self\._handle_capabilities\)\n)',
            r'\1'
            r'            self._app.router.add_get("/v1/video/library", self._handle_video_library)' "\n"
            r'            self._app.router.add_get("/v1/image/library", self._handle_image_library)' "\n"
            r'            self._app.router.add_get("/v1/news/library", self._handle_news_library)' "\n"
            r'            self._app.router.add_post("/v1/media/upload", self._handle_hub_media_upload)' "\n"
            r'            self._app.router.add_get("/v1/media/{media_id:.*}", self._handle_hub_media)' "\n"
            r'            self._app.router.add_get("/v1/hub/memory", self._handle_hub_memory)' "\n"
            r'            self._app.router.add_patch("/v1/hub/memory", self._handle_patch_hub_memory)' "\n"
            r'            self._app.router.add_get("/v1/hub/state", self._handle_get_hub_state)' "\n"
            r'            self._app.router.add_post("/v1/hub/state", self._handle_post_hub_state)' "\n"
            r'            self._app.router.add_delete("/v1/hub/state/{state_id}", self._handle_delete_hub_state)' "\n",
            "router hub support endpoints",
        )
        changes.append("router hub support endpoints")
    else:
        if not _route_registered(text, "POST", "/v1/media/upload", "_handle_hub_media_upload"):
            text, _ = _replace_regex_once(
                text,
                r'(^\s+self\._app\.router\.add_get\("/v1/video/library", self\._handle_video_library\)\n)',
                r'\1'
                r'            self._app.router.add_post("/v1/media/upload", self._handle_hub_media_upload)' "\n",
                "router media upload endpoint",
            )
            changes.append("router media upload endpoint")

        if not _route_registered(text, "GET", "/v1/media/{media_id:.*}", "_handle_hub_media"):
            text, _ = _replace_regex_once(
                text,
                r'(^\s+self\._app\.router\.add_get\("/v1/video/library", self\._handle_video_library\)\n)',
                r'\1'
                r'            self._app.router.add_get("/v1/media/{media_id:.*}", self._handle_hub_media)' "\n",
                "router media proxy endpoint",
            )
            changes.append("router media proxy endpoint")

        if not _route_registered(text, "GET", "/v1/news/library", "_handle_news_library"):
            text, _ = _replace_regex_once(
                text,
                r'(^\s+self\._app\.router\.add_get\("/v1/video/library", self\._handle_video_library\)\n)',
                r'\1'
                r'            self._app.router.add_get("/v1/news/library", self._handle_news_library)' "\n",
                "router news library endpoint",
            )
            changes.append("router news library endpoint")

        if not _route_registered(text, "GET", "/v1/image/library", "_handle_image_library"):
            text, _ = _replace_regex_once(
                text,
                r'(^\s+self\._app\.router\.add_get\("/v1/video/library", self\._handle_video_library\)\n)',
                r'\1'
                r'            self._app.router.add_get("/v1/image/library", self._handle_image_library)' "\n",
                "router image library endpoint",
            )
            changes.append("router image library endpoint")

    if not _route_registered(text, "GET", "/v1/hub/conversations", "_handle_get_hub_conversations"):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_get\("/v1/hub/state", self\._handle_get_hub_state\)\n)',
            r'\1'
            r'            self._app.router.add_get("/v1/hub/conversations", self._handle_get_hub_conversations)' "\n"
            r'            self._app.router.add_get("/v1/hub/conversations/events", self._handle_get_hub_conversations_events)' "\n"
            r'            self._app.router.add_post("/v1/hub/conversations/import", self._handle_post_hub_conversations_import)' "\n"
            r'            self._app.router.add_put("/v1/hub/conversations/{conversation_id}", self._handle_put_hub_conversation)' "\n"
            r'            self._app.router.add_delete("/v1/hub/conversations/{conversation_id}", self._handle_delete_hub_conversation)' "\n",
            "router hub conversations endpoints",
        )
        changes.append("router hub conversations endpoints")
    elif not _route_registered(
        text, "GET", "/v1/hub/conversations/events", "_handle_get_hub_conversations_events"
    ):
        text, _ = _replace_once(
            text,
            '            self._app.router.add_get("/v1/hub/conversations", self._handle_get_hub_conversations)\n',
            '            self._app.router.add_get("/v1/hub/conversations", self._handle_get_hub_conversations)\n'
            '            self._app.router.add_get("/v1/hub/conversations/events", self._handle_get_hub_conversations_events)\n',
            "router hub conversations events endpoint",
        )
        changes.append("router hub conversations events endpoint")

    if not _route_registered(text, "GET", "/v1/hub/notifications", "_handle_get_hub_notifications"):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_get\("/v1/hub/state", self\._handle_get_hub_state\)\n)',
            r'\1'
            r'            self._app.router.add_get("/v1/hub/notifications", self._handle_get_hub_notifications)' "\n"
            r'            self._app.router.add_post("/v1/hub/notifications", self._handle_post_hub_notification)' "\n"
            r'            self._app.router.add_patch("/v1/hub/notifications/{notification_id}", self._handle_patch_hub_notification)' "\n",
            "router hub notifications endpoints",
        )
        changes.append("router hub notifications endpoints")

    if not _route_registered(
        text, "POST", "/v1/audio/transcriptions", "_handle_audio_transcriptions"
    ):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_get\("/v1/hub/state", self\._handle_get_hub_state\)\n)',
            r'\1'
            r'            self._app.router.add_post("/v1/audio/transcriptions", self._handle_audio_transcriptions)' "\n",
            "router audio transcriptions endpoints",
        )
        changes.append("router audio transcriptions endpoints")

    if not _route_registered(text, "POST", "/v1/audio/speech", "_handle_audio_speech"):
        text, _ = _replace_regex_once(
            text,
            r'(^\s+self\._app\.router\.add_get\("/v1/hub/state", self\._handle_get_hub_state\)\n)',
            r'\1'
            r'            self._app.router.add_post("/v1/audio/speech", self._handle_audio_speech)' "\n",
            "router audio speech endpoint",
        )
        changes.append("router audio speech endpoint")

    kokoro_runtime = (
            "\n\n"
            "# HERMES_HUB_KOKORO_GPU_V7\n"
            "def _hermes_hub_kokoro_executor():\n"
            "    from concurrent.futures import ThreadPoolExecutor\n"
            "\n"
            "    global _hermes_hub_kokoro_thread_pool\n"
            "    if '_hermes_hub_kokoro_thread_pool' not in globals():\n"
            "        _hermes_hub_kokoro_thread_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='hermes-kokoro')\n"
            "    return _hermes_hub_kokoro_thread_pool\n"
            "\n"
            "\n"
            "def _hermes_hub_build_kokoro_model(force_cpu=False):\n"
            "    import gc\n"
            "    import os\n"
            "    from pathlib import Path\n"
            "\n"
            "    from kokoro_onnx import Kokoro\n"
            "\n"
            "    voices_path = Path(os.environ.get('HERMES_KOKORO_VOICES_PATH', '~/.hermes/kokoro-tts/models/voices-v1.0.bin')).expanduser()\n"
            "    cpu_path = Path(os.environ.get('HERMES_KOKORO_CPU_MODEL_PATH', '~/.hermes/kokoro-tts/models/kokoro-v1.0.int8.onnx')).expanduser()\n"
            "    gpu_path = Path(os.environ.get('HERMES_KOKORO_GPU_MODEL_PATH', '~/.hermes/kokoro-tts/models/kokoro-v1.0.fp16.onnx')).expanduser()\n"
            "    configured_path = str(os.environ.get('HERMES_KOKORO_MODEL_PATH', '')).strip()\n"
            "    provider = 'CPUExecutionProvider' if force_cpu else str(os.environ.get('HERMES_KOKORO_ONNX_PROVIDER', 'CUDAExecutionProvider')).strip()\n"
            "    require_gpu = str(os.environ.get('HERMES_KOKORO_REQUIRE_GPU', '1')).lower() not in {'0', 'false', 'no'}\n"
            "    device_id = int(os.environ.get('HERMES_KOKORO_CUDA_DEVICE', '1'))\n"
            "    use_gpu = provider == 'CUDAExecutionProvider' and gpu_path.is_file()\n"
            "    model_path = Path(configured_path).expanduser() if configured_path else (gpu_path if use_gpu else cpu_path)\n"
            "    if require_gpu and not use_gpu:\n"
            "        raise RuntimeError('Kokoro GPU is required but CUDAExecutionProvider or the FP16 model is unavailable')\n"
            "    if not model_path.is_file():\n"
            "        raise RuntimeError(f'Kokoro model not found: {model_path}')\n"
            "    if not voices_path.is_file():\n"
            "        raise RuntimeError(f'Kokoro voices not found: {voices_path}')\n"
            "\n"
            "    if use_gpu:\n"
            "        try:\n"
            "            import onnxruntime as _ort\n"
            "            if hasattr(_ort, 'preload_dlls'):\n"
            "                _ort.preload_dlls(directory='')\n"
            "            bootstrap_path = cpu_path if cpu_path.is_file() else model_path\n"
            "            model = Kokoro(str(bootstrap_path), str(voices_path))\n"
            "            session = _ort.InferenceSession(\n"
            "                str(model_path),\n"
            "                providers=[\n"
            "                    ('CUDAExecutionProvider', {'device_id': device_id, 'cudnn_conv_algo_search': 'HEURISTIC'}),\n"
            "                    'CPUExecutionProvider',\n"
            "                ],\n"
            "            )\n"
            "            if 'CUDAExecutionProvider' not in session.get_providers():\n"
            "                raise RuntimeError(f'CUDA provider unavailable: {session.get_providers()}')\n"
            "            previous_session = model.sess\n"
            "            model.sess = session\n"
            "            del previous_session\n"
            "            gc.collect()\n"
            "            print(f'Kokoro TTS provider: CUDAExecutionProvider device {device_id}, model {model_path.name}')\n"
            "        except Exception as exc:\n"
            "            if require_gpu:\n"
            "                raise RuntimeError('Kokoro CUDA initialization failed and CPU fallback is disabled') from exc\n"
            "            print('Kokoro CUDA unavailable, falling back to CPU:', exc)\n"
            "            if not cpu_path.is_file():\n"
            "                raise\n"
            "            model = Kokoro(str(cpu_path), str(voices_path))\n"
            "            provider = 'CPUExecutionProvider'\n"
            "    else:\n"
            "        model = Kokoro(str(model_path), str(voices_path))\n"
            "        provider = 'CPUExecutionProvider'\n"
            "\n"
            "    _hermes_hub_patch_kokoro_speed_dtype(model)\n"
            "    return model, provider\n"
            "\n"
            "\n"
            "def _hermes_hub_tts_segments(text, lang):\n"
            "    import os\n"
            "    import re\n"
            "\n"
            "    normalized_lang = str(lang or '').strip().lower().replace('_', '-')\n"
            "    mixed_language_enabled = str(os.environ.get('HERMES_KOKORO_TTS_MIXED_LANGUAGE', '1')).lower() not in {'0', 'false', 'no'}\n"
            "    if normalized_lang not in {'it', 'it-it'} or not mixed_language_enabled:\n"
            "        return [(text, lang, None)]\n"
            "\n"
            "    terms = (\n"
            "        r'chatgpt|openai|gpt(?:[- ]?\\d+(?:\\.\\d+)*)?|youtube|github|android|windows|google|apple|'\n"
            "        r'iphone|ipad|macos|linux|tts|stt|api|url|http(?:s)?|json|javascript|typescript|python|kotlin|'\n"
            "        r'c\\+\\+|c#|sql|html|css|wi-?fi|bluetooth|download|upload|streaming|browser|player|'\n"
            "        r'full[- ]?screen|gateway|voiceover|prompt|token|release|build|bug|crash|backup|cache|cloud'\n"
            "    )\n"
            "    pattern = re.compile(r'(?<!\\w)(?:' + terms + r')(?!\\w)', re.IGNORECASE)\n"
            "    english_voice = str(os.environ.get('HERMES_KOKORO_TTS_ENGLISH_VOICE', 'af_bella')).strip() or 'af_bella'\n"
            "    segments = []\n"
            "\n"
            "    def append_segment(value, segment_lang, segment_voice):\n"
            "        if not value:\n"
            "            return\n"
            "        if segments and segments[-1][1:] == (segment_lang, segment_voice):\n"
            "            segments[-1] = (segments[-1][0] + value, segment_lang, segment_voice)\n"
            "        else:\n"
            "            segments.append((value, segment_lang, segment_voice))\n"
            "\n"
            "    cursor = 0\n"
            "    for match in pattern.finditer(text):\n"
            "        append_segment(text[cursor:match.start()], lang, None)\n"
            "        append_segment(match.group(0), 'en-us', english_voice)\n"
            "        cursor = match.end()\n"
            "    append_segment(text[cursor:], lang, None)\n"
            "    return segments or [(text, lang, None)]\n"
            "\n"
            "\n"
            "def _hermes_hub_kokoro_speech_bytes(text, voice='if_sara', lang='it', speed=1.0):\n"
            "    import io\n"
            "    import os\n"
            "    import threading\n"
            "\n"
            "    import numpy as _np\n"
            "    import soundfile as _sf\n"
            "\n"
            "    global _hermes_hub_kokoro_model, _hermes_hub_kokoro_provider, _hermes_hub_kokoro_lock\n"
            "    if '_hermes_hub_kokoro_lock' not in globals():\n"
            "        _hermes_hub_kokoro_lock = threading.Lock()\n"
            "    with _hermes_hub_kokoro_lock:\n"
            "        if '_hermes_hub_kokoro_model' not in globals():\n"
            "            _hermes_hub_kokoro_model, _hermes_hub_kokoro_provider = _hermes_hub_build_kokoro_model()\n"
            "\n"
            "        def create_segment(segment_text, segment_voice, segment_lang):\n"
            "            global _hermes_hub_kokoro_model, _hermes_hub_kokoro_provider\n"
            "            try:\n"
            "                return _hermes_hub_kokoro_model.create(segment_text, voice=segment_voice, lang=segment_lang, speed=float(speed))\n"
            "            except Exception as exc:\n"
            "                detail = f'{type(exc).__name__}: {exc}'.lower()\n"
            "                provider_failure = any(token in detail for token in ('cuda', 'cudnn', 'cublas', 'onnxruntime', 'execution provider', 'device error'))\n"
            "                if _hermes_hub_kokoro_provider != 'CUDAExecutionProvider' or not provider_failure:\n"
            "                    raise\n"
            "                if str(os.environ.get('HERMES_KOKORO_REQUIRE_GPU', '1')).lower() not in {'0', 'false', 'no'}:\n"
            "                    raise RuntimeError('Kokoro CUDA inference failed and CPU fallback is disabled') from exc\n"
            "                print('Kokoro CUDA inference failed, switching to CPU:', exc)\n"
            "                _hermes_hub_kokoro_model, _hermes_hub_kokoro_provider = _hermes_hub_build_kokoro_model(force_cpu=True)\n"
            "                return _hermes_hub_kokoro_model.create(segment_text, voice=segment_voice, lang=segment_lang, speed=float(speed))\n"
            "\n"
            "        audio_parts = []\n"
            "        sample_rate = None\n"
            "        previous_lang = None\n"
            "        for segment_text, segment_lang, segment_voice in _hermes_hub_tts_segments(text, lang):\n"
            "            selected_voice = segment_voice or voice\n"
            "            try:\n"
            "                audio, current_sample_rate = create_segment(segment_text, selected_voice, segment_lang)\n"
            "            except Exception:\n"
            "                if segment_voice is None:\n"
            "                    raise\n"
            "                print(f'Kokoro English voice {selected_voice!r} unavailable; using {voice!r}.')\n"
            "                audio, current_sample_rate = create_segment(segment_text, voice, lang)\n"
            "                segment_lang = lang\n"
            "            current_sample_rate = int(current_sample_rate)\n"
            "            if sample_rate is None:\n"
            "                sample_rate = current_sample_rate\n"
            "            elif sample_rate != current_sample_rate:\n"
            "                raise RuntimeError(f'Kokoro sample-rate mismatch: {sample_rate} != {current_sample_rate}')\n"
            "            if audio_parts and previous_lang != segment_lang:\n"
            "                audio_parts.append(_np.zeros(max(1, round(sample_rate * 0.065)), dtype=_np.float32))\n"
            "            audio_parts.append(_np.asarray(audio, dtype=_np.float32).reshape(-1))\n"
            "            previous_lang = segment_lang\n"
            "    audio = _np.concatenate(audio_parts) if audio_parts else _np.zeros(0, dtype=_np.float32)\n"
            "    out = io.BytesIO()\n"
            "    _sf.write(out, audio, int(sample_rate), format='WAV')\n"
            "    return out.getvalue()\n"
            "\n"
            "\n"
            "def _hermes_hub_patch_kokoro_speed_dtype(model):\n"
            "    try:\n"
            "        import types\n"
            "        import numpy as _np\n"
            "\n"
            "        def _create_audio_compat(self, phonemes, voice, speed):\n"
            "            tokens = self.tokenizer.tokenize(phonemes[:510])\n"
            "            style = _np.asarray(voice[len(tokens)], dtype=_np.float32).reshape(1, 256)\n"
            "            input_ids = _np.array([[0, *tokens, 0]], dtype=_np.int64)\n"
            "            input_names = {item.name for item in self.sess.get_inputs()}\n"
            "            token_name = 'input_ids' if 'input_ids' in input_names else 'tokens'\n"
            "            outputs = self.sess.run(None, {token_name: input_ids, 'style': style, 'speed': _np.array([float(speed)], dtype=_np.float32)})\n"
            "            return _np.asarray(outputs[0], dtype=_np.float32).reshape(-1), 24000\n"
            "\n"
            "        model._create_audio = types.MethodType(_create_audio_compat, model)\n"
            "    except Exception:\n"
            "        pass\n"
    )

    if "def _hermes_hub_kokoro_speech_bytes(" not in text:
        text += kokoro_runtime
        changes.append("kokoro tts runtime helpers")
    elif "# HERMES_HUB_KOKORO_GPU_V7" not in text:
        runtime_start = text.find("# HERMES_HUB_KOKORO_GPU_")
        if runtime_start < 0:
            runtime_start = text.index("def _hermes_hub_kokoro_speech_bytes(")
        runtime_end = text.find("\ndef _hermes_hub_preload_kokoro():", runtime_start)
        if runtime_end < 0:
            raise PatchError("kokoro runtime upgrade anchor not found")
        text = text[:runtime_start] + kokoro_runtime.lstrip("\n") + text[runtime_end:]
        changes.append("upgrade Kokoro TTS runtime to required GPU v7")

    if "def _hermes_hub_preload_kokoro():" not in text:
        text += (
            "\n\n"
            "def _hermes_hub_preload_kokoro():\n"
            "    try:\n"
            "        import os\n"
            "        enabled = str(os.environ.get('HERMES_KOKORO_PRELOAD', '1')).lower() not in {'0', 'false', 'no'}\n"
            "        if not enabled:\n"
            "            return\n"
            "        voice = os.environ.get('HERMES_KOKORO_TTS_VOICE', 'if_sara')\n"
            "        _hermes_hub_kokoro_executor().submit(_hermes_hub_kokoro_speech_bytes, 'ok', voice, 'it', 1.08).result()\n"
            "        print('Kokoro TTS preloaded successfully.')\n"
            "    except Exception as e:\n"
            "        print('Failed to pre-load Kokoro TTS:', e)\n"
            "\n"
            "_hermes_hub_preload_kokoro()\n"
        )
        changes.append("pre-load kokoro tts at startup")
    elif "_hermes_hub_kokoro_speech_bytes('ok', voice, 'it', 1.08)" in text:
        text = text.replace(
            "_hermes_hub_kokoro_speech_bytes('ok', voice, 'it', 1.08)",
            "_hermes_hub_kokoro_executor().submit(_hermes_hub_kokoro_speech_bytes, 'ok', voice, 'it', 1.08).result()",
            1,
        )
        changes.append("preload kokoro on dedicated executor")

    if "def _hermes_hub_preload_whisper():" not in text:
        text += (
            "\n\n"
            "def _hermes_hub_preload_whisper():\n"
            "    try:\n"
            "        import os\n"
            "        from faster_whisper import WhisperModel\n"
            "        global _hermes_hub_whisper_model\n"
            "        print('Pre-loading faster-whisper large-v3-turbo on GPU 1...')\n"
            "        _hermes_hub_whisper_model = WhisperModel('large-v3-turbo', device='cuda', compute_type='int8', device_index=[1])\n"
            "        print('Whisper model loaded successfully.')\n"
            "    except Exception as e:\n"
            "        print('Failed to pre-load Whisper model:', e)\n"
            "\n"
            "_hermes_hub_preload_whisper()\n"
        )
        changes.append("pre-load whisper model at startup")

    text, hardening_changes = _harden_runtime(text)
    changes.extend(hardening_changes)

    text, sse_changes = _harden_sse_payload_updates(text)
    changes.extend(sse_changes)

    text, jarvis_changes = _patch_jarvis_v1(text)
    changes.extend(jarvis_changes)
    text, wellbeing_changes = _patch_wellbeing_v1(text)
    changes.extend(wellbeing_changes)
    text, bot_groups_changes = _patch_bot_groups_v1(text)
    changes.extend(bot_groups_changes)
    text, sqlite_sync_changes = _patch_sqlite_sync_v1(text)
    changes.extend(sqlite_sync_changes)
    text, correlation_changes = _patch_agent_runtime_and_correlation_v1(text)
    changes.extend(correlation_changes)
    text, shadow_changes = _patch_shadow_sessions_v1(text)
    changes.extend(shadow_changes)
    text, device_changes = _patch_device_security_v1(text)
    changes.extend(device_changes)
    text, phone_changes = _patch_phone_control_v1(text)
    changes.extend(phone_changes)
    text, botchat_changes = _patch_bot_chat_discovery_v1(text)
    changes.extend(botchat_changes)
    text, media_delivery_changes = _patch_session_media_delivery_v1(text)
    changes.extend(media_delivery_changes)
    text, tool_image_changes = _patch_tool_event_images_v1(text)
    changes.extend(tool_image_changes)
    # Gli handler media generati confrontano i token con hmac.compare_digest, ma
    # l'upstream non importa hmac: senza questo passo il modulo patchato va a
    # NameError (500 su ogni /v1/media) dopo ogni upgrade. Regola idempotente:
    # anchor preferito dopo l'import hashlib (ordine alfabetico), mai prima di
    # ``from __future__``.
    if "hmac.compare_digest" in text and not re.search(r"^import hmac$", text, re.MULTILINE):
        if "import hashlib\n" in text:
            text = text.replace("import hashlib\n", "import hashlib\nimport hmac\n", 1)
        elif "import json\n" in text:
            text = text.replace("import json\n", "import hmac\nimport json\n", 1)
        elif "import os\n" in text:
            text = text.replace("import os\n", "import hmac\nimport os\n", 1)
        elif "from __future__ import annotations\n" in text:
            text = text.replace(
                "from __future__ import annotations\n",
                "from __future__ import annotations\n\nimport hmac\n",
                1,
            )
        else:
            text = "import hmac\n" + text
        changes.append("hmac import for hub media token compare")

    text, session_home_changes = _patch_session_home_v1(text)
    changes.extend(session_home_changes)
    text, parity_changes = _patch_parity_routes_v1(text)
    changes.extend(parity_changes)
    text, telemetry_changes = _patch_engine_telemetry_v1(text)
    changes.extend(telemetry_changes)
    text, fanout_changes = _patch_run_fanout_v1(text)
    changes.extend(fanout_changes)

    return text, openai_routes_text, changes


def _patch_run_phase_runs_v1(text: str) -> tuple[str, list[str]]:
    """Emit prefill on the /v1/runs stream before the agent starts."""
    malformed = 'loop.call_soon(run.put_event, _run_event(run_id, "run.phase", {'
    if malformed in text:
        fixed = 'loop.call_soon(run.put_event, _run_event(run_id, "run.phase", **{'
        return text.replace(malformed, fixed, 1), ["/v1/runs run.phase event signature fix"]
    if 'HERMES_HUB_RUN_PHASE_V1' in text or '"run.phase"' in text:
        return text, []
    anchor = '        if run_id in self._stopping_run_ids:\n            _finish("cancelled")\n            return\n'
    if text.count(anchor) != 1:
        raise PatchError("Patch anchor not found or ambiguous: /v1/runs run.phase event")
    phase_event = r'''        # HERMES_HUB_RUN_PHASE_V1
        try:
            _approx_tokens = (sum(
                len(str(m.get("content") or "")) for m in run.conversation_history if isinstance(m, dict))
                + len(str(run.user_message or ""))) // 4
        except Exception:
            _approx_tokens = 0
        loop.call_soon(run.put_event, _run_event(run_id, "run.phase", **{
            "phase": "prefill", "prompt_tokens_approx": max(_approx_tokens, 0)}))
'''
    return text.replace(anchor, anchor + phase_event, 1), ["/v1/runs run.phase prefill event"]


def _patch_engine_telemetry_v1(text: str) -> tuple[str, list[str]]:
    """Expose the inference engine's measured telemetry and declare prefill on the wire."""
    changes: list[str] = []
    models_anchor = '    async def _handle_models(self, request: "web.Request") -> "web.Response":'
    if models_anchor not in text:
        models_anchor = "    async def _handle_models(self, request: web.Request) -> web.Response:"
    if models_anchor not in text:
        raise PatchError("Patch anchor not found: engine telemetry handlers")

    metrics_handler = r'''    # HERMES_HUB_ENGINE_TELEMETRY_V1
    async def _handle_engine_metrics(self, request: "web.Request") -> "web.Response":
        """Pass through the active inference provider's measured /metrics payload."""
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            import os
            from hermes_cli.config import load_config_readonly

            cfg = load_config_readonly() or {}
            base = (os.environ.get("HERMES_INFERENCE_BASE_URL") or "").strip()
            if not base:
                base = str(((cfg.get("model") or {}).get("base_url")) or "").strip()
            base = base.rstrip("/")
        except Exception:
            base = ""
        if not base:
            return _error_response(
                "No model base_url configured", 502,
                err_type="server_error", code="engine_metrics_unavailable",
            )
        for suffix in ("/chat/completions", "/v1"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
        metrics_url = base.rstrip("/") + "/metrics"
        try:
            import aiohttp

            timeout = aiohttp.ClientTimeout(total=2.5)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(metrics_url) as resp:
                    if resp.status != 200:
                        return _error_response(
                            "provider /metrics returned %s" % resp.status, 502,
                            err_type="server_error", code="engine_metrics_unavailable",
                        )
                    data = await resp.json(content_type=None)
        except Exception:
            return _error_response(
                "provider /metrics unreachable", 502,
                err_type="server_error", code="engine_metrics_unavailable",
            )
        return web.json_response(data)

'''
    gen_jobs_handler = r'''    async def _handle_engine_gen_jobs(self, request: "web.Request") -> "web.Response":
        """Return only the media jobs currently queued or running on the GPU manager."""
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            key = ""
            for cred in ("/run/credentials/hermes-gpu-manager.service/app.key",
                         "/run/credentials/hermes-gpu-manager.service/manager.key"):
                try:
                    key = Path(cred).read_text(encoding="utf-8").strip()
                    if key:
                        break
                except OSError:
                    continue
            if not key:
                key = (os.environ.get("HERMES_GPU_APP_KEY") or "").strip()
            if not key:
                return web.json_response({"jobs": [], "code": "gen_jobs_unavailable"})
            port = (os.environ.get("HERMES_GPU_MANAGER_PORT") or "8643").strip()
            import aiohttp

            timeout = aiohttp.ClientTimeout(total=1.5)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(
                    f"http://127.0.0.1:{port}/jobs?limit=12",
                    headers={"Authorization": f"Bearer {key}"},
                ) as resp:
                    if resp.status != 200:
                        return web.json_response({"jobs": [], "code": "gen_jobs_unavailable"})
                    rows = (await resp.json(content_type=None)).get("jobs") or []
            jobs = [{
                "job_id": str(r.get("job_id") or ""),
                "kind": str(r.get("kind") or ""),
                "status": str(r.get("status") or ""),
                "progress": r.get("progress"),
                "preset": str(r.get("preset") or ""),
            } for r in rows if str(r.get("status") or "") in ("queued", "running")]
            return web.json_response({"jobs": jobs})
        except Exception:
            return web.json_response({"jobs": [], "code": "gen_jobs_unavailable"})

'''
    if "async def _handle_engine_metrics" not in text:
        text = text.replace(models_anchor, metrics_handler + models_anchor, 1)
        changes.append("engine metrics handler")
    if "async def _handle_engine_gen_jobs" not in text:
        text = text.replace(models_anchor, gen_jobs_handler + models_anchor, 1)
        changes.append("engine gen-jobs handler")

    if "def _http_route_table(self)" not in text:
        legacy_begin = "            # HERMES_HUB_ENGINE_ROUTES_BEGIN"
        legacy_end = "            # HERMES_HUB_ENGINE_ROUTES_END"
        legacy_routes = r'''            # HERMES_HUB_ENGINE_ROUTES_BEGIN
            self._app.router.add_get("/v1/engine/metrics", self._handle_engine_metrics)
            self._app.router.add_get("/v1/engine/gen-jobs", self._handle_engine_gen_jobs)
            # HERMES_HUB_ENGINE_ROUTES_END'''
        text, changed = _upsert_versioned_block(
            text,
            begin=legacy_begin,
            end=legacy_end,
            block=legacy_routes,
            anchor='            self._app.router.add_get("/v1/capabilities", self._handle_capabilities)\n',
            label="engine telemetry legacy routes",
        )
        if changed:
            changes.append("engine telemetry legacy routes")

    history_pattern = re.compile(
        r"(?m)^(?P<indent>[ ]+)history = (?:await )?self\._conversation_history_for_session\(session_id\)\n"
    )
    if 'events.enqueue("run.phase"' not in text and "async def _run_and_signal" in text:
        candidates: list[tuple[int, int, str]] = []
        for signal in re.finditer(r"async def _run_and_signal", text):
            block = text[signal.start():signal.start() + 16000]
            match = history_pattern.search(block)
            if match and "stream_delta_callback=_delta" in block[match.end():match.end() + 4000]:
                candidates.append((signal.start() + match.start(), signal.start() + match.end(), match.group("indent")))
        if len(candidates) != 1:
            raise PatchError("Patch anchor not found or ambiguous: run.phase prefill event")
        phase_event = r'''                # HERMES_HUB_RUN_PHASE_V1
                try:
                    _approx_tokens = (sum(
                        len(str(m.get("content") or "")) for m in history if isinstance(m, dict))
                        + len(str(user_message or ""))) // 4
                except Exception:
                    _approx_tokens = 0
                events.enqueue("run.phase", {
                    "phase": "prefill", "prompt_tokens_approx": max(_approx_tokens, 0)})
'''
        import textwrap

        _, insert_at, indent = candidates[0]
        phase_event = textwrap.indent(textwrap.dedent(phase_event), indent)
        text = text[:insert_at] + phase_event + text[insert_at:]
        changes.append("run.phase prefill event")
    return text, changes


def _patch_session_media_delivery_v1(text: str) -> tuple[str, list[str]]:
    """POST /api/sessions/{session_id}/media: recapito file in chat senza turno LLM.

    L'endpoint e' una feature locale (commit 2dc81a0f6a del fork, 14/12) che ogni
    upgrade upstream cancella: senza questa regola media_watch.py non puo piu'
    consegnare i job GPU in chat (404). Ogni pezzo ha una propria sonda, perche'
    un upgrade puo' rigenerare la sola tabella capability (o la route table)
    lasciando intatto l'handler: la regola deve riparare il pezzo mancante, non
    fidarsi della presenza altrui. Se un anchor necessario non e' piu' unico/
    esistente l'upstream ha riorganizzato il modulo: la regola salta in silenzio
    e l'operatore riporta il diff a mano (nessuna scrittura parziale possibile).
    Deve stare DOPO la regola del capability-table nel chain: la riga che inserisce
    sopravvive alla rigenerazione del table-block perche' questa regola la re-inserisce."""
    changes: list[str] = []
    bad_roots_line = '    roots.append(_Path(os.environ.get("HERMES_MEDIA_OUTPUT_PATH") or "/opt/hermes/media-output")).expanduser()\n'
    good_roots_line = '    roots.append(_Path(os.environ.get("HERMES_MEDIA_OUTPUT_PATH") or "/opt/hermes/media-output").expanduser())\n'
    if bad_roots_line in text:
        text = text.replace(bad_roots_line, good_roots_line, 1)
        changes.append("session media delivery: media-output root fix")
    cap_wanted = '("session_media_delivery", ("POST"' not in text
    route_wanted = "self._handle_session_media_delivery)," not in text
    handler_wanted = "async def _handle_session_media_delivery" not in text
    roots_wanted = "HERMES_MEDIA_OUTPUT_PATH" not in text
    if not (cap_wanted or route_wanted or handler_wanted or roots_wanted):
        return text, changes

    cap_anchor = '    ("session_fork", ("POST", "/api/sessions/{session_id}/fork")),\n'
    route_anchor = '            ("POST", "/api/sessions/{session_id}/fork", self._handle_fork_session),\n'
    handler_anchor = "    async def _prepare_session_chat(self, request: web.Request) -> tuple:\n"
    roots_anchor = '    roots.append(_Path(raw_news).expanduser())\n'
    needed = [(cap_wanted, cap_anchor), (route_wanted, route_anchor),
              (handler_wanted, handler_anchor), (roots_wanted, roots_anchor)]
    if any(text.count(anchor) != 1 for wanted, anchor in needed if wanted):
        return text, changes

    if cap_wanted:
        text = text.replace(
            cap_anchor,
            cap_anchor + '    ("session_media_delivery", ("POST", "/api/sessions/{session_id}/media")),\n',
            1,
        )
        changes.append("session media delivery: capability entry")
    if route_wanted:
        text = text.replace(
            route_anchor,
            route_anchor + '            ("POST", "/api/sessions/{session_id}/media", self._handle_session_media_delivery),\n',
            1,
        )
        changes.append("session media delivery: route registration")

    handler = '''    @_require_auth
    async def _handle_session_media_delivery(self, request: web.Request) -> web.Response:
        """POST /api/sessions/{session_id}/media — recapito di file già pronti, senza LLM.

        Il watcher media chiama questa rotta quando i job del GPU manager sono terminali:
        i file compaiono subito in chat come riga assistant con righe ``MEDIA:``, senza
        che un turno agente li re-invi. Nessun modello viene interpellato: è un append
        diretto al transcript. I percorsi devono essere servibili dal media proxy (media
        roots); gli altri finiscono in ``skipped``. Idempotenza per retry del watcher: se
        l'ultima riga della sessione è già questa stessa consegna, non si duplica nulla."""
        session_id = request.match_info["session_id"]
        _session, err = await self._get_existing_session_or_404(session_id)
        if err:
            return err
        body, err = await self._read_json_body(request)
        if err:
            return err
        files = body.get("files")
        if not isinstance(files, list) or not (1 <= len(files) <= 10):
            return _error_response("'files' must be a list of 1..10 paths", 400, code="invalid_files")
        import urllib.parse as _urlparse

        caption = str(body.get("caption") or "").strip()[:500]
        delivered: list = []
        skipped: list = []
        for raw in files:
            media_id = None
            try:
                candidate = Path(str(raw or "").strip()).expanduser()
                resolved_file = candidate.resolve() if candidate.is_file() else None
            except Exception:
                resolved_file = None
            if resolved_file is not None:
                for root in _hermes_hub_media_roots():
                    try:
                        rel = resolved_file.relative_to(root)
                    except ValueError:
                        continue
                    media_id = _urlparse.quote(rel.as_posix(), safe="")
                    break
            if media_id:
                delivered.append({"path": str(raw), "media_url": f"/v1/media/{media_id}"})
            else:
                skipped.append(str(raw))
        if not delivered:
            return _error_response("no serveable file among 'files'", 400, code="media_unserveable")
        lines = ([caption] if caption else []) + [f"MEDIA:{item['path']}" for item in delivered]
        text = "\\n".join(lines)
        store = self._store_beside(await self._ensure_store_async())
        if store is None:
            return _error_response("session store unavailable", 503, code="store_unavailable")
        # A compressed/rotated session keeps delivering into its live continuation tip,
        # the same resolution the messages endpoint reads (see gateway/wake.py).
        try:
            resolved = await store.aio.lineage.resolve_resume_target(session_id)
            if resolved:
                session_id = str(resolved)
        except Exception:
            logger.debug("media delivery continuation resolve failed for %s", session_id, exc_info=True)
        try:
            previous = await store.aio.messages.read_transcript(session_id)
            if previous and str(previous[-1].as_wire_row().get("content") or "") == text:
                return web.json_response({
                    "object": "hermes.session.media_delivery", "session_id": session_id,
                    "delivered": delivered, "skipped": skipped, "duplicate": True})
            await store.aio.messages.append_batch(session_id, [NewMessage(
                role="assistant", content=text, timestamp=time.time(),
                display_metadata={"media_delivery": True})])
        except Exception as exc:
            logger.warning("media delivery append failed for %s: %s", session_id, exc)
            return _error_response("delivery append failed", 503, code="media_delivery_failed")
        logger.info(
            "media delivery: %d file recapitati in chat su sessione %s (no LLM turn)",
            len(delivered), session_id)
        return web.json_response({
            "object": "hermes.session.media_delivery", "session_id": session_id,
            "delivered": delivered, "skipped": skipped})

'''
    if handler_wanted:
        text = text.replace(handler_anchor, handler + handler_anchor, 1)
        changes.append("session media delivery: handler")

    if roots_wanted:
        # I job GPU writescono sotto /opt/hermes/media-output: senza questa root i
        # file consegnati non sono recuperabili dal media proxy.
        text = text.replace(
            roots_anchor,
            roots_anchor + good_roots_line,
            1,
        )
        changes.append("session media delivery: media-output served root")

    return text, changes


def _patch_phone_control_v1(text: str) -> tuple[str, list[str]]:
    """Coda comandi telefono (phone_use): l'agente accoda, il telefono armato esegue.

    Disegno sicurezza: la coda e' raggiungibile con Bearer (anche agente, per
    progetto: e' cosi' che guida il telefono). La sicurezza sta
    sull'ESECUZIONE: telefono armato esplicitamente, kill switch, comandi con
    scadenza, audit, tipi allowlist. Mai screenshot: solo albero UI testuale.
    """
    changes: list[str] = []

    if "def _hermes_hub_phone_store_path" not in text:
        helpers = r"""
def _hermes_hub_phone_store_path() -> "Path":
    return _hermes_hub_storage_path("HERMES_HUB_PHONE_FILE", "hub_phone.json")


def _hermes_hub_phone_load() -> Dict[str, Any]:
    import time as _time
    data = _hermes_hub_read_json(_hermes_hub_phone_store_path(), {"commands": []})
    items = data.get("commands")
    if not isinstance(items, list):
        items = []
    now = _time.time()
    live = [c for c in items if isinstance(c, dict) and float(c.get("expires_at", 0) or 0) > now]
    return {"commands": live[-50:]}


def _hermes_hub_phone_save(commands: list) -> None:
    _hermes_hub_write_json(_hermes_hub_phone_store_path(), {"commands": commands[-50:]})


def _hermes_hub_phone_kinds() -> Dict[str, str]:
    return {
        "tap": "tocco singolo",
        "swipe": "trascinamento",
        "text": "inserimento testo nel campo attivo",
        "key": "tasto sistema (back/home/recents)",
        "open_app": "apri app per package",
        "list_apps": "elenca app avviabili",
        "dump_tree": "albero UI testuale",
    }


def _hermes_hub_phone_validate(kind: str, payload: dict) -> "Optional[str]":
    kinds = _hermes_hub_phone_kinds()
    if kind not in kinds:
        return "kind non consentito (ammessi: " + ", ".join(sorted(kinds)) + ")"
    if not isinstance(payload, dict):
        return "payload deve essere un oggetto"

    def num(value: object, lo: float, hi: float) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and lo <= float(value) <= hi

    if kind in ("tap",):
        if not num(payload.get("x"), 0, 4096) or not num(payload.get("y"), 0, 4096):
            return "tap vuole x,y 0..4096"
    elif kind == "swipe":
        for key in ("x1", "y1", "x2", "y2"):
            if not num(payload.get(key), 0, 4096):
                return "swipe vuole " + key + " 0..4096"
        if not num(payload.get("ms", 300), 50, 5000):
            return "swipe vuole ms 50..5000"
    elif kind == "text":
        value = payload.get("text", "")
        if not isinstance(value, str) or not value.strip() or len(value) > 500:
            return "text vuole 1..500 caratteri"
    elif kind == "key":
        if str(payload.get("name", "")).lower() not in ("back", "home", "recents"):
            return "key vuole back|home|recents"
    elif kind == "open_app":
        import re as _re
        package = str(payload.get("package", "")).strip()
        if len(package) > 200 or not _re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+", package):
            return "package non valido"
    elif kind in ("list_apps", "dump_tree"):
        if payload:
            return "nessun parametro per questo kind"
    return None
"""
        storage_anchor = "def _hermes_hub_storage_path"
        if storage_anchor not in text:
            storage_anchor = "def _multimodal_validation_error"
        if storage_anchor not in text:
            return text, changes
        text = text.replace(storage_anchor, helpers + storage_anchor, 1)
        changes.append("phone control helpers")

    if "async def _handle_hub_phone_commands" not in text:
        handlers = r"""
    async def _handle_hub_phone_commands(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            body = await request.json()
        except Exception as exc:
            return web.json_response({"error": "Invalid JSON body", "detail": str(exc)}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON body must be an object"}, status=400)
        kind = str(body.get("kind") or "").strip().lower()
        payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
        problem = _hermes_hub_phone_validate(kind, payload)
        if problem is not None:
            return web.json_response({"error": problem}, status=400)
        import time as _time
        import uuid as _uuid
        store = _hermes_hub_phone_load()
        command = {
            "id": _uuid.uuid4().hex[:12],
            "kind": kind,
            "payload": payload,
            "status": "pending",
            "created_at": _time.time(),
            "expires_at": _time.time() + 600,
        }
        commands = store["commands"] + [command]
        try:
            _hermes_hub_phone_save(commands)
        except Exception as exc:
            return web.json_response({"error": "store failed: " + str(exc)}, status=500)
        try:
            _hermes_hub_audit_event({
                "event": "phone.command",
                "summary": "phone " + kind + " accodato",
                "tool": "phone",
                "risk": "high",
                "status": "ok",
            })
        except Exception:
            pass
        return web.json_response({"id": command["id"], "status": "queued"})

    async def _handle_hub_phone_poll(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        store = _hermes_hub_phone_load()
        pending = [c for c in store["commands"] if c.get("status") == "pending"]
        return web.json_response({"commands": pending})

    async def _handle_hub_phone_one(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        command_id = str(request.match_info.get("command_id", "") or "").strip()
        store = _hermes_hub_phone_load()
        for command in store["commands"]:
            if command.get("id") == command_id:
                return web.json_response(command)
        return web.json_response({"error": "unknown command"}, status=404)

    async def _handle_hub_phone_result(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        command_id = str(request.match_info.get("command_id", "") or "").strip()
        try:
            body = await request.json()
        except Exception as exc:
            return web.json_response({"error": "Invalid JSON body", "detail": str(exc)}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON body must be an object"}, status=400)
        store = _hermes_hub_phone_load()
        for command in store["commands"]:
            if command.get("id") == command_id and command.get("status") == "pending":
                command["status"] = "done" if body.get("ok") else "failed"
                command["result"] = str(body.get("result") or "")[:2000]
                import time as _time
                command["finished_at"] = _time.time()
                try:
                    _hermes_hub_phone_save(store["commands"])
                except Exception as exc:
                    return web.json_response({"error": "store failed: " + str(exc)}, status=500)
                try:
                    _hermes_hub_audit_event({
                        "event": "phone.result",
                        "summary": "phone " + str(command.get("kind")) + " " + command["status"],
                        "tool": "phone",
                        "risk": "medium" if command["status"] == "done" else "high",
                        "status": "ok",
                    })
                except Exception:
                    pass
                return web.json_response({"id": command_id, "status": command["status"]})
        return web.json_response({"error": "unknown or settled command"}, status=404)

    async def _handle_models(self, request: "web.Request") -> "web.Response":
"""
        models_anchor = '    async def _handle_models(self, request: "web.Request") -> "web.Response":'
        if models_anchor not in text:
            return text, changes
        text = text.replace(models_anchor, handlers, 1)
        changes.append("phone control handlers")

    routes_block = r"""
        # HERMES_HUB_PHONE_ROUTES_BEGIN
        routes.extend([
            ("POST", "/v1/hub/phone/commands", self._handle_hub_phone_commands),
            ("GET", "/v1/hub/phone/commands", self._handle_hub_phone_poll),
            ("GET", "/v1/hub/phone/commands/{command_id}", self._handle_hub_phone_one),
            ("POST", "/v1/hub/phone/commands/{command_id}/result", self._handle_hub_phone_result),
        ])
        # HERMES_HUB_PHONE_ROUTES_END
"""
    want_routes = routes_block.strip()
    if "# HERMES_HUB_PHONE_ROUTES_BEGIN" not in text:
        dyn_end = "        # HERMES_HUB_DYNAMIC_ROUTES_END"
        if dyn_end not in text:
            return text, changes
        text = text.replace(dyn_end, dyn_end + "\n" + want_routes, 1)
        changes.append("phone control routes")
    else:
        start = text.index("# HERMES_HUB_PHONE_ROUTES_BEGIN")
        end = text.index("# HERMES_HUB_PHONE_ROUTES_END", start) + len("# HERMES_HUB_PHONE_ROUTES_END")
        if text[start:end].strip() != want_routes:
            text = text[:start] + want_routes + text[end:]
            changes.append("phone control routes")
    return text, changes


def _patch_device_security_v1(text: str) -> tuple[str, list[str]]:
    """Chiavi dispositivo (firma P-256) + replay protection + push FCM job.

    - Registro in hub_devices.json (0600): id -> {public_key PEM, label,
      created, revoked, fcm_token}; nonce visti con scadenza (anti-replay,
      anche dopo restart).
    - Verifica via openssl CLI (niente dipendenze extra nel runtime gestito).
    - Enforcement firma su server action/maintenance quando ci sono chiavi
      attive (bootstrap: registro vuoto = solo Bearer legacy).
    - POST /v1/hub/jobs/notify (manager, Bearer) -> ventaglio FCM ai device
      con token (service account operatore, opzionale).
    """
    changes: list[str] = []

    # Layout vecchi senza i sottosistemi necessari: skip silenzioso (il
    # gateway resta patchato come prima, senza device security). Solo il
    # gate sugli handler esistenti e' rumoroso: se c'e' da proteggere e il
    # pattern non matcha, meglio fallire che restare aperti.
    helpers_anchor = None
    for candidate in ("def _hermes_hub_storage_path", "def _multimodal_validation_error"):
        if candidate in text:
            helpers_anchor = candidate
            break
    handlers_anchor = None
    for candidate in (
        '    async def _handle_models(self, request: "web.Request") -> "web.Response":',
        "    async def _handle_models(self, request: web.Request) -> web.Response:",
    ):
        if candidate in text:
            handlers_anchor = candidate
            break
    routes_anchor = None
    for candidate in (
        '            ("HEAD", "/v1/media/{media_id:.*}", self._handle_hub_media),\n',
        '            ("GET", "/v1/media/{media_id:.*}", self._handle_hub_media),\n',
        '            ("GET", "/v1/video/library", self._handle_video_library),\n',
    ):
        if candidate in text:
            routes_anchor = candidate
            break
    if helpers_anchor is None or handlers_anchor is None or routes_anchor is None:
        return text, changes

    if "def _hermes_hub_device_store_path" not in text:
        helpers = r'''def _hermes_hub_device_store_path() -> "Path":
    return _hermes_hub_storage_path("HERMES_HUB_DEVICES_FILE", "hub_devices.json")


def _hermes_hub_device_load() -> Dict[str, Any]:
    data = _hermes_hub_read_json(_hermes_hub_device_store_path(), {"devices": {}, "nonces": {}})
    devices = data.get("devices")
    if not isinstance(devices, dict):
        devices = {}
    nonces = data.get("nonces")
    if not isinstance(nonces, dict):
        nonces = {}
    return {"devices": devices, "nonces": nonces}


def _hermes_hub_device_save(store: Dict[str, Any]) -> None:
    path = _hermes_hub_device_store_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    devices = store.get("devices")
    nonces = store.get("nonces")
    _hermes_hub_write_json(path, {
        "devices": devices if isinstance(devices, dict) else {},
        "nonces": nonces if isinstance(nonces, dict) else {},
    })
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass


def _hermes_hub_device_fingerprint(public_key_pem: str) -> str:
    import base64 as _b64
    import hashlib as _hl
    body = "".join(
        line.strip() for line in public_key_pem.strip().splitlines() if "-----" not in line
    )
    try:
        raw = _b64.b64decode(body)
    except Exception:
        raw = public_key_pem.encode()
    return _hl.sha256(raw).hexdigest()[:16]


def _hermes_hub_device_check_pem(public_key_pem: str) -> bool:
    import base64 as _b64
    lines = [line.strip() for line in public_key_pem.strip().splitlines() if line.strip()]
    if len(lines) < 3:
        return False
    if lines[0] != "-----BEGIN PUBLIC KEY-----" or lines[-1] != "-----END PUBLIC KEY-----":
        return False
    try:
        raw = _b64.b64decode("".join(lines[1:-1]), validate=True)
    except Exception:
        return False
    return 64 <= len(raw) <= 512


def _hermes_hub_device_canonical(method: str, path_qs: str, timestamp: str, nonce: str, body_sha256: str) -> bytes:
    return "\n".join([method.upper(), path_qs, timestamp, nonce, body_sha256]).encode()


async def _hermes_hub_device_verify_signature(request: "web.Request", raw_body: bytes) -> "tuple[bool, str]":
    """Verifica firma dispositivo. Ritorna (ok, key_id | motivo)."""
    import base64 as _b64
    import hashlib as _hl
    import re as _re
    import subprocess as _sp
    import tempfile as _tf
    import time as _time
    headers = request.headers
    key_id = (headers.get("X-Hermes-Key-Id") or "").strip()
    timestamp = (headers.get("X-Hermes-Timestamp") or "").strip()
    nonce = (headers.get("X-Hermes-Nonce") or "").strip()
    signature_b64 = (headers.get("X-Hermes-Signature") or "").strip()
    if not _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", key_id):
        return False, "unknown device"
    if not _re.fullmatch(r"[A-Za-z0-9_-]{16,128}", nonce):
        return False, "bad nonce"
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False, "bad timestamp"
    now = int(_time.time())
    try:
        window = int(os.environ.get("HERMES_HUB_DEVICE_SIG_WINDOW", "300"))
    except (TypeError, ValueError):
        window = 300
    window = min(max(window, 60), 3600)
    if abs(now - ts) > window:
        return False, "stale timestamp"
    store = _hermes_hub_device_load()
    devices = store["devices"]
    entry = devices.get(key_id)
    if not isinstance(entry, dict) or entry.get("revoked"):
        return False, "unknown device"
    pem = str(entry.get("public_key") or "")
    if not _hermes_hub_device_check_pem(pem):
        return False, "unknown device"
    nonces = store["nonces"]
    pruned = {n: exp for n, exp in nonces.items() if isinstance(exp, (int, float)) and exp > now}
    if nonce in pruned:
        return False, "replay"
    path_qs = str(getattr(request, "path_qs", None) or request.path or "")
    if len(path_qs) > 2048:
        return False, "bad path"
    body_sha = _hl.sha256(raw_body or b"").hexdigest()
    canonical = _hermes_hub_device_canonical(getattr(request, "method", "POST") or "POST", path_qs, str(ts), nonce, body_sha)
    try:
        signature = _b64.b64decode(signature_b64, validate=True)
    except Exception:
        return False, "bad signature encoding"
    if not (8 <= len(signature) <= 256):
        return False, "bad signature"
    pem_file = sig_file = data_file = None
    try:
        tmpdir = str(_hermes_hub_device_store_path().parent)
        pem_fd, pem_file = _tf.mkstemp(prefix="devkey-", dir=tmpdir)
        os.chmod(pem_file, 0o600)
        with os.fdopen(pem_fd, "w", encoding="utf-8") as handle:
            handle.write(pem if pem.endswith("\n") else pem + "\n")
        sig_fd, sig_file = _tf.mkstemp(prefix="devsig-", dir=tmpdir)
        os.chmod(sig_file, 0o600)
        with os.fdopen(sig_fd, "wb") as handle:
            handle.write(signature)
        data_fd, data_file = _tf.mkstemp(prefix="devdata-", dir=tmpdir)
        os.chmod(data_file, 0o600)
        with os.fdopen(data_fd, "wb") as handle:
            handle.write(canonical)
        proc = await asyncio.to_thread(
            _sp.run,
            ["openssl", "dgst", "-sha256", "-verify", pem_file, "-signature", sig_file, data_file],
            capture_output=True,
            timeout=15,
        )
        ok = proc.returncode == 0 and b"Verified OK" in (proc.stdout or b"")
    except Exception:
        return False, "verifier error"
    finally:
        for temp in (pem_file, sig_file, data_file):
            try:
                if temp:
                    os.unlink(temp)
            except Exception:
                pass
    if not ok:
        return False, "bad signature"
    pruned[nonce] = now + window
    if len(pruned) > 5000:
        for old in sorted(pruned, key=lambda n: pruned[n])[: len(pruned) - 5000]:
            pruned.pop(old, None)
    store["nonces"] = pruned
    try:
        _hermes_hub_device_save(store)
    except Exception:
        pass
    return True, key_id


async def _hermes_hub_require_device_signature(request: "web.Request") -> "Optional[web.Response]":
    """Gate firma per le rotte pericolose. None = prosegui."""
    mode = os.environ.get("HERMES_HUB_DEVICE_SIGNATURE", "enforce").strip().lower()
    if mode in {"off", "0", "false", "no"}:
        return None
    store = _hermes_hub_device_load()
    devices = store["devices"] if isinstance(store.get("devices"), dict) else {}
    active = [key for key, entry in devices.items() if isinstance(entry, dict) and not entry.get("revoked")]
    if not active:
        # Bootstrap: nessuna chiave registrata = solo Bearer legacy.
        return None
    try:
        raw_body = await request.read()
    except Exception:
        raw_body = b""
    ok, detail = await _hermes_hub_device_verify_signature(request, raw_body)
    if ok:
        try:
            _hermes_hub_audit_event({
                "event": "device.signed",
                "summary": f"signed control by device {detail}",
                "tool": "device",
                "risk": "high",
                "status": "ok",
            })
        except Exception:
            pass
        return None
    return web.json_response({"error": "device signature required", "detail": detail}, status=403)


def _hermes_hub_fcm_client_config() -> "Optional[Dict[str, str]]":
    import json as _json
    raw_path = (os.environ.get("HERMES_HUB_FCM_CLIENT_JSON", "") or "").strip()
    if not raw_path:
        return None
    try:
        with open(raw_path, "r", encoding="utf-8") as handle:
            data = _json.load(handle)
        if not isinstance(data, dict):
            return None
        cfg = {key: str(data.get(key) or "").strip() for key in ("api_key", "app_id", "project_id", "sender_id")}
        if not all(cfg.values()):
            return None
        return cfg
    except Exception:
        return None


def _hermes_hub_fcm_access_token() -> "Optional[str]":
    import base64 as _b64
    import json as _json
    import subprocess as _sp
    import tempfile as _tf
    import time as _time
    import urllib.request as _urlreq
    cache = globals().setdefault("_hermes_hub_fcm_token_cache", {})
    now = int(_time.time())
    if cache.get("token") and int(cache.get("expiry", 0)) - 120 > now:
        return str(cache["token"])
    sa_path = (os.environ.get("HERMES_HUB_FCM_SERVICE_ACCOUNT", "") or "").strip()
    if not sa_path:
        return None
    try:
        with open(sa_path, "r", encoding="utf-8") as handle:
            sa = _json.load(handle)
        if not isinstance(sa, dict):
            return None
        client_email = str(sa.get("client_email") or "").strip()
        private_key = str(sa.get("private_key") or "")
        if not client_email or "-----BEGIN PRIVATE KEY-----" not in private_key:
            return None

        def _b64url(raw: bytes) -> str:
            return _b64.urlsafe_b64encode(raw).decode().rstrip("=")

        header = _b64url(_json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
        claims = _b64url(_json.dumps({
            "iss": client_email,
            "scope": "https://www.googleapis.com/auth/firebase.messaging",
            "aud": "https://oauth2.googleapis.com/token",
            "iat": now,
            "exp": now + 3600,
        }, separators=(",", ":")).encode())
        signing_input = f"{header}.{claims}".encode()
        key_file = None
        try:
            key_fd, key_file = _tf.mkstemp(prefix="fcmsa-")
            os.chmod(key_file, 0o600)
            with os.fdopen(key_fd, "w", encoding="utf-8") as handle:
                handle.write(private_key if private_key.endswith("\n") else private_key + "\n")
            proc = _sp.run(
                ["openssl", "dgst", "-sha256", "-sign", key_file],
                input=signing_input,
                capture_output=True,
                timeout=15,
            )
            if proc.returncode != 0 or not proc.stdout:
                return None
            assertion = f"{header}.{claims}.{_b64url(proc.stdout)}"
        finally:
            try:
                if key_file:
                    os.unlink(key_file)
            except Exception:
                pass
        token_req = _urlreq.Request(
            "https://oauth2.googleapis.com/token",
            data=f"grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer&assertion={assertion}".encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with _urlreq.urlopen(token_req, timeout=15) as resp:
            token_body = _json.load(resp)
        access_token = str(token_body.get("access_token") or "").strip()
        if not access_token:
            return None
        cache["token"] = access_token
        cache["expiry"] = now + int(token_body.get("expires_in", 3600) or 3600)
        return access_token
    except Exception:
        try:
            logger.exception("Hermes Hub FCM token failed")
        except Exception:
            pass
        return None


async def _hermes_hub_fcm_send(fcm_token: str, title: str, body: str, data: Dict[str, str]) -> str:
    """Invia una notifica FCM. Ritorna 'sent' | 'gone' | 'error'."""
    import json as _json
    import urllib.request as _urlreq
    cfg = _hermes_hub_fcm_client_config()
    if cfg is None or not fcm_token:
        return "error"
    access_token = await asyncio.to_thread(_hermes_hub_fcm_access_token)
    if not access_token:
        return "error"
    payload = {
        "message": {
            "token": fcm_token,
            "notification": {"title": title[:120], "body": body[:400]},
            "data": {str(k)[:64]: str(v)[:512] for k, v in (data or {}).items()},
            "android": {"priority": "high"},
        }
    }
    try:
        req = _urlreq.Request(
            f"https://fcm.googleapis.com/v1/projects/{cfg['project_id']}/messages:send",
            data=_json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {access_token}"},
            method="POST",
        )

        def _post() -> "tuple[int, str]":
            try:
                with _urlreq.urlopen(req, timeout=15) as resp:
                    return resp.status, resp.read().decode("utf-8", "replace")
            except _urlreq.HTTPError as http_error:
                try:
                    return http_error.code, http_error.read().decode("utf-8", "replace")
                except Exception:
                    return http_error.code, ""
            return 0, ""

        status, text = await asyncio.to_thread(_post)
        if status == 200:
            return "sent"
        if status in (400, 404) and any(code in text for code in ("NOT_FOUND", "UNREGISTERED", "INVALID_ARGUMENT")):
            return "gone"
        return "error"
    except Exception:
        return "error"


async def _hermes_hub_fanout_job_notify(job: Dict[str, Any]) -> Dict[str, int]:
    store = _hermes_hub_device_load()
    devices = store["devices"] if isinstance(store.get("devices"), dict) else {}
    targets = [
        (key_id, str(entry.get("fcm_token") or "").strip())
        for key_id, entry in devices.items()
        if isinstance(entry, dict) and not entry.get("revoked") and str(entry.get("fcm_token") or "").strip()
    ]
    if not targets:
        return {"notified": 0, "devices": 0}
    status = str(job.get("status") or "")
    label = str(job.get("preset") or job.get("kind") or "job")[:80]
    detail = str(job.get("detail") or job.get("error") or "")[:120]
    if status == "done":
        push_body = f"{label}: completato"
    elif status == "failed":
        push_body = f"{label}: fallito" + (f" ({detail})" if detail else "")
    else:
        push_body = f"{label}: {status}"
    data = {"job_id": str(job.get("job_id") or "")[:64], "status": status[:32]}
    sent = 0
    pruned = False
    for key_id, token in targets:
        outcome = await _hermes_hub_fcm_send(token, "HermesHub", push_body, data)
        if outcome == "sent":
            sent += 1
        elif outcome == "gone":
            entry = devices.get(key_id)
            if isinstance(entry, dict):
                entry.pop("fcm_token", None)
                pruned = True
    if pruned:
        try:
            _hermes_hub_device_save(store)
        except Exception:
            pass
    return {"notified": sent, "devices": len(targets)}


'''
        anchor = helpers_anchor
        text = text.replace(anchor, helpers + anchor, 1)
        changes.append("device security helpers")

    followups_handler = r'''    async def _handle_run_followups(self, request: "web.Request") -> "web.Response":
        """Best-effort next-turn suggestions for client follow-up chips.

        Reads the finished run's goal (resume store) + output (run status), asks
        the gateway's own chat route for up to 3 short follow-ups, caches per run.
        Never errors at the client: an empty list is the honest failure mode.
        """
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        run_id = str(request.match_info.get("run_id") or "")[:64]
        if not run_id:
            return web.json_response({"followups": []}, status=400)
        cache = getattr(self, "_hermes_hub_followups_cache", None)
        if cache is None:
            cache = self._hermes_hub_followups_cache = {}
        hit = cache.get(run_id)
        if hit is not None:
            return web.json_response({"followups": hit})
        status_row = dict(getattr(self, "_run_statuses", {}).get(run_id) or {})
        if status_row.get("status") != "completed":
            return web.json_response({"followups": []})
        output = str(status_row.get("output") or "")[:1500]
        goal = ""
        try:
            store = getattr(_api_runs, "_HERMES_RUN_RESUME_STORE", None)
            if store is not None:
                goal = str((store.get(run_id) or {}).get("user_goal") or "")[:800]
        except Exception:
            pass
        if not goal:
            session_id = str(status_row.get("session_id") or "")
            if session_id:
                try:
                    store = self._store_beside(await self._ensure_store_async())
                    if store is not None:
                        rows = await store.aio.messages.read_conversation(session_id)
                        history = [m.as_openai_message() for m in rows]
                        goal = next(
                            (str(m.get("content") or "") for m in reversed(history)
                             if m.get("role") == "user" and str(m.get("content") or "").strip()),
                            "",
                        )[:800]
                except Exception:
                    logger.debug("[hub] followups goal read failed", exc_info=True)
        if not output and not goal:
            return web.json_response({"followups": []})
        prompt = (
            "You suggest follow-up messages. Given this exchange, write up to 3 short "
            "prompts the user might plausibly send next. Same language as the user, "
            "max 10 words each. Output ONLY a JSON array of strings, no prose.\n"
            f"USER ASKED: {goal or '(unknown)'}\n"
            f"ASSISTANT ANSWERED: {output}"
        )
        followups: list = []
        internal_sid = ""
        import time
        t0 = time.time()
        try:
            import aiohttp as _aio

            path = request.path
            cut = path.find("/v1/runs/")
            prefix = path[:cut] if cut > 0 else ""
            url = f"http://127.0.0.1:{request.url.port or 80}{prefix}/v1/chat/completions"
            headers = {"Content-Type": "application/json"}
            auth = request.headers.get("Authorization")
            if auth:
                headers["Authorization"] = auth
            timeout = _aio.ClientTimeout(total=120)
            async with _aio.ClientSession(timeout=timeout) as session:
                async with session.post(
                    url,
                    json={
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 220,
                        "temperature": 0.7,
                        # Same fast-path shape the jarvis reactor uses: reasoning
                        # burns the whole budget in thinking and returns an empty
                        # body (observed: 12s timeout, chips never rendered).
                        "reasoning_effort": "off",
                        "chat_template_kwargs": {"enable_thinking": False},
                        "stream": False,
                    },
                    headers=headers,
                ) as resp:
                    internal_sid = resp.headers.get("X-Hermes-Session-Id", "").strip()
                    if resp.status == 200:
                        payload = await resp.json()
                        text = str(
                            (((payload.get("choices") or [{}])[0].get("message") or {})
                             .get("content") or ""))
                        import json as _json
                        import re as _re

                        found = _re.search(r"\[.*\]", text, _re.S)
                        if found:
                            arr = _json.loads(found.group(0))
                            if isinstance(arr, list):
                                followups = [
                                    str(item).strip()[:120]
                                    for item in arr[:3]
                                    if isinstance(item, (str, int, float)) and str(item).strip()
                                ][:3]
        except Exception:
            logger.debug("[hub] followups generation failed", exc_info=True)
            return web.json_response({"followups": []})
        finally:
            # La chiamata interna a /v1/chat/completions crea una sessione API:
            # la nascondiamo, altrimenti compare in elenco come una chat vera.
            try:
                store = self._store_beside(await self._ensure_store_async())
                if store is not None:
                    if internal_sid and internal_sid != str(status_row.get("session_id") or ""):
                        await store.aio.sessions.set_hidden(internal_sid, True)
                    if not internal_sid:
                        from persistence.conversation.sessions import (
                            SessionOrder,
                            SessionQuery,
                            SessionWindow,
                        )
                        entries = await store.aio.sessions.list_sessions(
                            SessionQuery(
                                order=SessionOrder.LAST_ACTIVE,
                                include_hidden=True,
                                search_text="You suggest follow-up",
                            ),
                            SessionWindow(limit=200),
                        )
                        for entry in entries:
                            row = entry.session
                            if (
                                row.started_at >= t0 - 2
                                and str(row.title or "").startswith("You suggest follow-up")
                            ):
                                await store.aio.sessions.set_hidden(row.session_id, True)
            except Exception:
                logger.debug("[hub] followups session hide failed", exc_info=True)
        if len(cache) > 32:
            cache.pop(next(iter(cache)))
        cache[run_id] = followups
        return web.json_response({"followups": followups})

'''
    if "async def _handle_hub_devices" not in text:
        handlers = r'''    async def _handle_hub_devices(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        store = _hermes_hub_device_load()
        devices = store.get("devices") if isinstance(store.get("devices"), dict) else {}
        items = []
        for key_id in sorted(devices):
            entry = devices[key_id]
            if not isinstance(entry, dict):
                continue
            items.append({
                "device_id": key_id,
                "label": str(entry.get("label") or "")[:80],
                "created": entry.get("created", 0),
                "revoked": bool(entry.get("revoked")),
                "fingerprint": _hermes_hub_device_fingerprint(str(entry.get("public_key") or "")),
                "has_token": bool(str(entry.get("fcm_token") or "")),
            })
        return web.json_response({"devices": items})

    async def _handle_hub_device_register(self, request: "web.Request") -> "web.Response":
        import re as _re
        import subprocess as _sp
        import tempfile as _tf
        import time as _time
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            body = await request.json()
        except Exception as exc:
            return web.json_response({"error": "Invalid JSON body", "detail": str(exc)}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON body must be an object"}, status=400)
        body_dict = body
        device_id = str(body_dict.get("device_id") or "").strip()
        public_key = str(body_dict.get("public_key") or "")
        label = str(body_dict.get("label") or "")[:80]
        if not _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", device_id):
            return web.json_response({"error": "bad device_id"}, status=400)
        if not _hermes_hub_device_check_pem(public_key):
            return web.json_response({"error": "bad public_key (EC P-256 SPKI PEM)"}, status=400)
        pem_file = None
        try:
            pem_fd, pem_file = _tf.mkstemp(prefix="devreg-")
            os.chmod(pem_file, 0o600)
            with os.fdopen(pem_fd, "w", encoding="utf-8") as handle:
                handle.write(public_key if public_key.endswith("\n") else public_key + "\n")
            proc = await asyncio.to_thread(
                _sp.run,
                ["openssl", "pkey", "-pubin", "-in", pem_file, "-text", "-noout"],
                capture_output=True,
                timeout=15,
            )
            if proc.returncode != 0 or b"NIST CURVE: P-256" not in (proc.stdout or b""):
                return web.json_response({"error": "key is not EC P-256"}, status=400)
        except Exception:
            return web.json_response({"error": "key check failed"}, status=400)
        finally:
            try:
                if pem_file:
                    os.unlink(pem_file)
            except Exception:
                pass
        store = _hermes_hub_device_load()
        devices = store["devices"]
        if device_id in devices and isinstance(devices[device_id], dict) and not devices[device_id].get("revoked"):
            return web.json_response({"error": "device already registered"}, status=409)
        devices[device_id] = {
            "public_key": public_key,
            "label": label,
            "created": int(_time.time()),
            "revoked": False,
            "fcm_token": "",
        }
        store["devices"] = devices
        try:
            _hermes_hub_device_save(store)
        except Exception as exc:
            return web.json_response({"error": f"store failed: {exc}"}, status=500)
        try:
            _hermes_hub_audit_event({
                "event": "device.register",
                "summary": f"device {device_id} registered ({label})",
                "tool": "device",
                "risk": "high",
                "status": "ok",
            })
        except Exception:
            pass
        return web.json_response({"device_id": device_id, "fingerprint": _hermes_hub_device_fingerprint(public_key)})

    async def _handle_hub_device_token(self, request: "web.Request") -> "web.Response":
        import re as _re
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        device_id = str(request.match_info.get("device_id", "") or "").strip()
        try:
            body = await request.json()
        except Exception as exc:
            return web.json_response({"error": "Invalid JSON body", "detail": str(exc)}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON body must be an object"}, status=400)
        body_dict = body
        token = str(body_dict.get("fcm_token") or "").strip()
        if not _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", device_id):
            return web.json_response({"error": "bad device_id"}, status=400)
        if not _re.fullmatch(r"[A-Za-z0-9_:\-]{32,4096}", token):
            return web.json_response({"error": "bad fcm_token"}, status=400)
        store = _hermes_hub_device_load()
        devices = store["devices"]
        entry = devices.get(device_id)
        if not isinstance(entry, dict) or entry.get("revoked"):
            return web.json_response({"error": "unknown device"}, status=404)
        entry["fcm_token"] = token
        try:
            _hermes_hub_device_save(store)
        except Exception as exc:
            return web.json_response({"error": f"store failed: {exc}"}, status=500)
        return web.json_response({"device_id": device_id, "push": True})

    async def _handle_hub_device_revoke(self, request: "web.Request") -> "web.Response":
        import re as _re
        import time as _time
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        device_id = str(request.match_info.get("device_id", "") or "").strip()
        if not _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", device_id):
            return web.json_response({"error": "bad device_id"}, status=400)
        store = _hermes_hub_device_load()
        devices = store["devices"]
        entry = devices.get(device_id)
        if not isinstance(entry, dict):
            return web.json_response({"error": "unknown device"}, status=404)
        label = str(entry.get("label") or "")
        devices[device_id] = {"label": label, "created": entry.get("created", 0), "revoked": True,
                              "revoked_at": int(_time.time()), "fcm_token": "",
                              "fingerprint": _hermes_hub_device_fingerprint(str(entry.get("public_key") or ""))}
        try:
            _hermes_hub_device_save(store)
        except Exception as exc:
            return web.json_response({"error": f"store failed: {exc}"}, status=500)
        try:
            _hermes_hub_audit_event({
                "event": "device.revoke",
                "summary": f"device {device_id} revoked",
                "tool": "device",
                "risk": "high",
                "status": "ok",
            })
        except Exception:
            pass
        return web.json_response({"device_id": device_id, "revoked": True})

    async def _handle_hub_push_config(self, request: "web.Request") -> "web.Response":
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        cfg = _hermes_hub_fcm_client_config()
        if cfg is None:
            return web.json_response({"configured": False, "client": None})
        return web.json_response({"configured": True, "client": cfg})

    async def _handle_hub_job_notify(self, request: "web.Request") -> "web.Response":
        import re as _re
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            body = await request.json()
        except Exception as exc:
            return web.json_response({"error": "Invalid JSON body", "detail": str(exc)}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON body must be an object"}, status=400)
        body_dict = body
        job_id = str(body_dict.get("job_id") or "")[:64]
        status = str(body_dict.get("status") or "")[:32]
        if not _re.fullmatch(r"[A-Za-z0-9_-]{1,64}", job_id):
            return web.json_response({"error": "bad job_id"}, status=400)
        if status not in ("done", "failed"):
            return web.json_response({"notified": 0, "devices": 0, "skipped": True})
        job = {
            "job_id": job_id,
            "status": status,
            "kind": str(body_dict.get("kind") or "")[:40],
            "preset": str(body_dict.get("preset") or "")[:80],
            "detail": str(body_dict.get("detail") or body_dict.get("error") or "")[:200],
        }
        result = await _hermes_hub_fanout_job_notify(job)
        return web.json_response(result)

    async def _handle_models(self, request: "web.Request") -> "web.Response":'''
        anchor = handlers_anchor
        text = text.replace(anchor, handlers, 1)
        changes.append("device security handlers")

    # Upgrade-safe: il blocco grande e' insert-one-shot. Il metodo follow-up
    # va rigenerato anche su gateway gia' patchati (regex + sessione interna).
    followups_pattern = re.compile(
        r"(?ms)^    async def _handle_run_followups\(.*?(?=^    (?:async )?def |^    @|\Z)"
    )
    previous_text = text
    text, _ = followups_pattern.subn(
        lambda _: followups_handler, text, count=1
    )
    if text != previous_text:
        changes.append("followups handler upgrade")
    elif "    async def _handle_run_followups" not in text:
        text = text.replace(handlers_anchor, followups_handler + handlers_anchor, 1)
        changes.append("followups handler insert")

    # Regione propria DOPO il blocco route dinamiche (che viene rigenerato
    # a ogni passata: righe estranee dentro sparirebbero e la seconda
    # passata non sarebbe mai pulita). Sostituzione integrale idempotente.
    device_routes = '''        # HERMES_HUB_DEVICE_ROUTES_BEGIN
        routes.extend([
            ("GET", "/v1/hub/devices", self._handle_hub_devices),
            ("POST", "/v1/hub/devices/register", self._handle_hub_device_register),
            ("POST", "/v1/hub/devices/{device_id}/token", self._handle_hub_device_token),
            ("DELETE", "/v1/hub/devices/{device_id}", self._handle_hub_device_revoke),
            ("GET", "/v1/hub/push-config", self._handle_hub_push_config),
            ("POST", "/v1/hub/jobs/notify", self._handle_hub_job_notify),
            ("GET", "/v1/runs/{run_id}/followups", self._handle_run_followups),
            ("GET", "/v1/runs/{run_id}/subagents", self._handle_run_subagents),
        ])
        # HERMES_HUB_DEVICE_ROUTES_END'''
    routes_anchor = "        # HERMES_HUB_DYNAMIC_ROUTES_END"
    if "# HERMES_HUB_DEVICE_ROUTES_BEGIN" not in text:
        if routes_anchor not in text:
            return text, changes
        text = text.replace(routes_anchor, routes_anchor + "\n" + device_routes, 1)
        changes.append("device security routes")
    else:
        start = text.index("# HERMES_HUB_DEVICE_ROUTES_BEGIN")
        end = text.index("# HERMES_HUB_DEVICE_ROUTES_END", start) + len("# HERMES_HUB_DEVICE_ROUTES_END")
        if text[start:end] != device_routes[8:]:
            text = text[:start] + device_routes[8:] + text[end:]
            changes.append("device security routes")

    # Upgrade-safe per gli handler: il blocco device-handlers grande è
    # insert-one-shot e NON viene rigenerato su file già patchati; le route
    # invece sì. Se il file ha le route nuove ma l'handler di una di queste
    # manca, l'adapter crasha su avvio (AttributeError, API server giù:
    # regressione reale su 0.6.362 con _handle_run_subagents). Regola
    # dedicata idempotente, àncora allo stesso punto del blocco grande.
    if "async def _handle_run_subagents" not in text:
        subagent_handler = '''    async def _handle_run_subagents(self, request: "web.Request") -> "web.Response":
        """Backfill del pannello deleghe: lo stato dichiarato dei subagent del run.

        Legge la tabella run_subagents popolata dall'hook degli eventi live:
        solo ciò che il gateway ha affermato. Nessuna riga = lista vuota
        (fallimento onesto), mai stati inventati dal server.
        """
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        run_id = str(request.match_info.get("run_id") or "")[:64]
        if not run_id:
            return web.json_response({"run_id": run_id, "subagents": []}, status=400)
        rows: list = []
        try:
            store = getattr(_api_runs, "_HERMES_RUN_RESUME_STORE", None)
            if store is not None:
                rows = store.list_subagents(run_id)
        except Exception:
            logger.debug("[hub] subagents backfill read failed", exc_info=True)
        return web.json_response({"run_id": run_id, "subagents": rows})

'''
        text = text.replace(handlers_anchor, subagent_handler + handlers_anchor, 1)
        changes.append("run-subagents handler")

    if '("device_keys", ("GET/POST/DELETE", "/v1/hub/devices"))' not in text:
        # Tabella capability solo informativa e non presente in tutti i
        # layout: se manca si salta senza fallire (rotte/handler/gate sopra
        # restano obbligatori e rumorosi).
        cap_anchor = '    ("media_proxy", ("GET/HEAD", "/v1/media/{media_id}")),\n'
        if cap_anchor in text:
            capabilities = cap_anchor + '''    ("device_keys", ("GET/POST/DELETE", "/v1/hub/devices")),
    ("push_config", ("GET", "/v1/hub/push-config")),
    ("job_notify", ("POST", "/v1/hub/jobs/notify")),
    ("run_followups", ("GET", "/v1/runs/{run_id}/followups")),
    ("run_subagents", ("GET", "/v1/runs/{run_id}/subagents")),
'''
            text = text.replace(cap_anchor, capabilities, 1)
            changes.append("device security capabilities")

    # Upgrade: la tabella capability e' insert-one-shot (guardata su
    # device_keys); su un file gia' patchato le righe nuove vanno inserite
    # da sole, altrimenti /v1/capabilities pubblicarebbe followups ma non
    # run_subagents. Soft: tabella assente o riga followups assente = skip.
    if '("run_followups"' in text and '("run_subagents"' not in text:
        cap_line = '    ("run_followups", ("GET", "/v1/runs/{run_id}/followups")),\n'
        if cap_line in text:
            text = text.replace(
                cap_line,
                cap_line + '    ("run_subagents", ("GET", "/v1/runs/{run_id}/subagents")),\n',
                1)
            changes.append("run-subagents capability")

    # Idempotenza: le due gate si inseriscono dopo il preambolo auth, che
    # resta identico (matcherebbe di nuovo). Una sola guardia globale basta:
    # o entrano entrambe o _replace_regex_once fallisce rumoroso.
    # Layout senza server handler: niente da proteggere, skip.
    if "_hermes_hub_require_device_signature(request)" not in text and \
            "async def _handle_hub_server_action" in text and \
            "async def _handle_hub_server_maintenance" in text:
        for handler_name in ("_handle_hub_server_action", "_handle_hub_server_maintenance"):
            pattern = (
                r"(    async def " + handler_name + r"\(self, request: (?:\"web\.Request\"|web\.Request)\) -> (?:\"web\.Response\"|web\.Response):\n"
                r"        auth_error = self\._check_auth\(request\)\n"
                r"        if auth_error is not None:\n"
                r"            return auth_error\n)"
            )
            replacement = (
                r"\1        device_error = await _hermes_hub_require_device_signature(request)\n"
                r"        if device_error is not None:\n"
                r"            return device_error\n"
            )
            text, changed = _replace_regex_once(text, pattern, replacement, f"device signature gate {handler_name}")
            if changed:
                changes.append(f"device signature gate {handler_name}")
    return text, changes


def _patch_shadow_sessions_v1(text: str) -> tuple[str, list[str]]:
    """Mirror foreign agent sessions as shadow Hub conversations on Hub pulls.

    Injects a best-effort hook at the top of
    ``_hermes_hub_conversations_payload`` that imports agent sessions from
    ``response_store.db`` (see adapters.hermes.shadow_sessions). No-ops when
    the payload helper is absent (layouts without Hub conversations).
    """
    changes: list[str] = []
    hook = (
        "def _hermes_hub_maybe_import_shadows() -> None:\n"
        '    """Import foreign agent sessions as shadow Hub conversations."""\n'
        "    try:\n"
        "        from hermes_hub_gateway.adapters.hermes.shadow_sessions import maybe_import_shadows\n"
        "    except Exception:\n"
        "        return\n"
        "    try:\n"
        "        maybe_import_shadows()\n"
        "    except Exception:\n"
        "        pass\n"
    )
    if "def _hermes_hub_maybe_import_shadows" not in text:
        anchor = "def _hermes_hub_conversations_payload("
        pos = text.find(anchor)
        if pos < 0:
            return text, changes
        text = text[:pos] + hook + "\n\n" + text[pos:]
        changes.append("shadow sessions import hook")
    call = "\n    _hermes_hub_maybe_import_shadows()\n"
    if call not in text:
        marker = "def _hermes_hub_conversations_payload("
        start = text.find(marker)
        if start >= 0:
            eol = text.find("\n", start)
            if eol >= 0:
                text = (
                    text[: eol + 1]
                    + "    _hermes_hub_maybe_import_shadows()\n"
                    + text[eol + 1 :]
                )
                changes.append("shadow sessions import on Hub pull")
    return text, changes


# ---------------------------------------------------------------------------
# Discovery hub della sessione canonica "Bot Chat" (GET /v1/hub/bot_chat)
# ---------------------------------------------------------------------------
# Il corpo vive in un modulo proprio, gateway/platforms/hermes_hub_botchat.py,
# generato qui e scritto dal bootstrap nello stesso transaction degli altri
# target. In api_server.py restano solo la delega e la riga di tabella, in
# blocchi a marcatori RIGENERATI a ogni passata: i blocchi insert-one-shot
# (l'handler grande, la tabella capability) non si rigenerano su un file gia'
# patchato, e una rotta aggiunta li' muore al primo upgrade del gateway
# (regressione reale su 0.6.362: route presenti, handler assente, adapter che
# crasha su AttributeError e API server che non si alza).
BOTCHAT_MODULE_NAME = "hermes_hub_botchat.py"
BOTCHAT_MODULE_MARKER = "# HERMES_HUB_BOTCHAT_V1"
_BOTCHAT_HANDLER_BEGIN = "    # HERMES_HUB_BOTCHAT_HANDLER_BEGIN"
_BOTCHAT_HANDLER_END = "    # HERMES_HUB_BOTCHAT_HANDLER_END"
_BOTCHAT_ROUTES_BEGIN = "        # HERMES_HUB_BOTCHAT_ROUTES_BEGIN"
_BOTCHAT_ROUTES_END = "        # HERMES_HUB_BOTCHAT_ROUTES_END"

# L'ancora della delega e' la tabella route: la rotta le sta subito sopra. Le
# varianti sono le firme che upstream ha usato nel tempo; la prima presente
# esattamente una volta vince. Se non c'e' nessuna ancora la regola fallisce
# chiusa: una riga di tabella senza handler e' un AttributeError su avvio, non
# un degrado silenzioso (e' la regressione reale vista su 0.6.362).
_BOTCHAT_HANDLER_ANCHORS = (
    "    def _http_route_table(self) -> list[tuple]:",
    "    def _http_route_table(self) -> List[tuple]:",
    '    async def _handle_models(self, request: "web.Request") -> "web.Response":',
    "    async def _handle_models(self, request: web.Request) -> web.Response:",
)
# Il blocco route va agganciato dopo l'ultima regione hub dei route: sono
# marcatori generati dal patcher, quindi su un file patched (o su una passata
# dove la regola device e' gia' corsa) il primo esiste gia'. Un layout legacy
# senza nessuna regione hub non riceve la superficie hub per niente: come le
# regole device/phone si salta in silenzio, per non registrare una rotta che
# nessuno puo' servire.
_BOTCHAT_ROUTES_HOST_ANCHORS = (
    "        # HERMES_HUB_DEVICE_ROUTES_END",
    "        # HERMES_HUB_PHONE_ROUTES_END",
    "        # HERMES_HUB_DYNAMIC_ROUTES_END",
)


def _find_botchat_module_target(api_server_path: Path) -> Path:
    """Il modulo hub accanto ad api_server.py (esiste solo dopo la prima apply)."""
    return api_server_path.with_name(BOTCHAT_MODULE_NAME)


def _botchat_module_text() -> str:
    """Sorgente completa del modulo discovery; il marker in testa e' contrattuale."""
    return r'''# HERMES_HUB_BOTCHAT_V1
"""Discovery of this profile's canonical "Bot Chat" session (Hermes Hub addition).

``GET /v1/hub/bot_chat`` answers ``{"session_id": <id>, "title": "Bot Chat"}`` for the
ONE session carrying the canonical title of the request's profile. That row is
``hidden=1`` in the sessions store: it never appears in ``GET /api/sessions``, while
``GET /api/sessions/{id}``, ``/messages`` and ``chat/stream`` answer on it normally and
every ``deliver: bot-chat`` notice lands in it. A client that wants the persistent
assistant lane resolves the id here instead of hardcoding it.

The lookup is the store's own canonical one: ``sessions.get_by_title`` with
``persistence.conversation.sessions.CANONICAL_BOT_CHAT_TITLE``. No hand-rolled SQL and no
local copy of the title: the store is what decides that a deliberately archived canonical
row reads as absent while an auto-archived one does not.

Answers ``(status, payload)`` pairs; building the HTTP response stays in the adapter's
thin delegation, so this module is importable and testable without a listener.
"""

from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)

BOT_CHAT_ABSENT = {"error": "bot_chat_absent"}
STORE_UNAVAILABLE = {"error": "session_store_unavailable"}
DISCOVERY_FAILED = {"error": "bot_chat_discovery_failed"}


def canonical_bot_chat_title() -> str:
    """The canonical title, taken from the persistence contract (never a local copy)."""
    from persistence.conversation.sessions import CANONICAL_BOT_CHAT_TITLE

    return CANONICAL_BOT_CHAT_TITLE


def _row_session_id(row) -> str:
    """The row's id, tolerant to the record object and to a plain dict."""
    if isinstance(row, dict):
        raw = row.get("session_id") or row.get("id")
    else:
        raw = getattr(row, "session_id", None) or getattr(row, "id", None)
    return str(raw or "").strip()


def resolve_bot_chat(sessions):
    """``{"session_id", "title"}`` for the canonical Bot Chat, else None.

    ``sessions`` is the persistence store's sessions interface; only
    ``get_by_title`` is called, so the store keeps its own canonical semantics
    (archived-and-deliberate reads as absent, hidden rows are found).
    """
    if sessions is None:
        return None
    try:
        title = canonical_bot_chat_title()
    except Exception:
        logger.debug("[hub] canonical Bot Chat title constant unavailable", exc_info=True)
        return None
    if not title:
        return None
    try:
        row = sessions.get_by_title(title)
    except Exception:
        logger.debug("[hub] canonical Bot Chat lookup failed", exc_info=True)
        return None
    if row is None:
        return None
    session_id = _row_session_id(row)
    if not session_id:
        logger.debug("[hub] canonical Bot Chat row carries no session id")
        return None
    return {"session_id": session_id, "title": title}


async def bot_chat_result(adapter, run_blocking=None):
    """``(status, payload)`` for GET /v1/hub/bot_chat on the request's profile scope.

    The adapter answers the store of the ACTIVE profile home (the runtime scope
    redirects the Hermes home per profile), so ``/p/<profile>/v1/hub/bot_chat``
    resolves that profile's canonical chat, never the owner's. A store that is
    simply not there is 503, not a fabricated 404: "no session" and "no store"
    are different facts and the client must be able to tell them.
    """
    try:
        store = adapter._store_beside(await adapter._ensure_store_async())
    except Exception:
        logger.debug("[hub] bot_chat store resolution failed", exc_info=True)
        return 503, dict(STORE_UNAVAILABLE)
    if store is None:
        return 503, dict(STORE_UNAVAILABLE)
    call = (lambda fn: asyncio.to_thread(fn)) if run_blocking is None else run_blocking
    try:
        found = await call(lambda: resolve_bot_chat(getattr(store, "sessions", None)))
    except Exception:
        logger.debug("[hub] bot_chat discovery failed", exc_info=True)
        return 500, dict(DISCOVERY_FAILED)
    if found is None:
        return 404, dict(BOT_CHAT_ABSENT)
    return 200, found
'''


def _botchat_handler_block() -> str:
    return (
        _BOTCHAT_HANDLER_BEGIN + "\n"
        '''    async def _handle_hub_bot_chat(self, request: "web.Request") -> "web.Response":
        """GET /v1/hub/bot_chat: la sessione canonica 'Bot Chat' del profilo.

        Tutta la logica e' nel modulo gateway/platforms/hermes_hub_botchat.py; qui
        resta solo l'auth, la chiamata off-loop (il read su state.db non deve
        parcheggiare l'event loop, stessa ragione del rescue in _handle_list_sessions)
        e la costruzione della risposta.
        """
        auth_error = self._check_auth(request)
        if auth_error is not None:
            return auth_error
        try:
            from gateway.platforms import hermes_hub_botchat as _hub_botchat

            status, payload = await _hub_botchat.bot_chat_result(
                self, run_blocking=lambda fn: _api_drain.drain_gate(self).to_thread(fn))
        except Exception:
            logger.debug("[hub] bot_chat discovery failed", exc_info=True)
            return web.json_response({"error": "bot_chat_discovery_failed"}, status=500)
        return web.json_response(payload, status=status)

''' + _BOTCHAT_HANDLER_END
    )


def _botchat_routes_block() -> str:
    return (
        _BOTCHAT_ROUTES_BEGIN + "\n"
        '        routes.append(("GET", "/v1/hub/bot_chat", self._handle_hub_bot_chat))\n'
        + _BOTCHAT_ROUTES_END
    )


def _resolve_single_anchor(text: str, candidates: tuple[str, ...]) -> "str | None":
    """La prima ancora presente esattamente una volta (varianti di firme migrate)."""
    for candidate in candidates:
        if text.count(candidate) == 1:
            return candidate
    return None


def _patch_bot_chat_discovery_v1(text: str) -> tuple[str, list[str]]:
    """Rotta di discovery hub per la lane continua del bot: GET /v1/hub/bot_chat.

    Regola dedicata e idempotente per costruzione: delega e rotta vivono in due
    blocchi a marcatori rigenerati a ogni passata, quindi un file patchato da una
    release precedente riceve comunque il pezzo che gli manca (e' esattamente lo
    stato che ha rotto l'avvio su 0.6.362: route presenti, handler assente).
    Handler e rotta entrano sempre insieme o per niente: senza una regione di
    route hub si salta (layout senza superficie hub), con le route ma senza
    ancora per la delega si alza PatchError perche' la riga in tabella senza
    handler e' un AttributeError su avvio del platform API.
    """
    changes: list[str] = []

    host = _resolve_single_anchor(text, _BOTCHAT_ROUTES_HOST_ANCHORS)
    if host is None:
        if _BOTCHAT_ROUTES_BEGIN in text or _BOTCHAT_HANDLER_BEGIN in text:
            raise PatchError("Hermes Hub bot chat discovery block has no route host")
        return text, changes

    handler_anchor = None
    if _BOTCHAT_HANDLER_BEGIN not in text:
        handler_anchor = _resolve_single_anchor(text, _BOTCHAT_HANDLER_ANCHORS)
        if handler_anchor is None:
            raise PatchError("Patch anchor not found: bot chat discovery handler host")

    text, handler_changed = _upsert_versioned_block(
        text,
        begin=_BOTCHAT_HANDLER_BEGIN,
        end=_BOTCHAT_HANDLER_END,
        block=_botchat_handler_block(),
        anchor=handler_anchor or _BOTCHAT_HANDLER_ANCHORS[0],
        label="Hermes Hub bot chat discovery handler",
    )
    if handler_changed:
        changes.append("bot chat discovery handler")

    if _BOTCHAT_ROUTES_BEGIN in text:
        text, routes_changed = _upsert_versioned_block(
            text,
            begin=_BOTCHAT_ROUTES_BEGIN,
            end=_BOTCHAT_ROUTES_END,
            block=_botchat_routes_block(),
            anchor=host,
            label="Hermes Hub bot chat discovery routes",
        )
    else:
        text = text.replace(host, host + "\n" + _botchat_routes_block(), 1)
        routes_changed = True
    if routes_changed:
        changes.append("bot chat discovery route")
    return text, changes


_PARITY_ROUTES_BEGIN = "        # HERMES_HUB_PARITY_ROUTES_BEGIN"
_PARITY_ROUTES_END = "        # HERMES_HUB_PARITY_ROUTES_END"


def _patch_parity_routes_v1(text: str) -> tuple[str, list[str]]:
    """Registra il bridge parity una volta, rigenerandolo a ogni patch pass."""
    original = text
    begin_token = _PARITY_ROUTES_BEGIN.strip()
    end_token = _PARITY_ROUTES_END.strip()
    if begin_token in text or end_token in text:
        if text.count(begin_token) != 1 or text.count(end_token) != 1:
            raise PatchError("Ambiguous Hermes parity routes markers")
        lines = text.splitlines(keepends=True)
        begins = [index for index, line in enumerate(lines) if begin_token in line]
        ends = [index for index, line in enumerate(lines) if end_token in line]
        if len(begins) != 1 or len(ends) != 1 or ends[0] < begins[0]:
            raise PatchError("Ambiguous Hermes parity routes markers")
        text = "".join(lines[:begins[0]] + lines[ends[0] + 1:])

    import_statement = "from hermes_hub_gateway.parity_routes import parity_routes as _hermes_parity_routes"
    dynamic_block = (
        _PARITY_ROUTES_BEGIN + "\n" + "        " + import_statement + "\n"
        + "        routes.extend(_hermes_parity_routes(self))\n"
        + _PARITY_ROUTES_END + "\n"
    )

    route_table = text.find("def _http_route_table")
    if route_table >= 0:
        anchor = text.find("        return routes\n", route_table)
        if anchor >= 0:
            patched = text[:anchor] + dynamic_block + text[anchor:]
            return (patched, ["Hermes parity routes"]) if patched != original else (original, [])

    # Legacy layout: routes are registered directly on the aiohttp application.
    connect = text.find("async def connect(")
    if connect >= 0:
        anchor = text.find('            self._app["api_server_adapter"] = self', connect)
        if anchor >= 0:
            line_end = text.find("\n", anchor)
            if line_end < 0:
                line_end = len(text)
            anchor_line = text[anchor:line_end]
            indent = anchor_line[:len(anchor_line) - len(anchor_line.lstrip())]
            legacy_block = (
                indent + begin_token + "\n" + indent + import_statement + "\n"
                + indent + "for _hermes_method, _hermes_path, _hermes_handler in _hermes_parity_routes(self):\n"
                + indent + "    self._app.router.add_route(_hermes_method, _hermes_path, _hermes_handler)\n"
                + indent + end_token + "\n"
            )
            patched = text[:anchor] + legacy_block + text[anchor:]
            return (patched, ["Hermes parity routes"]) if patched != original else (original, [])

    raise PatchError("Patch anchor not found: Hermes parity routes")


def _patch_text(text: str) -> tuple[str, list[str]]:
    """Patch the legacy single-file API server layout."""
    patched, _, changes = _patch_source_texts(text)
    return patched, changes


def _find_faster_whisper_audio() -> Path | None:
    """Resolve faster_whisper/audio.py in the gateway runtime environments."""
    candidates: list[Path] = []
    explicit = os.environ.get("HERMES_FASTER_WHISPER_AUDIO_PATH")
    if explicit:
        candidates.append(Path(explicit).expanduser())
    home = Path.home()
    tools_root = home / ".hermes" / "tools"
    if tools_root.is_dir():
        try:
            for runtime in sorted(tools_root.glob("python-*")):
                candidates.extend(sorted(runtime.glob("lib/python*/site-packages/faster_whisper/audio.py")))
        except Exception:
            pass
    agent_venv = home / ".hermes" / "hermes-agent" / "venv" / "lib"
    if agent_venv.is_dir():
        try:
            candidates.extend(sorted(agent_venv.glob("python*/site-packages/faster_whisper/audio.py")))
        except Exception:
            pass
    for entry in sys.path:
        if entry:
            candidates.append(Path(entry) / "faster_whisper" / "audio.py")
    seen: set[str] = set()
    for path in candidates:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        try:
            if path.is_file():
                return path
        except Exception:
            continue
    return None


def _patch_faster_whisper_audio(text: str) -> tuple[str, list[str]]:
    """Tolerate PyAV builds without the metadata_errors open() option.

    faster-whisper 1.2.1 passes metadata_errors="ignore" to av.open, which
    PyAV >= 14 rejects with TypeError. The fallback keeps older PyAV behavior
    unchanged and lets newer PyAV open the container with defaults. If
    upstream changes the call, this patch becomes a no-op instead of failing.
    """
    if _FASTER_WHISPER_PYAV_MARKER in text:
        return text, []
    old = '    with av.open(input_file, mode="r", metadata_errors="ignore") as container:\n'
    if old not in text:
        return text, []
    new = (
        f"    {_FASTER_WHISPER_PYAV_MARKER}\n"
        '    try:\n'
        '        _container = av.open(input_file, mode="r", metadata_errors="ignore")\n'
        "    except TypeError:\n"
        '        _container = av.open(input_file, mode="r")\n'
        "    with _container as container:\n"
    )
    return text.replace(old, new, 1), ["faster-whisper PyAV metadata_errors compat"]


def _patch_agent_chat_completion_helpers(text: str) -> tuple[str, list[str]]:
    changes: list[str] = []

    if "def _hermes_hub_model_extra_dict(value):" not in text:
        text, _ = _replace_once(
            text,
            "def interruptible_streaming_api_call(agent, api_kwargs: dict, *, on_first_delta=None):\n",
            "def _hermes_hub_model_extra_dict(value):\n"
            "    try:\n"
            "        if value is None:\n"
            "            return {}\n"
            "        if isinstance(value, dict):\n"
            "            return value\n"
            "        if hasattr(value, \"model_dump\"):\n"
            "            dumped = value.model_dump()\n"
            "            return dumped if isinstance(dumped, dict) else {}\n"
            "        if hasattr(value, \"dict\"):\n"
            "            dumped = value.dict()\n"
            "            return dumped if isinstance(dumped, dict) else {}\n"
            "    except Exception:\n"
            "        return {}\n"
            "    return {}\n"
            "\n"
            "\n"
            "def _hermes_hub_chunk_field(chunk, field):\n"
            "    try:\n"
            "        direct = getattr(chunk, field, None)\n"
            "        if direct is not None:\n"
            "            return direct\n"
            "    except Exception:\n"
            "        pass\n"
            "    extra = _hermes_hub_model_extra_dict(getattr(chunk, \"model_extra\", None))\n"
            "    return extra.get(field)\n"
            "\n"
            "\n"
            "def _hermes_hub_plain(value):\n"
            "    if value is None:\n"
            "        return None\n"
            "    if isinstance(value, (str, int, float, bool)):\n"
            "        return value\n"
            "    if isinstance(value, dict):\n"
            "        return {str(k): _hermes_hub_plain(v) for k, v in value.items()}\n"
            "    if isinstance(value, (list, tuple)):\n"
            "        return [_hermes_hub_plain(v) for v in value]\n"
            "    dumped = _hermes_hub_model_extra_dict(value)\n"
            "    if dumped:\n"
            "        return _hermes_hub_plain(dumped)\n"
            "    return str(value)\n"
            "\n"
            "\n"
            "def _hermes_hub_float(value):\n"
            "    try:\n"
            "        return float(value)\n"
            "    except Exception:\n"
            "        return None\n"
            "\n"
            "\n"
            "def _hermes_hub_int(value):\n"
            "    try:\n"
            "        return int(value)\n"
            "    except Exception:\n"
            "        return None\n"
            "\n"
            "\n"
            "def _hermes_hub_reasoning_text(chunk):\n"
            "    direct = _hermes_hub_plain(_hermes_hub_chunk_field(chunk, \"reasoning_content\"))\n"
            "    if isinstance(direct, str) and direct:\n"
            "        return direct\n"
            "    choices = _hermes_hub_plain(_hermes_hub_chunk_field(chunk, \"choices\"))\n"
            "    if not isinstance(choices, list):\n"
            "        return None\n"
            "    for choice in choices:\n"
            "        if not isinstance(choice, dict):\n"
            "            continue\n"
            "        delta = choice.get(\"delta\")\n"
            "        if not isinstance(delta, dict):\n"
            "            continue\n"
            "        reasoning = delta.get(\"reasoning_content\") or delta.get(\"reasoning\")\n"
            "        if isinstance(reasoning, str) and reasoning:\n"
            "            return reasoning\n"
            "    return None\n"
            "\n"
            "\n"
            "def _hermes_hub_emit_llama_stream_metadata(agent, chunk):\n"
            "    cb = getattr(agent, \"tool_progress_callback\", None)\n"
            "    if cb is None:\n"
            "        return\n"
            "    prompt_progress = _hermes_hub_plain(_hermes_hub_chunk_field(chunk, \"prompt_progress\"))\n"
            "    timings = _hermes_hub_plain(_hermes_hub_chunk_field(chunk, \"timings\"))\n"
            "    reasoning = _hermes_hub_reasoning_text(chunk)\n"
            "    if reasoning:\n"
            "        try:\n"
            "            cb(\"reasoning.available\", \"_thinking\", reasoning, {})\n"
            "        except Exception:\n"
            "            pass\n"
            "    if not prompt_progress and not timings:\n"
            "        return\n"
            "    payload = {\n"
            "        \"type\": \"hermes.processing.progress\",\n"
            "        \"event\": \"hermes.processing.progress\",\n"
            "        \"phase\": \"processing\" if prompt_progress else \"generation\",\n"
            "        \"source\": \"llama.cpp\",\n"
            "        \"estimated\": False,\n"
            "    }\n"
            "    if isinstance(prompt_progress, dict):\n"
            "        payload[\"prompt_progress\"] = prompt_progress\n"
            "        total = _hermes_hub_int(prompt_progress.get(\"total\"))\n"
            "        processed = _hermes_hub_int(prompt_progress.get(\"processed\"))\n"
            "        if total and total > 0 and processed is not None:\n"
            "            progress = max(0.0, min(1.0, processed / float(total)))\n"
            "            payload[\"progress\"] = progress\n"
            "            payload[\"percent\"] = round(progress * 100.0)\n"
            "        payload[\"label\"] = \"Elaborazione prompt\"\n"
            "    if isinstance(timings, dict):\n"
            "        payload[\"timings\"] = timings\n"
            "        tps = _hermes_hub_float(timings.get(\"predicted_per_second\") or timings.get(\"tokens_per_second\"))\n"
            "        if tps is not None and tps > 0:\n"
            "            payload[\"tokens_per_second\"] = tps\n"
            "            payload.setdefault(\"phase\", \"generation\")\n"
            "            payload.setdefault(\"label\", \"Generazione risposta\")\n"
            "    try:\n"
            "        cb(\"hermes.processing.progress\", \"llama.cpp\", payload.get(\"label\", \"llama.cpp\"), {}, **payload)\n"
            "    except Exception:\n"
            "        pass\n"
            "\n"
            "\n"
            "def interruptible_streaming_api_call(agent, api_kwargs: dict, *, on_first_delta=None):\n",
            "agent helpers llama stream metadata functions",
        )
        changes.append("agent helpers llama stream metadata functions")

    if 'api_kwargs["extra_body"] = _hermes_hub_extra_body' not in text:
        text, _ = _replace_once(
            text,
            "def interruptible_streaming_api_call(agent, api_kwargs: dict, *, on_first_delta=None):\n",
            "def interruptible_streaming_api_call(agent, api_kwargs: dict, *, on_first_delta=None):\n"
            "    _hermes_hub_extra_body = api_kwargs.get(\"extra_body\")\n"
            "    if not isinstance(_hermes_hub_extra_body, dict):\n"
            "        _hermes_hub_extra_body = {}\n"
            "    _hermes_hub_extra_body.setdefault(\"return_progress\", True)\n"
            "    _hermes_hub_extra_body.setdefault(\"timings_per_token\", True)\n"
            "    api_kwargs[\"extra_body\"] = _hermes_hub_extra_body\n",
            "agent request real llama prompt progress and timings",
        )
        changes.append("agent request real llama prompt progress and timings")

    if (
        'agent._touch_activity("receiving stream response")\n            _hermes_hub_emit_llama_stream_metadata(agent, chunk)' not in text
        and 'self.agent._touch_activity("receiving stream response")\n        _hermes_hub_emit_llama_stream_metadata(self.agent, chunk)' not in text
    ):
        legacy_anchor = (
            '            agent._touch_activity("receiving stream response")\n'
            '\n'
            '            # Update per-attempt diagnostic counters.'
        )
        modular_anchor = '        self.agent._touch_activity("receiving stream response")\n'
        if legacy_anchor in text:
            text, _ = _replace_once(
                text,
                legacy_anchor,
                '            agent._touch_activity("receiving stream response")\n'
                '            _hermes_hub_emit_llama_stream_metadata(agent, chunk)\n'
                '\n'
                '            # Update per-attempt diagnostic counters.',
                "agent emit real llama prompt progress and timings",
            )
        elif text.count(modular_anchor) == 1 and "def _count_chunk(self, diag, chunk)" in text:
            text, _ = _replace_once(
                text,
                modular_anchor,
                modular_anchor + '        _hermes_hub_emit_llama_stream_metadata(self.agent, chunk)\n',
                "agent emit real llama prompt progress and timings",
            )
        else:
            raise RuntimeError("Patch anchor not found: agent emit real llama prompt progress and timings")
        changes.append("agent emit real llama prompt progress and timings")

    return text, changes


def _find_session_api_media_target(api_server_path: Path) -> Path | None:
    """gateway/session_api_media.py (next to platforms/), or None when absent."""
    candidate = api_server_path.parent.parent / "session_api_media.py"
    return candidate if candidate.is_file() else None


# Appended verbatim by _patch_session_api_media_tool_images_v1 (ported from the
# verified gateway commit e44bce7016, HermesChat v150 contract).
_SESSION_API_MEDIA_TOOL_IMAGES_BLOCK = r'''# Image-like tool arguments: the picture the agent itself puts in front of its eyes.
# ``vision_analyze`` and the image-edit tools take one ``image_url``/``image_path``
# (file path or URL); ``delegate_task`` nests an ``images`` list per task. Keys are
# exact on purpose: a ``path`` arg (read_file…) is not evidence of visual analysis.
_IMAGE_ARG_KEYS = ("image_url", "image_path")
_IMAGE_ARG_LIST_KEYS = ("images",)
_TOOL_EVENT_IMAGE_LIMIT = 4


def _tool_event_image_url(raw, roots):
    """One image arg -> a URL the client can fetch, or None when nothing is serveable.

    http(s) args pass through untouched (public pixels are already public); an absolute
    path under a media root becomes a ``/v1/media/`` id; any other existing image file
    gets its bytes committed to the native-inputs store first, so a screenshot under a
    24h-pruned scratch dir is still fetchable after the sweep. ``data:`` args are
    skipped: their bytes already travel in model payloads, not in UI event frames.
    """
    value = str(raw or "").strip()
    if not value or value.startswith("data:"):
        return None
    if value.startswith(("http://", "https://")):
        return value
    media_id = media_id_for_path(value, roots)
    if media_id:
        return f"/v1/media/{media_id}"
    try:
        from gateway.session_ingress_media import capture_native_media, restore_native_media, sniff_image_mime
        candidate = Path(value).expanduser()
        if not candidate.is_file():
            return None
        with candidate.open("rb") as handle:
            if sniff_image_mime(handle.read(16)) is None:
                return None
        committed = next(iter(restore_native_media(capture_native_media([candidate]))), None)
    except Exception:
        return None
    media_id = media_id_for_path(committed, roots) if committed else None
    return f"/v1/media/{media_id}" if media_id else None


def tool_event_images(args, roots):
    """Media-proxy URLs for the images a tool call's arguments point at ([] when none).

    The live ``tool.started`` event already carries ``args``; a chat client can't fetch
    a server path, so the gateway resolves each image arg to a fetchable URL and the
    client shows WHAT the agent is looking at while the tool runs. Deduplicated and
    capped; an unresolvable arg is simply absent (the tool's own preview still shows).
    """
    refs: list = []
    if isinstance(args, dict):
        for key in _IMAGE_ARG_KEYS:
            value = args.get(key)
            if isinstance(value, str):
                refs.append(value)
        for key in _IMAGE_ARG_LIST_KEYS:
            value = args.get(key)
            if isinstance(value, list):
                refs.extend(v for v in value if isinstance(v, str))
        for task in args.get("tasks") or ():
            if isinstance(task, dict) and isinstance(task.get("images"), list):
                refs.extend(v for v in task["images"] if isinstance(v, str))
    urls: list = []
    seen = set()
    for raw in refs:
        url = _tool_event_image_url(raw, roots)
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
        if len(urls) >= _TOOL_EVENT_IMAGE_LIMIT:
            break
    return urls
'''


# The path->media-id resolver the tool-event block calls. Like the block below
# it, it lives in an UPSTREAM-owned module (same lesson as media delivery): if
# an upgrade drops it, tool frames degrade to no-images silently — so the rule
# guarantees both symbols, each probed separately.
_MEDIA_ID_FOR_PATH_BLOCK = r'''def media_id_for_path(raw: str, roots) -> str | None:
    """The media-proxy id (URL-quoted path relative to a served root) for an absolute file path
    the hub can actually serve; None when the file is missing or sits outside every media root.
    ``roots`` is the caller-provided list of served root Paths (api_server keeps that list)."""
    import urllib.parse as _urlparse

    try:
        candidate = Path(str(raw or "").strip()).expanduser()
        if not candidate.is_file():
            return None
        resolved = candidate.resolve()
    except Exception:
        return None
    for root in roots():
        try:
            rel = resolved.relative_to(Path(root).resolve())
        except ValueError:
            continue
        return _urlparse.quote(rel.as_posix(), safe="")
    return None
'''


# Rebuilds the v119-era history rehydration (its original code is gone, lost
# with the pre-slimming api_server generation): persisted user-image rows carry
# ``[Image attached at: <abs path>]`` hint lines; the chat history endpoint must
# hand clients image_url parts instead, or the apps print the raw path.
_HISTORY_REHYDRATE_BLOCK = r'''def history_rehydrate_inline_images(content, roots):
    """Turn persisted user-image hint lines back into ``image_url`` parts.

    Returns the parts list when at least one hinted path is servable by the
    media proxy; returns None (leave the stored row untouched) otherwise.
    Non-servable hints stay inline in the text part."""
    import re as _re

    if not isinstance(content, str) or "[Image attached at: " not in content:
        return None
    images = []
    text = content
    for match in _re.finditer(r'\[Image attached at: ([^\]]+)\]', content):
        media_id = media_id_for_path(match.group(1).strip(), roots)
        if media_id is None:
            continue
        text = text.replace(match.group(0), "", 1)
        images.append({"type": "image_url", "image_url": {"url": f"/v1/media/{media_id}"}})
    if not images:
        return None
    text = _re.sub(r'\n{3,}', "\n\n", text).strip()
    parts = ([{"type": "text", "text": text}] if text else []) + images
    return parts
'''


def _patch_session_api_media_tool_images_v1(text: str) -> tuple[str, list[str]]:
    """SOFT presentation rule on the media module: guarantee the symbols the image
    features need (``media_id_for_path`` resolver, ``tool_event_images`` entry
    point, ``history_rehydrate_inline_images`` for chat history).

    Pure appends behind per-symbol probes, so there is no anchor that could
    move: an upstream regeneration of the module re-adds exactly what is
    missing on the next pass; a module that already defines them is left
    byte-identical.
    """
    changes: list[str] = []
    if "def media_id_for_path(" not in text:
        text = text.rstrip("\n") + "\n\n\n" + _MEDIA_ID_FOR_PATH_BLOCK
        changes.append("session_api_media: media_id_for_path resolver")
    if "def history_rehydrate_inline_images(" not in text:
        text = text.rstrip("\n") + "\n\n\n" + _HISTORY_REHYDRATE_BLOCK
        changes.append("session_api_media: history_rehydrate_inline_images resolver")
    if "def tool_event_images(" not in text:
        text = text.rstrip("\n") + "\n\n\n" + _SESSION_API_MEDIA_TOOL_IMAGES_BLOCK
        changes.append("session_api_media: tool_event_images resolver")
    return text, changes


def _patch_tool_event_images_v1(text: str) -> tuple[str, list[str]]:
    """SOFT presentation rule on the session chat stream: ``tool.started``/
    ``tool.completed``/``tool.failed`` frames carry an ``images`` list next to
    ``args`` — the pictures those args point at, resolved by the media module —
    so a client can SHOW what the agent is looking at while the tool runs
    (HermesChat tool card, v150).

    Soft by design (purely presentational): when the upstream anchor moved, the
    frames stay exactly as upstream wrote them, no raise. Idempotent via the
    call-site marker; the try/except keeps a broken resolver from ever
    breaking a live tool frame.
    """
    if "tool_event_images(args, _hermes_hub_media_roots)" in text:
        return text, []
    inject = (
        '                # The picture the agent is putting in front of its eyes: when the tool\n'
        '                # args reference an image (vision_analyze, I2I tools, delegate images)\n'
        '                # the event carries fetchable media-proxy URLs, so a client can SHOW\n'
        '                # what is being looked at while the tool runs (HermesChat tool card).\n'
        '                try:\n'
        '                    from gateway.session_api_media import tool_event_images\n'
        '                    images = tool_event_images(args, _hermes_hub_media_roots)\n'
        '                except Exception:\n'
        '                    images = []\n'
        '                if images:\n'
        '                    payload["images"] = images\n'
    )
    anchor = (
        '                events.enqueue(event_name, {"message_id": message_id, '
        '"tool_name": tool_name, "preview": preview, "args": args})\n'
    )
    payload_anchor = (
        '                payload = {"message_id": message_id, "tool_name": tool_name, '
        '"preview": preview, "args": args}\n'
    )
    if anchor in text:
        replacement = payload_anchor + inject + '                events.enqueue(event_name, payload)\n'
        text = text.replace(anchor, replacement, 1)
        return text, ["chat stream tool events carry the images their args point at"]
    # Upstream >= 2026-12-24 (v0.23.x): the payload dict is built first, then
    # tool_call_id is added and the enqueue happens at the end. Inject right
    # after the dict so the images ride in every later mutation.
    if payload_anchor in text:
        text = text.replace(payload_anchor, payload_anchor + inject, 1)
        return text, ["chat stream tool events carry the images their args point at"]
    return text, []


# --------------------------------------------------------------------------
# Session-home fallback (regola 2026-12-19): un id di sessione appartiene a un
# solo profilo. Una rotta di lane (/p/<profile>/api/sessions/<id>...) legge
# solo lo store di quel profilo, quindi una chat creata sotto un bot e aperta
# sotto un altro risponde 404 "session_not_found" e dal client diventa
# irraggiungibile (osservato sull'app: chat del profilo core riaperte dalla
# lane coder). La regola delega a un modulo generato accanto ad api_server.py:
# sull'miss cerca il profilo owner nel registry delle autorita' e installa
# quello store come override request-scoped, cosi' messaggi e continuazione
# leggono dove vive la riga. Il costo e' pagato solo sull'miss; gateway non
# multiplexati non hanno altre autorita' e restano con il comportamento
# upstream. Le due sostituzioni (_get_existing_session_or_404 + _store_beside)
# entrano insieme o per niente: da sola la prima servirebbe una trascrizione
# vuota (riga dall'owner, messaggi dalla lane) al posto del 404, che e' una
# bugia peggiore dell'errore.
# --------------------------------------------------------------------------
SESSION_HOME_MODULE_NAME = "hermes_hub_session_home.py"
_SESSION_HOME_GET_MARKER = "from gateway.platforms.hermes_hub_session_home import resolve_session_home"
_SESSION_HOME_STORE_MARKER = "from gateway.platforms.hermes_hub_session_home import store_override"

_SESSION_HOME_GET_ANCHOR = '''        store = self._store_beside(await self._ensure_store_async())
        if store is None:
            return None, self._session_db_unavailable()
        session = await store.aio.sessions.get(session_id)
        if session is None:
            return None, _error_response(f"Session not found: {session_id}", 404, code="session_not_found")
'''
_SESSION_HOME_GET_NEW = '''        store = self._store_beside(await self._ensure_store_async())
        if store is None:
            return None, self._session_db_unavailable()
        session = await store.aio.sessions.get(session_id)
        # HERMES_HUB_SESSION_HOME_BEGIN
        # A session id belongs to exactly one profile: on a miss in the lane
        # store, ask the session-authority registry who owns the id before
        # answering 404. A hit installs the owning store as the request-scoped
        # store_override so the rest of the request reads the same rows.
        if session is None:
            from gateway.platforms.hermes_hub_session_home import resolve_session_home
            session = resolve_session_home(self, session_id)
        # HERMES_HUB_SESSION_HOME_END
        if session is None:
            return None, _error_response(f"Session not found: {session_id}", 404, code="session_not_found")
'''
_SESSION_HOME_STORE_ANCHOR = '''        from gateway.platforms.api_server_store import adapter_persistence
        return None if db is None or (store := adapter_persistence(self)) is None else _api_drain.wrap_store_aio(store, _api_drain.drain_gate(self))'''
_SESSION_HOME_STORE_NEW = '''        from gateway.platforms.api_server_store import adapter_persistence
        # HERMES_HUB_SESSION_HOME_BEGIN
        from gateway.platforms.hermes_hub_session_home import store_override
        store = store_override()
        if store is None:
            store = adapter_persistence(self)
        # HERMES_HUB_SESSION_HOME_END
        return None if db is None or store is None else _api_drain.wrap_store_aio(store, _api_drain.drain_gate(self))'''


def _find_session_home_module_target(api_server_path: Path) -> Path:
    """Il modulo hub accanto ad api_server.py (esiste solo dopo la prima apply)."""
    return api_server_path.with_name(SESSION_HOME_MODULE_NAME)


def _session_home_module_text() -> str:
    """Sorgente completa del modulo session-home; il marker in testa e' contrattuale."""
    return r'''# HERMES_HUB_SESSION_HOME_V1
"""Cross-profile session-home resolution for session routes (Hermes Hub addition).

A session id belongs to exactly one profile store, and a profile-scoped route
(``/p/<profile>/api/sessions/{id}`` and friends) reads only that profile's
store. A client that names an exact id created under another bot therefore
gets ``404 session_not_found`` and the chat becomes unreachable from the
current lane. ``resolve_session_home`` is the adapter's miss-path: it asks the
session-authority registry which profile owns the id, caches the answer (an id
never changes owner), and installs the owning store as a request-scoped
``store_override()`` — a ContextVar, so it lives exactly as long as the
request task — which keeps follow-up reads (messages, single message, chat
continuation) on the store the row came from.

The module is pure logic: no HTTP, no listener, no upstream symbols at import
time. ``gateway.session_authorities`` is imported lazily inside the function,
so a checkout without the multiplexing registry degrades to "no other owner"
and the upstream 404 stands.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar

logger = logging.getLogger(__name__)

_owner_by_session: dict[str, str] = {}
_MAX_CACHE = 4096

_store_override: ContextVar = ContextVar("hermes_hub_session_store_override", default=None)


def store_override():
    """The owning profile's persistence for the current request, or None."""
    return _store_override.get()


def _record_from(authority, session_id: str):
    sessions = getattr(authority, "sessions", None)
    persistence = getattr(authority, "persistence", None)
    if sessions is None or persistence is None:
        return None
    try:
        return sessions.get(session_id)
    except Exception:  # a store that cannot answer is simply not the owner
        logger.debug("hermes_hub_session_home: store lookup failed for %r", session_id,
                     exc_info=True)
        return None


def resolve_session_home(adapter, session_id: str):
    """Return the session record from the profile that owns *session_id*, else None.

    On a hit the owning authority's persistence becomes this request's
    ``store_override()``. The lookup is synchronous on purpose: a ContextVar
    set inside ``asyncio.to_thread`` would not propagate back to the request
    task, and each probe is one indexed SELECT per authority, paid only on a
    lane miss.
    """
    runner = getattr(adapter, "gateway_runner", None)
    if runner is None or not session_id:
        return None
    try:
        from gateway.session_authorities import all_authorities, authority_for_home
    except Exception:
        return None
    cached_home = _owner_by_session.get(session_id)
    if cached_home is not None:
        authority = authority_for_home(runner, cached_home)
        record = _record_from(authority, session_id) if authority is not None else None
        if record is None:
            _owner_by_session.pop(session_id, None)
        else:
            _store_override.set(authority.persistence)
            return record
    for authority in all_authorities(runner):
        record = _record_from(authority, session_id)
        if record is None:
            continue
        home = getattr(authority, "profile_id", None)
        if home is not None and len(_owner_by_session) < _MAX_CACHE:
            _owner_by_session[session_id] = str(home)
        _store_override.set(authority.persistence)
        logger.info("hermes_hub_session_home: %s is owned by %s; serving this request "
                    "from its store", session_id, home or "<launch>")
        return record
    return None
'''


def _patch_session_home_v1(text: str) -> tuple[str, list[str]]:
    """Entrambe le sostituzioni insieme o per niente (vedi commento sopra)."""
    changes: list[str] = []
    get_done = _SESSION_HOME_GET_MARKER in text
    store_done = _SESSION_HOME_STORE_MARKER in text
    if get_done and store_done:
        return text, changes
    if get_done or store_done:
        raise PatchError(
            "Hermes Hub session-home block is half-applied and the missing half's "
            "anchor is gone: lane/owner mix would answer an empty transcript")
    if text.count(_SESSION_HOME_GET_ANCHOR) != 1 or text.count(_SESSION_HOME_STORE_ANCHOR) != 1:
        # Layout without both exact bodies: upstream moved the method, or a
        # pre-multiplex checkout. Keep the upstream per-profile 404.
        return text, changes
    text = text.replace(_SESSION_HOME_GET_ANCHOR, _SESSION_HOME_GET_NEW, 1)
    text = text.replace(_SESSION_HOME_STORE_ANCHOR, _SESSION_HOME_STORE_NEW, 1)
    changes.append("session-home fallback on session routes")
    return text, changes


def _find_api_server_store_target(api_server_path: Path) -> Path | None:
    """Sibling of the api_server target: the store module that serves
    GET /api/sessions/{id}/messages. None when the layout has no such file."""
    candidate = Path(api_server_path).resolve().parent / "api_server_store.py"
    return candidate if candidate.is_file() else None


# History image rehydration on the messages endpoint (same lost feature as the
# media-module resolver above): the store builds rows with the raw persisted
# content, so user attachments would show as path text in the clients.
_STORE_MESSAGES_OLD = (
    '    return json_response({\n'
    '        "object": "list", "session_id": resolved_id,\n'
    '        "data": [adapter._message_response(m.as_wire_row()) for m in page.rows],\n'
    '        "pagination": pagination,\n'
    '    })\n'
)
_STORE_MESSAGES_NEW = (
    '    data = [adapter._message_response(m.as_wire_row()) for m in page.rows]\n'
    '    try:\n'
    '        # Presentation only: user rows persist attachments as "[Image attached at:\n'
    '        # <path>]" hint lines; turn servable ones back into image_url parts so the\n'
    '        # clients show the picture instead of printing the path. Any failure leaves\n'
    '        # the rows exactly as stored.\n'
    '        from gateway.session_api_media import history_rehydrate_inline_images\n'
    '        from gateway.platforms.api_server import _hermes_hub_media_roots\n'
    '        for row in data:\n'
    '            if row.get("role") != "user":\n'
    '                continue\n'
    '            content = history_rehydrate_inline_images(row.get("content"), _hermes_hub_media_roots)\n'
    '            if content is not None:\n'
    '                row["content"] = content\n'
    '    except Exception:\n'
    '        pass\n'
    '    return json_response({\n'
    '        "object": "list", "session_id": resolved_id,\n'
    '        "data": data,\n'
    '        "pagination": pagination,\n'
    '    })\n'
)


def _patch_api_store_history_images_v1(text: str) -> tuple[str, list[str]]:
    """SOFT presentation rule on GET /api/sessions/{id}/messages (store module).

    Idempotent via the call-site marker; soft like every presentation rule: an
    upstream layout change moves the anchor, the endpoint keeps upstream output.
    """
    if "history_rehydrate_inline_images(" in text:
        return text, []
    if _STORE_MESSAGES_OLD not in text:
        return text, []
    text = text.replace(_STORE_MESSAGES_OLD, _STORE_MESSAGES_NEW, 1)
    return text, ["messages history rehydrates user-image hints into image_url parts"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", help="Path to gateway/platforms/api_server.py")
    parser.add_argument("--check", action="store_true", help="Validate patchability without writing")
    args = parser.parse_args()

    target = _find_target(args.target)
    original = target.read_text(encoding="utf-8")
    patched, changes = _patch_text(original)
    helper_target = _find_agent_chat_completion_helpers(target)
    helper_original = None
    helper_patched = None
    helper_changes: list[str] = []
    if helper_target is not None:
        helper_original = helper_target.read_text(encoding="utf-8")
        helper_patched, helper_changes = _patch_agent_chat_completion_helpers(helper_original)
    else:
        helper_changes = ["agent chat_completion_helpers.py not found; raw llama progress passthrough skipped"]

    fw_target = _find_faster_whisper_audio()
    fw_original = None
    fw_patched = None
    fw_changes: list[str] = []
    if fw_target is not None:
        fw_original = fw_target.read_text(encoding="utf-8")
        fw_patched, fw_changes = _patch_faster_whisper_audio(fw_original)
    else:
        fw_changes = ["faster_whisper/audio.py not found; PyAV compat patch skipped"]

    if args.check:
        actionable_helper_changes = [
            change for change in helper_changes
            if not change.endswith("not found; raw llama progress passthrough skipped")
        ]
        actionable_fw_changes = [
            change for change in fw_changes
            if not change.endswith("not found; PyAV compat patch skipped")
        ]
        state = "already patched" if not changes and not actionable_helper_changes and not actionable_fw_changes else "patchable"
        print(f"Hermes native gateway patch {state}: {target}")
        if changes:
            for change in changes:
                print(f"- {change}")
        if helper_target is not None:
            print(f"Hermes Agent stream helper: {helper_target}")
            for change in helper_changes:
                print(f"- {change}")
        else:
            print("- agent chat_completion_helpers.py not found; raw llama progress passthrough skipped")
        if fw_target is not None:
            print(f"faster-whisper audio: {fw_target}")
            for change in fw_changes:
                print(f"- {change}")
        else:
            print("- faster_whisper/audio.py not found; PyAV compat patch skipped")
        return 0

    actionable_helper_changes = [
        change for change in helper_changes
        if not change.endswith("not found; raw llama progress passthrough skipped")
    ]
    actionable_fw_changes = [
        change for change in fw_changes
        if not change.endswith("not found; PyAV compat patch skipped")
    ]

    if not changes and not actionable_helper_changes and not actionable_fw_changes:
        print(f"Hermes native gateway already patched: {target}")
        if helper_target is not None:
            print(f"Hermes Agent stream helper already patched: {helper_target}")
        if fw_target is not None:
            print(f"faster-whisper audio already patched: {fw_target}")
        return 0

    updates: list[tuple[Path, str]] = []
    if changes:
        updates.append((target, patched))
    if helper_target is not None and actionable_helper_changes and helper_patched is not None:
        updates.append((helper_target, helper_patched))
    if fw_target is not None and actionable_fw_changes and fw_patched is not None:
        updates.append((fw_target, fw_patched))

    backups = _write_compiled_transaction(updates)

    if changes:
        print(f"Hermes native gateway patched: {target}")
        print(f"Backup: {backups[target]}")
    else:
        print(f"Hermes native gateway already patched: {target}")
    for change in changes:
        print(f"- {change}")
    if helper_target is not None and actionable_helper_changes:
        print(f"Hermes Agent stream helper patched: {helper_target}")
        print(f"Backup: {backups[helper_target]}")
        for change in helper_changes:
            print(f"- {change}")
    elif helper_target is not None:
        print(f"Hermes Agent stream helper already patched: {helper_target}")
    else:
        print("- agent chat_completion_helpers.py not found; raw llama progress passthrough skipped")
    if fw_target is not None and actionable_fw_changes:
        print(f"faster-whisper audio patched: {fw_target}")
        print(f"Backup: {backups[fw_target]}")
        for change in fw_changes:
            print(f"- {change}")
    elif fw_target is not None:
        print(f"faster-whisper audio already patched: {fw_target}")
    else:
        print("- faster_whisper/audio.py not found; PyAV compat patch skipped")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
def _patch_agent_runtime_and_correlation_v1(text: str) -> tuple[str, list[str]]:
    """Compose correlation and AgentRuntime around unchanged upstream logic."""

    changes: list[str] = []
    if _AGENT_RUNTIME_MARKER not in text:
        legacy_method = "    async def _run_agent(\n"
        if legacy_method not in text:
            raise PatchError("Hermes Agent _run_agent anchor not found")
        text = text.replace(
            legacy_method,
            "    async def _hermes_hub_legacy_run_agent(\n",
            1,
        )
        wrapper_anchor = "\n    # ------------------------------------------------------------------\n    # /v1/runs"
        if wrapper_anchor not in text:
            # Hermes 6f7 moved /v1/runs to a dedicated module and exposes thin
            # delegators after _run_agent instead of the legacy section header.
            wrapper_anchor = "\n    # -- /v1/runs, room grants, room dispatch: thin delegators"
        wrapper = r'''    # HERMES_HUB_AGENT_RUNTIME_ADAPTER_V1
    async def _run_agent(
        self,
        user_message: str,
        conversation_history: List[Dict[str, str]],
        ephemeral_system_prompt: Optional[str] = None,
        session_id: Optional[str] = None,
        stream_delta_callback=None,
        tool_progress_callback=None,
        tool_start_callback=None,
        tool_complete_callback=None,
        agent_ref: Optional[list] = None,
        gateway_session_key: Optional[str] = None,
        route: Optional[Dict[str, Any]] = None,
        request_id: Optional[str] = None,
        correlation_id: Optional[str] = None,
        run_id: Optional[str] = None,
        relay_metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> tuple:
        from hermes_hub_gateway.adapters.hermes.agent_runtime import AgentRunRequest

        context = _hermes_hub_request_context()
        legacy_kwargs = {
            "user_message": user_message,
            "conversation_history": conversation_history,
            "ephemeral_system_prompt": ephemeral_system_prompt,
            "session_id": session_id,
            "stream_delta_callback": stream_delta_callback,
            "tool_progress_callback": tool_progress_callback,
            "tool_start_callback": tool_start_callback,
            "tool_complete_callback": tool_complete_callback,
            "agent_ref": agent_ref,
            "gateway_session_key": gateway_session_key,
            "route": route,
            **kwargs,
        }
        request = AgentRunRequest(
            request_id=request_id or context.request_id,
            correlation_id=correlation_id or context.correlation_id,
            prompt=user_message,
            model=str((route or {}).get("model") or getattr(self, "_model_name", "hermes-agent")),
            preferred_protocol="hermes-native",
            run_id=run_id or session_id,
            metadata={
                "surface": "hermes-gateway",
                "_hermes_hub_legacy_kwargs": legacy_kwargs,
                "relay_metadata": relay_metadata or {},
                "extra_kwargs": sorted(kwargs.keys()),
            },
        )
        adapter_result = await _hermes_hub_agent_runtime_adapter(self).run(request)
        if isinstance(adapter_result.result, tuple) and len(adapter_result.result) == 2:
            return adapter_result.result
        return (
            {"final_response": adapter_result.text},
            dict(adapter_result.usage or {}),
        )
'''
        if wrapper_anchor not in text:
            raise PatchError("Hermes Agent runtime wrapper anchor not found")
        text = text.replace(wrapper_anchor, wrapper + wrapper_anchor, 1)
        changes.append("AgentRuntime adapter composition over upstream agent loop")

    # The wrapper is a one-shot block: already-patched gateways must also receive
    # the streaming control kwargs (active_run_id, steer/approval callbacks).
    legacy_controls_anchor = '''            "route": route,
        }
        request = AgentRunRequest('''
    if _AGENT_RUNTIME_MARKER in text and legacy_controls_anchor in text:
        text = text.replace(
            legacy_controls_anchor,
            '''            "route": route,
            **kwargs,
        }
        request = AgentRunRequest(''',
            1,
        )
        changes.append("AgentRuntime forwards run control kwargs")

    if _CORRELATION_RUNTIME_MARKER not in text:
        runtime = r'''# HERMES_HUB_CORRELATION_RUNTIME_V1
# HERMES_HUB_CORRELATION_SYSPATH_V1 (2026-12-17): the isolated (-I) launcher
# ignores the unit's PYTHONPATH, so the startup path must resolve the packaged
# Hub root itself before its first hub import — same resolution order as
# _hermes_hub_gateway_runtime_store() below, kept as a standalone helper so no
# store/side effects run at listener startup.
def _hermes_hub_gateway_ensure_syspath() -> None:
    import sys as _sys
    from pathlib import Path as _Path
    roots = []
    configured = os.environ.get("HERMES_HUB_GATEWAY_PACKAGE", "").strip()
    if configured:
        roots.append(_Path(configured).expanduser())
    roots.extend([
        _Path.home() / ".local" / "share" / "hermes-hub-gateway" / "current",
        _Path(__file__).resolve().parent,
    ])
    for root in roots:
        for candidate in (root, root / "scripts"):
            if (candidate / "hermes_hub_gateway").is_dir():
                selected = str(candidate)
                if selected in _sys.path:
                    _sys.path.remove(selected)
                _sys.path.insert(0, selected)
                return


def _hermes_hub_request_context(request=None):
    from hermes_hub_gateway.adapters.hermes.correlation_runtime import request_context
    return request_context(request)


def _hermes_hub_bind_request_context(request):
    from hermes_hub_gateway.adapters.hermes.correlation_runtime import bind_request_context
    return bind_request_context(request)


def _hermes_hub_agent_runtime_adapter(owner):
    from hermes_hub_gateway.adapters.hermes.agent_runtime import adapter_for_legacy_owner
    return adapter_for_legacy_owner(owner)


async def _hermes_hub_correlation_middleware(request, handler):
    from hermes_hub_gateway.adapters.hermes.correlation_runtime import correlation_middleware
    return await correlation_middleware(request, handler)


def _hermes_hub_install_correlation_runtime():
    _hermes_hub_gateway_ensure_syspath()
    from hermes_hub_gateway.adapters.hermes.correlation_runtime import install
    return install(web)
'''
        text += "\n\n" + runtime.rstrip() + "\n"
        changes.append("request/correlation bridge and canonical SSE envelope runtime")

    app_anchor = "            self._app = web.Application(middlewares=mws, client_max_size=MAX_REQUEST_BYTES)\n"
    middleware_line = "            mws.append(web.middleware(_hermes_hub_correlation_middleware))\n"
    if middleware_line not in text and app_anchor in text:
        text = text.replace(
            app_anchor,
            "            _hermes_hub_install_correlation_runtime()\n"
            + middleware_line
            + app_anchor,
            1,
        )
        changes.append("correlation middleware composition")
    return text, changes


voiceprint_runtime = r'''_VOICEPRINT_LOCK = threading.Lock()
_VOICEPRINT_ENROLL = {"remaining": 0, "samples": []}
_VOICEPRINT_JUST_ENROLLED = False
_VOICEPRINT_PATH = os.path.expanduser("~/.hermes/voiceprint.json")


def _voiceprint_enabled() -> bool:
    return str(os.environ.get("HERMES_VOICEPRINT_ENABLED", "1")).lower() not in {"0", "false", "no", "off"}


def _voiceprint_url() -> str:
    return str(os.environ.get("HERMES_VOICEPRINT_URL", "http://127.0.0.1:8013")).rstrip("/")


def _voiceprint_threshold() -> float:
    try:
        return float(os.environ.get("HERMES_VOICEPRINT_THRESHOLD", "0.55"))
    except (TypeError, ValueError):
        return 0.55


def _voiceprint_embed(path: str) -> list:
    import urllib.request as _urllib_request

    with open(path, "rb") as handle:
        audio = handle.read()
    request = _urllib_request.Request(
        _voiceprint_url() + "/embed",
        data=audio,
        method="POST",
        headers={"Content-Type": "audio/wav"},
    )
    timeout = float(os.environ.get("HERMES_VOICEPRINT_TIMEOUT_SECONDS", "20"))
    with _urllib_request.urlopen(request, timeout=timeout) as response:
        if response.status != 200:
            raise RuntimeError(f"voiceprint HTTP {response.status}")
        payload = json.loads(response.read().decode("utf-8"))
    embedding = [float(item) for item in payload.get("embedding") or []]
    if len(embedding) < 32:
        raise RuntimeError("voiceprint embedding too short")
    return embedding


def _voiceprint_cosine(left: list, right: list) -> float:
    if len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = sum(a * a for a in left) ** 0.5
    right_norm = sum(b * b for b in right) ** 0.5
    if left_norm <= 0 or right_norm <= 0:
        return 0.0
    return dot / (left_norm * right_norm)


def _voiceprint_load() -> list:
    try:
        with open(_VOICEPRINT_PATH, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        embedding = [float(item) for item in payload.get("embedding") or []]
        return embedding if len(embedding) >= 32 else []
    except Exception:
        return []


def _voiceprint_save(embedding: list) -> None:
    import tempfile as _tempfile

    directory = os.path.dirname(_VOICEPRINT_PATH)
    os.makedirs(directory, exist_ok=True)
    payload = {
        "embedding": embedding,
        "samples": 3,
        "threshold": _voiceprint_threshold(),
        "updated_at": time.time(),
    }
    with _tempfile.NamedTemporaryFile("w", delete=False, dir=directory, encoding="utf-8") as handle:
        json.dump(payload, handle)
        temp_name = handle.name
    os.replace(temp_name, _VOICEPRINT_PATH)


def _voiceprint_begin_enrollment(samples: int = 3) -> None:
    global _VOICEPRINT_JUST_ENROLLED
    with _VOICEPRINT_LOCK:
        _VOICEPRINT_ENROLL["remaining"] = max(1, int(samples))
        _VOICEPRINT_ENROLL["samples"] = []
        _VOICEPRINT_JUST_ENROLLED = False


def _voiceprint_enrollment_active() -> bool:
    with _VOICEPRINT_LOCK:
        return int(_VOICEPRINT_ENROLL.get("remaining") or 0) > 0


def _voiceprint_enrollment_add(embedding: list) -> bool:
    global _VOICEPRINT_JUST_ENROLLED
    with _VOICEPRINT_LOCK:
        remaining = int(_VOICEPRINT_ENROLL.get("remaining") or 0)
        if remaining <= 0:
            return False
        samples = _VOICEPRINT_ENROLL.setdefault("samples", [])
        samples.append(embedding)
        remaining -= 1
        _VOICEPRINT_ENROLL["remaining"] = remaining
        if remaining > 0:
            return False
        average = [
            sum(sample[index] for sample in samples) / len(samples)
            for index in range(len(samples[0]))
        ]
        norm = sum(value * value for value in average) ** 0.5
        if norm > 0:
            average = [value / norm for value in average]
        _voiceprint_save(average)
        _VOICEPRINT_JUST_ENROLLED = True
        print(f"[voiceprint] enrolled from {len(samples)} samples", flush=True)
        return True


def _voiceprint_take_just_enrolled() -> bool:
    global _VOICEPRINT_JUST_ENROLLED
    with _VOICEPRINT_LOCK:
        value = _VOICEPRINT_JUST_ENROLLED
        _VOICEPRINT_JUST_ENROLLED = False
        return value


def _voiceprint_delete() -> None:
    try:
        os.unlink(_VOICEPRINT_PATH)
    except FileNotFoundError:
        pass


def _voiceprint_is_enroll_command(text: str) -> bool:
    lowered = " ".join(str(text or "").lower().split())
    return any(
        phrase in lowered
        for phrase in ("impara la mia voce", "registra la mia voce", "voiceprint")
    )


def _voiceprint_check(path: str, text: str) -> tuple[bool, float | None]:
    if not _voiceprint_enabled():
        return True, None
    if _voiceprint_is_enroll_command(text):
        return True, None
    if _voiceprint_enrollment_active():
        try:
            embedding = _voiceprint_embed(path)
            _voiceprint_enrollment_add(embedding)
        except Exception as exc:
            print(f"[voiceprint] enrollment embed failed: {exc}", flush=True)
        return True, None
    stored = _voiceprint_load()
    if not stored:
        return True, None
    try:
        embedding = _voiceprint_embed(path)
        score = _voiceprint_cosine(stored, embedding)
        threshold = _voiceprint_threshold()
        allowed = score >= threshold
        print(
            f"[voiceprint] score={score:.3f} threshold={threshold:.2f} allowed={allowed}",
            flush=True,
        )
        return allowed, score
    except Exception as exc:
        print(f"[voiceprint] verifier unavailable, allowing: {exc}", flush=True)
        return True, None


'''
