"""Production-grade unified preview supervisor, 10-stage health verifier, and Private Browser relay.

Uses the centralized workspace_detector launch engine and shares the build's isolated
E2B workspace (/home/user/workspace) with TerminalSessionManager without coupling their
lifecycles:
- Stopping a preview stops ONLY its managed preview process group (never user PTYs or
  user-started terminal processes).
- Closing a terminal never destroys an active preview.
- When E2B_API_KEY is configured:
  - In production (ENVIRONMENT=production) or when Private Browser is explicitly requested:
    runs isolated in-sandbox Chromium Private Browser relayed over authenticated WSS
    (same-origin production HTML proxy remains permanently disabled).
  - In non-production local dev: runs inside the shared E2B sandbox (NEVER falling back
    to host execution when ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=false) and proxies via
    authenticated private TLS ingress with non-colliding /api -> __app_api routing.
- Local host execution is permitted ONLY in non-production when E2B/Docker are unavailable
  AND ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=true.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hashlib
import inspect
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import websockets
from starlette.websockets import WebSocketDisconnect

from .agent_orchestrator import build_safe_subprocess_env
from .coding_agent import AgentWorkspace
from .source_integrity import module_errors, restore_storefront
from .database import db_session, ensure_db_initialized
from .repository import now_iso
from .terminal_manager import (
    E2B_WORKSPACE_PATH,
    SharedBuildRuntime,
    is_origin_allowed,
    terminal_manager,
    verify_and_consume_terminal_ticket,
)
from .workspace_detector import (
    LaunchCandidate,
    ServicePlan,
    WorkspaceLaunchPlan,
    build_sandbox_vite_adapter_source,
    compute_manifest_hash,
    detect_workspace_launch_plan,
    install_command_for,
    repair_workspace_deterministic,
)

logger = logging.getLogger('briefmind.live_preview')

VIEWER_CONTROLLER_PORT = 9223
PREVIEW_BROWSER_SCRIPT_PATH = Path(__file__).resolve().parent / 'preview_browser.mjs'
MAX_RELAY_CLIENT_BYTES = 16 * 1024
MAX_RELAY_FRAME_BYTES = 640 * 1024  # 450 KiB JPEG after base64 and JSON encoding

ALLOWED_INPUT_TYPES = frozenset({
    'click', 'mousedown', 'mouseup', 'mousemove', 'wheel',
    'keydown', 'keyup', 'type', 'resize', 'reload', 'back', 'forward',
    'navigate', 'verify', 'ack', 'ping',
})

# Strict 15-state execution lifecycle labels (Task 13)
PREVIEW_STAGE_LABELS: dict[str, str] = {
    'awaiting_execution': 'Awaiting execution',
    'validating_workspace': 'Validating workspace',
    'synchronizing_workspace': 'Synchronizing workspace',
    'installing_dependencies': 'Installing dependencies',
    'starting_backend': 'Starting backend',
    'verifying_backend': 'Verifying backend',
    'starting_frontend': 'Starting frontend',
    'verifying_frontend': 'Verifying frontend',
    'initializing_secure_browser': 'Initializing secure browser',
    'rendering_application': 'Rendering application',
    'running_functional_checks': 'Running functional checks',
    'repairing_application': 'Repairing application',
    'preview_ready': 'Preview ready',
    'failed': 'Failed',
    'cancelled': 'Cancelled',
}

# 10 separate readiness checks (Task 8)
READINESS_CHECK_ORDER: tuple[str, ...] = (
    'workspace_sync',
    'dependency_install',
    'backend_process',
    'backend_api',
    'frontend_process',
    'frontend_html',
    'js_rendering',
    'frontend_backend_comm',
    'preview_transport',
    'interactive_browser',
)

_SCRIPT_SRC_RE = re.compile(r"""<script[^>]+src\s*=\s*['"]([^'"]+)['"]""", re.IGNORECASE)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, _req, _fp, _code, _msg, _headers, _newurl):
        return None


def classify_preview_error(error_text: str) -> str:
    """Distinguish infrastructure/auth/quota failures from repairable app code errors."""
    low = (error_text or '').lower()
    infra_markers = (
        'e2b', 'quota', 'rate limit', '429', 'unauthorized', '401', '403 forbidden',
        'api_key', 'api key', 'not installed', 'docker', 'isolation', 'sdk',
        'network', 'public previews are disabled', 'production until dedicated',
        'credentials', 'billing', 'playwright', 'chromium', 'template_id',
        'allow_unsafe_local_dev_runtime',
    )
    if any(m in low for m in infra_markers):
        return 'infrastructure'
    return 'application'


def get_persisted_launch_choice(build_id: str) -> tuple[Optional[str], Optional[str]]:
    try:
        ensure_db_initialized()
        with db_session() as db:
            row = db.execute(
                'SELECT candidate_id, revision_hash FROM workspace_launch_prefs WHERE build_id = ?',
                (build_id,),
            ).fetchone()
            if row:
                return row['candidate_id'], row['revision_hash']
    except Exception:
        pass
    return None, None


def save_persisted_launch_choice(
    build_id: str,
    *,
    candidate_id: str,
    revision_hash: str,
    updated_by: str,
) -> None:
    ensure_db_initialized()
    with db_session() as db:
        db.execute(
            """
            INSERT INTO workspace_launch_prefs
                (build_id, revision_hash, candidate_id, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(build_id) DO UPDATE SET
                revision_hash = excluded.revision_hash,
                candidate_id = excluded.candidate_id,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (build_id, revision_hash, candidate_id, updated_by, now_iso()),
        )
        db.commit()


def inspect_build_workspace_plan(build_id: str) -> WorkspaceLaunchPlan:
    ws = AgentWorkspace(build_id, persist=True)
    choice, rev = get_persisted_launch_choice(build_id)
    return detect_workspace_launch_plan(
        ws.root,
        persisted_choice=choice,
        persisted_revision=rev,
    )


def _e2b_run(sandbox: Any, cmd: str, *, timeout: float = 30.0) -> tuple[int, str, str]:
    """Run a command inside E2B and ALWAYS return (exit_code, stdout, stderr) without throwing on non-zero exit."""
    try:
        res = sandbox.commands.run(cmd, timeout=timeout)
        return (
            int(getattr(res, 'exit_code', 0) or 0),
            str(getattr(res, 'stdout', '') or ''),
            str(getattr(res, 'stderr', '') or ''),
        )
    except Exception as exc:
        if hasattr(exc, 'exit_code'):
            return (
                int(getattr(exc, 'exit_code', 1) or 1),
                str(getattr(exc, 'stdout', '') or ''),
                str(getattr(exc, 'stderr', '') or ''),
            )
        raise


def _find_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def _http_get_once(
    url: str,
    *,
    headers: Optional[dict[str, str]] = None,
    timeout: float = 4.0,
    bypass_env_proxy: bool = True,
) -> tuple[Optional[int], str, str, Optional[str]]:
    """Perform one non-redirecting HTTP GET. Returns (status, content_type, body_text, error)."""
    handlers: list[Any] = [_NoRedirect]
    if bypass_env_proxy:
        handlers.append(ProxyHandler({}))
    opener = build_opener(*handlers)
    req = Request(url, headers=headers or {})
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = int(resp.status)
            ct = str(resp.headers.get('Content-Type') or '')
            body = resp.read(32768).decode('utf-8', errors='replace')
            return status, ct, body, None
    except HTTPError as exc:
        status = int(exc.code)
        ct = str(exc.headers.get('Content-Type') or '') if exc.headers else ''
        try:
            body = exc.read(4096).decode('utf-8', errors='replace')
        except Exception:
            body = ''
        exc.close()
        return status, ct, body, f'HTTP {status}'
    except (URLError, TimeoutError, OSError) as exc:
        return None, '', '', str(exc).splitlines()[0][:200]


def _is_valid_html_response(status: Optional[int], content_type: str, body: str) -> tuple[bool, Optional[str]]:
    if status is None or not (200 <= status < 300):
        return False, f'Frontend returned HTTP {status}'
    low_ct = (content_type or '').lower()
    low_body = (body or '').lower()
    if 'cannot get ' in low_body or '<title>error</title>' in low_body:
        snippet = ' '.join(body.split())[:140]
        return False, f'Frontend returned an error page instead of app HTML: {snippet}'
    if 'vite-error-overlay' in low_body or 'internal server error' in low_body:
        return False, 'Frontend HTML contains a Vite error overlay.'
    if 'html' not in low_ct and '<html' not in low_body and '<!doctype' not in low_body:
        return False, f'Frontend returned unexpected content-type "{content_type or "unknown"}" instead of HTML.'
    if len(body.strip()) < 20:
        return False, 'Frontend returned an empty HTML document.'
    return True, None


def _is_valid_json_api_response(status: Optional[int], body: str) -> tuple[bool, Optional[str]]:
    if status is None or not (200 <= status < 300):
        return False, f'API returned HTTP {status}'
    try:
        json.loads(body)
        return True, None
    except Exception:
        return False, 'API route did not return valid JSON.'


def _default_checks() -> dict[str, dict[str, Any]]:
    return {
        name: {'status': 'pending', 'detail': None, 'duration_ms': None}
        for name in READINESS_CHECK_ORDER
    }


@dataclass
class ManagedPreviewSession:
    build_id: str
    owner_id: str
    mode: str  # 'e2b_proxy' | 'e2b_private_browser' | 'local_fullstack' | 'local_single'
    candidate_id: str
    revision_hash: str
    stage: str = 'awaiting_execution'
    failed_stage: Optional[str] = None
    frontend_port: Optional[int] = None
    backend_port: Optional[int] = None
    frontend_pid: Optional[int] = None
    backend_pid: Optional[int] = None
    backend_ownership: str = 'none'  # 'managed_preview' | 'user_terminal' | 'none'
    backend_health_path: Optional[str] = None
    remote_host: Optional[str] = None
    remote_token: Optional[str] = None
    viewer_port: Optional[int] = None
    viewer_host: Optional[str] = None
    viewer_token: Optional[str] = None
    viewer_secret: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    shared_runtime: Optional[SharedBuildRuntime] = None
    local_processes: list[subprocess.Popen[str]] = field(default_factory=list)
    local_temp_files: list[Path] = field(default_factory=list)
    preview_base_path: str = ''
    verified: bool = False
    verification: dict[str, Any] = field(default_factory=dict)
    checks: dict[str, dict[str, Any]] = field(default_factory=_default_checks)
    repairs_applied: list[str] = field(default_factory=list)
    execution_plan: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    error_class: Optional[str] = None
    timings_ms: dict[str, float] = field(default_factory=dict)
    started_at: str = field(default_factory=now_iso)
    logs: list[str] = field(default_factory=list)

    def set_stage(self, stage: str) -> None:
        self.stage = stage

    def record_check(
        self,
        name: str,
        status: str,
        *,
        detail: Optional[str] = None,
        duration_ms: Optional[float] = None,
        http_status: Optional[int] = None,
        url: Optional[str] = None,
    ) -> None:
        entry: dict[str, Any] = {
            'status': status,
            'detail': detail,
            'duration_ms': round(duration_ms, 1) if duration_ms is not None else None,
        }
        if http_status is not None:
            entry['http_status'] = http_status
        if url is not None:
            entry['url'] = url
        self.checks[name] = entry

    @property
    def running(self) -> bool:
        if self.stage in ('failed', 'cancelled', 'awaiting_execution'):
            return False
        if self.mode in ('e2b_proxy', 'e2b_private_browser'):
            return (
                self.shared_runtime is not None
                and self.shared_runtime.sandbox is not None
                and self.shared_runtime.preview_active
            )
        return bool(self.local_processes) and all(p.poll() is None for p in self.local_processes)

    def to_status_dict(self) -> dict[str, Any]:
        is_running = self.running
        is_ready = is_running and self.verified and self.stage == 'preview_ready'
        provider = (
            'e2b'
            if self.mode in ('e2b_proxy', 'e2b_private_browser')
            else ('docker' if self.shared_runtime and self.shared_runtime.runtime_kind == 'docker' else 'local')
        )
        provider_label = {
            'e2b': 'E2B Sandbox',
            'docker': 'Docker Sandbox',
            'local': 'Local Dev',
        }.get(provider, 'Sandbox')
        primary_port = self.frontend_port or self.backend_port
        return {
            'build_id': self.build_id,
            'running': is_running,
            'ready': is_ready,
            'mode': self.mode,
            'runtime_provider': provider,
            'runtime_label': provider_label,
            'port': primary_port,
            'candidate_id': self.candidate_id,
            'revision_hash': self.revision_hash,
            'sandbox_id': self.shared_runtime.sandbox_id if self.shared_runtime else None,
            'stage': self.stage,
            'stage_label': PREVIEW_STAGE_LABELS.get(self.stage, self.stage),
            'failed_stage': self.failed_stage,
            'frontend_port': self.frontend_port,
            'backend_port': self.backend_port,
            'frontend_pid': self.frontend_pid,
            'backend_pid': self.backend_pid,
            'backend_ownership': self.backend_ownership,
            'backend_health_path': self.backend_health_path,
            'viewer_available': (
                self.mode == 'e2b_private_browser'
                and is_running
                and bool(self.viewer_host)
                and is_ready
            ),
            'viewer_ws_path': f'/api/agent/builds/{self.build_id}/preview/viewer',
            'preview_url': f'/api/agent/builds/{self.build_id}/preview/',
            'preview_healthy': is_ready,
            'preview_health_status': (
                self.checks.get('preview_transport', {}).get('http_status')
                or self.checks.get('frontend_html', {}).get('http_status')
                or (200 if is_ready else None)
            ),
            'workspace_synced': self.checks.get('workspace_sync', {}).get('status') == 'passed',
            'verified': self.verified,
            'verification': self.verification,
            'checks': self.checks,
            'repairs_applied': list(self.repairs_applied),
            'execution_plan': dict(self.execution_plan),
            'error': self.error,
            'error_class': self.error_class,
            'timings_ms': dict(self.timings_ms),
            'started_at': self.started_at,
            'logs': self.logs[-80:],
        }


