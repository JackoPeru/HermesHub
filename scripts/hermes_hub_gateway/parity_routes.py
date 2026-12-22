from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
from functools import partial
from pathlib import Path
from typing import Any

from aiohttp import web
from fastapi import HTTPException


def _profile(adapter: Any, request: web.Request) -> str | None:
    try:
        return adapter._resolve_request_profile(request)
    except Exception:
        return None


def _error(exc: Exception) -> web.Response:
    if isinstance(exc, HTTPException):
        return web.json_response({"error": exc.detail}, status=exc.status_code)
    if isinstance(exc, web.HTTPException):
        return web.json_response({"error": getattr(exc, "text", None) or exc.reason}, status=exc.status)
    if isinstance(exc, PermissionError):
        return web.json_response({"error": str(exc)}, status=403)
    if isinstance(exc, FileNotFoundError):
        return web.json_response({"error": str(exc)}, status=404)
    return web.json_response({"error": str(exc)}, status=500)


async def _body(request: web.Request) -> dict[str, Any]:
    try:
        value = await request.json()
    except Exception as exc:
        raise web.HTTPBadRequest(text="Invalid JSON body") from exc
    if not isinstance(value, dict):
        raise web.HTTPBadRequest(text="JSON body must be an object")
    return value


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _home() -> Path:
    try:
        from hermes_constants import get_hermes_home_override
        override = get_hermes_home_override()
        if override:
            return Path(override).expanduser().resolve()
    except Exception:
        pass
    return Path.home().resolve()


def _roots() -> list[Path]:
    roots = [_home()]
    raw = os.environ.get("HERMES_HUB_FILE_ROOTS", "")
    roots.extend(Path(item).expanduser() for item in raw.split(":") if item.strip())
    return [root.resolve() for root in roots]


def _resolve_path(raw: str) -> Path:
    candidate = Path(str(raw or "")).expanduser()
    if not candidate.is_absolute():
        candidate = _home() / candidate
    candidate = candidate.resolve()
    if not any(candidate == root or root in candidate.parents for root in _roots()):
        raise PermissionError(f"Path outside allowed roots: {candidate}")
    return candidate


_SENSITIVE_FILE_NAMES = frozenset({
    "auth.json", "auth.lock", "credentials", "config.yaml", ".envrc", ".netrc",
    ".npmrc", ".git-credentials", "vault.key", "vault.json.enc", "google_token.json",
    "google_client_secret.json", "google_oauth.json", "google_oauth_pending.json",
    "webhook_subscriptions.json",
})
_SENSITIVE_DIR_SEQUENCES = (
    ("mcp-tokens",), (".ssh",), (".aws",), (".kube",), (".config", "gh"),
    (".config", "gcloud"), (".docker",),
)
_HIDDEN_DIR_NAMES = frozenset({
    ".git", ".hg", ".svn", ".cache", ".next", ".turbo", ".venv", "__pycache__",
    "build", "dist", "node_modules", "target", "venv",
})


def _is_sensitive_path(path: Path) -> bool:
    # Use the canonical managed-files policy when the agent runtime is available;
    # the small fallback keeps this bridge testable without the full agent tree.
    try:
        from hermes_cli.web_routers.files import _is_local_sensitive_path
        return bool(_is_local_sensitive_path(path))
    except Exception:
        pass
    name = path.name.lower()
    if name == ".env" or name.startswith(".env.") or name in _SENSITIVE_FILE_NAMES:
        return True
    parts = tuple(part.lower() for part in path.parts)
    return any(
        parts[index:index + len(sequence)] == sequence
        for sequence in _SENSITIVE_DIR_SEQUENCES
        for index in range(len(parts) - len(sequence) + 1)
    )


def _guard_path(path: Path) -> Path:
    if _is_sensitive_path(path):
        raise PermissionError("Access to sensitive files is not allowed")
    return path


