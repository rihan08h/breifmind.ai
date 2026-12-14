"""Sandbox Process Supervisor, Interactive Terminal (PTY on Linux / Subprocess on Windows),
and Live Application Preview Proxy for generated BriefMind builds.
"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .agent_orchestrator import build_safe_subprocess_env
from .coding_agent import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_PROJECT_BYTES,
    AgentWorkspace,
    CodeAgentError,
)
from .repository import now_iso

logger = logging.getLogger(__name__)

E2B_WORKSPACE_PATH = '/home/user/workspace'

# Active E2B terminal sandboxes keyed by build_id -> sandbox object id -> (sandbox, synced_paths).
# Lets AgentWorkspace.write_bytes stream newly generated files straight into open E2B terminals
# one by one, and prevents closing an older terminal from deleting newly generated workspace files.
_ACTIVE_E2B_TERMINALS_LOCK = threading.Lock()
_ACTIVE_E2B_TERMINALS: dict[str, dict[int, tuple[Any, set[str]]]] = {}


def _is_excluded_e2b_file(relative_path: str) -> bool:
    parts = [p for p in relative_path.replace('\\', '/').split('/') if p]
    if not parts:
        return True
    excluded_dirs = {'.git', '.venv', 'venv', 'node_modules', '__pycache__'}
    if any(part in excluded_dirs for part in parts[:-1]):
        return True
    lower_name = parts[-1].lower()
    return (
        lower_name == '.env'
        or lower_name.startswith('.env.')
        or lower_name in ('.npmrc', '.netrc', 'id_rsa', 'id_ed25519')
        or lower_name.endswith(('.pem', '.key'))
    )


def _register_e2b_terminal(build_id: str, sandbox: Any, synced_paths: set[str]) -> None:
    with _ACTIVE_E2B_TERMINALS_LOCK:
        _ACTIVE_E2B_TERMINALS.setdefault(build_id, {})[id(sandbox)] = (sandbox, synced_paths)


def _unregister_e2b_terminal(build_id: str, sandbox: Any) -> Optional[set[str]]:
    with _ACTIVE_E2B_TERMINALS_LOCK:
        bucket = _ACTIVE_E2B_TERMINALS.get(build_id)
        if not bucket:
            return None
        entry = bucket.pop(id(sandbox), None)
        if not bucket:
            _ACTIVE_E2B_TERMINALS.pop(build_id, None)
        return set(entry[1]) if entry is not None else None


def push_file_to_active_e2b_sandboxes(build_id: str, relative_path: str, content: bytes) -> None:
    """Best-effort live push of a single newly written file into active E2B sandboxes for build_id."""
    clean_path = str(relative_path or '').replace('\\', '/').lstrip('/')
    if not clean_path or _is_excluded_e2b_file(clean_path):
        return

    targets: list[tuple[Any, Optional[set[str]]]] = []
    with _ACTIVE_E2B_TERMINALS_LOCK:
        for sandbox, synced_paths in (_ACTIVE_E2B_TERMINALS.get(build_id) or {}).values():
            targets.append((sandbox, synced_paths))

    # Also sync into an active E2B preview sandbox if one is running for this build.
    try:
        sup = globals().get('supervisor')
        managed = sup._procs.get(build_id) if sup is not None else None
        if managed is not None and managed.remote_sandbox is not None:
            targets.append((managed.remote_sandbox, None))
    except Exception:
        pass

    try:
        from .terminal_manager import terminal_manager

        terminal_manager.notify_local_file_write(build_id, clean_path, content)
    except Exception:
        logger.debug('TerminalManager incremental sync skipped for %s/%s.', build_id, clean_path)

    if not targets:
        return

    remote_path = f'{E2B_WORKSPACE_PATH}/{clean_path}'

    def _upload_one() -> None:
        for sandbox, synced_paths in targets:
            try:
                sandbox.files.write_files([{'path': remote_path, 'data': content}])
                if synced_paths is not None:
                    with _ACTIVE_E2B_TERMINALS_LOCK:
                        synced_paths.add(clean_path)
            except Exception:
                logger.debug('Live E2B file sync skipped for %s/%s.', build_id, clean_path, exc_info=True)

    threading.Thread(target=_upload_one, name=f'e2b-push-{build_id[:8]}', daemon=True).start()


def sync_workspace_to_active_e2b_terminals(build_id: str, workspace_root: Path) -> None:
    """Best-effort full workspace sync into any already-open E2B terminals for build_id."""
    try:
        from .terminal_manager import terminal_manager

        terminal_manager.notify_local_workspace_bulk_sync(build_id, workspace_root)
    except Exception:
        logger.debug('TerminalManager bulk sync skipped for %s.', build_id)

    with _ACTIVE_E2B_TERMINALS_LOCK:
        targets = list((_ACTIVE_E2B_TERMINALS.get(build_id) or {}).values())
    if not targets:
        return

    def _sync_all() -> None:
        for sandbox, synced_paths in targets:
            try:
                _upload_workspace_to_e2b(sandbox, workspace_root, uploaded_paths=synced_paths)
            except Exception:
                logger.debug('Bulk E2B terminal sync skipped for %s.', build_id, exc_info=True)

    threading.Thread(target=_sync_all, name=f'e2b-sync-{build_id[:8]}', daemon=True).start()


def _parse_resize_control(chunk: str) -> Optional[tuple[int, int]]:
    if not chunk or not chunk.startswith('{"__briefmind_resize__":'):
        return None
    try:
        payload = json.loads(chunk)
        if isinstance(payload, dict) and payload.get('__briefmind_resize__') is True:
            cols = max(20, min(400, int(payload.get('cols', 120))))
            rows = max(5, min(200, int(payload.get('rows', 28))))
            return rows, cols
    except Exception:
        return None
    return None


class _NoPreviewRedirect(HTTPRedirectHandler):
    def redirect_request(self, _request, _response, _code, _message, _headers, _new_url):
        return None


def _allow_unsafe_local_dev_runtime() -> bool:
    if os.getenv('ENVIRONMENT', '').strip().lower() == 'production':
        return False
    return os.getenv('ALLOW_UNSAFE_LOCAL_DEV_RUNTIME', 'false').strip().lower() in ('1', 'true', 'yes')


_DOCKER_READY_TTL_SECONDS = 30.0
_DOCKER_READY_LOCK = threading.Lock()
_DOCKER_READY_CACHE: tuple[float, bool] | None = None


def _docker_daemon_ready(force_refresh: bool = False) -> bool:
    global _DOCKER_READY_CACHE
    now = time.monotonic()
    cached = _DOCKER_READY_CACHE
    if not force_refresh and cached is not None and (now - cached[0]) < _DOCKER_READY_TTL_SECONDS:
        return cached[1]
    with _DOCKER_READY_LOCK:
        cached = _DOCKER_READY_CACHE
        if not force_refresh and cached is not None and (time.monotonic() - cached[0]) < _DOCKER_READY_TTL_SECONDS:
            return cached[1]
        ready = False
        if shutil.which('docker'):
            try:
                res = subprocess.run(
                    ['docker', 'info', '--format', '{{.ServerVersion}}'],
                    capture_output=True,
                    text=True,
                    timeout=4,
                )
                ready = res.returncode == 0
            except Exception:
                ready = False
        _DOCKER_READY_CACHE = (time.monotonic(), ready)
        return ready


def _e2b_configured() -> bool:
    return bool(os.getenv('E2B_API_KEY', '').strip())


def runtime_isolation_status() -> dict[str, Any]:
    docker_ok = _docker_daemon_ready()
    e2b_configured = _e2b_configured()
    local_opt_in = _allow_unsafe_local_dev_runtime()
    production = os.getenv('ENVIRONMENT', '').strip().lower() == 'production'
    preview_runtime_available = e2b_configured or docker_ok or local_opt_in
    mode = (
        'e2b_sandbox'
        if e2b_configured
        else ('docker_sandbox' if docker_ok else ('local_dev_opt_in' if local_opt_in else 'disabled'))
    )
    provider_label = (
        'E2B Sandbox'
        if e2b_configured
        else ('Docker Sandbox' if docker_ok else ('Local Dev' if local_opt_in else 'Unavailable'))
    )
    return {
        'mode': mode,
        'provider_label': provider_label,
        'isolated': docker_ok or e2b_configured,
        'docker_ready': docker_ok,
        'e2b_configured': e2b_configured,
        'unsafe_local_dev_enabled': local_opt_in,
        'terminal_available': e2b_configured or docker_ok or local_opt_in,
        'preview_runtime_available': preview_runtime_available,
        'preview_base_domain_configured': bool(os.getenv('PREVIEW_BASE_DOMAIN', '').strip()),
        'preview_origin_isolated': not production,
        'preview_available': preview_runtime_available and not production,
        'private_browser_available': e2b_configured,
        'preview_public_block_reason': (
            'Public previews are disabled in production until dedicated preview-domain '
            'routing and TLS are implemented and verified.'
            if production
            else None
        ),
    }


def _upload_workspace_to_e2b(
    sandbox: Any,
    workspace_root: Path,
    uploaded_paths: Optional[set[str]] = None,
) -> int:
    excluded_dirs = {'.git', '.venv', 'venv', 'node_modules', '__pycache__'}
    files = []
    rel_paths: list[str] = []
    for current, dirs, names in os.walk(workspace_root, followlinks=False):
        current_path = Path(current)
        dirs[:] = [
            name for name in dirs
            if name not in excluded_dirs and not (current_path / name).is_symlink()
        ]
        for name in names:
            path = current_path / name
            lower_name = name.lower()
            if (
                path.is_symlink()
                or lower_name == '.env'
                or lower_name.startswith('.env.')
                or lower_name in ('.npmrc', '.netrc', 'id_rsa', 'id_ed25519')
                or lower_name.endswith(('.pem', '.key'))
            ):
                continue
            rel = path.relative_to(workspace_root).as_posix()
            rel_paths.append(rel)
            files.append({
                'path': f'{E2B_WORKSPACE_PATH}/{rel}',
                'data': path.read_bytes(),
            })

    sandbox.commands.run(f'mkdir -p {E2B_WORKSPACE_PATH}')
    if files:
        sandbox.files.write_files(files)
    if uploaded_paths is not None:
        uploaded_paths.update(rel_paths)
    return len(files)


def _sandbox_metadata(build_id: str, purpose: str, user_id: Optional[str] = None) -> dict[str, str]:
    from .database import ensure_db_initialized, get_connection
    from .repository import get_agent_build

    metadata = {'build_id': build_id, 'purpose': purpose}
    ensure_db_initialized()
    db = get_connection()
    try:
        record = get_agent_build(db, build_id)
        if record:
            if record.linked_project_id:
                metadata['project_id'] = record.linked_project_id
            if record.created_by:
                metadata['owner_id'] = record.created_by
    finally:
        db.close()
    if user_id:
        metadata['owner_id'] = user_id
    return metadata


def _sync_e2b_workspace(
    sandbox: Any,
    workspace: AgentWorkspace,
    synced_paths: Optional[set[str]] = None,
) -> None:
    entries = sandbox.files.list(E2B_WORKSPACE_PATH, depth=20)
    remote_files: dict[str, bytes] = {}
    total_bytes = 0
    for entry in entries:
        if getattr(getattr(entry, 'type', None), 'value', None) != 'file':
            continue
        if getattr(entry, 'symlink_target', None):
            continue
        remote_path = entry.path
        prefix = f'{E2B_WORKSPACE_PATH}/'
        if not remote_path.startswith(prefix):
            raise RuntimeError('E2B returned a workspace path outside the build directory.')
        relative = remote_path[len(prefix):]
        parts = relative.split('/')
        if any(part in ('.git', '.venv', 'venv', 'node_modules', '__pycache__') for part in parts):
            continue
        try:
            workspace._target(relative)
        except CodeAgentError as exc:
            # Secret-like files are excluded from synchronization; invalid paths are rejected.
            if any(
                part.lower() == '.env'
                or part.lower().startswith('.env.')
                or part.lower() in ('.npmrc', '.netrc', 'id_rsa', 'id_ed25519')
                or part.lower().endswith(('.pem', '.key'))
                for part in parts
            ):
                continue
            raise RuntimeError(f'E2B returned an invalid workspace path: {relative}') from exc
        if getattr(entry, 'size', 0) > MAX_FILE_BYTES:
            raise RuntimeError(f'E2B workspace file exceeds the supported size: {relative}')
        content = sandbox.files.read(remote_path, format='bytes')
        total_bytes += len(content)
        if total_bytes > MAX_PROJECT_BYTES:
            raise RuntimeError('E2B workspace exceeds the supported project size.')
        if len(remote_files) >= MAX_FILES:
            raise RuntimeError(f'E2B workspace exceeds the {MAX_FILES}-file limit.')
        remote_files[relative] = content

    for relative in workspace._all_file_paths():
        if relative not in remote_files:
            # Only delete a local file if it was previously synced to this E2B sandbox
            # (meaning the user deleted it in the terminal). Never wipe newly generated
            # files from an older/empty terminal session closing.
            if synced_paths is not None and relative not in synced_paths:
                continue
            target = workspace._target(relative)
            if target.is_file():
                target.unlink()
    for relative, content in remote_files.items():
        result = workspace.write_bytes(relative, content)
        if 'error' in result:
            raise RuntimeError(f'Could not synchronize E2B file {relative}: {result["error"]}')
    workspace.sync_to_database(replace=True)


async def _run_e2b_terminal(
    websocket,
    build_id: str,
    workspace: AgentWorkspace,
    user_id: Optional[str] = None,
) -> None:
    try:
        from e2b import PtySize, Sandbox
    except ImportError:
        await websocket.send_text('\x1b[31mE2B is configured, but its SDK is not installed. Install backend requirements and reconnect.\x1b[0m\r\n')
        await websocket.close(code=1011, reason='E2B SDK is unavailable.')
        logger.exception('E2B_API_KEY is set but the E2B SDK is unavailable.')
        return

    await websocket.send_text('\x1b[36mStarting isolated E2B terminal...\x1b[0m\r\n')
    try:
        def create_session():
            workspace.sync_to_database(replace=True)
            sandbox = Sandbox.create(
                timeout=3600,
                metadata=_sandbox_metadata(build_id, 'terminal', user_id),
                network={
                    'allow_public_traffic': False,
                    'expose_localhost_ports': False,
                },
            )
            try:
                uploaded_paths: set[str] = set()
                _upload_workspace_to_e2b(sandbox, workspace.root, uploaded_paths=uploaded_paths)
                terminal = sandbox.pty.create(
                    PtySize(rows=28, cols=120),
                    cwd=E2B_WORKSPACE_PATH,
                    envs={'TERM': 'xterm-256color'},
                    timeout=0,
                )
                _register_e2b_terminal(build_id, sandbox, uploaded_paths)
                return sandbox, terminal, len(uploaded_paths)
            except Exception:
                try:
                    sandbox.kill()
                except Exception:
                    logger.exception('Unable to stop E2B sandbox after terminal startup failed.')
                raise

        sandbox, terminal, uploaded_count = await asyncio.to_thread(create_session)
    except Exception as exc:
        logger.exception('Unable to start E2B sandbox for build %s.', build_id)
        await websocket.send_text(f'\x1b[31mUnable to start E2B sandbox: {exc}\x1b[0m\r\n')
        await websocket.close(code=1011, reason='Unable to start E2B sandbox.')
        return

    loop = asyncio.get_running_loop()
    output_queue: asyncio.Queue[Optional[str]] = asyncio.Queue()

    def stream_terminal() -> None:
        def enqueue_output(data: bytes) -> None:
            text = data.decode('utf-8', errors='replace')
            loop.call_soon_threadsafe(output_queue.put_nowait, text)

        try:
            terminal.wait(on_pty=enqueue_output)
        finally:
            loop.call_soon_threadsafe(output_queue.put_nowait, None)

    terminal_task = asyncio.create_task(asyncio.to_thread(stream_terminal))
    receive_task = asyncio.create_task(websocket.receive_text())
    output_task = asyncio.create_task(output_queue.get())
    top_entries = sorted(
        entry.name
        for entry in workspace.root.iterdir()
        if entry.name not in {'.git', '.venv', 'venv', 'node_modules', '__pycache__'}
    ) if workspace.root.exists() else []
    scripts_hint = ''
    pkg_path = workspace.root / 'package.json'
    if pkg_path.is_file():
        try:
            scripts = list((json.loads(pkg_path.read_text(encoding='utf-8')).get('scripts') or {}).keys())
            if scripts:
                scripts_hint = f'\x1b[90mpackage.json scripts: {", ".join(scripts)}\x1b[0m\r\n'
        except Exception:
            pass
    files_line = (
        f'\x1b[90mTop-level workspace entries: {", ".join(top_entries[:12])}'
        f'{" ..." if len(top_entries) > 12 else ""}\x1b[0m\r\n'
        if top_entries
        else ''
    )
    await websocket.send_text(
        f'\x1b[36mBriefMind E2B Isolated Terminal — {build_id}\x1b[0m\r\n'
        f'\x1b[90mAlready inside project root ({E2B_WORKSPACE_PATH}) — {uploaded_count} file(s) synced. '
        f'Run commands like ls, npm install, or npm run build directly (no need to cd into the project name).\x1b[0m\r\n'
        + files_line
        + scripts_hint
    )

    try:
        while True:
            done, _ = await asyncio.wait(
                {receive_task, output_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if output_task in done:
                output = output_task.result()
                if output is None:
                    break
                await websocket.send_text(output)
                output_task = asyncio.create_task(output_queue.get())
            if receive_task in done:
                chunk = receive_task.result()
                resize = _parse_resize_control(chunk)
                if resize is not None:
                    rows, cols = resize
                    try:
                        await asyncio.to_thread(
                            sandbox.pty.resize,
                            terminal.pid,
                            PtySize(rows=rows, cols=cols),
                        )
                    except Exception:
                        pass
                else:
                    await asyncio.to_thread(
                        sandbox.pty.send_stdin,
                        terminal.pid,
                        chunk.encode('utf-8'),
                    )
                receive_task = asyncio.create_task(websocket.receive_text())
            if terminal_task.done() and output_queue.empty():
                break
        await terminal_task
    except Exception as exc:
        logger.exception('E2B terminal session failed for build %s.', build_id)
        await websocket.send_text(f'\x1b[31mE2B terminal error: {exc}\x1b[0m\r\n')
    finally:
        for task in (receive_task, output_task):
            if not task.done():
                task.cancel()
        if not terminal_task.done():
            try:
                await asyncio.to_thread(sandbox.pty.kill, terminal.pid)
            except Exception:
                logger.exception('Unable to stop E2B terminal process for build %s.', build_id)
        synced_paths = _unregister_e2b_terminal(build_id, sandbox)
        sync_error: Optional[str] = None
        try:
            await asyncio.to_thread(_sync_e2b_workspace, sandbox, workspace, synced_paths)
        except Exception as exc:
            logger.exception('Unable to synchronize E2B workspace for build %s.', build_id)
            sync_error = str(exc)[:300]
        try:
            await asyncio.to_thread(sandbox.kill)
        except Exception as exc:
            logger.exception('Unable to stop E2B sandbox for build %s.', build_id)
            if sync_error is None:
                sync_error = f'Unable to stop E2B sandbox: {exc}'[:300]
        if sync_error:
            try:
                await websocket.send_text(f'\x1b[31mE2B cleanup warning: {sync_error}\x1b[0m\r\n')
            except Exception:
                logger.debug('WebSocket closed before E2B cleanup warning could be delivered.')


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return int(sock.getsockname()[1])


def _is_recursive_npm_install_script(script: Any) -> bool:
    if not isinstance(script, str):
        return False
    normalized = ' '.join(script.strip().lower().split())
    return bool(re.search(r'\bnpm\s+(?:i|install|ci)\b', normalized))


def _sanitize_workspace_package_json(root: Path) -> None:
    """Remove self-recursive npm install lifecycle hooks before running npm install."""
    pkg_json = root / 'package.json'
    if not pkg_json.is_file():
        return
    try:
        pkg = json.loads(pkg_json.read_text(encoding='utf-8'))
    except Exception:
        return
    if not isinstance(pkg, dict) or not isinstance(pkg.get('scripts'), dict):
        return
    scripts = pkg['scripts']
    changed = False
    for hook in ('install', 'preinstall', 'postinstall'):
        if hook in scripts and _is_recursive_npm_install_script(scripts.get(hook)):
            del scripts[hook]
            changed = True
    if changed:
        pkg_json.write_text(json.dumps(pkg, indent=2), encoding='utf-8')


def _ensure_vite_allowed_hosts(root: Path) -> bool:
    """Ensure Vite >=5.4.12 / 6.x allows E2B and proxied preview hostnames (prevents HTTP 403)."""
    pkg_json = root / 'package.json'
    pkg: dict[str, Any] = {}
    if pkg_json.is_file():
        try:
            parsed = json.loads(pkg_json.read_text(encoding='utf-8'))
            if isinstance(parsed, dict):
                pkg = parsed
        except Exception:
            pkg = {}
    if not _is_vite_project(root, pkg):
        return False

    config_candidates = (
        'vite.config.js',
        'vite.config.mjs',
        'vite.config.cjs',
        'vite.config.ts',
        'vite.config.mts',
    )
    existing_cfg = next((root / name for name in config_candidates if (root / name).is_file()), None)
    if existing_cfg is None:
        is_esm = str(pkg.get('type') or '').strip().lower() == 'module'
        cfg_name = 'vite.config.js' if is_esm else 'vite.config.mjs'
        (root / cfg_name).write_text(
            "export default {\n"
            "  server: { host: '0.0.0.0', allowedHosts: true },\n"
            "  preview: { host: '0.0.0.0', allowedHosts: true },\n"
            "};\n",
            encoding='utf-8',
        )
        return True

    try:
        text = existing_cfg.read_text(encoding='utf-8')
    except Exception:
        return False
    if 'allowedHosts' in text:
        return False

    updated = text
    server_match = re.search(r'\bserver\s*:\s*\{', updated)
    if server_match:
        idx = server_match.end()
        updated = updated[:idx] + '\n    allowedHosts: true,' + updated[idx:]
    else:
        for pattern in (r'defineConfig\s*\(\s*\{', r'export\s+default\s*\{', r'module\.exports\s*=\s*\{'):
            m = re.search(pattern, updated)
            if m:
                idx = m.end()
                updated = (
                    updated[:idx]
                    + "\n  server: { host: '0.0.0.0', allowedHosts: true },"
                    + updated[idx:]
                )
                break

    if updated != text:
        existing_cfg.write_text(updated, encoding='utf-8')
        return True
    return False


def _is_vite_project(root: Path, pkg: dict[str, Any]) -> bool:
    scripts = pkg.get('scripts') or {}
    dependencies = pkg.get('dependencies') or {}
    dev_dependencies = pkg.get('devDependencies') or {}
    if 'vite' in dependencies or 'vite' in dev_dependencies:
        return True
    for key in ('dev', 'preview', 'build'):
        val = scripts.get(key)
        if isinstance(val, str) and 'vite' in val.lower():
            return True
    return any(
        (root / name).is_file()
        for name in ('vite.config.js', 'vite.config.ts', 'vite.config.mjs', 'vite.config.cjs')
    )


def _detect_preview_command(root: Path, port: int) -> tuple[list[str], str]:
    """Choose the right dev/preview command for a generated project workspace."""
    pkg_json = root / 'package.json'
    if pkg_json.is_file():
        try:
            pkg = json.loads(pkg_json.read_text(encoding='utf-8'))
            scripts = pkg.get('scripts') or {}
            dependencies = pkg.get('dependencies') or {}
            dev_dependencies = pkg.get('devDependencies') or {}
            if (
                (root / 'index.html').is_file()
                and not dependencies
                and not dev_dependencies
            ):
                return (
                    [sys.executable, '-m', 'http.server', str(port), '--bind', '127.0.0.1'],
                    'static-http',
                )
            npm_bin = shutil.which('npm.cmd') or shutil.which('npm') or 'npm'
            if _is_vite_project(root, pkg):
                if 'dev' in scripts:
                    return (
                        [npm_bin, 'run', 'dev', '--', '--host', '127.0.0.1', '--port', str(port), '--strictPort'],
                        'vite-hmr',
                    )
                if 'preview' in scripts:
                    return (
                        [npm_bin, 'run', 'preview', '--', '--host', '127.0.0.1', '--port', str(port)],
                        'vite-preview',
                    )
            if 'start' in scripts:
                return ([npm_bin, 'run', 'start'], 'node-server')
            if 'dev' in scripts:
                return ([npm_bin, 'run', 'dev'], 'node-server')
            if 'preview' in scripts:
                return (
                    [npm_bin, 'run', 'preview', '--', '--host', '127.0.0.1', '--port', str(port)],
                    'vite-preview',
                )
        except Exception:
            pass

    if (root / 'server.js').is_file() and not (root / 'index.html').is_file():
        node_bin = shutil.which('node.exe') or shutil.which('node') or 'node'
        return ([node_bin, 'server.js'], 'node-server')

    return (
        [sys.executable, '-m', 'http.server', str(port), '--bind', '127.0.0.1'],
        'static-http',
    )


def _terminal_dev_server(project_dir: Path) -> tuple[str, int, str] | None:
    """Return a sandboxed dev-server command and container port for `npm run dev`."""
    package_json = project_dir / 'package.json'
    if not package_json.is_file():
        if (project_dir / 'index.html').is_file():
            return 'python:3.12-alpine', 8000, 'python3 -m http.server 8000 --bind 0.0.0.0'
        return None

    pkg = json.loads(package_json.read_text(encoding='utf-8'))
    if not isinstance(pkg, dict):
        return None
    scripts = pkg.get('scripts') or {}
    dependencies = pkg.get('dependencies') or {}
    dev_dependencies = pkg.get('devDependencies') or {}
    if (
        (project_dir / 'index.html').is_file()
        and not dependencies
        and not dev_dependencies
    ):
        return 'python:3.12-alpine', 8000, 'python3 -m http.server 8000 --bind 0.0.0.0'
    if 'dev' not in scripts:
        return None
    return (
        'node:22-alpine',
        5173,
        'npm install --no-audit --no-fund '
        '&& npm run dev -- --host 0.0.0.0 --port 5173',
    )


@dataclass
class ManagedProcess:
    build_id: str
    port: int
    mode: str
    command: list[str]
    process: Optional[subprocess.Popen[str]]
    started_at: str = field(default_factory=now_iso)
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=250))
    remote_sandbox: Any = None
    remote_host: Optional[str] = None
    remote_token: Optional[str] = None
    preview_base_path: str = ''
    workspace_synced: bool = False
    preview_healthy: bool = False
    preview_health_status: Optional[int] = None
    preview_health_checked_at: Optional[str] = None
    preview_health_error: Optional[str] = None

    @property
    def running(self) -> bool:
        if self.remote_sandbox is not None:
            return True
        return self.process is not None and self.process.poll() is None

    def status_dict(self) -> dict[str, Any]:
        return {
            'build_id': self.build_id,
            'running': self.running,
            'pid': self.process.pid if self.process and self.running else None,
            'exit_code': self.process.poll() if self.process else None,
            'port': self.port,
            'mode': self.mode,
            'preview_url': f'/api/agent/builds/{self.build_id}/preview/',
            'workspace_synced': self.workspace_synced,
            'preview_healthy': self.running and self.preview_healthy,
            'preview_health_status': self.preview_health_status,
            'preview_health_checked_at': self.preview_health_checked_at,
            'preview_health_error': self.preview_health_error,
            'started_at': self.started_at,
            'logs': list(self.logs)[-80:],
        }


class SandboxProcessSupervisor:
    """Starts, stops, restarts, and captures logs for per-build preview servers."""

    def __init__(self):
        self._lock = threading.Lock()
        self._procs: dict[str, ManagedProcess] = {}
        self._build_locks: dict[str, threading.RLock] = {}

    def _build_lock(self, build_id: str) -> threading.RLock:
        with self._lock:
            return self._build_locks.setdefault(build_id, threading.RLock())

    def _pump_logs(self, managed: ManagedProcess) -> None:
        process = managed.process
        if process is None:
            return
        stream = process.stdout
        if not stream:
            return
        try:
            for line in iter(stream.readline, ''):
                if not line:
                    break
                managed.logs.append(line.rstrip('\r\n'))
        except Exception:
            pass

    def status(self, build_id: str) -> dict[str, Any]:
        with self._lock:
            managed = self._procs.get(build_id)
            if not managed:
                return {
                    'build_id': build_id,
                    'running': False,
                    'pid': None,
                    'exit_code': None,
                    'port': None,
                    'mode': None,
                    'preview_url': None,
                    'workspace_synced': False,
                    'preview_healthy': False,
                    'preview_health_status': None,
                    'preview_health_checked_at': None,
                    'preview_health_error': None,
                    'started_at': None,
                    'logs': [],
                }
            return managed.status_dict()

    def get_port(self, build_id: str) -> Optional[int]:
        with self._lock:
            managed = self._procs.get(build_id)
            if managed and managed.running:
                return managed.port
            return None

    def get_preview_target(self, build_id: str) -> Optional[str]:
        with self._lock:
            managed = self._procs.get(build_id)
            if not managed or not managed.running:
                return None
            base = (managed.preview_base_path or '').rstrip('/')
            if managed.remote_host:
                return f'https://{managed.remote_host}{base}'
            return f'http://127.0.0.1:{managed.port}{base}'

    def get_preview_headers(self, build_id: str) -> dict[str, str]:
        with self._lock:
            managed = self._procs.get(build_id)
            if managed and managed.remote_token:
                return {'e2b-traffic-access-token': managed.remote_token}
            return {}

    def start(self, build_id: str) -> dict[str, Any]:
        with self._build_lock(build_id):
            iso = runtime_isolation_status()
            if not iso['preview_available']:
                if iso.get('preview_public_block_reason'):
                    raise RuntimeError(iso['preview_public_block_reason'])
                raise RuntimeError(
                    'Isolated preview runtime is unavailable: configure E2B_API_KEY, start Docker Desktop, '
                    'or explicitly opt in with ALLOW_UNSAFE_LOCAL_DEV_RUNTIME for local development.'
                )
            workspace = AgentWorkspace(build_id, persist=True)
            workspace.sync_to_database(replace=True)
            workspace_files = workspace.list_files()
            if not workspace_files:
                raise RuntimeError('Cannot start a preview because the workspace has no generated files.')
            with self._lock:
                existing = self._procs.get(build_id)
                if existing and existing.running and existing.preview_healthy:
                    return existing.status_dict()
                if existing and existing.running:
                    self.stop(build_id)

            if iso.get('e2b_configured'):
                self._start_e2b_preview(build_id, workspace)
            else:
                _sanitize_workspace_package_json(workspace.root)
                _ensure_vite_allowed_hosts(workspace.root)
                port = _find_free_port()
                cmd, mode = _detect_preview_command(workspace.root, port)
                preview_base_path = (
                    f'/api/agent/builds/{build_id}/preview' if mode == 'vite-hmr' else ''
                )
                if preview_base_path:
                    cmd = [*cmd, '--base', f'{preview_base_path}/']
                env = build_safe_subprocess_env({'PORT': str(port), 'HOST': '127.0.0.1', 'BROWSER': 'none'})

                if (mode.startswith('vite') or mode == 'node-server') and (workspace.root / 'package.json').is_file() and not (workspace.root / 'node_modules').exists():
                    npm_bin = shutil.which('npm.cmd') or shutil.which('npm') or 'npm'
                    subprocess.run(
                        [npm_bin, 'install', '--no-audit', '--no-fund'],
                        cwd=str(workspace.root),
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=180,
                    )

                proc = subprocess.Popen(
                    cmd,
                    cwd=str(workspace.root),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                )
                managed = ManagedProcess(
                    build_id=build_id,
                    port=port,
                    mode=mode,
                    command=cmd,
                    process=proc,
                    preview_base_path=preview_base_path,
                    workspace_synced=True,
                )
                with self._lock:
                    self._procs[build_id] = managed
                t = threading.Thread(target=self._pump_logs, args=(managed,), daemon=True)
                t.start()

            with self._lock:
                managed = self._procs[build_id]
            if not self._wait_for_preview_health(
                managed,
                timeout_seconds=90.0 if managed.remote_sandbox is not None else 12.0,
            ):
                detail = managed.preview_health_error or 'preview did not return a healthy response'
                self.stop(build_id)
                raise RuntimeError(f'Preview health verification failed: {detail}')
            return managed.status_dict()

    def _read_e2b_preview_logs(self, managed: ManagedProcess) -> tuple[Optional[int], list[str]]:
        sandbox = managed.remote_sandbox
        if sandbox is None:
            return None, []
        exit_code: Optional[int] = None
        log_lines: list[str] = []
        try:
            exit_raw = sandbox.files.read('/tmp/briefmind-preview.exit')
            if isinstance(exit_raw, bytes):
                exit_raw = exit_raw.decode('utf-8', errors='replace')
            exit_str = (exit_raw or '').strip()
            if exit_str:
                exit_code = int(exit_str.splitlines()[-1].strip())
        except Exception:
            exit_code = None
        try:
            log_raw = sandbox.files.read('/tmp/briefmind-preview.log')
            if isinstance(log_raw, bytes):
                log_raw = log_raw.decode('utf-8', errors='replace')
            if log_raw:
                log_lines = [line.rstrip('\r') for line in log_raw.splitlines() if line.strip()][-40:]
        except Exception:
            log_lines = []
        return exit_code, log_lines

    def _wait_for_preview_health(
        self,
        managed: ManagedProcess,
        *,
        timeout_seconds: float,
    ) -> bool:
        deadline = time.monotonic() + timeout_seconds
        last_error = 'preview did not respond before the health-check deadline'
        poll_count = 0
        while managed.running and time.monotonic() < deadline:
            poll_count += 1
            base = (managed.preview_base_path or '').rstrip('/')
            if managed.remote_host:
                url = f'https://{managed.remote_host}{base}/'
            else:
                url = f'http://127.0.0.1:{managed.port}{base}/'
            headers = (
                {'e2b-traffic-access-token': managed.remote_token}
                if managed.remote_host and managed.remote_token
                else {}
            )
            try:
                request = Request(url, headers=headers)
                with build_opener(_NoPreviewRedirect).open(request, timeout=3.0) as response:
                    status = int(response.status)
                if 200 <= status < 400:
                    managed.workspace_synced = True
                    managed.preview_healthy = True
                    managed.preview_health_status = status
                    managed.preview_health_checked_at = now_iso()
                    managed.preview_health_error = None
                    return True
                last_error = f'preview returned HTTP {status}'
            except HTTPError as exc:
                if 300 <= exc.code < 400:
                    exc.close()
                    managed.workspace_synced = True
                    managed.preview_healthy = True
                    managed.preview_health_status = int(exc.code)
                    managed.preview_health_checked_at = now_iso()
                    managed.preview_health_error = None
                    return True
                body_hint = ''
                try:
                    raw_body = exc.read(180)
                    if raw_body:
                        cleaned = ' '.join(raw_body.decode('utf-8', errors='replace').split())
                        if cleaned:
                            body_hint = f': {cleaned[:160]}'
                except Exception:
                    body_hint = ''
                last_error = f'preview returned HTTP {exc.code}{body_hint}'
                exc.close()
            except (URLError, TimeoutError, OSError) as exc:
                last_error = str(exc).splitlines()[0][:200] or exc.__class__.__name__

            # Check if the remote E2B server process exited with an error so we fail fast with real logs
            if managed.remote_sandbox is not None and poll_count % 4 == 0:
                exit_code, log_lines = self._read_e2b_preview_logs(managed)
                if log_lines:
                    managed.logs.clear()
                    managed.logs.extend(log_lines)
                if exit_code is not None:
                    tail = ' | '.join(log_lines[-6:]) if log_lines else f'exit code {exit_code}'
                    last_error = f'preview process exited ({exit_code}): {tail[:400]}'
                    break

            managed.preview_healthy = False
            managed.preview_health_error = last_error
            time.sleep(min(0.5, 0.05 * poll_count) if not managed.remote_host else min(0.5, 0.1 * poll_count))

        if managed.remote_sandbox is not None:
            _, log_lines = self._read_e2b_preview_logs(managed)
            if log_lines:
                managed.logs.clear()
                managed.logs.extend(log_lines)
                if 'preview process exited' not in last_error:
                    tail = ' | '.join(log_lines[-5:])
                    last_error = f'{last_error} ({tail[:320]})'
        elif managed.logs:
            tail = ' | '.join(list(managed.logs)[-5:])
            last_error = f'{last_error} ({tail[:320]})'

        managed.preview_health_checked_at = now_iso()
        managed.preview_health_error = last_error
        return False

    def _start_e2b_preview(self, build_id: str, workspace: AgentWorkspace) -> dict[str, Any]:
        try:
            from e2b import Sandbox
        except ImportError as exc:
            raise RuntimeError(
                'E2B is configured, but its SDK is not installed. Install backend requirements.'
            ) from exc

        sandbox = None
        try:
            _sanitize_workspace_package_json(workspace.root)
            _ensure_vite_allowed_hosts(workspace.root)
            sandbox = Sandbox.create(
                timeout=3600,
                metadata=_sandbox_metadata(build_id, 'preview'),
                network={
                    'allow_public_traffic': False,
                    'expose_localhost_ports': False,
                },
            )
            uploaded_file_count = _upload_workspace_to_e2b(sandbox, workspace.root)
            if uploaded_file_count == 0:
                raise RuntimeError('The workspace upload did not contain any files.')
            _, mode = _detect_preview_command(workspace.root, 5173)
            preview_base_path = ''
            if mode.startswith('vite'):
                port = 5173
                script = 'dev' if mode == 'vite-hmr' else 'preview'
                base_flag = ''
                if mode == 'vite-hmr':
                    preview_base_path = f'/api/agent/builds/{build_id}/preview'
                    base_flag = f' --strictPort --base={preview_base_path}/'
                inner_command = (
                    'npm install --no-audit --no-fund && '
                    f'PORT={port} HOST=0.0.0.0 npm run {script} -- --host 0.0.0.0 --port {port}{base_flag}'
                )
            elif mode == 'node-server':
                port = 3000
                pkg_path = workspace.root / 'package.json'
                pkg_data: dict[str, Any] = {}
                if pkg_path.is_file():
                    try:
                        pkg_data = json.loads(pkg_path.read_text(encoding='utf-8'))
                    except Exception:
                        pkg_data = {}
                scripts = pkg_data.get('scripts') if isinstance(pkg_data.get('scripts'), dict) else {}
                has_deps = bool(pkg_data.get('dependencies') or pkg_data.get('devDependencies'))
                install_prefix = 'npm install --no-audit --no-fund && ' if has_deps else ''
                if 'start' in scripts:
                    run_cmd = f'PORT={port} HOST=0.0.0.0 npm run start'
                elif 'dev' in scripts:
                    run_cmd = f'PORT={port} HOST=0.0.0.0 npm run dev'
                else:
                    run_cmd = f'PORT={port} HOST=0.0.0.0 node server.js'
                inner_command = f'{install_prefix}{run_cmd}'
            else:
                port = 8000
                inner_command = f'python3 -m http.server {port} --bind 0.0.0.0'

            command = (
                f'rm -f /tmp/briefmind-preview.log /tmp/briefmind-preview.exit && '
                f'({inner_command}) > /tmp/briefmind-preview.log 2>&1; '
                f'echo $? > /tmp/briefmind-preview.exit'
            )
            sandbox.commands.run(command, cwd=E2B_WORKSPACE_PATH, background=True)
            remote_host = sandbox.get_host(port)
            managed = ManagedProcess(
                build_id=build_id,
                port=port,
                mode=f'e2b_{mode}',
                command=[inner_command],
                process=None,
                remote_sandbox=sandbox,
                remote_host=remote_host,
                remote_token=sandbox.traffic_access_token,
                preview_base_path=preview_base_path,
                workspace_synced=True,
            )
            with self._lock:
                self._procs[build_id] = managed
            return managed.status_dict()
        except Exception as exc:
            if sandbox is not None:
                try:
                    sandbox.kill()
                except Exception:
                    logger.exception('Unable to stop E2B preview sandbox after startup failed.')
            logger.exception('Unable to start E2B preview for build %s.', build_id)
            raise RuntimeError(f'Unable to start E2B preview: {exc}') from exc

    def stop(self, build_id: str) -> dict[str, Any]:
        with self._build_lock(build_id):
            with self._lock:
                managed = self._procs.get(build_id)
            if managed and managed.remote_sandbox is not None:
                managed.remote_sandbox.kill()
                managed.remote_sandbox = None
                managed.remote_token = None
            elif managed and managed.process and managed.running:
                managed.process.terminate()
                try:
                    managed.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    managed.process.kill()
            return self.status(build_id)

    def restart(self, build_id: str, owner_id: Optional[str] = None) -> dict[str, Any]:
        with self._build_lock(build_id):
            if self is supervisor:
                from .live_preview import live_preview_manager

                resolved_owner = owner_id or 'local-dev'
                if owner_id is None:
                    try:
                        from .database import db_session, ensure_db_initialized
                        from .repository import get_agent_build

                        ensure_db_initialized()
                        with db_session() as db:
                            rec = get_agent_build(db, build_id)
                            if rec and rec.created_by:
                                resolved_owner = rec.created_by
                    except Exception:
                        pass
                self.stop(build_id)
                return live_preview_manager.start(
                    build_id,
                    owner_id=resolved_owner,
                    force_restart=True,
                )
            self.stop(build_id)
            return self.start(build_id)


supervisor = SandboxProcessSupervisor()


# --------------------------------------------------------------------------- #
# Interactive Terminal Session (PTY on Linux/Docker, Subprocess on Windows)
# --------------------------------------------------------------------------- #

async def run_terminal_websocket(websocket, build_id: str) -> None:
    """Authenticated, isolated WebSocket terminal.

    Runs commands inside a hardened Docker container when Docker is ready.
    Never silently falls back to an unrestricted host shell unless ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=true.
    """
    auth_required = os.getenv('AUTH_REQUIRED', 'false').strip().lower() in ('1', 'true', 'yes')
    authenticated_user_id: Optional[str] = None
    if auth_required:
        ticket = websocket.query_params.get('ticket') or ''
        if not ticket:
            await websocket.close(code=4401, reason='Terminal access ticket required.')
            return
        try:
            from .security import decode_terminal_token

            token_payload = decode_terminal_token(ticket, build_id)
        except Exception:
            await websocket.close(code=4401, reason='Invalid or expired terminal ticket.')
            return
        from .database import get_connection
        from .repository import agent_build_access_allowed, get_agent_build

        db = get_connection()
        try:
            user_id = token_payload.get('sub')
            session_id = token_payload.get('sid')
            ticket_id = token_payload.get('jti')
            if (
                not isinstance(user_id, str)
                or not isinstance(session_id, str)
                or not isinstance(ticket_id, str)
            ):
                await websocket.close(code=4403, reason='Build access denied.')
                return
            user = db.execute(
                """
                SELECT u.id FROM users u
                JOIN auth_sessions s ON s.user_id = u.id
                JOIN terminal_tickets t ON t.user_id = u.id AND t.session_id = s.id
                WHERE u.id = ? AND s.id = ? AND s.revoked_at IS NULL
                  AND s.expires_at > ? AND t.id = ? AND t.build_id = ?
                  AND t.used_at IS NULL AND t.expires_at > ?
                """,
                (
                    user_id,
                    session_id,
                    now_iso(),
                    ticket_id,
                    build_id,
                    now_iso(),
                ),
            ).fetchone()
            build = get_agent_build(db, build_id)
            if not user or not build:
                await websocket.close(code=4403, reason='Build access denied.')
                return
            if token_payload.get('role') != 'admin' and not agent_build_access_allowed(db, build, user_id):
                await websocket.close(code=4403, reason='Build access denied.')
                return
            consumed = db.execute(
                """
                UPDATE terminal_tickets SET used_at = ?
                WHERE id = ? AND build_id = ? AND user_id = ? AND session_id = ?
                  AND used_at IS NULL AND expires_at > ?
                """,
                (now_iso(), ticket_id, build_id, user_id, session_id, now_iso()),
            )
            if consumed.rowcount != 1:
                await websocket.close(code=4401, reason='Terminal ticket has already been used.')
                return
            db.commit()
            authenticated_user_id = user_id
        finally:
            db.close()

    workspace = AgentWorkspace(build_id, persist=True)
    env = build_safe_subprocess_env({'TERM': 'xterm-256color'})
    await websocket.accept()

    iso = runtime_isolation_status()
    if not iso['terminal_available']:
        await websocket.send_text(
            '\x1b[33m[Runtime Isolation Blocker]\x1b[0m\r\n'
            'Interactive terminal execution is disabled because no E2B or hardened Docker sandbox is available.\r\n'
            'BriefMind refuses to fall back silently to an unrestricted host shell.\r\n'
            'Configure E2B_API_KEY, start Docker Desktop, or explicitly set ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=true for local-only development.\r\n'
        )
        await websocket.close(code=1008)
        return

    if iso.get('e2b_configured'):
        await _run_e2b_terminal(websocket, build_id, workspace, authenticated_user_id)
        return

    if iso['docker_ready']:
        # Hardened container command runner scoped strictly to /workspace
        # Supports persistent cd, Up/Down command history, and live Ctrl+C cancellation.
        import uuid

        rel_cwd = Path('.')
        history: list[str] = []
        hist_idx = 0

        def _docker_prompt() -> str:
            sub = '' if str(rel_cwd) in ('.', '') else f'/{rel_cwd.as_posix()}'
            return f'\x1b[32msandbox:/workspace{sub}$\x1b[0m '

        scripts_hint = ''
        pkg_path = workspace.root / 'package.json'
        if pkg_path.is_file():
            try:
                scripts = list((json.loads(pkg_path.read_text(encoding='utf-8')).get('scripts') or {}).keys())
                if scripts:
                    scripts_hint = f'\x1b[90mpackage.json scripts: {", ".join(scripts)} (Ctrl+C stops running commands)\x1b[0m\r\n'
            except Exception:
                pass

        net_mode = os.getenv('DOCKER_TERMINAL_NETWORK', 'bridge').strip() or 'bridge'
        await websocket.send_text(
            f'\x1b[36mBriefMind Isolated Docker Terminal — {build_id}\x1b[0m\r\n'
            f'\x1b[90mSandbox: --network={net_mode} --cap-drop=ALL --security-opt=no-new-privileges --memory=1024m --cpus=1.5\x1b[0m\r\n'
            f'\x1b[90mBackend workspace: {workspace.root} (mounted in the sandbox as /workspace)\x1b[0m\r\n'
            + scripts_hint
            + '\r\n'
            + _docker_prompt()
        )

        loop = asyncio.get_running_loop()
        buf = ''
        active_proc: Optional[subprocess.Popen[bytes]] = None
        active_cname: Optional[str] = None
        active_task: Optional[asyncio.Task[Any]] = None

        async def _kill_active() -> None:
            nonlocal active_proc, active_cname
            cname = active_cname
            proc = active_proc
            if cname:
                await loop.run_in_executor(
                    None,
                    lambda: subprocess.run(['docker', 'rm', '-f', cname], capture_output=True),
                )
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass

        async def _run_docker_command(cmd: str) -> None:
            nonlocal active_proc, active_cname
            sub = '' if str(rel_cwd) in ('.', '') else f'/{rel_cwd.as_posix()}'
            cname = f'bm-term-{uuid.uuid4().hex[:10]}'
            active_cname = cname
            lower_cmd = cmd.lstrip().lower()
            is_python_cmd = lower_cmd.startswith(('python ', 'python3 ', 'pip ', 'pip3 ', 'pytest'))
            image = 'python:3.12-alpine' if is_python_cmd else 'node:22-alpine'
            container_port: Optional[int] = None
            host_port: Optional[int] = None
            if lower_cmd in ('npm run dev', 'npm.cmd run dev'):
                try:
                    dev_server = _terminal_dev_server((workspace.root / rel_cwd).resolve())
                except (OSError, json.JSONDecodeError) as exc:
                    await websocket.send_text(f'\x1b[31mUnable to read the project package.json: {exc}\x1b[0m\r\n')
                    await websocket.send_text(_docker_prompt())
                    active_cname = None
                    return
                if not dev_server:
                    await websocket.send_text(
                        '\x1b[31mNo runnable dev script was found here. cd to the app folder or add a package.json dev script.\x1b[0m\r\n'
                    )
                    await websocket.send_text(_docker_prompt())
                    active_cname = None
                    return
                if net_mode.lower() in ('host', 'none'):
                    await websocket.send_text(
                        '\x1b[31mPort forwarding needs a Docker bridge network. Set DOCKER_TERMINAL_NETWORK=bridge.\x1b[0m\r\n'
                    )
                    await websocket.send_text(_docker_prompt())
                    active_cname = None
                    return
                image, container_port, cmd = dev_server
                host_port = _find_free_port()
                await websocket.send_text(
                    f'\x1b[36mDev server URL: http://127.0.0.1:{host_port} '
                    f'(sandbox port {container_port})\x1b[0m\r\n'
                )
            docker_cmd = [
                'docker', 'run', '--rm',
                '--name', cname,
                '--cap-drop=ALL',
                '--security-opt=no-new-privileges:true',
                f'--network={net_mode}',
                '--memory=1024m',
                '--cpus=1.5',
                '--pids-limit=128',
                '-e', 'PYTHONUNBUFFERED=1',
                '-e', 'FORCE_COLOR=1',
                '-e', 'NPM_CONFIG_COLOR=always',
                f'--workdir=/workspace{sub}',
                '-v', f'{workspace.root.resolve()}:/workspace:rw',
            ]
            if container_port == 5173:
                docker_cmd.extend(['-v', f'/workspace{sub}/node_modules'])
            if host_port is not None and container_port is not None:
                docker_cmd.extend(['-p', f'127.0.0.1:{host_port}:{container_port}'])
            docker_cmd.extend([image, 'sh', '-lc', cmd])
            proc = subprocess.Popen(
                docker_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
            )
            active_proc = proc
            assert proc.stdout is not None
            stdout_fd = proc.stdout.fileno()
            try:
                while True:
                    data = await loop.run_in_executor(None, os.read, stdout_fd, 4096)
                    if not data:
                        break
                    text = data.decode('utf-8', errors='replace').replace('\r\n', '\n').replace('\n', '\r\n')
                    await websocket.send_text(text)
                await loop.run_in_executor(None, proc.wait)
            except asyncio.CancelledError:
                await _kill_active()
            except Exception as exc:
                await websocket.send_text(f'\x1b[31mError: {exc}\x1b[0m\r\n')
            finally:
                active_proc = None
                active_cname = None
                try:
                    await websocket.send_text(_docker_prompt())
                except Exception:
                    pass

        async def _replace_line(new_text: str) -> None:
            nonlocal buf
            if buf:
                await websocket.send_text('\b \b' * len(buf))
            buf = new_text
            if buf:
                await websocket.send_text(buf)

        try:
            while True:
                chunk = await websocket.receive_text()
                if _parse_resize_control(chunk) is not None:
                    continue
                # If a command is currently running, allow Ctrl+C to interrupt it immediately
                if active_task and not active_task.done():
                    if '\x03' in chunk:
                        await websocket.send_text('^C\r\n')
                        active_task.cancel()
                    continue

                # Handle xterm Up/Down arrow escape sequences for command history
                if chunk == '\x1b[A':
                    if history and hist_idx > 0:
                        hist_idx -= 1
                        await _replace_line(history[hist_idx])
                    continue
                if chunk == '\x1b[B':
                    if history and hist_idx < len(history) - 1:
                        hist_idx += 1
                        await _replace_line(history[hist_idx])
                    else:
                        hist_idx = len(history)
                        await _replace_line('')
                    continue
                if chunk.startswith('\x1b'):
                    continue

                for ch in chunk:
                    if ch in ('\r', '\n'):
                        cmd = buf.strip()
                        buf = ''
                        await websocket.send_text('\r\n')
                        if cmd:
                            if not history or history[-1] != cmd:
                                history.append(cmd)
                            hist_idx = len(history)
                            low = cmd.lower()
                            if low in ('exit', 'quit'):
                                await websocket.send_text('Sandbox session closed.\r\n')
                                return
                            if low in ('cls', 'clear'):
                                await websocket.send_text('\x1b[2J\x1b[H' + _docker_prompt())
                                continue
                            if low == 'pwd':
                                sub = '' if str(rel_cwd) in ('.', '') else f'/{rel_cwd.as_posix()}'
                                await websocket.send_text(f'/workspace{sub}\r\n' + _docker_prompt())
                                continue
                            if low == 'cd' or low.startswith('cd '):
                                arg = cmd[2:].strip().strip('"').strip("'")
                                root_resolved = workspace.root.resolve()
                                target = root_resolved if not arg else (root_resolved / rel_cwd / arg).resolve()
                                try:
                                    rel = target.relative_to(root_resolved)
                                    if target.is_dir():
                                        rel_cwd = rel
                                    else:
                                        await websocket.send_text(f'\x1b[31mDirectory not found: {arg}\x1b[0m\r\n')
                                except ValueError:
                                    await websocket.send_text('\x1b[31mAccess denied: cannot leave /workspace.\x1b[0m\r\n')
                                await websocket.send_text(_docker_prompt())
                                continue
                            active_task = asyncio.create_task(_run_docker_command(cmd))
                            break
                        await websocket.send_text(_docker_prompt())
                    elif ch in ('\x7f', '\b'):
                        if buf:
                            buf = buf[:-1]
                            await websocket.send_text('\b \b')
                    elif ch == '\x03':
                        buf = ''
                        await websocket.send_text('^C\r\n' + _docker_prompt())
                    elif ord(ch) >= 32:
                        buf += ch
                        await websocket.send_text(ch)
        except Exception:
            pass
        finally:
            if active_task and not active_task.done():
                active_task.cancel()
            await _kill_active()
            await _persist_terminal_workspace(websocket, workspace, build_id)
        return

    is_posix_pty = os.name == 'posix'
    if is_posix_pty:
        import pty  # type: ignore[import-not-found]

        master_fd, slave_fd = pty.openpty()
        shell = os.getenv('SHELL') or '/bin/sh'
        proc = subprocess.Popen(
            [shell],
            cwd=str(workspace.root),
            env=env,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            close_fds=True,
        )
        os.close(slave_fd)

        loop = asyncio.get_running_loop()

        async def _reader():
            try:
                while proc.poll() is None:
                    data = await loop.run_in_executor(None, os.read, master_fd, 4096)
                    if not data:
                        break
                    await websocket.send_text(data.decode('utf-8', errors='replace'))
            except Exception:
                pass

        read_task = asyncio.create_task(_reader())
        try:
            while proc.poll() is None:
                msg = await websocket.receive_text()
                if _parse_resize_control(msg) is not None:
                    continue
                os.write(master_fd, msg.encode('utf-8'))
        except Exception:
            pass
        finally:
            read_task.cancel()
            try:
                os.close(master_fd)
            except OSError:
                pass
            if proc.poll() is None:
                proc.terminate()
            await _persist_terminal_workspace(websocket, workspace, build_id)
        return

    # Windows real interactive terminal (works on both Selector and Proactor event loops)
    current_dir = workspace.root.resolve()
    root_dir = workspace.root.resolve()
    running_proc: Optional[subprocess.Popen[bytes]] = None
    loop = asyncio.get_running_loop()

    def _prompt() -> str:
        return f'\x1b[32mPS {current_dir}>\x1b[0m '

    await websocket.send_text(
        f'\x1b[36mBriefMind Integrated Terminal — {build_id}\x1b[0m\r\n'
        f'\x1b[90mWorkspace: {root_dir}\x1b[0m\r\n\r\n'
        + _prompt()
    )
    buf = ''
    try:
        while True:
            chunk = await websocket.receive_text()
            if _parse_resize_control(chunk) is not None:
                continue
            for ch in chunk:
                if ch in ('\r', '\n'):
                    cmd = buf.strip()
                    buf = ''
                    await websocket.send_text('\r\n')
                    if cmd:
                        low = cmd.lower()
                        if low in ('exit', 'quit'):
                            await websocket.send_text('Session closed.\r\n')
                            return
                        if low in ('cls', 'clear'):
                            await websocket.send_text('\x1b[2J\x1b[H' + _prompt())
                            continue
                        if low == 'pwd':
                            await websocket.send_text(f'{current_dir}\r\n' + _prompt())
                            continue
                        if low == 'cd' or low.startswith('cd '):
                            arg = cmd[2:].strip().strip('"').strip("'")
                            target = root_dir if not arg else (current_dir / arg).resolve()
                            try:
                                target.relative_to(root_dir)
                                if target.is_dir():
                                    current_dir = target
                                else:
                                    await websocket.send_text(f'\x1b[31mDirectory not found: {arg}\x1b[0m\r\n')
                            except ValueError:
                                await websocket.send_text('\x1b[31mAccess denied: cannot leave build workspace.\x1b[0m\r\n')
                            await websocket.send_text(_prompt())
                            continue

                        # Execute real command via PowerShell / cmd inside current_dir
                        shell_cmd = ['powershell', '-NoLogo', '-NoProfile', '-Command', cmd]
                        try:
                            running_proc = subprocess.Popen(
                                shell_cmd,
                                cwd=str(current_dir),
                                env=env,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                bufsize=0,
                            )
                            assert running_proc.stdout is not None
                            win_fd = running_proc.stdout.fileno()

                            while True:
                                data = await loop.run_in_executor(None, os.read, win_fd, 4096)
                                if not data:
                                    break
                                text = data.decode('utf-8', errors='replace').replace('\r\n', '\n').replace('\n', '\r\n')
                                await websocket.send_text(text)
                            await loop.run_in_executor(None, running_proc.wait)
                        except Exception as exc:  # noqa: BLE001
                            await websocket.send_text(f'\x1b[31mError: {exc}\x1b[0m\r\n')
                        finally:
                            running_proc = None

                    await websocket.send_text(_prompt())
                elif ch in ('\x7f', '\b'):
                    if buf:
                        buf = buf[:-1]
                        await websocket.send_text('\b \b')
                elif ch == '\x03':
                    if running_proc and running_proc.poll() is None:
                        running_proc.terminate()
                    buf = ''
                    await websocket.send_text('^C\r\n' + _prompt())
                elif ord(ch) >= 32:
                    buf += ch
                    await websocket.send_text(ch)
    except Exception:
        pass
    finally:
        if running_proc and running_proc.poll() is None:
            running_proc.terminate()
        await _persist_terminal_workspace(websocket, workspace, build_id)


async def _persist_terminal_workspace(websocket, workspace: AgentWorkspace, build_id: str) -> None:
    try:
        await asyncio.to_thread(workspace.sync_to_database, replace=True)
    except Exception as exc:
        logger.exception('Unable to persist terminal workspace for build %s.', build_id)
        try:
            await websocket.send_text(f'\x1b[31mWorkspace persistence failed: {exc}\x1b[0m\r\n')
        except Exception:
            logger.debug('WebSocket closed before workspace persistence warning could be delivered.')