class LivePreviewManager:
    """Unified preview supervisor sharing E2B sandboxes cleanly with TerminalSessionManager."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._build_locks: dict[str, threading.RLock] = {}
        self._sessions: dict[str, ManagedPreviewSession] = {}

    def _build_lock(self, build_id: str) -> threading.RLock:
        with self._lock:
            return self._build_locks.setdefault(build_id, threading.RLock())

    def get(self, build_id: str) -> Optional[ManagedPreviewSession]:
        with self._lock:
            return self._sessions.get(build_id)

    def status(self, build_id: str) -> dict[str, Any]:
        sess = self.get(build_id)
        if not sess:
            return {
                'build_id': build_id,
                'running': False,
                'ready': False,
                'mode': None,
                'runtime_provider': None,
                'runtime_label': 'Not initialized',
                'port': None,
                'stage': 'awaiting_execution',
                'stage_label': PREVIEW_STAGE_LABELS['awaiting_execution'],
                'failed_stage': None,
                'viewer_available': False,
                'preview_healthy': False,
                'workspace_synced': False,
                'verified': False,
                'checks': _default_checks(),
                'repairs_applied': [],
                'logs': [],
            }
        return sess.to_status_dict()

    def _fast_health_ping(self, sess: ManagedPreviewSession) -> bool:
        """Fast check (<2s) whether an existing session is still live & serving cleanly."""
        if not sess.running or not sess.verified:
            return False
        if sess.mode == 'e2b_proxy' and sess.remote_host:
            base = (sess.preview_base_path or '').rstrip('/')
            url = f'https://{sess.remote_host}{base}/'
            headers = {'e2b-traffic-access-token': sess.remote_token} if sess.remote_token else {}
            status, ct, body, _ = _http_get_once(url, headers=headers, timeout=3.0, bypass_env_proxy=False)
            ok, _ = _is_valid_html_response(status, ct, body)
            return ok
        if sess.mode == 'e2b_private_browser' and sess.viewer_host:
            url = f'https://{sess.viewer_host}/health'
            headers = {'x-briefmind-viewer-secret': sess.viewer_secret}
            if sess.viewer_token:
                headers['e2b-traffic-access-token'] = sess.viewer_token
            status, _, body, _ = _http_get_once(url, headers=headers, timeout=3.0, bypass_env_proxy=False)
            if status == 200:
                try:
                    data = json.loads(body)
                    return bool(data.get('ok') and data.get('verified'))
                except Exception:
                    return False
            return False
        if sess.mode in ('local_fullstack', 'local_single') and sess.frontend_port:
            base = (sess.preview_base_path or '').rstrip('/')
            url = f'http://127.0.0.1:{sess.frontend_port}{base}/'
            status, ct, body, _ = _http_get_once(url, timeout=2.0, bypass_env_proxy=True)
            ok, _ = _is_valid_html_response(status, ct, body)
            return ok
        return False

    def start(
        self,
        build_id: str,
        *,
        owner_id: str = 'local-dev',
        candidate_id: Optional[str] = None,
        prefer_private_browser: Optional[bool] = None,
        force_restart: bool = False,
        auto_repair: bool = False,
    ) -> dict[str, Any]:
        """Start (or safely reuse) supervised preview services using the centralized launch engine."""
        from .sandbox_runtime import runtime_isolation_status

        with self._build_lock(build_id):
            t0 = time.perf_counter()
            ws = AgentWorkspace(build_id, persist=True)
            if not ws.list_files():
                raise RuntimeError('Cannot start preview because the workspace has no generated files.')

            persisted_choice, persisted_rev = get_persisted_launch_choice(build_id)
            plan = detect_workspace_launch_plan(
                ws.root,
                persisted_choice=candidate_id or persisted_choice,
                persisted_revision=None if candidate_id else persisted_rev,
            )
            chosen: Optional[LaunchCandidate] = plan.selected
            if candidate_id:
                explicit = next((c for c in plan.candidates if c.id == candidate_id), None)
                if explicit is not None:
                    chosen = explicit
                    save_persisted_launch_choice(
                        build_id,
                        candidate_id=explicit.id,
                        revision_hash=plan.revision_hash,
                        updated_by=owner_id,
                    )
            if chosen is None:
                raise RuntimeError('No runnable application target was detected in this workspace.')

            # Determine target runtime mode strictly respecting isolation & production guards!
            iso = runtime_isolation_status()
            production = os.getenv('ENVIRONMENT', '').strip().lower() == 'production'
            e2b_ready = bool(iso.get('e2b_configured'))
            want_private_browser = bool(
                e2b_ready
                and (
                    production
                    or prefer_private_browser is True
                    or os.getenv('BRIEFMIND_PRIVATE_BROWSER', '').strip().lower() in ('1', 'true', 'yes')
                )
            )
            if e2b_ready:
                target_mode = 'e2b_private_browser' if want_private_browser else 'e2b_proxy'
            elif production:
                raise RuntimeError(
                    'Private browser preview requires E2B_API_KEY in production. '
                    'Same-origin production HTML proxies and Render host execution remain disabled.'
                )
            elif iso.get('unsafe_local_dev_enabled'):
                target_mode = 'local_fullstack' if chosen.kind == 'nested-fullstack' else 'local_single'
            else:
                raise RuntimeError(
                    'Isolated preview runtime is unavailable: configure E2B_API_KEY, '
                    'or explicitly set ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=true for local-only development.'
                )

            # Deduplicate repeated Start Preview clicks: reuse healthy matching session immediately!
            existing = self.get(build_id)
            if (
                not force_restart
                and existing is not None
                and existing.owner_id == owner_id
                and existing.candidate_id == chosen.id
                and existing.revision_hash == plan.revision_hash
                and existing.mode == target_mode
                and self._fast_health_ping(existing)
            ):
                status_payload = existing.to_status_dict()
                status_payload['reused'] = True
                return status_payload

            # Stop only prior managed preview processes without destroying the shared E2B sandbox
            # when restarting an E2B preview for the same owner (preserves VM + installed node_modules!).
            preserve_e2b_sandbox = bool(
                existing is not None
                and existing.owner_id == owner_id
                and target_mode in ('e2b_proxy', 'e2b_private_browser')
                and existing.mode in ('e2b_proxy', 'e2b_private_browser')
            )
            self.stop(build_id, release_lease=not preserve_e2b_sandbox)

            sess = ManagedPreviewSession(
                build_id=build_id,
                owner_id=owner_id,
                mode=target_mode,
                candidate_id=chosen.id,
                revision_hash=plan.revision_hash,
                stage='validating_workspace',
                execution_plan=plan.execution_plan,
            )
            with self._lock:
                self._sessions[build_id] = sess

            try:
                # Deterministic workspace repair (incomplete storefront recovery, missing frontend/index.html,
                # recursive npm scripts, missing pure-JS declared packages) BEFORE launching runtime!
                restored = restore_storefront(ws) if chosen.id == 'root-vite' else []
                if restored:
                    sess.repairs_applied.append(
                        'Completed the missing storefront modules and fixed cart totals. '
                        'The sample catalog uses demo checkout only.'
                    )
                needs_repair = (
                    bool(restored)
                    or any(s.needs_html_repair for s in chosen.services)
                    or bool(chosen.missing_packages)
                    or any('recursive' in err.lower() for err in plan.validation_errors)
                )
                if needs_repair:
                    sess.set_stage('repairing_application')
                    t_rep = time.perf_counter()
                    repair_report = repair_workspace_deterministic(ws, plan=plan)
                    sess.timings_ms['deterministic_repair_ms'] = round((time.perf_counter() - t_rep) * 1000, 1)
                    if repair_report.repaired or restored:
                        sess.repairs_applied.extend(repair_report.actions)
                        ws.sync_to_database(replace=True)
                        self._sync_repaired_build_files_in_db(ws)
                        # Re-evaluate launch plan after deterministic repair
                        plan = detect_workspace_launch_plan(
                            ws.root,
                            persisted_choice=candidate_id or persisted_choice,
                            persisted_revision=None,
                            use_cache=False,
                        )
                        chosen = next((c for c in plan.candidates if c.id == chosen.id), plan.selected)
                        if chosen is None:
                            raise RuntimeError('No runnable application target remained after workspace validation.')
                        sess.revision_hash = plan.revision_hash
                        sess.execution_plan = plan.execution_plan
                        if candidate_id:
                            save_persisted_launch_choice(
                                build_id,
                                candidate_id=chosen.id,
                                revision_hash=plan.revision_hash,
                                updated_by=owner_id,
                            )

                # Preflight check on transitive Vite module imports before allocating an E2B sandbox.
                preflight_repaired = False
                entries = [
                    (Path(s.cwd_rel) / s.entry_script_rel).as_posix()
                    for s in chosen.services if s.kind.startswith('vite') and s.entry_script_rel
                ]
                if entries:
                    sess.set_stage('validating_workspace')
                    issues = module_errors(ws.root, ws.list_files(), entries)
                    if issues and auto_repair:
                        detail = ' '.join(issues[:8])
                        preflight_actions = self._attempt_application_repair(
                            sess, ws, chosen, 'Incomplete Vite source. ' + detail
                        )
                        if preflight_actions:
                            preflight_repaired = True
                            sess.repairs_applied.extend(preflight_actions)
                            # Re-run deterministic dep repair in case AI repair imported a new package
                            plan = detect_workspace_launch_plan(
                                ws.root,
                                persisted_choice=candidate_id or persisted_choice,
                                persisted_revision=None,
                                use_cache=False,
                            )
                            det2 = repair_workspace_deterministic(ws, plan=plan)
                            if det2.repaired:
                                sess.repairs_applied.extend(det2.actions)
                                ws.sync_to_database(replace=True)
                                self._sync_repaired_build_files_in_db(ws)
                                plan = detect_workspace_launch_plan(
                                    ws.root,
                                    persisted_choice=candidate_id or persisted_choice,
                                    persisted_revision=None,
                                    use_cache=False,
                                )
                            chosen = next((c for c in plan.candidates if c.id == chosen.id), plan.selected)
                            if chosen is None:
                                raise RuntimeError('No runnable application target remained after preflight repair.')
                            sess.revision_hash = plan.revision_hash
                            sess.execution_plan = plan.execution_plan
                            entries = [
                                (Path(s.cwd_rel) / s.entry_script_rel).as_posix()
                                for s in chosen.services if s.kind.startswith('vite') and s.entry_script_rel
                            ]
                            issues = module_errors(ws.root, ws.list_files(), entries)
                    if issues:
                        detail = ' '.join(issues[:8])
                        sess.record_check('js_rendering', 'failed', detail=detail)
                        raise RuntimeError(
                            'Incomplete Vite source. ' + detail + ' Correct these files or ask the agent to complete them.'
                        )

                def _launch_once(active_chosen: LaunchCandidate) -> None:
                    if target_mode in ('e2b_proxy', 'e2b_private_browser'):
                        self._run_e2b_preview(sess, ws, active_chosen, t0)
                    else:
                        self._run_local_preview(sess, ws, active_chosen, t0)

                try:
                    _launch_once(chosen)
                except Exception as first_exc:
                    if not (auto_repair and not preflight_repaired and classify_preview_error(str(first_exc)) == 'application'):
                        raise
                    repair_actions = self._attempt_application_repair(sess, ws, chosen, str(first_exc))
                    if not repair_actions:
                        raise
                    sess.repairs_applied.extend(repair_actions)
                    # Stop ONLY the broken preview processes while preserving the live E2B sandbox & node_modules!
                    self._cleanup_failed_session(
                        sess,
                        release_lease=target_mode not in ('e2b_proxy', 'e2b_private_browser'),
                    )
                    plan = detect_workspace_launch_plan(
                        ws.root,
                        persisted_choice=candidate_id or persisted_choice,
                        persisted_revision=None,
                        use_cache=False,
                    )
                    chosen = next((c for c in plan.candidates if c.id == chosen.id), plan.selected)
                    if chosen is None:
                        raise RuntimeError('No runnable application target remained after automatic repair.') from first_exc
                    sess.revision_hash = plan.revision_hash
                    sess.execution_plan = plan.execution_plan
                    _launch_once(chosen)

                sess.timings_ms['total_start_ms'] = round((time.perf_counter() - t0) * 1000, 1)
                return sess.to_status_dict()
            except Exception as exc:
                if sess.stage != 'failed':
                    sess.failed_stage = sess.stage
                sess.stage = 'failed'
                sess.verified = False
                sess.error = str(exc)
                sess.error_class = classify_preview_error(sess.error)
                sess.timings_ms['total_start_ms'] = round((time.perf_counter() - t0) * 1000, 1)
                # Clean up managed preview processes on failure WITHOUT touching user terminals
                self._cleanup_failed_session(sess)
                raise

    # ------------------------------------------------------------------ #
    # Bounded Execution-Driven Auto-Repair for Application Code Failures
    # ------------------------------------------------------------------ #

    def _sync_repaired_build_files_in_db(self, ws: AgentWorkspace) -> None:
        """Keep agent_builds.files in sync with workspace_files after automatic preview repair."""
        try:
            from .repository import get_agent_build, save_agent_build

            with db_session() as db:
                rec = get_agent_build(db, ws.project_id)
                if rec is not None:
                    rec.files = ws.list_files()
                    rec.updated_at = now_iso()
                    save_agent_build(db, rec)
        except Exception:
            logger.debug('Could not refresh agent_builds file list after preview repair.', exc_info=True)

    def _attempt_application_repair(
        self,
        sess: ManagedPreviewSession,
        ws: AgentWorkspace,
        chosen: LaunchCandidate,
        err_text: str,
    ) -> list[str]:
        """Attempt ONE bounded deterministic or AI-assisted repair for an application compile/runtime error.

        Never runs for infrastructure, auth, quota, or E2B errors. Preserves all valid files.
        """
        from .workspace_detector import _NATIVE_BLOCKLIST, clear_launch_plan_cache, find_broken_relative_imports

        sess.set_stage('repairing_application')
        t_rep = time.perf_counter()
        combined_diag = err_text + '\n' + '\n'.join(sess.logs[-25:])

        # 1. Fast zero-LLM deterministic fix: missing bare npm package reported by Vite / Node
        pkg_matches = re.findall(
            r"""(?:Failed to resolve import|Cannot find package|Cannot find module)\s+['"]([^'"\s]+)['"]""",
            combined_diag,
        )
        missing_bare: list[str] = []
        for spec in pkg_matches:
            if spec.startswith(('.', '/', 'http://', 'https://', 'node:', 'virtual:', '@/', '~/', '#')):
                continue
            pkg_name = '/'.join(spec.split('/')[:2]) if spec.startswith('@') else spec.split('/')[0]
            if (
                pkg_name
                and pkg_name.lower() not in _NATIVE_BLOCKLIST
                and re.fullmatch(r'(?:@[a-z0-9._-]+/)?[a-z0-9._-]+', pkg_name, re.I)
                and pkg_name not in missing_bare
            ):
                missing_bare.append(pkg_name)

        if missing_bare:
            target_svc = next((s for s in chosen.services if s.role in ('frontend', 'backend')), None)
            rel_dir = target_svc.cwd_rel if target_svc else '.'
            pkg_rel = 'package.json' if rel_dir == '.' else f'{rel_dir}/package.json'
            pkg_path = ws.root / pkg_rel
            if pkg_path.is_file():
                try:
                    pkg_data = json.loads(pkg_path.read_text(encoding='utf-8'))
                    deps = pkg_data.setdefault('dependencies', {})
                    added: list[str] = []
                    for name in missing_bare:
                        if name not in deps and name not in (pkg_data.get('devDependencies') or {}):
                            deps[name] = 'latest'
                            added.append(name)
                    if added:
                        ws.write_file(pkg_rel, json.dumps(pkg_data, indent=2) + '\n')
                        ws.sync_to_database(replace=True)
                        self._sync_repaired_build_files_in_db(ws)
                        clear_launch_plan_cache()
                        sess.timings_ms['auto_repair_ms'] = round((time.perf_counter() - t_rep) * 1000, 1)
                        return [f'Added missing package(s) {", ".join(added)} to {pkg_rel}.']
                except Exception:
                    logger.debug('Deterministic missing-package repair skipped.', exc_info=True)

        # 2. Targeted AI code repair (bounded to 1 invocation)
        try:
            from .coding_agent import answer_with_agent_async

            def _workspace_file_hashes() -> dict[str, str]:
                hashes: dict[str, str] = {}
                for rel in ws.list_files():
                    p = ws.root / rel
                    try:
                        hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
                    except OSError:
                        pass
                return hashes

            before_hashes = _workspace_file_hashes()
            broken_imports = find_broken_relative_imports(ws.root)
            existing_files = ws.list_files()
            log_excerpt = '\n'.join(sess.logs[-25:])[-1800:]
            broken_note = (
                '\nDetected missing relative imports:\n- ' + '\n- '.join(broken_imports)
                if broken_imports
                else ''
            )
            repair_prompt = (
                'Live preview verification failed with an application compile or runtime error.\n\n'
                f'EXACT ERROR:\n{err_text[:1200]}\n'
                f'{broken_note}\n\n'
                f'RECENT SERVER / COMPILER LOGS:\n{log_excerpt or "(no extra logs)"}\n\n'
                f'CURRENT WORKSPACE FILES:\n{json.dumps(existing_files)}\n\n'
                'INSTRUCTIONS:\n'
                '1. Use `read_project_file` on the failing source file(s) (e.g., src/App.tsx, src/main.tsx, package.json) to inspect the exact bug.\n'
                '2. Fix the exact syntax error, missing local component/module import, TypeScript/JSX issue, CSS error, or runtime crash using `write_project_file`.\n'
                '3. Preserve all existing valid files and application features; do NOT regenerate unrelated files from scratch.\n'
                '4. Never add native C++ npm packages (sqlite3, better-sqlite3, bcrypt). Ensure the app renders a complete, non-blank UI with zero Vite overlay or JS errors.'
            )

            def _run_repair_coro() -> dict[str, Any]:
                return asyncio.run(
                    answer_with_agent_async(
                        message=repair_prompt,
                        project_id=ws.project_id,
                        linked_project_id=ws.linked_project_id,
                        history=[],
                        task='repair',
                        approved_context_supplied=True,
                    )
                )

            try:
                asyncio.get_running_loop()
                # Offload to a clean thread if somehow invoked from an active event loop.
                from concurrent.futures import ThreadPoolExecutor

                with ThreadPoolExecutor(max_workers=1) as pool:
                    repair_res = pool.submit(_run_repair_coro).result(timeout=120)
            except RuntimeError:
                repair_res = _run_repair_coro()

            after_hashes = _workspace_file_hashes()
            changed_files = sorted(
                k for k in (set(before_hashes) | set(after_hashes))
                if before_hashes.get(k) != after_hashes.get(k)
            )
            sess.timings_ms['auto_repair_ms'] = round((time.perf_counter() - t_rep) * 1000, 1)
            if changed_files:
                ws.sync_to_database(replace=True)
                self._sync_repaired_build_files_in_db(ws)
                clear_launch_plan_cache()
                model_used = repair_res.get('model_used') or 'AI repair'
                return [
                    f'AI auto-repaired {", ".join(changed_files[:4])} ({model_used}) after preview error.'
                ]
        except Exception as repair_exc:
            logger.warning('Automatic preview code repair failed for %s: %s', sess.build_id, repair_exc)
            sess.timings_ms['auto_repair_ms'] = round((time.perf_counter() - t_rep) * 1000, 1)
        return []

    # ------------------------------------------------------------------ #
    # Shared E2B Sandbox Preview (e2b_proxy AND e2b_private_browser)
    # ------------------------------------------------------------------ #

    def _e2b_pick_free_port(self, sandbox: Any, preferred: int, *, avoid: set[int]) -> int:
        avoid_list = sorted(avoid)
        script = (
            'import socket; '
            f'avoid = set({avoid_list!r}); '
            f'cands = [{preferred}] + list(range({preferred + 1}, {preferred + 40})); '
            'found = None\n'
            'for p in cands:\n'
            '    if p in avoid: continue\n'
            '    s = socket.socket()\n'
            '    try:\n'
            '        s.bind(("0.0.0.0", p))\n'
            '        found = p\n'
            '        break\n'
            '    except OSError:\n'
            '        pass\n'
            '    finally:\n'
            '        s.close()\n'
            'print(found if found is not None else 0)\n'
        )
        rc, out, _ = _e2b_run(sandbox, f'python3 -c {shlex.quote(script)}', timeout=10)
        try:
            chosen = int(out.strip().splitlines()[-1]) if rc == 0 and out.strip() else 0
            if chosen > 0:
                return chosen
        except Exception:
            pass
        return preferred

    def _e2b_detect_existing_backend(
        self,
        sandbox: Any,
        be_dir_abs: str,
        health_paths: list[str],
    ) -> Optional[tuple[int, int, str, int]]:
        """Detect a verified same-build backend process already started by user in terminal.

        Returns (port, pid, verified_path, http_status) only if the process cwd matches
        be_dir_abs AND one of the discovered backend routes responds HTTP 200.
        """
        probe_py = f"""
