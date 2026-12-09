"""Persist Jarvis voice/glasses transcripts as Hermes chats.

Frames, audio and the perception bus are never persisted. Only the text
transcript is written into the jarvis profile's Hermes state DB, so the
conversation appears in the Jarvis chat list. Enabled by default; set
HERMES_JARVIS_PERSIST_TRANSCRIPT=false to disable.
"""
from __future__ import annotations

import logging
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

_LOG = logging.getLogger("hermes_hub_gateway.jarvis_persistence")


def _enabled() -> bool:
    raw = str(os.environ.get("HERMES_JARVIS_PERSIST_TRANSCRIPT", "1")).strip().lower()
    return raw not in {"0", "false", "no", "off", "disabled"}


def _profile_home() -> Path:
    root = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes")).expanduser()
    profile = str(os.environ.get("HERMES_JARVIS_PROFILE", "jarvis")).strip() or "jarvis"
    return root / "profiles" / profile


def _default_model() -> str:
    return str(os.environ.get("HERMES_JARVIS_PERSIST_MODEL", "qwen4-35b-a3b-gsq-rco-uncensored")).strip()


def _title(turns: list[tuple[str, str]]) -> str:
    for role, content in turns:
        if role == "user":
            text = re.sub(r"\s+", " ", content).strip()
            if text:
                return text[:80]
    return "Jarvis · " + datetime.now().astimezone().strftime("%d/%m %H:%M")


def persist_jarvis_session(
    session: Mapping[str, Any],
    *,
    profile_home: str | Path | None = None,
    db_path: str | Path | None = None,
    model: str | None = None,
) -> str | None:
    """Write the text transcript to the jarvis profile; return the new chat id."""
    if not _enabled():
        return None
    turns: list[tuple[str, str]] = []
    for item in session.get("transcript") or []:
        if not isinstance(item, Mapping):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = item.get("content")
        if role not in {"user", "assistant"} or not isinstance(content, str):
            continue
        content = content.strip()
        if content:
            turns.append((role, content))
    if not any(role == "user" for role, _ in turns):
        return None
    sid = "jarvis_" + str(session.get("id") or uuid.uuid4().hex)
    if db_path is not None:
        path = Path(db_path).expanduser()
    else:
        path = (Path(profile_home).expanduser() if profile_home is not None else _profile_home()) / "state.db"
    if not path.is_file():
        _LOG.warning("Jarvis persistence skipped: %s missing", path)
        return None
    title = _title(turns)
    model_name = (model or str(session.get("model") or "") or _default_model()).strip()
    try:
        from hermes_state import SessionDB
        with SessionDB(path) as db:
            if db.get_session(sid):
                return sid
            db.create_session(
                sid,
                source="api_server",
                model=model_name,
                session_key=f"agent:jarvis:api_server:dm:{sid}",
                chat_id=sid,
                chat_type="dm",
                display_name=title,
                model_config={"provider": "custom", "base_url": "http://127.0.0.1:18451/v1", "jarvis": True},
            )
            db.set_session_title(sid, title)
            for role, content in turns:
                db.append_message(sid, role=role, content=content)
            db.end_session(sid, "jarvis_session_ended")
        _LOG.info("Jarvis transcript persisted as %s (%d messages)", sid, len(turns))
        return sid
    except Exception as exc:
        _LOG.warning("Jarvis transcript persistence failed: %s", exc)
        return None