def _required_path(body: dict[str, Any]) -> Path:
    raw = body.get("path")
    if not isinstance(raw, str) or not raw.strip():
        raise web.HTTPBadRequest(text="path required")
    return _resolve_path(raw)


def _default_cwd(adapter: Any, request: web.Request) -> Path:
    try:
        from hermes_cli.web_routers.files import _fs_default_cwd
        return Path(_fs_default_cwd(_profile(adapter, request))).expanduser().resolve()
    except Exception:
        return _home()


def _mask_secret_container(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): "***" for key in value}
    if isinstance(value, list):
        return [_mask_secret_container(item) for item in value]
    return "***" if value is not None else value


def _secret_key(name: str) -> bool:
    normalized = name.lower().replace("-", "_")
    return normalized in {
        "api_key", "apikey", "bearer_token", "token", "password", "secret",
        "authorization", "client_secret", "access_token", "refresh_token", "private_key",
    } or normalized.endswith(("_token", "_secret", "_password", "_api_key"))


def _public_config(value: Any, key: str = "") -> Any:
    if key.lower() in {"env", "headers"}:
        return _mask_secret_container(value)
    if isinstance(value, dict):
        result = {}
        for name, item in value.items():
            if _secret_key(str(name)):
                result[name] = "***"
            else:
                result[name] = _public_config(item, str(name))
        return result
    if isinstance(value, list):
        return [_public_config(item, key) for item in value]
    if isinstance(value, str) and "://" in value:
        return re.sub(r"(?<=://)[^/@\s]+:[^/@\s]+@", "***:***@", value)
    return value


def _mcp_enabled(config: dict[str, Any]) -> bool:
    try:
        from tools.mcp.models import mcp_server_enabled
        return bool(mcp_server_enabled(config))
    except Exception:
        if config.get("disabled") is True:
            return False
        enabled = config.get("enabled", True)
        return enabled if isinstance(enabled, bool) else True


def _domain_response(result: Any) -> web.Response:
    payload = _jsonable(result)
    failed = isinstance(payload, dict) and (
        payload.get("ok") is False or payload.get("success") is False
    )
    return web.json_response(payload, status=409 if failed else 200)