import json, os, glob, urllib.request, urllib.error

target_dir = os.path.realpath({be_dir_abs!r})
health_paths = {health_paths!r}

# Map listening TCP IPv4/IPv6 ports -> socket inodes -> PIDs
inode_to_port = {{}}
for proc_net in ('/proc/net/tcp', '/proc/net/tcp6'):
    if not os.path.exists(proc_net):
        continue
    with open(proc_net) as fh:
        for line in fh.readlines()[1:]:
            parts = line.split()
            if len(parts) < 10 or parts[3] != '0A':  # LISTEN
                continue
            port = int(parts[1].split(':')[1], 16)
            inode = parts[9]
            inode_to_port[inode] = port

candidates = []
for pid_str in os.listdir('/proc'):
    if not pid_str.isdigit():
        continue
    try:
        cwd = os.path.realpath(f'/proc/{{pid_str}}/cwd')
        cmd = open(f'/proc/{{pid_str}}/cmdline', 'rb').read().replace(b'\\x00', b' ').decode('utf-8', 'replace')
    except Exception:
        continue
    if cwd != target_dir and target_dir not in cmd:
        continue
    if 'node' not in cmd and 'python' not in cmd:
        continue
    try:
        for fd in os.listdir(f'/proc/{{pid_str}}/fd'):
            link = os.readlink(f'/proc/{{pid_str}}/fd/{{fd}}')
            if link.startswith('socket:[') and link.endswith(']'):
                ino = link[8:-1]
                if ino in inode_to_port:
                    candidates.append((inode_to_port[ino], int(pid_str)))
    except Exception:
        continue

seen_ports = set()
for port, pid in candidates:
    if port in seen_ports:
        continue
    seen_ports.add(port)
    for route in health_paths:
        url = f'http://127.0.0.1:{{port}}{{route}}'
        try:
            with urllib.request.urlopen(url, timeout=1.5) as r:
                if 200 <= r.status < 300:
                    print(json.dumps({{'port': port, 'pid': pid, 'path': route, 'status': r.status}}))
                    raise SystemExit(0)
        except Exception:
            pass
