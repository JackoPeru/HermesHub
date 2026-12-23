"""CLI composition for the upstream Hermes gateway adapter.

The bootstrap owns target discovery, patch planning, and transaction wiring;
the upstream-specific transformations live in ``adapters.hermes`` so the
public patch script stays a thin launcher.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from ..adapters.hermes import legacy_patcher


@dataclass(frozen=True, slots=True)
class GatewayPatchPlan:
    target: Path
    patched: str
    changes: tuple[str, ...]
    target_changed: bool = False
    route_target: Path | None = None
    route_patched: str | None = None
    route_changed: bool = False
    runs_target: Path | None = None
    runs_preserves_active_tasks: bool = False
    runs_resume_patched: str | None = None
    runs_resume_changed: bool = False
    runs_resume_changes: tuple[str, ...] = ()
    detach_changes: tuple[str, ...] = ()
    detach_routes_changes: tuple[str, ...] = ()
    helper_target: Path | None = None
    helper_patched: str | None = None
    helper_changes: tuple[str, ...] = ()
    # A Hub feature may own a module of its own next to api_server.py. It is
    # generated from the same template that patches the adapter, so it ships in
    # the same transaction (and a fresh checkout gets it on the first apply).
    module_target: Path | None = None
    module_text: str | None = None
    module_changed: bool = False
    # SOFT append rule on upstream's session_api_media module (tool-event image
    # resolver). Not Hub-owned: patched in place like faster_whisper/audio.py.
    session_media_target: Path | None = None
    session_media_patched: str | None = None
    session_media_changed: bool = False
    # SOFT rule on the upstream api_server_store module (history image
    # rehydration for GET /api/sessions/{id}/messages). Also not Hub-owned.
    store_target: Path | None = None
    store_patched: str | None = None
    store_changed: bool = False
    # Generated hub module for the session-home fallback, beside api_server.py
    # (same contract as the botchat module: regenerated on every pass).
    session_module_target: Path | None = None
    session_module_text: str | None = None
    session_module_changed: bool = False

    @property
    def actionable_helper_changes(self) -> tuple[str, ...]:
        return tuple(
            change
            for change in self.helper_changes
            if not change.endswith("not found; raw llama progress passthrough skipped")
        )

    @property
    def actionable_module_changes(self) -> tuple[str, ...]:
        if not self.module_changed or self.module_target is None:
            return ()
        return (f"hub module {self.module_target.name}",)

    @property
    def actionable_session_media_changes(self) -> tuple[str, ...]:
        if (not self.session_media_changed or self.session_media_target is None
                or self.session_media_patched is None):
            return ()
        return (f"session media module {self.session_media_target.name}",)

    @property
    def actionable_store_changes(self) -> tuple[str, ...]:
        if not self.store_changed or self.store_target is None or self.store_patched is None:
            return ()
        return (f"messages store module {self.store_target.name}",)

    @property
    def actionable_session_module_changes(self) -> tuple[str, ...]:
        if not self.session_module_changed or self.session_module_target is None:
            return ()
        return (f"session-home module {self.session_module_target.name}",)


def build_patch_plan(target: Path, helper_target: Path | None = None) -> GatewayPatchPlan:
    original = target.read_text(encoding="utf-8")
    module_target = legacy_patcher._find_botchat_module_target(target)
    module_text = legacy_patcher._botchat_module_text()
    module_original = (
        module_target.read_text(encoding="utf-8") if module_target.is_file() else None
    )
    module_changed = module_text != module_original
    session_module_target = legacy_patcher._find_session_home_module_target(target)
    session_module_text = legacy_patcher._session_home_module_text()
    session_module_original = (
        session_module_target.read_text(encoding="utf-8") if session_module_target.is_file() else None
    )
    session_module_changed = session_module_text != session_module_original
    route_target = legacy_patcher._find_openai_routes_target(target)
    route_original = route_target.read_text(encoding="utf-8") if route_target is not None else None
    runs_target = legacy_patcher._find_runs_module_target(target)
    runs_original = runs_target.read_text(encoding="utf-8") if runs_target is not None else None
    if runs_original is None:
        runs_resume_patched: str | None = None
        runs_resume_changed = False
        runs_resume_changes: tuple[str, ...] = (
            "run lifecycle module not found; persistent resume patch skipped",)
    else:
        runs_resume_patched, resume_changes = legacy_patcher._patch_runs_resume(runs_original)
        runs_resume_patched, run_phase_changes = legacy_patcher._patch_run_phase_runs_v1(runs_resume_patched)
        resume_changes.extend(run_phase_changes)
        runs_resume_changed = runs_resume_patched != runs_original
        runs_resume_changes = tuple(resume_changes)
    session_media_target = legacy_patcher._find_session_api_media_target(target)
    session_media_patched: str | None = None
    session_media_changed = False
    if session_media_target is not None:
        session_media_original = session_media_target.read_text(encoding="utf-8")
        session_media_patched, _sm_changes = legacy_patcher._patch_session_api_media_tool_images_v1(
            session_media_original)
        session_media_changed = session_media_patched != session_media_original
    store_target = legacy_patcher._find_api_server_store_target(target)
    store_patched: str | None = None
    store_changed = False
    if store_target is not None:
        store_original = store_target.read_text(encoding="utf-8")
        store_patched, _store_changes = legacy_patcher._patch_api_store_history_images_v1(
            store_original)
        store_changed = store_patched != store_original
    if route_original is None and runs_original is None:
        patched, changes = legacy_patcher._patch_text(original)
        route_patched = None
    else:
        patched, route_patched, changes = legacy_patcher._patch_source_texts(
            original,
            route_original,
            runs_original,
        )
    # Continue-on-disconnect applies on top; a layout without the upstream
    # anchors skips detach only (other patches still apply: unknown body
    # fields are ignored by older gateways, degrading to kill-on-disconnect).
    try:
        patched, detach_changes = legacy_patcher._patch_detach_api_server(patched)
    except legacy_patcher.PatchError as exc:
        detach_changes = (f"continue-on-disconnect skipped for api_server: {exc}",)
    detach_routes_changes: tuple[str, ...] = ()
    detach_routes_base = route_patched if route_patched is not None else route_original
    if route_target is not None and detach_routes_base is not None:
        try:
            route_patched, detach_routes_changes = legacy_patcher._patch_detach_openai_routes(
                detach_routes_base)
        except legacy_patcher.PatchError as exc:
            detach_routes_changes = (f"continue-on-disconnect skipped for openai routes: {exc}",)
    resolved_helper = helper_target if helper_target is not None else legacy_patcher._find_agent_chat_completion_helpers(target)
    if resolved_helper is None:
        return GatewayPatchPlan(
            target=target,
            patched=patched,
            changes=tuple(changes),
            target_changed=patched != original,
            route_target=route_target,
            route_patched=route_patched,
            route_changed=route_patched != route_original if route_patched is not None else False,
            runs_target=runs_target,
            runs_preserves_active_tasks=(
                legacy_patcher._runs_module_preserves_active_tasks(runs_original)
                if runs_original is not None else False
            ),
            runs_resume_patched=runs_resume_patched,
            runs_resume_changed=runs_resume_changed,
            runs_resume_changes=runs_resume_changes,
            detach_changes=detach_changes,
            detach_routes_changes=detach_routes_changes,
            helper_changes=("agent chat_completion_helpers.py not found; raw llama progress passthrough skipped",),
            module_target=module_target,
            module_text=module_text,
            module_changed=module_changed,
            session_module_target=session_module_target,
            session_module_text=session_module_text,
            session_module_changed=session_module_changed,
            session_media_target=session_media_target,
            session_media_patched=session_media_patched,
            session_media_changed=session_media_changed,
            store_target=store_target,
            store_patched=store_patched,
            store_changed=store_changed,
        )

    helper_original = resolved_helper.read_text(encoding="utf-8")
    helper_patched, helper_changes = legacy_patcher._patch_agent_chat_completion_helpers(helper_original)
    return GatewayPatchPlan(
        target=target,
        patched=patched,
        changes=tuple(changes),
        target_changed=patched != original,
        route_target=route_target,
        route_patched=route_patched,
        route_changed=route_patched != route_original if route_patched is not None else False,
        runs_target=runs_target,
        runs_preserves_active_tasks=(
            legacy_patcher._runs_module_preserves_active_tasks(runs_original)
            if runs_original is not None else False
        ),
        runs_resume_patched=runs_resume_patched,
        runs_resume_changed=runs_resume_changed,
        runs_resume_changes=runs_resume_changes,
        detach_changes=detach_changes,
        detach_routes_changes=detach_routes_changes,
        helper_target=resolved_helper,
        helper_patched=helper_patched,
        helper_changes=tuple(helper_changes),
        module_target=module_target,
        module_text=module_text,
        module_changed=module_changed,
        session_module_target=session_module_target,
        session_module_text=session_module_text,
        session_module_changed=session_module_changed,
        session_media_target=session_media_target,
        session_media_patched=session_media_patched,
        session_media_changed=session_media_changed,
        store_target=store_target,
        store_patched=store_patched,
        store_changed=store_changed,
    )


def _actionable_detach_changes(plan: GatewayPatchPlan) -> tuple[str, ...]:
    """Detach changes that actually modify files (skip notices are inert)."""
    return tuple(
        change
        for change in (*plan.detach_changes, *plan.detach_routes_changes)
        if "skipped for " not in change
    )


def _print_check(plan: GatewayPatchPlan) -> None:
    pending = bool(plan.changes or plan.actionable_helper_changes or plan.actionable_module_changes
                   or plan.actionable_session_module_changes)
    state = "already patched" if not pending else "patchable"
    print(f"Hermes native gateway patch {state}: {plan.target}")
    for change in plan.changes:
        print(f"- {change}")
    for change in plan.actionable_module_changes:
        print(f"- {change}")
    for change in plan.actionable_session_module_changes:
        print(f"- {change}")
    for change in plan.actionable_session_media_changes:
        print(f"- {change}")
    for change in plan.actionable_store_changes:
        print(f"- {change}")
    if plan.helper_target is not None:
        print(f"Hermes Agent stream helper: {plan.helper_target}")
        for change in plan.helper_changes:
            print(f"- {change}")
    else:
        print("- agent chat_completion_helpers.py not found; raw llama progress passthrough skipped")
    if plan.route_target is not None:
        print(f"Hermes OpenAI route module: {plan.route_target}")
    if plan.runs_target is not None:
        state = "preserves active run tasks" if plan.runs_preserves_active_tasks else "requires lifecycle patch"
        print(f"Hermes run lifecycle module {state}: {plan.runs_target}")
        for change in plan.runs_resume_changes:
            print(f"- {change}")
    else:
        print("- run lifecycle module not found; persistent resume patch skipped")
    for change in (*plan.detach_changes, *plan.detach_routes_changes):
        print(f"- {change}")


def run_patcher(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", help="Path to gateway/platforms/api_server.py")
    parser.add_argument("--check", action="store_true", help="Validate patchability without writing")
    args = parser.parse_args(argv)

    target = legacy_patcher._find_target(args.target)
    plan = build_patch_plan(target)
    actionable_resume_changes = tuple(
        change for change in plan.runs_resume_changes
        if not change.endswith("persistent resume patch skipped")
    )
    actionable_detach_changes = _actionable_detach_changes(plan)
    actionable_module_changes = plan.actionable_module_changes
    actionable_session_media = plan.actionable_session_media_changes
    actionable_store = plan.actionable_store_changes
    actionable_session_module = plan.actionable_session_module_changes
    if args.check:
        _print_check(plan)
        # Exit status drives rehub-patch.sh: 0 = already patched (skip),
        # 1 = changes pending (apply), anything else = error.
        if (plan.changes or plan.actionable_helper_changes or actionable_resume_changes
                or actionable_detach_changes or actionable_module_changes
                or actionable_session_media or actionable_store
                or actionable_session_module):
            return 1
        return 0

    if (not plan.target_changed and not plan.route_changed and not plan.actionable_helper_changes
            and not actionable_resume_changes and not actionable_detach_changes
            and not actionable_module_changes and not actionable_session_media
            and not actionable_store and not actionable_session_module):
        print(f"Hermes native gateway already patched: {plan.target}")
        if plan.route_target is not None:
            print(f"Hermes OpenAI route module already patched: {plan.route_target}")
        if plan.helper_target is not None:
            print(f"Hermes Agent stream helper already patched: {plan.helper_target}")
        if plan.runs_target is not None:
            print(f"Hermes run lifecycle module already patched: {plan.runs_target}")
        return 0

    updates: list[tuple[Path, str]] = []
    if plan.target_changed:
        updates.append((plan.target, plan.patched))
    if plan.route_target is not None and plan.route_changed and plan.route_patched is not None:
        updates.append((plan.route_target, plan.route_patched))
    if plan.helper_target is not None and plan.actionable_helper_changes and plan.helper_patched is not None:
        updates.append((plan.helper_target, plan.helper_patched))
    if plan.runs_target is not None and actionable_resume_changes and plan.runs_resume_patched is not None:
        updates.append((plan.runs_target, plan.runs_resume_patched))
    module_created = bool(
        plan.module_target is not None and actionable_module_changes
        and not plan.module_target.is_file())
    if plan.module_target is not None and plan.module_changed and plan.module_text is not None:
        # The module belongs to the feature's template, not to the operator: it
        # is regenerated exactly like a marker-bounded block, so an agent update
        # that deletes it on disk gets it back on the next patch pass.
        updates.append((plan.module_target, plan.module_text))
    if (plan.session_media_target is not None and actionable_session_media
            and plan.session_media_patched is not None):
        updates.append((plan.session_media_target, plan.session_media_patched))
    if (plan.store_target is not None and actionable_store
            and plan.store_patched is not None):
        updates.append((plan.store_target, plan.store_patched))
    session_module_created = bool(
        plan.session_module_target is not None and actionable_session_module
        and not plan.session_module_target.is_file())
    if (plan.session_module_target is not None and plan.session_module_changed
            and plan.session_module_text is not None):
        # Same contract as the botchat module: regenerated like a
        # marker-bounded block, so an agent update that deletes it gets it
        # back on the next patch pass.
        updates.append((plan.session_module_target, plan.session_module_text))
    backups = legacy_patcher._write_compiled_transaction(updates)
    if plan.module_target is not None and actionable_module_changes:
        print(f"{'Created' if module_created else 'Updated'} Hub module: {plan.module_target}")
    if plan.session_module_target is not None and actionable_session_module:
        print(f"{'Created' if session_module_created else 'Updated'} Hub module: "
              f"{plan.session_module_target}")
    if actionable_session_media:
        print(f"Updated session media module: {plan.session_media_target}")
    if actionable_store:
        print(f"Updated messages store module: {plan.store_target}")

    if plan.target_changed:
        print(f"Hermes native gateway patched: {plan.target}")
        print(f"Backup: {backups[plan.target]}")
    else:
        print(f"Hermes native gateway already patched: {plan.target}")
    if plan.route_target is not None:
        if plan.route_changed:
            print(f"Hermes OpenAI route module patched: {plan.route_target}")
            print(f"Backup: {backups[plan.route_target]}")
        else:
            print(f"Hermes OpenAI route module already patched: {plan.route_target}")
    for change in plan.changes:
        print(f"- {change}")
    if plan.helper_target is not None and plan.actionable_helper_changes:
        print(f"Hermes Agent stream helper patched: {plan.helper_target}")
        print(f"Backup: {backups[plan.helper_target]}")
        for change in plan.helper_changes:
            print(f"- {change}")
    elif plan.helper_target is not None:
        print(f"Hermes Agent stream helper already patched: {plan.helper_target}")
    else:
        print("- agent chat_completion_helpers.py not found; raw llama progress passthrough skipped")
    if plan.runs_target is not None and actionable_resume_changes:
        print(f"Hermes run lifecycle module patched: {plan.runs_target}")
        print(f"Backup: {backups[plan.runs_target]}")
        for change in plan.runs_resume_changes:
            print(f"- {change}")
    elif plan.runs_target is not None:
        print(f"Hermes run lifecycle module already patched: {plan.runs_target}")
    else:
        print("- run lifecycle module not found; persistent resume patch skipped")
    for change in actionable_detach_changes:
        print(f"- {change}")
    return 0