async def files_list(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    try:
        path = _guard_path(_resolve_path(request.query.get("path") or str(_home())))
        if not path.is_dir():
            raise FileNotFoundError(f"Directory not found: {path}")
        entries = []
        for child in sorted(path.iterdir(), key=lambda item: item.name.lower()):
            try:
                if _is_sensitive_path(child) or (child.is_dir() and child.name in _HIDDEN_DIR_NAMES):
                    continue
                stat = child.stat()
                entries.append({
                    "name": child.name,
                    "path": str(child),
                    "is_dir": child.is_dir(),
                    "size": 0 if child.is_dir() else stat.st_size,
                    "mime_type": mimetypes.guess_type(child.name)[0] or "application/octet-stream",
                })
            except OSError:
                continue
        return web.json_response({
            "path": str(path),
            "parent": str(path.parent) if path.parent != path else None,
            "entries": entries,
        })
    except Exception as exc:
        return _error(exc)


async def files_read(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    try:
        path = _guard_path(_resolve_path(request.query.get("path") or ""))
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")
        raw = path.read_bytes()[: 8 * 1024 * 1024]
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if mime.startswith("text/") or mime in {"application/json", "application/xml", "application/javascript"}:
            content: dict[str, Any] = {"text": raw.decode("utf-8", errors="replace")}
        else:
            content = {"data_url": f"data:{mime};base64," + base64.b64encode(raw).decode()}
        return web.json_response({
            "name": path.name,
            "path": str(path),
            "size": path.stat().st_size,
            "mime_type": mime,
            **content,
        })
    except Exception as exc:
        return _error(exc)


async def files_write(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    try:
        body = await _body(request)
        path = _guard_path(_required_path(body))
        if path.exists() and path.is_dir():
            raise HTTPException(status_code=409, detail="A directory already exists at that path")
        content = body.get("content", "")
        if not isinstance(content, str):
            raise web.HTTPBadRequest(text="content must be a string")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return web.json_response({"ok": True, "path": str(path)})
    except Exception as exc:
        return _error(exc)


async def files_mkdir(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    try:
        body = await _body(request)
        path = _guard_path(_required_path(body))
        if path.exists() and not path.is_dir():
            raise HTTPException(status_code=409, detail="A file already exists at that path")
        path.mkdir(parents=True, exist_ok=True)
        return web.json_response({"ok": True, "path": str(path)})
    except Exception as exc:
        return _error(exc)


async def files_delete(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    try:
        body = await _body(request)
        path = _guard_path(_required_path(body))
        if path in _roots() or path.parent == path:
            raise PermissionError("Cannot delete an allowed root")
        if not path.exists():
            raise FileNotFoundError(f"Path not found: {path}")
        if path.is_dir():
            if body.get("recursive"):
                shutil.rmtree(path)
            else:
                path.rmdir()
        elif path.exists():
            path.unlink()
        return web.json_response({"ok": True, "path": str(path)})
    except Exception as exc:
        return _error(exc)


async def terminal_exec(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    try:
        body = await _body(request)
        command = str(body.get("command") or "").strip()
        if not command:
            return web.json_response({"error": "command required"}, status=400)
        cwd = _resolve_path(str(body.get("cwd") or str(_default_cwd(adapter, request))))
        if not cwd.is_dir():
            cwd = _home()

        def run() -> dict[str, Any]:
            completed = subprocess.run(
                command,
                shell=True,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                timeout=30,
            )
            return {
                "stdout": completed.stdout[-100_000:],
                "stderr": completed.stderr[-100_000:],
                "code": completed.returncode,
                "cwd": str(cwd),
            }

        return web.json_response(await asyncio.to_thread(run))
    except subprocess.TimeoutExpired:
        return web.json_response({"error": "Terminal command timed out after 30s"}, status=504)
    except Exception as exc:
        return _error(exc)


async def skills_list(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err

    def run() -> list[dict[str, Any]]:
        from hermes_cli.config import load_config
        from hermes_cli.skills_config import get_disabled_skills
        from tools.skills_tool import find_all_skills

        with adapter._profile_scope(_profile(adapter, request)):
            disabled = get_disabled_skills(load_config())
            return [
                {
                    "name": item.get("name", ""),
                    "description": item.get("description", ""),
                    "category": item.get("category"),
                    "enabled": item.get("name") not in disabled,
                }
                for item in find_all_skills(skip_disabled=True)
            ]

    try:
        return web.json_response({"data": await asyncio.to_thread(run)})
    except Exception as exc:
        return _error(exc)


async def skills_toggle(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    body = await _body(request)
    name = str(body.get("name") or "").strip()
    enabled = bool(body.get("enabled"))
    if not name:
        return web.json_response({"error": "name required"}, status=400)

    def run() -> dict[str, Any]:
        from hermes_cli.config import load_config
        from hermes_cli.config_backend import CONFIG_MUTATION_LOCK
        from hermes_cli.skills_config import get_disabled_skills, save_disabled_skills

        with adapter._profile_scope(_profile(adapter, request)), CONFIG_MUTATION_LOCK:
            config = load_config()
            disabled = get_disabled_skills(config)
            if enabled:
                disabled.discard(name)
            else:
                disabled.add(name)
            save_disabled_skills(config, disabled)
        return {"ok": True, "name": name, "enabled": enabled}

    try:
        return web.json_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def toolsets_toggle(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    name = request.match_info.get("name", "")
    body = await _body(request)
    enabled = bool(body.get("enabled"))
    if not name:
        return web.json_response({"error": "name required"}, status=400)

    def run() -> dict[str, Any]:
        from hermes_cli.config import load_config, save_config
        from hermes_cli.config_backend import CONFIG_MUTATION_LOCK
        from hermes_cli.tools_config import _CONFIG_ONLY_TOOLSETS, _save_platform_tools
        from tools.toolsets import _get_platform_tools, validate_toolset

        if not validate_toolset(name):
            raise ValueError(f"Unknown toolset: {name}")
        with adapter._profile_scope(_profile(adapter, request)), CONFIG_MUTATION_LOCK:
            config = load_config()
            if name in _CONFIG_ONLY_TOOLSETS:
                section = config.setdefault(name, {})
                if not isinstance(section, dict):
                    section = {}
                    config[name] = section
                section["enabled"] = enabled
                save_config(config)
            else:
                # HermesChat lists /v1/toolsets, whose rows are api_server rows.
                platform = "api_server"
                selected = set(_get_platform_tools(config, platform, include_default_mcp_servers=False))
                if enabled:
                    selected.add(name)
                else:
                    selected.discard(name)
                _save_platform_tools(config, platform, selected)
        return {"ok": True, "name": name, "enabled": enabled}

    try:
        return web.json_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def plugins_list(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err

    def run() -> list[dict[str, Any]]:
        from hermes_cli.plugins import _ensure_plugins_discovered

        with adapter._profile_scope(_profile(adapter, request)):
            return _ensure_plugins_discovered().list_plugins()

    try:
        return web.json_response({"data": _jsonable(await asyncio.to_thread(run))})
    except Exception as exc:
        return _error(exc)


async def plugin_install(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    body = await _body(request)
    identifier = str(body.get("identifier") or body.get("catalog_name") or "").strip()
    if not identifier:
        return web.json_response({"error": "identifier required"}, status=400)

    def run() -> dict[str, Any]:
        from hermes_cli.plugins_cmd_install import dashboard_install_plugin

        with adapter._profile_scope(_profile(adapter, request)):
            return dashboard_install_plugin(
                identifier,
                force=bool(body.get("force")),
                enable=bool(body.get("enable", True)),
                catalog_name=body.get("catalog_name"),
            )

    try:
        return _domain_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def plugin_toggle(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    name = request.match_info.get("name", "")
    enabled = request.path.rstrip("/").endswith("/enable")

    def run() -> dict[str, Any]:
        from hermes_cli.plugins_cmd import dashboard_set_agent_plugin_enabled

        with adapter._profile_scope(_profile(adapter, request)):
            return dashboard_set_agent_plugin_enabled(name, enabled=enabled)

    try:
        return _domain_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def mcp_list(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err

    def run() -> list[dict[str, Any]]:
        from hermes_cli.mcp_config import _get_mcp_servers, server_configs_with_sources

        with adapter._profile_scope(_profile(adapter, request)):
            servers, owners = server_configs_with_sources(_get_mcp_servers())
            rows = []
            for name, config in sorted(servers.items()):
                public = _public_config(config)
                enabled = _mcp_enabled(config)
                if isinstance(public, dict):
                    public["enabled"] = enabled
                rows.append({
                    "name": name, "owner": owners.get(name), "enabled": enabled, "config": public,
                })
            return rows

    try:
        return web.json_response({"data": await asyncio.to_thread(run)})
    except Exception as exc:
        return _error(exc)


async def mcp_create(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    try:
        body = await _body(request)
        name = str(body.get("name") or "").strip()
        if not name:
            return web.json_response({"error": "name required"}, status=400)
        url = str(body.get("url") or "").strip()
        command = str(body.get("command") or "").strip()
        if bool(url) == bool(command):
            raise web.HTTPBadRequest(text="Provide exactly one of URL or command")
        config: dict[str, Any] = {}
        if url:
            config["url"] = url
        else:
            config["command"] = command
            args = body.get("args") or []
            if not isinstance(args, list):
                raise web.HTTPBadRequest(text="args must be a list")
            config["args"] = [str(item) for item in args]
        if body.get("env") is not None:
            if not isinstance(body["env"], dict):
                raise web.HTTPBadRequest(text="env must be an object")
            config["env"] = {str(k): str(v) for k, v in body["env"].items()}
        if body.get("auth"):
            config["auth"] = str(body["auth"])
        if body.get("bearer_token"):
            config["bearer_token"] = str(body["bearer_token"])

        def run() -> dict[str, Any]:
            from hermes_cli.config_backend import CONFIG_MUTATION_LOCK
            from hermes_cli.mcp_config import (
                _get_mcp_servers, _save_mcp_server, server_configs_with_sources,
            )

            with adapter._profile_scope(_profile(adapter, request)), CONFIG_MUTATION_LOCK:
                servers, _owners = server_configs_with_sources(_get_mcp_servers())
                if name in servers:
                    raise HTTPException(status_code=409, detail=f"Server '{name}' already exists")
                if not _save_mcp_server(name, config):
                    raise HTTPException(status_code=400, detail="MCP server configuration rejected")
            return {"ok": True, "name": name}

        return web.json_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def mcp_delete(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    name = request.match_info.get("name", "")

    def run() -> dict[str, Any]:
        from hermes_cli.config_backend import CONFIG_MUTATION_LOCK
        from hermes_cli.mcp_config import (
            _get_mcp_servers, _remove_mcp_server, server_configs_with_sources,
        )

        with adapter._profile_scope(_profile(adapter, request)), CONFIG_MUTATION_LOCK:
            servers, owners = server_configs_with_sources(_get_mcp_servers())
            if name not in servers:
                raise FileNotFoundError(name)
            if owners.get(name):
                raise PermissionError(f"Server '{name}' is provided by plugin '{owners[name]}'")
            if not _remove_mcp_server(name):
                raise FileNotFoundError(name)
        return {"ok": True, "name": name}

    try:
        return web.json_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def mcp_enabled(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    name = request.match_info.get("name", "")
    body = await _body(request)
    enabled = bool(body.get("enabled"))

    def run() -> dict[str, Any]:
        from hermes_cli.mcp_config import save_mcp_server_enabled

        with adapter._profile_scope(_profile(adapter, request)):
            save_mcp_server_enabled(name, enabled)
        return {"ok": True, "name": name, "enabled": enabled}

    try:
        return web.json_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def mcp_test(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    name = request.match_info.get("name", "")

    def run() -> dict[str, Any]:
        from hermes_cli.mcp_config import (
            _get_mcp_servers, probe_or_live_mcp_server, server_configs_with_sources,
        )

        with adapter._profile_scope(_profile(adapter, request)):
            servers, _owners = server_configs_with_sources(_get_mcp_servers())
            config = servers.get(name)
            if config is None:
                raise FileNotFoundError(name)
            return probe_or_live_mcp_server(name, config)

    try:
        return _domain_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def providers_list(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    try:
        from hermes_cli.web_routers.config_env import list_custom_endpoints

        result = await asyncio.to_thread(list_custom_endpoints, _profile(adapter, request))
        return web.json_response(_jsonable(result))
    except Exception as exc:
        return _error(exc)


async def provider_upsert(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    body = await _body(request)

    def run() -> dict[str, Any]:
        from hermes_cli.web_models import CustomEndpointUpdate
        from hermes_cli.web_routers.config_env import upsert_custom_endpoint

        with adapter._profile_scope(_profile(adapter, request)):
            return upsert_custom_endpoint(CustomEndpointUpdate(**body), _profile(adapter, request))

    try:
        return _domain_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def provider_activate(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    endpoint_id = request.match_info.get("endpoint_id", "")

    def run() -> dict[str, Any]:
        from hermes_cli.web_routers.config_env import activate_custom_endpoint

        with adapter._profile_scope(_profile(adapter, request)):
            return activate_custom_endpoint(endpoint_id, _profile(adapter, request))

    try:
        return _domain_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def provider_delete(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    endpoint_id = request.match_info.get("endpoint_id", "")

    def run() -> dict[str, Any]:
        from hermes_cli.web_routers.config_env import delete_custom_endpoint

        with adapter._profile_scope(_profile(adapter, request)):
            return delete_custom_endpoint(endpoint_id, _profile(adapter, request))

    try:
        return _domain_response(await asyncio.to_thread(run))
    except Exception as exc:
        return _error(exc)


async def env_list(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    try:
        from hermes_cli.web_routers.config_env import get_env_vars

        return web.json_response(_jsonable(await get_env_vars(_profile(adapter, request))))
    except Exception as exc:
        return _error(exc)


async def env_set(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    body = await _body(request)
    try:
        from hermes_cli.web_models import EnvVarUpdate
        from hermes_cli.web_routers.config_env import set_env_var

        result = await set_env_var(EnvVarUpdate(**body), _profile(adapter, request))
        return web.json_response(_jsonable(result))
    except Exception as exc:
        return _error(exc)


async def env_delete(adapter: Any, request: web.Request) -> web.Response:
    if (err := adapter._check_auth(request)) is not None:
        return err
    body = await _body(request)
    try:
        from hermes_cli.web_models import EnvVarDelete
        from hermes_cli.web_routers.config_env import remove_env_var

        result = await remove_env_var(EnvVarDelete(**body), _profile(adapter, request))
        return web.json_response(_jsonable(result))
    except Exception as exc:
        return _error(exc)


def parity_routes(adapter: Any) -> list[tuple[str, str, Any]]:
    return [
        ("GET", "/api/files", partial(files_list, adapter)),
        ("GET", "/api/files/read", partial(files_read, adapter)),
        ("POST", "/api/files/write", partial(files_write, adapter)),
        ("POST", "/api/files/mkdir", partial(files_mkdir, adapter)),
        ("DELETE", "/api/files", partial(files_delete, adapter)),
        ("POST", "/api/terminal/exec", partial(terminal_exec, adapter)),
        ("GET", "/api/parity/skills", partial(skills_list, adapter)),
        ("PUT", "/api/parity/skills/toggle", partial(skills_toggle, adapter)),
        ("PUT", "/api/parity/toolsets/{name:.*}", partial(toolsets_toggle, adapter)),
        ("GET", "/api/parity/plugins", partial(plugins_list, adapter)),
        ("POST", "/api/parity/plugins/install", partial(plugin_install, adapter)),
        ("POST", "/api/parity/plugins/{name:.*}/enable", partial(plugin_toggle, adapter)),
        ("POST", "/api/parity/plugins/{name:.*}/disable", partial(plugin_toggle, adapter)),
        ("GET", "/api/parity/mcp", partial(mcp_list, adapter)),
        ("POST", "/api/parity/mcp", partial(mcp_create, adapter)),
        ("DELETE", "/api/parity/mcp/{name:.*}", partial(mcp_delete, adapter)),
        ("POST", "/api/parity/mcp/{name:.*}/enabled", partial(mcp_enabled, adapter)),
        ("POST", "/api/parity/mcp/{name:.*}/test", partial(mcp_test, adapter)),
        ("GET", "/api/parity/providers", partial(providers_list, adapter)),
        ("POST", "/api/parity/providers/custom-endpoints", partial(provider_upsert, adapter)),
        ("POST", "/api/parity/providers/custom-endpoints/{endpoint_id:.*}/activate", partial(provider_activate, adapter)),
        ("DELETE", "/api/parity/providers/custom-endpoints/{endpoint_id:.*}", partial(provider_delete, adapter)),
        ("GET", "/api/parity/env", partial(env_list, adapter)),
        ("PUT", "/api/parity/env", partial(env_set, adapter)),
        ("DELETE", "/api/parity/env", partial(env_delete, adapter)),
    ]