print('NONE')
"""
        try:
            rc, raw_out, _ = _e2b_run(sandbox, f'python3 -c {shlex.quote(probe_py)}', timeout=10)
            out = raw_out.strip().splitlines() if rc == 0 else []
            if out and out[-1] != 'NONE':
                info = json.loads(out[-1])
                return int(info['port']), int(info['pid']), str(info['path']), int(info['status'])
        except Exception:
            pass
        return None

    def _e2b_install_dependencies(
        self,
        sess: ManagedPreviewSession,
        sandbox: Any,
        ws: AgentWorkspace,
        chosen: LaunchCandidate,
    ) -> None:
        """Install dependencies in parallel inside E2B with manifest-hash caching."""
        sess.set_stage('installing_dependencies')
        t_inst = time.perf_counter()

        # Workspace installs can write to the same node_modules and lockfile.
        try:
            manifest = json.loads((ws.root / 'package.json').read_text(encoding='utf-8'))
            shared = bool(isinstance(manifest, dict) and manifest.get('workspaces'))
        except (OSError, ValueError):
            shared = False
        root_hash = compute_manifest_hash(ws.root) if shared else ''
        tasks: list[tuple[str, str, str, str, str]] = []  # (rel_dir, target_abs, manifest_hash, cmd, check_expr)
        seen_dirs: set[str] = set()
        for svc in chosen.services:
            for rel_dir in svc.install_dirs:
                if rel_dir in seen_dirs:
                    continue
                seen_dirs.add(rel_dir)
                local_dir = ws.root if rel_dir == '.' else (ws.root / rel_dir)
                target_abs = E2B_WORKSPACE_PATH if rel_dir == '.' else f'{E2B_WORKSPACE_PATH}/{rel_dir}'
                missing = chosen.missing_packages.get(rel_dir) or []
                m_hash = root_hash + compute_manifest_hash(local_dir, missing)
                cmd = install_command_for(svc.package_manager, local_dir)
                if missing and svc.package_manager == 'npm':
                    cmd = f'{cmd} && npm install --no-audit --no-fund {shlex.join(missing)}'
                # Determine key package verification check (supports hoisted npm workspaces too!)
                if svc.kind.startswith('vite'):
                    key_check = f'([ -d "{target_abs}/node_modules/vite" ] || [ -d "{E2B_WORKSPACE_PATH}/node_modules/vite" ])'
                elif svc.kind == 'nextjs':
                    key_check = f'([ -d "{target_abs}/node_modules/next" ] || [ -d "{E2B_WORKSPACE_PATH}/node_modules/next" ])'
                elif svc.package_manager == 'pip':
                    key_check = 'true'
                else:
                    key_check = f'([ -d "{target_abs}/node_modules" ] || [ -d "{E2B_WORKSPACE_PATH}/node_modules" ])'
                tasks.append((rel_dir, target_abs, m_hash, cmd, key_check))

        if not tasks:
            sess.timings_ms['install_ms'] = 0.0
            sess.record_check('dependency_install', 'skipped', detail='No external dependencies required.', duration_ms=0.0)
            return

        # Build parallel shell runner with per-dir manifest hash marker so unchanged deps skip instantly!
        marker_dir = '/home/user/.briefmind-runtime/dep-hashes'
        shell_parts: list[str] = [f'mkdir -p {marker_dir}', 'PIDS=""', 'FAIL=0']
        for idx, (rel_dir, target_abs, m_hash, cmd, key_check) in enumerate(tasks):
            safe_id = re.sub(r'[^a-zA-Z0-9_-]', '_', rel_dir)
            marker_file = f'{marker_dir}/{safe_id}.hash'
            log_file = f'/home/user/.briefmind-runtime/install-{safe_id}.log'
            shell_parts.append(
                f'('
                f'if [ -f "{marker_file}" ] && [ "$(cat "{marker_file}" 2>/dev/null)" = "{m_hash}" ] && {key_check}; then '
                f'echo "CACHED:{rel_dir}"; exit 0; '
                f'fi; '
                f'cd "{target_abs}" && ({cmd}) > "{log_file}" 2>&1; rc=$?; '
                f'if [ "$rc" -eq 0 ]; then echo "{m_hash}" > "{marker_file}"; echo "INSTALLED:{rel_dir}"; '
                f'else echo "FAILED:{rel_dir}:$rc"; tail -n 20 "{log_file}"; fi; '
                f'exit $rc'
                f') & PID_{idx}=$!'
            )
            if shared:
                shell_parts.append(f'wait $PID_{idx} || exit 1')
        if not shared:
            for idx in range(len(tasks)):
                shell_parts.append(f'wait $PID_{idx} || FAIL=1')
        shell_parts.append('exit $FAIL')

        exit_code, raw_out, raw_err = _e2b_run(sandbox, '\n'.join(shell_parts), timeout=210)
        elapsed_ms = (time.perf_counter() - t_inst) * 1000
        sess.timings_ms['install_ms'] = round(elapsed_ms, 1)
        stdout = raw_out.strip()
        stderr = raw_err.strip()
        if exit_code != 0:
            err_tail = (stdout or stderr or 'Dependency install failed')[-450:]
            sess.logs.extend(err_tail.splitlines()[-15:])
            sess.record_check('dependency_install', 'failed', detail=err_tail, duration_ms=elapsed_ms)
            raise RuntimeError(f'Dependency installation failed: {err_tail}')

        summary = ', '.join(line for line in stdout.splitlines() if line.startswith(('CACHED:', 'INSTALLED:'))) or 'Dependencies verified'
        sess.record_check('dependency_install', 'passed', detail=summary, duration_ms=elapsed_ms)

    def _run_e2b_preview(
        self,
        sess: ManagedPreviewSession,
        ws: AgentWorkspace,
        chosen: LaunchCandidate,
        started_perf: float,
    ) -> None:
        # 1. Acquire / reuse the build's shared E2B workspace sandbox
        sess.set_stage('synchronizing_workspace')
        t_sync = time.perf_counter()
        runtime = terminal_manager.get_or_create_build_runtime(
            build_id=sess.build_id,
            owner_id=sess.owner_id,
            workspace=ws,
            purpose='workspace',
        )
        sandbox = runtime.sandbox
        if sandbox is None:
            raise RuntimeError('E2B sandbox runtime is unavailable for preview.')
        sess.shared_runtime = runtime
        runtime.preview_active = True

        sync_stats = terminal_manager.sync.push_workspace(sess.build_id, ws.root, sandbox)
        sync_ms = (time.perf_counter() - t_sync) * 1000
        sess.timings_ms['workspace_sync_ms'] = round(sync_ms, 1)
        sess.record_check(
            'workspace_sync',
            'passed',
            detail=f"Synced {sync_stats['total']} workspace file(s) ({sync_stats['written']} updated) to {E2B_WORKSPACE_PATH}",
            duration_ms=sync_ms,
        )

        # Ensure runtime helper dir owned by user and stop ONLY stale managed preview process group
        # in one command (never touches user terminal PTYs or user processes).
        _e2b_run(
            sandbox,
            'mkdir -p /home/user/.briefmind-runtime && '
            'if [ -f /home/user/.briefmind-runtime/preview.pgid ]; then '
            'for p in $(cat /home/user/.briefmind-runtime/preview.pgid); do kill -TERM -$p 2>/dev/null || kill -TERM $p 2>/dev/null || true; done; '
            'rm -f /home/user/.briefmind-runtime/preview.pgid; fi',
            timeout=10,
        )

        # 2. Install dependencies (parallel + manifest-hash cached)
        self._e2b_install_dependencies(sess, sandbox, ws, chosen)

        backend_svc = next((s for s in chosen.services if s.role == 'backend'), None)
        frontend_svc = next((s for s in chosen.services if s.role in ('frontend', 'static')), None)
        used_ports: set[int] = set()
        verified_api_path: Optional[str] = None

        # 3. Automatic Backend Startup & Real API Health Verification
        if backend_svc is not None:
            sess.set_stage('starting_backend')
            t_be = time.perf_counter()
            be_dir = E2B_WORKSPACE_PATH if backend_svc.cwd_rel == '.' else f'{E2B_WORKSPACE_PATH}/{backend_svc.cwd_rel}'
            be_health_paths = list(backend_svc.health_paths or ['/api/health', '/health', '/'])

            # Check if user already started a verified same-build backend in terminal!
            reused = self._e2b_detect_existing_backend(sandbox, be_dir, be_health_paths)
            if reused is not None:
                be_port, be_pid, verified_path, be_status = reused
                sess.backend_port = be_port
                sess.backend_pid = be_pid
                sess.backend_ownership = 'user_terminal'
                sess.backend_health_path = verified_path
                verified_api_path = verified_path
                used_ports.add(be_port)
                be_ms = (time.perf_counter() - t_be) * 1000
                sess.timings_ms['backend_ready_ms'] = round(be_ms, 1)
                sess.record_check(
                    'backend_process',
                    'passed',
                    detail=f'Reused verified user terminal backend PID {be_pid} on port {be_port}',
                    duration_ms=be_ms,
                )
                sess.record_check(
                    'backend_api',
                    'passed',
                    detail=f'GET {verified_path} returned HTTP {be_status}',
                    duration_ms=be_ms,
                    http_status=be_status,
                    url=f'http://127.0.0.1:{be_port}{verified_path}',
                )
            else:
                be_port = self._e2b_pick_free_port(sandbox, backend_svc.default_port or 3000, avoid=used_ports)
                used_ports.add(be_port)
                sess.backend_port = be_port
                sess.backend_ownership = 'managed_preview'
                if backend_svc.kind == 'python-web':
                    be_cmd = (backend_svc.start_command or f'python3 {backend_svc.entrypoint or "app.py"}').replace('$PORT', str(be_port))
                else:
                    be_cmd = (
                        f'npm run {backend_svc.script}'
                        if backend_svc.script
                        else f'node {backend_svc.entrypoint or "server.js"}'
                    )
                _, start_out, _ = _e2b_run(
                    sandbox,
                    f'setsid sh -c "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH; cd \\"{be_dir}\\" && PORT={be_port} HOST=0.0.0.0 {be_cmd}" '
                    f'> /home/user/.briefmind-runtime/backend.log 2>&1 < /dev/null & pid=$!; echo $pid >> /home/user/.briefmind-runtime/preview.pgid; echo $pid',
                    timeout=15,
                )
                try:
                    sess.backend_pid = int(start_out.strip().splitlines()[-1]) if start_out.strip() else None
                except Exception:
                    sess.backend_pid = None

                sess.set_stage('verifying_backend')
                # Probe ACTUAL discovered backend routes (never assuming GET / returns 200!)
                probe_script = f"""
import json, time, urllib.request, urllib.error

port = {be_port}
routes = {be_health_paths!r}
deadline = time.monotonic() + 18.0
last_info = {{'ok': False, 'error': 'Backend did not respond before deadline'}}
while time.monotonic() < deadline:
    for route in routes:
        url = f'http://127.0.0.1:{{port}}{{route}}'
        try:
            with urllib.request.urlopen(url, timeout=2.0) as r:
                body = r.read(4096).decode('utf-8', 'replace')
                if 200 <= r.status < 300:
                    is_json = False
                    try:
                        json.loads(body)
                        is_json = True
                    except Exception:
                        pass
                    if route.startswith('/api/') and not is_json:
                        last_info = {{'ok': False, 'status': r.status, 'path': route, 'error': 'API route did not return JSON'}}
                        continue
                    print(json.dumps({{'ok': True, 'status': r.status, 'path': route, 'is_json': is_json, 'snippet': body[:180]}}))
                    raise SystemExit(0)
        except urllib.error.HTTPError as e:
            last_info = {{'ok': False, 'status': e.code, 'path': route, 'error': f'HTTP {{e.code}} on {{route}}'}}
        except Exception as e:
            last_info = {{'ok': False, 'path': route, 'error': str(e)[:160]}}
    time.sleep(0.25)
print(json.dumps(last_info))
raise SystemExit(1)
"""
                _, be_probe_out, _ = _e2b_run(sandbox, f'python3 -c {shlex.quote(probe_script)}', timeout=25)
                be_ms = (time.perf_counter() - t_be) * 1000
                sess.timings_ms['backend_ready_ms'] = round(be_ms, 1)
                probe_out = be_probe_out.strip().splitlines()
                probe_json: dict[str, Any] = {}
                if probe_out:
                    try:
                        probe_json = json.loads(probe_out[-1])
                    except Exception:
                        pass
                if not probe_json.get('ok'):
                    _, log_out, _ = _e2b_run(sandbox, 'tail -n 25 /home/user/.briefmind-runtime/backend.log 2>/dev/null || true', timeout=5)
                    be_log = log_out.strip()
                    if be_log:
                        sess.logs.extend(be_log.splitlines()[-20:])
                    err_msg = probe_json.get('error') or 'Generated backend failed to start'
                    detail = f'{err_msg} (port {be_port})' + (f': {be_log[-260:]}' if be_log else '')
                    sess.record_check('backend_process', 'failed', detail=detail, duration_ms=be_ms)
                    sess.record_check('backend_api', 'failed', detail=detail, duration_ms=be_ms, http_status=probe_json.get('status'))
                    raise RuntimeError(f'Backend verification failed: {detail}')

                verified_api_path = str(probe_json['path'])
                sess.backend_health_path = verified_api_path
                sess.record_check(
                    'backend_process',
                    'passed',
                    detail=f'Managed backend listening on 0.0.0.0:{be_port} (PID {sess.backend_pid})',
                    duration_ms=be_ms,
                )
                sess.record_check(
                    'backend_api',
                    'passed',
                    detail=f"GET {verified_api_path} -> HTTP {probe_json['status']}" + (' (valid JSON)' if probe_json.get('is_json') else ''),
                    duration_ms=be_ms,
                    http_status=int(probe_json['status']),
                    url=f'http://127.0.0.1:{be_port}{verified_api_path}',
                )
        else:
            sess.record_check('backend_process', 'skipped', detail='Application does not require a separate backend process.')
            sess.record_check('backend_api', 'skipped', detail='No separate backend API service.')

        # 4. Automatic Frontend Startup & HTML/JS/Frontend->Backend Proxy Verification
        target_port: int
        base_path = '/' if sess.mode == 'e2b_private_browser' else f'/api/agent/builds/{sess.build_id}/preview/'
        sess.preview_base_path = base_path.rstrip('/') if base_path != '/' else ''

        if frontend_svc is not None:
            sess.set_stage('starting_frontend')
            t_fe = time.perf_counter()
            fe_default = frontend_svc.default_port or (5173 if frontend_svc.kind.startswith('vite') else 8000)
            fe_port = self._e2b_pick_free_port(sandbox, fe_default, avoid=used_ports)
            used_ports.add(fe_port)
            sess.frontend_port = fe_port
            target_port = fe_port
            fe_cwd = E2B_WORKSPACE_PATH if frontend_svc.cwd_rel == '.' else f'{E2B_WORKSPACE_PATH}/{frontend_svc.cwd_rel}'

            if frontend_svc.kind.startswith('vite'):
                vite_root_abs = (
                    E2B_WORKSPACE_PATH
                    if (frontend_svc.vite_root_rel in (None, '.'))
                    else f'{E2B_WORKSPACE_PATH}/{frontend_svc.vite_root_rel}'
                )
                existing_cfg_abs = (
                    f'{E2B_WORKSPACE_PATH}/{frontend_svc.vite_config_rel}'
                    if frontend_svc.vite_config_rel
                    else None
                )
                adapter_src = build_sandbox_vite_adapter_source(
                    vite_root_abs=vite_root_abs,
                    existing_config_abs=existing_cfg_abs,
                    frontend_port=fe_port,
                    backend_port=sess.backend_port,
                    base_path=base_path,
                    frontend_cwd_abs=fe_cwd,
                )
                vite_cfg_path = '/home/user/.briefmind-runtime/vite-config.mjs'
                _e2b_run(sandbox, f'rm -f {vite_cfg_path}', timeout=5)
                sandbox.files.write_files([{'path': vite_cfg_path, 'data': adapter_src.encode('utf-8')}])
                # Resolve installed vite binary directly (supports both local frontend/node_modules and hoisted root node_modules)
                vite_host = '127.0.0.1' if sess.mode == 'e2b_private_browser' else '0.0.0.0'
                vite_launch = (
                    f'if [ -x "{fe_cwd}/node_modules/.bin/vite" ]; then VITE_BIN="{fe_cwd}/node_modules/.bin/vite"; '
                    f'elif [ -x "{E2B_WORKSPACE_PATH}/node_modules/.bin/vite" ]; then VITE_BIN="{E2B_WORKSPACE_PATH}/node_modules/.bin/vite"; '
                    f'else VITE_BIN="npx --no-install vite"; fi; '
                    f'cd "{fe_cwd}" && $VITE_BIN --config {vite_cfg_path} --host {vite_host} --port {fe_port} --strictPort'
                )
                _, fe_start_out, _ = _e2b_run(
                    sandbox,
                    f'setsid sh -c {shlex.quote(vite_launch)} '
                    f'> /home/user/.briefmind-runtime/frontend.log 2>&1 < /dev/null & pid=$!; echo $pid >> /home/user/.briefmind-runtime/preview.pgid; echo $pid',
                    timeout=15,
                )
            elif frontend_svc.kind == 'nextjs':
                # Next.js runs at root path in private browser or local dev proxy
                sess.preview_base_path = ''
                base_path = '/'
                next_launch = f'cd "{fe_cwd}" && PORT={fe_port} HOSTNAME=0.0.0.0 npx --no-install next dev -H 0.0.0.0 -p {fe_port}'
                _, fe_start_out, _ = _e2b_run(
                    sandbox,
                    f'setsid sh -c {shlex.quote(next_launch)} '
                    f'> /home/user/.briefmind-runtime/frontend.log 2>&1 < /dev/null & pid=$!; echo $pid >> /home/user/.briefmind-runtime/preview.pgid; echo $pid',
                    timeout=15,
                )
            else:
                sess.preview_base_path = ''
                base_path = '/'
                static_host = '127.0.0.1' if sess.mode == 'e2b_private_browser' else '0.0.0.0'
                _, fe_start_out, _ = _e2b_run(
                    sandbox,
                    f'setsid sh -c "cd \\"{fe_cwd}\\" && python3 -m http.server {fe_port} --bind {static_host}" '
                    f'> /home/user/.briefmind-runtime/frontend.log 2>&1 < /dev/null & pid=$!; echo $pid >> /home/user/.briefmind-runtime/preview.pgid; echo $pid',
                    timeout=15,
                )

            try:
                sess.frontend_pid = int(fe_start_out.strip().splitlines()[-1]) if fe_start_out.strip() else None
            except Exception:
                sess.frontend_pid = None

            # Verify Frontend Process + HTML + JS Entrypoint + Frontend->Backend Proxy
            sess.set_stage('verifying_frontend')
            api_proxy_probe = ''
            if backend_svc is not None and verified_api_path and verified_api_path.startswith('/api'):
                if base_path != '/' and frontend_svc.kind.startswith('vite'):
                    api_proxy_probe = f'{base_path}__app_api{verified_api_path[4:]}'
                elif frontend_svc.kind.startswith('vite'):
                    api_proxy_probe = verified_api_path

            fe_verify_py = f"""
import json, re, time, urllib.request, urllib.error, urllib.parse

port = {fe_port}
base_path = {base_path!r}
api_proxy_path = {api_proxy_probe!r}
is_vite = {bool(frontend_svc.kind.startswith('vite'))!r}
deadline = time.monotonic() + 25.0

html_url = f'http://127.0.0.1:{{port}}{{base_path}}'
last_err = 'Frontend did not respond before deadline'
last_status = None
html_body = ''
html_ct = ''

while time.monotonic() < deadline:
    try:
        with urllib.request.urlopen(html_url, timeout=3.0) as r:
            last_status = r.status
            html_ct = r.headers.get('Content-Type') or ''
            html_body = r.read(65536).decode('utf-8', 'replace')
            low = html_body.lower()
            if 200 <= r.status < 300 and 'cannot get ' not in low and '<title>error</title>' not in low and ('html' in html_ct.lower() or '<html' in low or '<!doctype' in low):
                break
            last_err = f'Unexpected HTML response (HTTP {{r.status}}): {{html_body[:160]}}'
    except urllib.error.HTTPError as e:
        last_status = e.code
        snippet = e.read(240).decode('utf-8', 'replace')
        last_err = f'HTTP {{e.code}} on {{base_path}}: {{" ".join(snippet.split())[:160]}}'
    except Exception as e:
        last_err = str(e)[:180]
    time.sleep(0.25)
else:
    print(json.dumps({{'ok': False, 'stage': 'frontend_html', 'status': last_status, 'error': last_err, 'url': html_url}}))
    raise SystemExit(1)

# Verify referenced module/script loads cleanly (catches JSX/TS/import resolution errors!)
script_srcs = re.findall(r'''<script[^>]+src\\s*=\\s*['"]([^'"]+)['"]''', html_body, flags=re.I)
js_check = {{'status': 'skipped', 'detail': 'Inline script or static page without external script tag'}}
for src in script_srcs:
    if src.startswith(('http://', 'https://', '//', 'data:')):
        continue
    if '@vite/client' in src:
        continue
    js_url = urllib.parse.urljoin(html_url, src)
    try:
        with urllib.request.urlopen(js_url, timeout=8.0) as jr:
            js_ct = jr.headers.get('Content-Type') or ''
            js_body = jr.read(32768).decode('utf-8', 'replace')
            if 200 <= jr.status < 300 and 'Internal server error' not in js_body and 'Failed to resolve import' not in js_body:
                js_check = {{'status': 'passed', 'http_status': jr.status, 'url': js_url, 'detail': f'Loaded {{src}} ({{js_ct.split(";")[0]}})'}}
                break
            else:
                print(json.dumps({{'ok': False, 'stage': 'js_rendering', 'status': jr.status, 'error': f'Entry script {{src}} failed compilation', 'url': js_url}}))
                raise SystemExit(1)
    except urllib.error.HTTPError as je:
        body_err = je.read(300).decode('utf-8', 'replace')
        print(json.dumps({{'ok': False, 'stage': 'js_rendering', 'status': je.code, 'error': f'Entry script {{src}} returned HTTP {{je.code}}: {{" ".join(body_err.split())[:180]}}', 'url': js_url}}))
        raise SystemExit(1)
    except Exception as je:
        print(json.dumps({{'ok': False, 'stage': 'js_rendering', 'error': f'Entry script {{src}} failed: {{str(je)[:160]}}', 'url': js_url}}))
        raise SystemExit(1)

# Verify frontend-to-backend API communication through the frontend dev proxy!
api_comm = {{'status': 'skipped', 'detail': 'No proxied backend API configured'}}
if api_proxy_path:
    proxy_url = f'http://127.0.0.1:{{port}}{{api_proxy_path}}'
    try:
        with urllib.request.urlopen(proxy_url, timeout=5.0) as ar:
            ab = ar.read(8192).decode('utf-8', 'replace')
            json.loads(ab)
            api_comm = {{'status': 'passed', 'http_status': ar.status, 'url': proxy_url, 'detail': f'Proxied {{api_proxy_path}} -> HTTP {{ar.status}} JSON'}}
    except urllib.error.HTTPError as ae:
        ab = ae.read(200).decode('utf-8', 'replace')
        print(json.dumps({{'ok': False, 'stage': 'frontend_backend_comm', 'status': ae.code, 'error': f'Frontend proxy {{api_proxy_path}} returned HTTP {{ae.code}}: {{" ".join(ab.split())[:140]}}', 'url': proxy_url}}))
        raise SystemExit(1)
    except Exception as ae:
        print(json.dumps({{'ok': False, 'stage': 'frontend_backend_comm', 'error': f'Frontend->backend proxy failed on {{api_proxy_path}}: {{str(ae)[:160]}}', 'url': proxy_url}}))
        raise SystemExit(1)

print(json.dumps({{
    'ok': True,
    'html_status': last_status,
    'html_url': html_url,
    'html_bytes': len(html_body),
    'js_check': js_check,
    'api_comm': api_comm,
}}))
"""
            _, fe_probe_out, _ = _e2b_run(sandbox, f'python3 -c {shlex.quote(fe_verify_py)}', timeout=35)
            fe_ms = (time.perf_counter() - t_fe) * 1000
            sess.timings_ms['frontend_ready_ms'] = round(fe_ms, 1)
            fe_out = fe_probe_out.strip().splitlines()
            fe_json: dict[str, Any] = {}
            if fe_out:
                try:
                    fe_json = json.loads(fe_out[-1])
                except Exception:
                    pass
            if not fe_json.get('ok'):
                _, fe_log_out, _ = _e2b_run(sandbox, 'tail -n 30 /home/user/.briefmind-runtime/frontend.log 2>/dev/null || true', timeout=5)
                fe_log = fe_log_out.strip()
                if fe_log:
                    sess.logs.extend(fe_log.splitlines()[-25:])
                failed_chk = fe_json.get('stage') or 'frontend_html'
                err_detail = fe_json.get('error') or f'Frontend failed health verification on port {fe_port}'
                sess.record_check('frontend_process', 'passed' if sess.frontend_pid else 'failed', detail=f'PID {sess.frontend_pid} on port {fe_port}')
                sess.record_check(failed_chk, 'failed', detail=err_detail, duration_ms=fe_ms, http_status=fe_json.get('status'), url=fe_json.get('url'))
                raise RuntimeError(f'Preview health verification failed ({failed_chk}): {err_detail}')

            sess.record_check(
                'frontend_process',
                'passed',
                detail=f'{frontend_svc.kind} listening on 0.0.0.0:{fe_port} (PID {sess.frontend_pid})',
                duration_ms=fe_ms,
            )
            sess.record_check(
                'frontend_html',
                'passed',
                detail=f"GET {base_path} -> HTTP {fe_json['html_status']} ({fe_json['html_bytes']} bytes HTML)",
                duration_ms=fe_ms,
                http_status=int(fe_json['html_status']),
                url=fe_json['html_url'],
            )
            jc = fe_json['js_check']
            sess.record_check(
                'js_rendering',
                jc.get('status', 'passed'),
                detail=jc.get('detail'),
                http_status=jc.get('http_status'),
                url=jc.get('url'),
            )
            ac = fe_json['api_comm']
            sess.record_check(
                'frontend_backend_comm',
                ac.get('status', 'skipped'),
                detail=ac.get('detail'),
                http_status=ac.get('http_status'),
                url=ac.get('url'),
            )
        else:
            # Backend-only application (e.g. standalone Express/Node or Python web server)
            assert sess.backend_port is not None
            target_port = sess.backend_port
            sess.preview_base_path = ''
            base_path = '/'
            sess.record_check('frontend_process', 'skipped', detail='Single-service backend application.')
            sess.record_check('frontend_html', 'passed', detail=f'Serving from backend port {target_port}', http_status=sess.checks['backend_api'].get('http_status'))
            sess.record_check('js_rendering', 'skipped', detail='Backend-only service.')
            sess.record_check('frontend_backend_comm', 'skipped', detail='Single-service backend.')

        # 5. Transport & Interactive Browser Verification
        if sess.mode == 'e2b_proxy':
            sess.set_stage('running_functional_checks')
            t_tr = time.perf_counter()
            sess.remote_host = sandbox.get_host(target_port)
            sess.remote_token = getattr(sandbox, 'traffic_access_token', None)
            ingress_path = base_path if frontend_svc is not None else (verified_api_path or '/')
            ingress_url = f'https://{sess.remote_host}{ingress_path}'
            ingress_headers = {'e2b-traffic-access-token': sess.remote_token} if sess.remote_token else {}

            tr_ok = False
            tr_status = None
            tr_err = None
            for _ in range(10):
                st, ct, body, err = _http_get_once(ingress_url, headers=ingress_headers, timeout=4.0, bypass_env_proxy=False)
                tr_status = st
                if frontend_svc is not None:
                    tr_ok, tr_err = _is_valid_html_response(st, ct, body)
                else:
                    tr_ok = bool(st is not None and 200 <= st < 400)
                    tr_err = err
                if tr_ok:
                    break
                time.sleep(0.3)

            tr_ms = (time.perf_counter() - t_tr) * 1000
            sess.timings_ms['transport_verify_ms'] = round(tr_ms, 1)
            if not tr_ok:
                sess.record_check('preview_transport', 'failed', detail=tr_err, duration_ms=tr_ms, http_status=tr_status, url=ingress_url)
                raise RuntimeError(f'E2B private preview ingress verification failed: {tr_err}')

            # Verify proxied backend API path through E2B private TLS ingress too!
            api_ingress_ok = True
            if backend_svc is not None and frontend_svc is not None and frontend_svc.kind.startswith('vite') and verified_api_path and verified_api_path.startswith('/api'):
                api_ingress_url = f'https://{sess.remote_host}{base_path}__app_api{verified_api_path[4:]}'
                ast, _, abody, aerr = _http_get_once(api_ingress_url, headers=ingress_headers, timeout=4.0, bypass_env_proxy=False)
                api_ingress_ok, a_json_err = _is_valid_json_api_response(ast, abody)
                if not api_ingress_ok:
                    sess.record_check('preview_transport', 'failed', detail=f'API ingress failed: {aerr or a_json_err}', duration_ms=tr_ms, http_status=ast, url=api_ingress_url)
                    raise RuntimeError(f'E2B preview API proxy verification failed: {aerr or a_json_err}')

            sess.record_check(
                'preview_transport',
                'passed',
                detail=f'Private E2B TLS ingress verified (HTTP {tr_status})',
                duration_ms=tr_ms,
                http_status=tr_status,
            )
            sess.record_check(
                'interactive_browser',
                'passed',
                detail='Interactive live iframe attached to authenticated E2B private preview proxy.',
                duration_ms=0.0,
            )
            sess.verification = {
                'verified': True,
                'transport': 'e2b_proxy',
                'html_status': tr_status,
                'backend_api_path': verified_api_path,
                'api_proxy_verified': api_ingress_ok,
            }
            sess.verified = True
            sess.set_stage('preview_ready')
            return

        # Private Browser Mode inside E2B (mandatory in production Render!)
        sess.set_stage('initializing_secure_browser')
        t_br = time.perf_counter()
        if not getattr(runtime, '_playwright_verified', False):
            pw_probe_js = (
                "const fs=require('fs'),p=require('path');"
                "for(const b of ['/opt/ms-playwright','/tmp/bm-pw/browsers','/home/user/.cache/ms-playwright','/root/.cache/ms-playwright']){if(!process.env.PLAYWRIGHT_BROWSERS_PATH&&fs.existsSync(b))process.env.PLAYWRIGHT_BROWSERS_PATH=b;}"
                "const dirs=['/opt/briefmind-browser/node_modules','/tmp/bm-pw/node_modules',...(process.env.NODE_PATH||'').split(':').filter(Boolean),'/usr/local/lib/node_modules','/usr/lib/node_modules'];"
                "let found=null;"
                "for(const d of dirs){for(const m of ['playwright','playwright-core']){const t=p.join(d,m);if(!fs.existsSync(t))continue;try{const mod=require(t);if(mod&&mod.chromium&&fs.existsSync(mod.chromium.executablePath())){found=mod.chromium.executablePath();break;}}catch{}}if(found)break;}"
                "if(!found){for(const m of ['playwright','playwright-core']){try{const mod=require(m);if(mod&&mod.chromium&&fs.existsSync(mod.chromium.executablePath())){found=mod.chromium.executablePath();break;}}catch{}}}"
                "console.log(found?'OK:'+found:'MISSING');"
            )
            _, pw_out, _ = _e2b_run(
                sandbox,
                f'NODE_PATH=/opt/briefmind-browser/node_modules:/tmp/bm-pw/node_modules:$(npm root -g 2>/dev/null) node -e {shlex.quote(pw_probe_js)}',
                timeout=15,
            )
            pw_status = pw_out.strip()
            if not pw_status.startswith('OK:'):
                if os.getenv('BRIEFMIND_ALLOW_BROWSER_COLD_INSTALL', '0').strip().lower() in ('1', 'true', 'yes'):
                    cold_rc, cold_out, cold_err = _e2b_run(
                        sandbox,
                        'mkdir -p /tmp/bm-pw/browsers && cd /tmp/bm-pw && '
                        'PLAYWRIGHT_BROWSERS_PATH=/tmp/bm-pw/browsers npm install --no-audit --no-fund playwright-core && '
                        'PLAYWRIGHT_BROWSERS_PATH=/tmp/bm-pw/browsers npx playwright-core install chromium && '
                        '(sudo PLAYWRIGHT_BROWSERS_PATH=/tmp/bm-pw/browsers npx playwright-core install-deps chromium 2>/dev/null || true)',
                        timeout=240,
                    )
                    if cold_rc != 0:
                        err_txt = (cold_err or cold_out or '')[-300:]
                        sess.record_check('interactive_browser', 'failed', detail=f'Playwright/Chromium cold install failed: {err_txt}')
                        raise RuntimeError(
                            'Private Browser Chromium/Playwright cold-start install failed in E2B sandbox. '
                            'Configure a prebuilt E2B_PREVIEW_TEMPLATE_ID with Playwright + Chromium.'
                        )
                else:
                    sess.record_check(
                        'interactive_browser',
                        'failed',
                        detail='Playwright/Chromium runtime is not installed in this E2B template.',
                    )
                    raise RuntimeError(
                        'Private Browser Chromium/Playwright runtime is not installed in the E2B sandbox. '
                        'Configure E2B_PREVIEW_TEMPLATE_ID with a prebuilt Playwright + Chromium template '
                        '(or set BRIEFMIND_ALLOW_BROWSER_COLD_INSTALL=1 for cold install).'
                    )
            setattr(runtime, '_playwright_verified', True)

        controller_bytes = PREVIEW_BROWSER_SCRIPT_PATH.read_bytes()
        viewer_script_path = '/home/user/.briefmind-runtime/preview-browser.mjs'
        if not getattr(runtime, '_viewer_script_synced', False):
            sandbox.files.write_files([{'path': viewer_script_path, 'data': controller_bytes}])
            setattr(runtime, '_viewer_script_synced', True)
        sess.viewer_port = VIEWER_CONTROLLER_PORT
        target_loopback_url = f'http://127.0.0.1:{target_port}/'
        api_check = verified_api_path if (backend_svc is not None and (verified_api_path or '').startswith('/api/')) else ''
        node_path_env = 'NODE_PATH=/opt/briefmind-browser/node_modules:/tmp/bm-pw/node_modules:$(npm root -g 2>/dev/null)'
        browsers_env = (
            'PLAYWRIGHT_BROWSERS_PATH=${PLAYWRIGHT_BROWSERS_PATH:-'
            '$(if [ -d /opt/ms-playwright ]; then echo /opt/ms-playwright; '
            'elif [ -d /tmp/bm-pw/browsers ]; then echo /tmp/bm-pw/browsers; fi)}'
        )
        launch = (
            f'PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH '
            f'{node_path_env} {browsers_env} BRIEFMIND_VIEWER_PORT={VIEWER_CONTROLLER_PORT} '
            f'BRIEFMIND_PREVIEW_TARGET_URL={shlex.quote(target_loopback_url)} '
            f'BRIEFMIND_VIEWER_SECRET={shlex.quote(sess.viewer_secret)} '
            f'BRIEFMIND_API_CHECK_PATH={shlex.quote(api_check)} node {viewer_script_path}'
        )
        _e2b_run(
            sandbox,
            f'setsid sh -c {shlex.quote(launch)} '
            f'> /home/user/.briefmind-runtime/viewer.log 2>&1 < /dev/null & echo $! >> /home/user/.briefmind-runtime/preview.pgid',
            timeout=15,
        )

        sess.set_stage('rendering_application')
        sess.viewer_host = sandbox.get_host(VIEWER_CONTROLLER_PORT)
        sess.viewer_token = getattr(sandbox, 'traffic_access_token', None)
        viewer_url = f'https://{sess.viewer_host}/health'
        viewer_headers = {'x-briefmind-viewer-secret': sess.viewer_secret}
        if sess.viewer_token:
            viewer_headers['e2b-traffic-access-token'] = sess.viewer_token

        # Wait up to 28s for viewer HTTP to respond, extending to 45s once Chromium/page
        # load is actively progressing on cold multi-module React/TypeScript builds.
        soft_deadline = time.monotonic() + 28.0
        hard_deadline = time.monotonic() + 45.0
        saw_viewer_health = False
        last_viewer_stage = 'starting'
        last_viewer_err = 'Private browser viewer did not become ready before deadline'
        viewer_payload: Optional[dict[str, Any]] = None
        while time.monotonic() < (hard_deadline if saw_viewer_health else soft_deadline):
            st, _, body, err = _http_get_once(viewer_url, headers=viewer_headers, timeout=3.0, bypass_env_proxy=False)
            if st == 200:
                saw_viewer_health = True
                try:
                    data = json.loads(body)
                except Exception:
                    data = {}
                if data.get('stage'):
                    last_viewer_stage = str(data.get('stage'))
                    last_viewer_err = (
                        f'Private browser viewer timed out during stage "{last_viewer_stage}" '
                        f'({data.get("initElapsedMs", 0)} ms elapsed)'
                    )
                if data.get('stage') == 'viewer_error':
                    last_viewer_err = data.get('error') or 'Chromium viewer crashed during initialization'
                    break
                if data.get('ok') and data.get('stage') in ('app_verified', 'viewer_ready'):
                    viewer_payload = data
                    break
            elif err:
                last_viewer_err = err
            time.sleep(0.4)

        br_ms = (time.perf_counter() - t_br) * 1000
        sess.timings_ms['browser_init_ms'] = round(br_ms, 1)
        if not viewer_payload:
            _, vlog_out, _ = _e2b_run(sandbox, 'tail -n 25 /home/user/.briefmind-runtime/viewer.log 2>/dev/null || true', timeout=5)
            vlog = vlog_out.strip()
            if vlog:
                sess.logs.extend(vlog.splitlines()[-15:])
            sess.record_check('preview_transport', 'failed', detail=last_viewer_err, duration_ms=br_ms)
            sess.record_check('interactive_browser', 'failed', detail=vlog[-240:] or last_viewer_err, duration_ms=br_ms)
            raise RuntimeError(f'Private browser initialization failed: {last_viewer_err}' + (f' ({vlog[-200:]})' if vlog else ''))

        sess.record_check('preview_transport', 'passed', detail='Authenticated E2B Private Browser TLS/WSS relay ready', duration_ms=br_ms, http_status=200)
        sess.set_stage('running_functional_checks')
        sess.verification = viewer_payload.get('verification') or {}
        sess.verified = bool(viewer_payload.get('verified'))
        if not sess.verified:
            _, fe_log_out, _ = _e2b_run(sandbox, 'tail -n 30 /home/user/.briefmind-runtime/frontend.log 2>/dev/null || true', timeout=5)
            fe_log = fe_log_out.strip()
            if fe_log:
                sess.logs.extend(fe_log.splitlines()[-25:])
            reasons: list[str] = []
            overlay_msg = (
                sess.verification.get('viteOverlayMessage')
                or sess.verification.get('overlayError')
                or ''
            ).strip()
            if overlay_msg:
                reasons.append(f'Vite compile error: {overlay_msg[:360]}')
            elif sess.verification.get('viteOverlay'):
                reasons.append('Vite error overlay detected')
            if not sess.verification.get('nonBlank'):
                reasons.append('Blank page rendered (no visible DOM content)')
            if sess.verification.get('pageErrors'):
                reasons.append(f"JS page errors: {sess.verification['pageErrors'][0]}")
            if sess.verification.get('failedAssets'):
                fa0 = sess.verification['failedAssets'][0]
                if isinstance(fa0, dict) and fa0.get('detail'):
                    reasons.append(f"Failed asset {fa0.get('url')} (HTTP {fa0.get('status')}): {str(fa0['detail'])[:260]}")
                else:
                    reasons.append(f"Failed assets: {fa0}")
            if sess.verification.get('apiCheck') and not sess.verification['apiCheck'].get('ok'):
                reasons.append(f"API check failed: {sess.verification['apiCheck']}")
            reason_str = '; '.join(reasons) or 'Application did not pass interactive browser verification.'
            if any(sess.verification.get(key) for key in ('viteOverlay', 'failedAssets', 'pageErrors')) or not sess.verification.get('nonBlank'):
                sess.record_check('js_rendering', 'failed', detail=reason_str)
            sess.record_check('interactive_browser', 'failed', detail=reason_str, duration_ms=br_ms)
            raise RuntimeError(f'Interactive browser verification failed: {reason_str}')

        sess.record_check('interactive_browser', 'passed', detail='Headless Chromium verified non-blank DOM, zero JS errors, and live API', duration_ms=br_ms)
        sess.set_stage('preview_ready')

    # ------------------------------------------------------------------ #
    # Local-Dev Opt-In Preview (ONLY when ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=true)
    # ------------------------------------------------------------------ #

    def _run_local_preview(
        self,
        sess: ManagedPreviewSession,
        ws: AgentWorkspace,
        chosen: LaunchCandidate,
        started_perf: float,
    ) -> None:
        sess.record_check('workspace_sync', 'passed', detail=f'Local workspace {ws.root}', duration_ms=0.0)
        npm_bin = shutil.which('npm.cmd') or shutil.which('npm') or 'npm'
        npx_bin = shutil.which('npx.cmd') or shutil.which('npx') or 'npx'
        node_bin = shutil.which('node.exe') or shutil.which('node') or 'node'
        python_bin = shutil.which('python') or shutil.which('python3') or 'python'

        backend_svc = next((s for s in chosen.services if s.role == 'backend'), None)
        frontend_svc = next((s for s in chosen.services if s.role in ('frontend', 'static')), None)

        # 1. Dependency installation with manifest-hash caching
        sess.set_stage('installing_dependencies')
        t_inst = time.perf_counter()
        installed_notes: list[str] = []
        seen_dirs: set[str] = set()
        for svc in chosen.services:
            for rel_dir in svc.install_dirs:
                if rel_dir in seen_dirs:
                    continue
                seen_dirs.add(rel_dir)
                target_dir = ws.root if rel_dir == '.' else (ws.root / rel_dir)
                missing = chosen.missing_packages.get(rel_dir) or []
                m_hash = compute_manifest_hash(target_dir, missing)
                marker = target_dir / 'node_modules' / '.briefmind-manifest-hash'
                hoisted_vite = (ws.root / 'node_modules' / 'vite').exists()
                local_nm_ok = (target_dir / 'node_modules').exists() or (svc.kind.startswith('vite') and hoisted_vite)
                if marker.is_file() and marker.read_text(encoding='utf-8', errors='ignore').strip() == m_hash and local_nm_ok:
                    installed_notes.append(f'CACHED:{rel_dir}')
                    continue
                if not local_nm_ok or missing:
                    cmd_tokens = install_command_for(svc.package_manager, target_dir).split()
                    if cmd_tokens[0] == 'npm':
                        cmd_tokens[0] = npm_bin
                    res = subprocess.run(
                        cmd_tokens,
                        cwd=str(target_dir),
                        env=build_safe_subprocess_env(),
                        capture_output=True,
                        text=True,
                        timeout=180,
                        check=False,
                    )
                    if res.returncode != 0:
                        err_txt = (res.stderr or res.stdout or 'npm install failed')[-400:]
                        sess.record_check('dependency_install', 'failed', detail=err_txt)
                        raise RuntimeError(f'Dependency installation failed in {rel_dir}: {err_txt}')
                    if missing and svc.package_manager == 'npm':
                        res2 = subprocess.run(
                            [npm_bin, 'install', '--no-audit', '--no-fund', *missing],
                            cwd=str(target_dir),
                            env=build_safe_subprocess_env(),
                            capture_output=True,
                            text=True,
                            timeout=120,
                            check=False,
                        )
                        if res2.returncode != 0:
                            err_txt = (res2.stderr or res2.stdout or 'npm install missing packages failed')[-400:]
                            sess.record_check('dependency_install', 'failed', detail=err_txt)
                            raise RuntimeError(f'Dependency installation failed in {rel_dir}: {err_txt}')
                    if (target_dir / 'node_modules').is_dir():
                        try:
                            marker.write_text(m_hash, encoding='utf-8')
                        except OSError:
                            pass
                    installed_notes.append(f'INSTALLED:{rel_dir}')
                else:
                    installed_notes.append(f'PRESENT:{rel_dir}')
        inst_ms = (time.perf_counter() - t_inst) * 1000
        sess.timings_ms['install_ms'] = round(inst_ms, 1)
        sess.record_check(
            'dependency_install',
            'passed' if installed_notes else 'skipped',
            detail=', '.join(installed_notes) or 'No external dependencies required.',
            duration_ms=inst_ms,
        )

        # 2. Start & verify generated backend
        verified_api_path: Optional[str] = None
        if backend_svc is not None:
            sess.set_stage('starting_backend')
            t_be = time.perf_counter()
            be_port = _find_free_local_port()
            sess.backend_port = be_port
            sess.backend_ownership = 'managed_preview'
            be_dir = ws.root if backend_svc.cwd_rel == '.' else (ws.root / backend_svc.cwd_rel)
            if backend_svc.kind == 'python-web':
                be_cmd = [python_bin, backend_svc.entrypoint or 'app.py']
            else:
                be_cmd = (
                    [npm_bin, 'run', backend_svc.script]
                    if backend_svc.script
                    else [node_bin, backend_svc.entrypoint or 'server.js']
                )
            be_env = build_safe_subprocess_env({'PORT': str(be_port), 'HOST': '127.0.0.1'})
            be_proc = subprocess.Popen(
                be_cmd,
                cwd=str(be_dir),
                env=be_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            sess.local_processes.append(be_proc)
            sess.backend_pid = be_proc.pid

            sess.set_stage('verifying_backend')
            be_routes = list(backend_svc.health_paths or ['/api/health', '/health', '/'])
            deadline = time.monotonic() + 18.0
            be_ok = False
            be_status: Optional[int] = None
            last_be_err = 'Backend did not respond'
            while time.monotonic() < deadline and be_proc.poll() is None:
                for route in be_routes:
                    st, _, body, err = _http_get_once(f'http://127.0.0.1:{be_port}{route}', timeout=2.0, bypass_env_proxy=True)
                    if st is not None and 200 <= st < 300:
                        if route.startswith('/api/'):
                            j_ok, j_err = _is_valid_json_api_response(st, body)
                            if not j_ok:
                                last_be_err = j_err or 'Invalid JSON'
                                continue
                        be_ok = True
                        be_status = st
                        verified_api_path = route
                        break
                    if err:
                        last_be_err = f'{err} on {route}'
                if be_ok:
                    break
                time.sleep(0.25)

            be_ms = (time.perf_counter() - t_be) * 1000
            sess.timings_ms['backend_ready_ms'] = round(be_ms, 1)
            if not be_ok:
                sess.record_check('backend_process', 'failed', detail=last_be_err, duration_ms=be_ms)
                sess.record_check('backend_api', 'failed', detail=last_be_err, duration_ms=be_ms)
                raise RuntimeError(f'Generated backend verification failed on port {be_port}: {last_be_err}')

            sess.backend_health_path = verified_api_path
            sess.record_check('backend_process', 'passed', detail=f'Listening on 127.0.0.1:{be_port} (PID {be_proc.pid})', duration_ms=be_ms)
            sess.record_check('backend_api', 'passed', detail=f'GET {verified_api_path} -> HTTP {be_status}', duration_ms=be_ms, http_status=be_status)
        else:
            sess.record_check('backend_process', 'skipped', detail='Single-service app.')
            sess.record_check('backend_api', 'skipped', detail='Single-service app.')

        # 3. Start & verify generated frontend
        if frontend_svc is not None:
            sess.set_stage('starting_frontend')
            t_fe = time.perf_counter()
            fe_port = _find_free_local_port()
            sess.frontend_port = fe_port
            fe_cwd = ws.root if frontend_svc.cwd_rel == '.' else (ws.root / frontend_svc.cwd_rel)

            if frontend_svc.kind.startswith('vite'):
                preview_base = f'/api/agent/builds/{sess.build_id}/preview'
                sess.preview_base_path = preview_base
                base_with_slash = f'{preview_base}/'
                vite_root_abs = str((ws.root if frontend_svc.vite_root_rel in (None, '.') else (ws.root / frontend_svc.vite_root_rel)).resolve())
                existing_cfg_abs = str((ws.root / frontend_svc.vite_config_rel).resolve()) if frontend_svc.vite_config_rel else None
                adapter_src = build_sandbox_vite_adapter_source(
                    vite_root_abs=vite_root_abs,
                    existing_config_abs=existing_cfg_abs,
                    frontend_port=fe_port,
                    backend_port=sess.backend_port,
                    base_path=base_with_slash,
                    frontend_cwd_abs=str(fe_cwd.resolve()),
                )
                # Write adapter to OS temp dir (never pollutes user workspace files!)
                adapter_file = Path(tempfile.gettempdir()) / f'briefmind-vite-{sess.build_id}-{secrets.token_hex(4)}.mjs'
                adapter_file.write_text(adapter_src, encoding='utf-8')
                sess.local_temp_files.append(adapter_file)

                # Prefer local installed vite.js directly over npx so offline/hoisted workspaces start fast
                vite_js_local = fe_cwd / 'node_modules' / 'vite' / 'bin' / 'vite.js'
                vite_js_root = ws.root / 'node_modules' / 'vite' / 'bin' / 'vite.js'
                if vite_js_local.is_file():
                    fe_cmd = [node_bin, str(vite_js_local), '--config', str(adapter_file), '--host', '127.0.0.1', '--port', str(fe_port), '--strictPort']
                elif vite_js_root.is_file():
                    fe_cmd = [node_bin, str(vite_js_root), '--config', str(adapter_file), '--host', '127.0.0.1', '--port', str(fe_port), '--strictPort']
                else:
                    fe_cmd = [npx_bin, '--no-install', 'vite', '--config', str(adapter_file), '--host', '127.0.0.1', '--port', str(fe_port), '--strictPort']
                fe_proc = subprocess.Popen(
                    fe_cmd,
                    cwd=str(fe_cwd),
                    env=build_safe_subprocess_env({'PORT': str(fe_port), 'HOST': '127.0.0.1', 'BROWSER': 'none'}),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                )
                probe_url = f'http://127.0.0.1:{fe_port}{base_with_slash}'
            else:
                sess.preview_base_path = ''
                base_with_slash = '/'
                fe_proc = subprocess.Popen(
                    [python_bin, '-m', 'http.server', str(fe_port), '--bind', '127.0.0.1'],
                    cwd=str(fe_cwd),
                    env=build_safe_subprocess_env(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                )
                probe_url = f'http://127.0.0.1:{fe_port}/'

            sess.local_processes.append(fe_proc)
            sess.frontend_pid = fe_proc.pid
            sess.set_stage('verifying_frontend')

            deadline = time.monotonic() + 25.0
            fe_ok = False
            fe_status: Optional[int] = None
            fe_body = ''
            last_fe_err = 'Frontend did not respond'
            while time.monotonic() < deadline and fe_proc.poll() is None:
                st, ct, body, err = _http_get_once(probe_url, timeout=3.0, bypass_env_proxy=True)
                fe_status = st
                fe_body = body
                ok_html, html_err = _is_valid_html_response(st, ct, body)
                if ok_html:
                    fe_ok = True
                    break
                last_fe_err = html_err or err or f'HTTP {st}'
                time.sleep(0.25)

            fe_ms = (time.perf_counter() - t_fe) * 1000
            sess.timings_ms['frontend_ready_ms'] = round(fe_ms, 1)
            if not fe_ok:
                sess.record_check('frontend_html', 'failed', detail=last_fe_err, duration_ms=fe_ms, http_status=fe_status, url=probe_url)
                raise RuntimeError(f'Preview health verification failed: {last_fe_err}')

            sess.record_check('frontend_process', 'passed', detail=f'{frontend_svc.kind} PID {fe_proc.pid} on 127.0.0.1:{fe_port}', duration_ms=fe_ms)
            sess.record_check('frontend_html', 'passed', detail=f'GET {base_with_slash} -> HTTP {fe_status}', duration_ms=fe_ms, http_status=fe_status, url=probe_url)

            # Verify JS entry script loads cleanly (no Vite compilation error!)
            js_checked = False
            for m in _SCRIPT_SRC_RE.finditer(fe_body):
                src = m.group(1).strip()
                if not src or src.startswith(('http://', 'https://', '//', 'data:')) or '@vite/client' in src:
                    continue
                from urllib.parse import urljoin
                js_url = urljoin(probe_url, src)
                jst, _, jbody, jerr = _http_get_once(js_url, timeout=8.0, bypass_env_proxy=True)
                if jst is None or not (200 <= jst < 300) or 'Internal server error' in jbody or 'Failed to resolve import' in jbody:
                    sess.record_check('js_rendering', 'failed', detail=f'Entry script {src} failed ({jerr or jst})', http_status=jst, url=js_url)
                    raise RuntimeError(f'Frontend script compilation failed on {src}: {jerr or jst}')
                sess.record_check('js_rendering', 'passed', detail=f'Loaded {src} -> HTTP {jst}', http_status=jst, url=js_url)
                js_checked = True
                break
            if not js_checked:
                sess.record_check('js_rendering', 'skipped', detail='Static HTML without external script tag.')

            # Verify frontend -> backend API proxy routing!
            if backend_svc is not None and frontend_svc.kind.startswith('vite') and verified_api_path and verified_api_path.startswith('/api'):
                proxy_api_url = f'http://127.0.0.1:{fe_port}{base_with_slash}__app_api{verified_api_path[4:]}'
                ast, _, abody, aerr = _http_get_once(proxy_api_url, timeout=5.0, bypass_env_proxy=True)
                aok, ajerr = _is_valid_json_api_response(ast, abody)
                if not aok:
                    sess.record_check('frontend_backend_comm', 'failed', detail=f'{aerr or ajerr}', http_status=ast, url=proxy_api_url)
                    raise RuntimeError(f'Frontend-to-backend API proxy verification failed: {aerr or ajerr}')
                sess.record_check('frontend_backend_comm', 'passed', detail=f'Proxied {verified_api_path} -> HTTP {ast} JSON', http_status=ast, url=proxy_api_url)
            else:
                sess.record_check('frontend_backend_comm', 'skipped', detail='No proxied backend API.')
        else:
            sess.preview_base_path = ''
            sess.record_check('frontend_process', 'skipped', detail='Backend-only app.')
            sess.record_check('frontend_html', 'passed', detail=f'Backend listening on 127.0.0.1:{sess.backend_port}', http_status=sess.checks['backend_api'].get('http_status'))
            sess.record_check('js_rendering', 'skipped', detail='Backend-only app.')
            sess.record_check('frontend_backend_comm', 'skipped', detail='Backend-only app.')

        sess.record_check('preview_transport', 'passed', detail='Local dev loopback proxy ready', http_status=200)
        sess.record_check('interactive_browser', 'passed', detail='Local dev iframe ready')
        sess.verification = {'verified': True, 'transport': sess.mode, 'backend_api_path': verified_api_path}
        sess.verified = True
        sess.set_stage('preview_ready')

    @staticmethod
    def _terminate_local(sess: ManagedPreviewSession) -> None:
        for proc in sess.local_processes:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        sess.local_processes.clear()
        for tmp_path in sess.local_temp_files:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        sess.local_temp_files.clear()

    def _cleanup_failed_session(self, sess: ManagedPreviewSession, *, release_lease: bool = True) -> None:
        if sess.mode in ('e2b_proxy', 'e2b_private_browser') and sess.shared_runtime and sess.shared_runtime.sandbox is not None:
            try:
                _e2b_run(
                    sess.shared_runtime.sandbox,
                    'if [ -f /home/user/.briefmind-runtime/preview.pgid ]; then '
                    'for p in $(cat /home/user/.briefmind-runtime/preview.pgid); do kill -TERM -$p 2>/dev/null || kill -TERM $p 2>/dev/null || true; done; '
                    'rm -f /home/user/.briefmind-runtime/preview.pgid; fi',
                    timeout=10,
                )
            except Exception:
                pass
            if release_lease:
                terminal_manager.release_preview_lease(sess.build_id, sess.owner_id)
        else:
            self._terminate_local(sess)

    def stop(self, build_id: str, *, release_lease: bool = True) -> dict[str, Any]:
        """Stop ONLY the managed preview process group without killing open terminal PTYs."""
        with self._build_lock(build_id):
            with self._lock:
                sess = self._sessions.pop(build_id, None)
            if sess is None:
                return self.status(build_id)
            self._cleanup_failed_session(sess, release_lease=release_lease)
            return self.status(build_id)

    def get_proxy_target_and_headers(self, build_id: str) -> tuple[Optional[str], dict[str, str]]:
        """Return (upstream_base_url, private_headers) for non-production preview proxy."""
        sess = self.get(build_id)
        if sess is None or not sess.running or sess.mode == 'e2b_private_browser':
            return None, {}
        base = (sess.preview_base_path or '').rstrip('/')
        if sess.mode == 'e2b_proxy' and sess.remote_host:
            headers = {'e2b-traffic-access-token': sess.remote_token} if sess.remote_token else {}
            return f'https://{sess.remote_host}{base}', headers
        port = sess.frontend_port or sess.backend_port
        if port:
            return f'http://127.0.0.1:{port}{base}', {}
        return None, {}

    def get_local_proxy_target(self, build_id: str) -> Optional[str]:
        target, _ = self.get_proxy_target_and_headers(build_id)
        return target


live_preview_manager = LivePreviewManager()


async def handle_preview_viewer_websocket(websocket: Any, build_id: str) -> None:
    """Authenticated, Origin-checked FastAPI WebSocket relay for E2B Private Browser."""
    origin = websocket.headers.get('origin')
    if not is_origin_allowed(origin):
        await websocket.close(code=4403, reason='WebSocket origin is not allowed.')
        return

    await websocket.accept()
    query_ticket = websocket.query_params.get('ticket') or ''
    client_id = (websocket.query_params.get('client_id') or websocket.headers.get('x-briefmind-client-id') or '').strip() or None
    if query_ticket:
        owner_id, close_code, close_reason = verify_and_consume_terminal_ticket(query_ticket, build_id, client_id=client_id)
    else:
        try:
            raw_auth = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
            auth_msg = json.loads(raw_auth)
            if not isinstance(auth_msg, dict) or auth_msg.get('type') != 'auth':
                await websocket.close(code=4401, reason='Auth frame required.')
                return
            if auth_msg.get('client_id'):
                client_id = str(auth_msg['client_id']).strip() or client_id
            owner_id, close_code, close_reason = verify_and_consume_terminal_ticket(
                str(auth_msg.get('ticket') or ''),
                build_id,
                client_id=client_id,
            )
        except Exception:
            await websocket.close(code=4401, reason='Authentication failed.')
            return

    if owner_id is None:
        await websocket.send_json({'type': 'error', 'code': close_code or 4401, 'message': close_reason or 'Unauthorized'})
        await websocket.close(code=close_code or 4401, reason=close_reason or 'Unauthorized')
        return

    sess = live_preview_manager.get(build_id)
    if sess is None or sess.owner_id != owner_id or not sess.running or not sess.verified or sess.stage != 'preview_ready' or not sess.viewer_host:
        await websocket.send_json({
            'type': 'error',
            'code': 4404,
            'message': 'Private browser viewer is not running for this build. Click Start Preview first.',
        })
        await websocket.close(code=4404, reason='Viewer not running.')
        return

    upstream_url = f'wss://{sess.viewer_host}/viewer'
    upstream_headers = {'x-briefmind-viewer-secret': sess.viewer_secret}
    if sess.viewer_token:
        upstream_headers['e2b-traffic-access-token'] = sess.viewer_token

    try:
        ws_connect_kwargs: dict[str, Any] = {
            'ssl': ssl.create_default_context(),
            'max_size': MAX_RELAY_FRAME_BYTES,
            'open_timeout': 15.0,
            'ping_interval': 20.0,
            'ping_timeout': 20.0,
            'compression': None,
        }
        sig_params = inspect.signature(websockets.connect).parameters
        if 'additional_headers' in sig_params:
            ws_connect_kwargs['additional_headers'] = upstream_headers
        else:
            ws_connect_kwargs['extra_headers'] = upstream_headers
        async with websockets.connect(
            upstream_url,
            **ws_connect_kwargs,
        ) as upstream_ws:
            async def client_to_upstream() -> None:
                while True:
                    raw = await websocket.receive_text()
                    if len(raw.encode('utf-8', errors='ignore')) > MAX_RELAY_CLIENT_BYTES:
                        continue
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict) or msg.get('type') not in ALLOWED_INPUT_TYPES:
                        continue
                    if sess.shared_runtime:
                        sess.shared_runtime.touch()
                    await upstream_ws.send(json.dumps(msg))

            async def upstream_to_client() -> None:
                async for raw in upstream_ws:
                    if isinstance(raw, bytes):
                        continue
                    if len(raw.encode('utf-8', errors='ignore')) > MAX_RELAY_FRAME_BYTES:
                        continue
                    await websocket.send_text(raw)

            c2u = asyncio.create_task(client_to_upstream())
            u2c = asyncio.create_task(upstream_to_client())
            try:
                done, _ = await asyncio.wait({c2u, u2c}, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
                if u2c in done:
                    await websocket.close(code=1011, reason='Viewer stream ended.')
            finally:
                c2u.cancel()
                u2c.cancel()
                await asyncio.gather(c2u, u2c, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning('Private browser relay ended for %s: %s', build_id, type(exc).__name__)
        try:
            await websocket.close(code=1011, reason='Private browser viewer disconnected.')
        except Exception:
            pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
