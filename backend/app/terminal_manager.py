"""Persistent, owner-scoped PTY terminal session manager and shared workspace runtime.

Decouples interactive PTY processes, isolated sandboxes (E2B / Docker / local-dev opt-in),
and supervised previews from individual WebSocket lifecycles.
"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from starlette.websockets import WebSocketDisconnect

from .agent_orchestrator import build_safe_subprocess_env
from .coding_agent import AgentWorkspace
from .database import db_session, ensure_db_initialized, get_connection
from .repository import agent_build_access_allowed, get_agent_build, now_iso
from .security import SlidingWindowRateLimiter, decode_terminal_token
from .workspace_detector import compute_workspace_revision, detect_workspace_launch_plan

logger = logging.getLogger('briefmind.terminal')

E2B_WORKSPACE_PATH = '/home/user/workspace'
DEFAULT_SCROLLBACK_BYTES = 64 * 1024
DEFAULT_DETACHED_TTL_SECONDS = int(os.getenv('BRIEFMIND_TERMINAL_DETACHED_TTL', '600'))
DEFAULT_IDLE_TTL_SECONDS = int(os.getenv('BRIEFMIND_TERMINAL_IDLE_TTL', '900'))
MAX_SESSIONS_PER_USER = int(os.getenv('BRIEFMIND_MAX_TERMINALS_PER_USER', '6'))
MAX_SESSIONS_PER_BUILD = int(os.getenv('BRIEFMIND_MAX_TERMINALS_PER_BUILD', '4'))
WS_AUTH_DEADLINE_SECONDS = 10.0
WS_MAX_FRAME_BYTES = 64 * 1024
WORKER_LEASE_OWNER = f'worker-{os.getpid()}-{secrets.token_hex(4)}'
_LOCAL_CLIENT_ID_RE = re.compile(r'^[a-zA-Z0-9_-]{8,64}$')

SYNC_EXCLUDED_DIRS = frozenset({'.git', '.venv', 'venv', 'node_modules', '__pycache__'})
SYNC_EXCLUDED_FILES = frozenset({'.env', '.npmrc', '.netrc', 'id_rsa', 'id_ed25519'})
SYNC_EXCLUDED_SUFFIXES = ('.pem', '.key')


class TerminalRuntimeUnavailableError(RuntimeError):
    """Raised when no secure isolated terminal runtime is available."""


class TerminalQuotaExceededError(RuntimeError):
    """Raised when a user or build exceeds active terminal session limits."""

    def __init__(self, message: str, *, meta: Optional[dict[str, Any]] = None):
        super().__init__(message)
        self.meta: dict[str, Any] = meta or {}


def resolve_local_owner_id(user_id: Optional[str], client_id: Optional[str] = None) -> str:
    """Resolve owner scope cleanly: strict authenticated user_id in production/auth mode,
    or isolated per-browser local client ID when AUTH_REQUIRED=false in local development."""
    if user_id:
        return user_id
    auth_required = os.getenv('AUTH_REQUIRED', 'false').strip().lower() in ('1', 'true', 'yes')
    if _is_production() or auth_required:
        return 'local-dev'
    clean_client = (client_id or '').strip()
    if clean_client and _LOCAL_CLIENT_ID_RE.match(clean_client):
        return f'local-dev:{clean_client}'
    return 'local-dev'


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    return (dt or _utc_now()).isoformat()


def _is_production() -> bool:
    return os.getenv('ENVIRONMENT', '').strip().lower() == 'production'


def _allow_unsafe_local_dev() -> bool:
    # Hard fail-closed guard: production NEVER permits unsafe host local shells.
    if _is_production():
        return False
    return os.getenv('ALLOW_UNSAFE_LOCAL_DEV_RUNTIME', 'false').strip().lower() in ('1', 'true', 'yes')


def allowed_ws_origins() -> set[str]:
    raw = os.getenv('CORS_ORIGINS', 'http://localhost:5173,http://127.0.0.1:5173')
    origins = {val.strip().rstrip('/') for val in raw.split(',') if val.strip()}
    if not _is_production():
        origins.update({
            'http://localhost:5173',
            'http://127.0.0.1:5173',
            'http://localhost:4173',
            'http://127.0.0.1:4173',
            'http://localhost:8000',
            'http://127.0.0.1:8000',
        })
    return origins


def is_origin_allowed(origin: Optional[str]) -> bool:
    if not origin:
        # Non-browser clients / TestClient do not send Origin; browser requests always do.
        return True
    cleaned = origin.strip().rstrip('/')
    if cleaned in allowed_ws_origins():
        return True
    # Normalize default ports (e.g. https://host:443 -> https://host)
    parsed = urlsplit(cleaned)
    if parsed.scheme and parsed.hostname:
        if (parsed.scheme == 'https' and parsed.port == 443) or (parsed.scheme == 'http' and parsed.port == 80):
            normalized = f'{parsed.scheme}://{parsed.hostname}'
            if normalized in allowed_ws_origins():
                return True
    return False


# --------------------------------------------------------------------------- #
# Bounded UTF-8-safe Scrollback Ring Buffer with Monotonic Sequence Numbers
# --------------------------------------------------------------------------- #

class ScrollbackRing:
    """Stores bounded (~64 KiB) UTF-8 output chunks indexed by monotonic sequence IDs."""

    def __init__(self, max_bytes: int = DEFAULT_SCROLLBACK_BYTES):
        self.max_bytes = max(4096, max_bytes)
        self._lock = threading.Lock()
        self._entries: deque[tuple[int, str, int]] = deque()
        self._total_bytes = 0
        self._seq = 0

    @property
    def last_seq(self) -> int:
        with self._lock:
            return self._seq

    def append(self, text: str) -> int:
        if not text:
            return self.last_seq
        encoded = text.encode('utf-8', errors='replace')
        size = len(encoded)
        # If a single chunk exceeds max_bytes, keep its UTF-8-safe tail.
        if size > self.max_bytes:
            tail = encoded[-self.max_bytes:]
            # Advance past any UTF-8 continuation bytes (10xxxxxx) so we never split a codepoint.
            idx = 0
            while idx < len(tail) and (tail[idx] & 0xC0) == 0x80:
                idx += 1
            text = tail[idx:].decode('utf-8', errors='replace')
            size = len(text.encode('utf-8'))

        with self._lock:
            self._seq += 1
            seq = self._seq
            self._entries.append((seq, text, size))
            self._total_bytes += size
            while self._total_bytes > self.max_bytes and len(self._entries) > 1:
                _, _, removed = self._entries.popleft()
                self._total_bytes -= removed
            return seq

    def since(self, last_seq: int) -> list[tuple[int, str]]:
        with self._lock:
            return [(seq, txt) for seq, txt, _ in self._entries if seq > last_seq]


# --------------------------------------------------------------------------- #
# Serialized Workspace File Sync Coordinator (no daemon-thread races)
# --------------------------------------------------------------------------- #

def _is_sync_excluded_path(rel_posix: str) -> bool:
    clean = rel_posix.replace('\\', '/').lstrip('/')
    if not clean:
        return True
    parts = clean.split('/')
    if any(part in SYNC_EXCLUDED_DIRS for part in parts):
        return True
    name = parts[-1].lower()
    if name in SYNC_EXCLUDED_FILES or name.startswith('.env.') or name.endswith(SYNC_EXCLUDED_SUFFIXES):
        return True
    return False


def compute_file_manifest(workspace_root: Path) -> dict[str, str]:
    """Return {rel_posix: sha256_hex} for all sync-eligible files in workspace_root."""
    manifest: dict[str, str] = {}
    if not workspace_root.exists():
        return manifest
    for current, dirs, names in os.walk(workspace_root, followlinks=False):
        current_path = Path(current)
        dirs[:] = [
            d for d in dirs
            if d not in SYNC_EXCLUDED_DIRS and not (current_path / d).is_symlink()
        ]
        for name in names:
            full = current_path / name
            if full.is_symlink():
                continue
            rel = full.relative_to(workspace_root).as_posix()
            if _is_sync_excluded_path(rel):
                continue
            try:
                manifest[rel] = hashlib.sha256(full.read_bytes()).hexdigest()
            except OSError:
                continue
    return manifest


class WorkspaceSyncCoordinator:
    """Serializes pushes/pulls between local AgentWorkspace and an E2B sandbox."""

    def __init__(self) -> None:
        self._locks_guard = threading.Lock()
        self._build_locks: dict[str, threading.RLock] = {}
        self._manifests: dict[str, dict[str, str]] = {}

    def _lock_for(self, build_id: str) -> threading.RLock:
        with self._locks_guard:
            return self._build_locks.setdefault(build_id, threading.RLock())

    def push_workspace(
        self,
        build_id: str,
        workspace_root: Path,
        sandbox: Any,
        *,
        full: bool = False,
    ) -> dict[str, int]:
        """Push created/updated/deleted workspace files into an E2B sandbox in order."""
        with self._lock_for(build_id):
            current = compute_file_manifest(workspace_root)
            previous = {} if full else dict(self._manifests.get(build_id) or {})
            to_write: list[dict[str, Any]] = []
            for rel, digest in current.items():
                if full or previous.get(rel) != digest:
                    full_path = workspace_root / rel
                    if full_path.is_file():
                        to_write.append({
                            'path': f'{E2B_WORKSPACE_PATH}/{rel}',
                            'data': full_path.read_bytes(),
                        })
            to_delete = [
                rel for rel in previous
                if rel not in current and not _is_sync_excluded_path(rel)
            ]

            sandbox.commands.run(f'mkdir -p {E2B_WORKSPACE_PATH}')
            if to_write:
                sandbox.files.write_files(to_write)
            for rel in to_delete:
                try:
                    sandbox.files.remove(f'{E2B_WORKSPACE_PATH}/{rel}')
                except Exception:
                    pass
            self._manifests[build_id] = current
            return {'written': len(to_write), 'deleted': len(to_delete), 'total': len(current)}

    def push_single_file(
        self,
        build_id: str,
        rel_path: str,
        content: bytes,
        sandbox: Any,
    ) -> bool:
        clean = rel_path.replace('\\', '/').lstrip('/')
        if _is_sync_excluded_path(clean):
            return False
        digest = hashlib.sha256(content).hexdigest()
        with self._lock_for(build_id):
            manifest = self._manifests.setdefault(build_id, {})
            if manifest.get(clean) == digest:
                return False  # Echo prevention
            sandbox.files.write_files([{'path': f'{E2B_WORKSPACE_PATH}/{clean}', 'data': content}])
            manifest[clean] = digest
            return True

    def delete_single_file(self, build_id: str, rel_path: str, sandbox: Any) -> bool:
        clean = rel_path.replace('\\', '/').lstrip('/')
        if _is_sync_excluded_path(clean):
            return False
        with self._lock_for(build_id):
            manifest = self._manifests.setdefault(build_id, {})
            try:
                sandbox.files.remove(f'{E2B_WORKSPACE_PATH}/{clean}')
            except Exception:
                pass
            manifest.pop(clean, None)
            return True

    def pull_workspace(
        self,
        build_id: str,
        workspace: AgentWorkspace,
        sandbox: Any,
    ) -> dict[str, int]:
        """Pull sandbox edits back to local workspace with conflict detection and atomic writes."""
        with self._lock_for(build_id):
            baseline = dict(self._manifests.get(build_id) or {})
            local_now = compute_file_manifest(workspace.root)
            entries = sandbox.files.list(E2B_WORKSPACE_PATH, depth=20)
            remote_bytes: dict[str, bytes] = {}
            total_bytes = 0
            for entry in entries:
                if getattr(getattr(entry, 'type', None), 'value', None) != 'file':
                    continue
                entry_path = str(getattr(entry, 'path', '') or '').replace('\\', '/')
                prefix = f'{E2B_WORKSPACE_PATH}/'
                if not entry_path.startswith(prefix):
                    continue
                rel = entry_path[len(prefix):]
                if _is_sync_excluded_path(rel):
                    continue
                data = sandbox.files.read(entry_path, format='bytes')
                raw = bytes(data) if isinstance(data, (bytes, bytearray)) else str(data).encode('utf-8')
                total_bytes += len(raw)
                if len(raw) > 200_000 or total_bytes > 2_000_000:
                    continue
                remote_bytes[rel] = raw

            written = 0
            skipped_conflicts = 0
            deleted = 0
            for rel, raw in remote_bytes.items():
                remote_digest = hashlib.sha256(raw).hexdigest()
                local_digest = local_now.get(rel)
                base_digest = baseline.get(rel)
                if local_digest == remote_digest:
                    continue
                # Conflict protection: if local changed AFTER baseline and differs from remote,
                # preserve the newer agent/editor edit instead of clobbering it.
                if base_digest is not None and local_digest is not None and local_digest != base_digest and remote_digest == base_digest:
                    skipped_conflicts += 1
                    continue
                if base_digest is not None and local_digest is not None and local_digest != base_digest and remote_digest != base_digest:
                    skipped_conflicts += 1
                    continue
                target = workspace._target(rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = target.with_name(f'.{target.name}.{secrets.token_hex(4)}.tmp')
                tmp_path.write_bytes(raw)
                os.replace(tmp_path, target)
                written += 1

            # Only remove files that existed in baseline, were deleted in sandbox, and were NOT modified locally.
            for rel, base_digest in baseline.items():
                if rel not in remote_bytes and local_now.get(rel) == base_digest:
                    target = workspace._target(rel)
                    if target.is_file():
                        target.unlink()
                        deleted += 1

            if written or deleted:
                workspace.sync_to_database(replace=True)
            self._manifests[build_id] = compute_file_manifest(workspace.root)
            return {'written': written, 'deleted': deleted, 'conflicts_preserved': skipped_conflicts}


# --------------------------------------------------------------------------- #
# Real PTY Backends (E2B, Long-Lived Hardened Docker, Local ConPTY / POSIX PTY)
# --------------------------------------------------------------------------- #

class BasePtyBackend:
    runtime_kind: str = 'unknown'

    @property
    def pid(self) -> Optional[int]:
        return None

    @property
    def sandbox_id(self) -> Optional[str]:
        return None

    @property
    def alive(self) -> bool:
        return False

    def write(self, data: bytes) -> None:
        raise NotImplementedError

    def resize(self, rows: int, cols: int) -> None:
        pass

    def send_signal(self, sig_name: str) -> None:
        if sig_name.upper() in ('SIGINT', 'INT'):
            self.write(b'\x03')

    def kill(self) -> None:
        raise NotImplementedError


class E2BPtyBackend(BasePtyBackend):
    runtime_kind = 'e2b'

    def __init__(
        self,
        sandbox: Any,
        *,
        cwd: str,
        rows: int,
        cols: int,
        on_output: Callable[[str], None],
        on_exit: Callable[[Optional[int]], None],
    ):
        from e2b import PtySize

        self._sandbox = sandbox
        self._pty_size_cls = PtySize
        self._on_output = on_output
        self._on_exit = on_exit
        self._alive = True
        self._handle = sandbox.pty.create(
            PtySize(rows=rows, cols=cols),
            cwd=cwd,
            envs={'TERM': 'xterm-256color', 'COLORTERM': 'truecolor'},
            timeout=0,
        )
        self._reader = threading.Thread(
            target=self._read_loop,
            name=f'e2b-pty-{self.pid}',
            daemon=True,
        )
        self._reader.start()

    @property
    def pid(self) -> Optional[int]:
        return getattr(self._handle, 'pid', None)

    @property
    def sandbox_id(self) -> Optional[str]:
        return getattr(self._sandbox, 'sandbox_id', None)

    @property
    def alive(self) -> bool:
        return self._alive

    def _read_loop(self) -> None:
        exit_code: Optional[int] = None
        try:
            def _handle_chunk(data: bytes) -> None:
                if data:
                    self._on_output(data.decode('utf-8', errors='replace'))

            result = self._handle.wait(on_pty=_handle_chunk)
            exit_code = getattr(result, 'exit_code', 0)
        except Exception as exc:
            logger.debug('E2B PTY reader ended: %s', exc)
        finally:
            self._alive = False
            self._on_exit(exit_code)

    def write(self, data: bytes) -> None:
        if self._alive and self.pid is not None:
            self._sandbox.pty.send_stdin(self.pid, data)

    def resize(self, rows: int, cols: int) -> None:
        if self._alive and self.pid is not None:
            try:
                self._sandbox.pty.resize(self.pid, self._pty_size_cls(rows=rows, cols=cols))
            except Exception:
                pass

    def kill(self) -> None:
        self._alive = False
        if self.pid is not None:
            try:
                self._sandbox.pty.kill(self.pid)
            except Exception:
                pass


class LocalConPtyBackend(BasePtyBackend):
    """Real Windows ConPTY backend via pywinpty (strictly local-dev opt-in only)."""
    runtime_kind = 'local_conpty'

    def __init__(
        self,
        *,
        cwd: Path,
        rows: int,
        cols: int,
        on_output: Callable[[str], None],
        on_exit: Callable[[Optional[int]], None],
        command: Optional[list[str]] = None,
        extra_env: Optional[dict[str, str]] = None,
    ):
        from winpty import PtyProcess  # type: ignore[import-not-found]

        self._on_output = on_output
        self._on_exit = on_exit
        self._alive = True
        safe_win_keys = (
            'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'USERPROFILE',
            'HOMEDRIVE', 'HOMEPATH', 'TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA',
            'PROGRAMFILES', 'PROGRAMFILES(X86)', 'OS', 'PROCESSOR_ARCHITECTURE',
            'NUMBER_OF_PROCESSORS',
        )
        win_extra = {k: os.environ[k] for k in safe_win_keys if k in os.environ and os.environ[k]}
        git_usr_bin = Path(r'C:\Program Files\Git\usr\bin')
        path_val = os.environ.get('PATH', '')
        if git_usr_bin.is_dir() and str(git_usr_bin).lower() not in path_val.lower():
            path_val = f'{git_usr_bin};{path_val}' if path_val else str(git_usr_bin)
        env = build_safe_subprocess_env({
            **win_extra,
            'PATH': path_val,
            'TERM': 'xterm-256color',
            'COLORTERM': 'truecolor',
            'MSYS2_PATH_TYPE': 'inherit',
            **(extra_env or {}),
        })
        argv = command or self._select_shell()
        self._proc = PtyProcess.spawn(
            argv,
            cwd=str(cwd),
            env=env,
            dimensions=(rows, cols),
        )
        self._reader = threading.Thread(
            target=self._read_loop,
            name=f'conpty-{self.pid}',
            daemon=True,
        )
        self._reader.start()

    @staticmethod
    def _select_shell() -> list[str]:
        override = (os.getenv('BRIEFMIND_LOCAL_SHELL') or '').strip()
        if override and Path(override).is_file():
            return [override]
        # Prefer native Win32 PowerShell under ConPTY (supports pwd, ls, cd, npm, node,
        # git, Ctrl+C, persistent cwd/env, and avoids MSYS2 0xC0000142 DLL init issues).
        pwsh = shutil.which('pwsh.exe') or shutil.which('pwsh')
        if pwsh:
            return [pwsh, '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass']
        ps = shutil.which('powershell.exe') or shutil.which('powershell')
        if ps:
            return [ps, '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass']
        return ['cmd.exe']

    @property
    def pid(self) -> Optional[int]:
        return getattr(self._proc, 'pid', None)

    @property
    def alive(self) -> bool:
        try:
            return self._alive and bool(self._proc.isalive())
        except Exception:
            return False

    def _read_loop(self) -> None:
        exit_code: Optional[int] = None
        try:
            while self._alive:
                try:
                    chunk = self._proc.read(4096)
                except EOFError:
                    break
                except Exception:
                    if not self._proc.isalive():
                        break
                    time.sleep(0.02)
                    continue
                if not chunk:
                    if not self._proc.isalive():
                        break
                    continue
                self._on_output(chunk if isinstance(chunk, str) else chunk.decode('utf-8', errors='replace'))
            exit_code = getattr(self._proc, 'exitstatus', None)
        finally:
            self._alive = False
            self._on_exit(exit_code)

    def write(self, data: bytes) -> None:
        if self.alive:
            self._proc.write(data.decode('utf-8', errors='replace'))

    def resize(self, rows: int, cols: int) -> None:
        if self.alive:
            try:
                self._proc.setwinsize(rows, cols)
            except Exception:
                pass

    def kill(self) -> None:
        self._alive = False
        try:
            self._proc.terminate(force=True)
        except Exception:
            try:
                self._proc.close()
            except Exception:
                pass


class LocalPosixPtyBackend(BasePtyBackend):
    """Real POSIX PTY backend with controlling TTY, process groups, and TIOCSWINSZ."""
    runtime_kind = 'local_pty'

    def __init__(
        self,
        *,
        cwd: Path,
        rows: int,
        cols: int,
        on_output: Callable[[str], None],
        on_exit: Callable[[Optional[int]], None],
        command: Optional[list[str]] = None,
    ):
        import fcntl
        import pty  # type: ignore[import-not-found]
        import struct
        import termios

        self._fcntl = fcntl
        self._struct = struct
        self._termios = termios
        self._on_output = on_output
        self._on_exit = on_exit
        self._alive = True

        master_fd, slave_fd = pty.openpty()
        self._master_fd = master_fd
        env = build_safe_subprocess_env({'TERM': 'xterm-256color', 'COLORTERM': 'truecolor'})
        shell = command or [shutil.which('bash') or os.getenv('SHELL') or '/bin/sh', '-i']

        def _preexec() -> None:
            os.setsid()
            try:
                fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
            except OSError:
                pass

        self._proc = subprocess.Popen(
            shell,
            cwd=str(cwd),
            env=env,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            close_fds=True,
            preexec_fn=_preexec,
        )
        os.close(slave_fd)
        self.resize(rows, cols)
        self._reader = threading.Thread(
            target=self._read_loop,
            name=f'posix-pty-{self.pid}',
            daemon=True,
        )
        self._reader.start()

    @property
    def pid(self) -> Optional[int]:
        return self._proc.pid

    @property
    def alive(self) -> bool:
        return self._alive and self._proc.poll() is None

    def _read_loop(self) -> None:
        exit_code: Optional[int] = None
        try:
            while self._alive:
                try:
                    data = os.read(self._master_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                self._on_output(data.decode('utf-8', errors='replace'))
            exit_code = self._proc.wait(timeout=2) if self._proc.poll() is None else self._proc.poll()
        except Exception:
            exit_code = self._proc.poll()
        finally:
            self._alive = False
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self._on_exit(exit_code)

    def write(self, data: bytes) -> None:
        if self.alive:
            os.write(self._master_fd, data)

    def resize(self, rows: int, cols: int) -> None:
        if self._alive:
            try:
                winsize = self._struct.pack('HHHH', rows, cols, 0, 0)
                self._fcntl.ioctl(self._master_fd, self._termios.TIOCSWINSZ, winsize)
            except OSError:
                pass

    def kill(self) -> None:
        self._alive = False
        try:
            os.killpg(os.getpgid(self._proc.pid), signal.SIGTERM)
        except Exception:
            try:
                self._proc.terminate()
            except Exception:
                pass


class DockerPtyBackend(BasePtyBackend):
    """Real interactive PTY attached to a long-lived hardened non-root workspace container."""
    runtime_kind = 'docker'

    def __init__(
        self,
        *,
        container_name: str,
        cwd: Path,
        rows: int,
        cols: int,
        on_output: Callable[[str], None],
        on_exit: Callable[[Optional[int]], None],
    ):
        self.container_name = container_name
        cmd = [
            'docker', 'exec', '-it',
            '-w', '/workspace',
            '-e', 'TERM=xterm-256color',
            container_name,
            'sh', '-c', 'if command -v bash >/dev/null 2>&1; then exec bash -i; else exec sh -i; fi',
        ]
        if os.name == 'nt':
            self._inner: BasePtyBackend = LocalConPtyBackend(
                cwd=cwd,
                rows=rows,
                cols=cols,
                on_output=on_output,
                on_exit=on_exit,
                command=cmd,
            )
        else:
            self._inner = LocalPosixPtyBackend(
                cwd=cwd,
                rows=rows,
                cols=cols,
                on_output=on_output,
                on_exit=on_exit,
                command=cmd,
            )

    @property
    def pid(self) -> Optional[int]:
        return self._inner.pid

    @property
    def alive(self) -> bool:
        return self._inner.alive

    def write(self, data: bytes) -> None:
        self._inner.write(data)

    def resize(self, rows: int, cols: int) -> None:
        self._inner.resize(rows, cols)

    def kill(self) -> None:
        self._inner.kill()


# --------------------------------------------------------------------------- #
# Shared Build Runtime (One Isolated Workspace VM/Container per Owner + Build)
# --------------------------------------------------------------------------- #

@dataclass
class SharedBuildRuntime:
    build_id: str
    owner_id: str
    runtime_kind: str  # 'e2b' | 'docker' | 'local'
    sandbox: Any = None
    sandbox_id: Optional[str] = None
    docker_container: Optional[str] = None
    terminal_session_ids: set[str] = field(default_factory=set)
    preview_active: bool = False
    created_at: float = field(default_factory=time.monotonic)
    last_activity_at: float = field(default_factory=time.monotonic)
    last_renewal: float = field(default_factory=time.monotonic)
    lock: threading.RLock = field(default_factory=threading.RLock)

    def touch(self) -> None:
        self.last_activity_at = time.monotonic()

    def renew_e2b_lease(self, timeout_seconds: int = 3600) -> bool:
        if self.runtime_kind == 'e2b' and self.sandbox is not None:
            try:
                self.sandbox.set_timeout(timeout_seconds)
                self.last_renewal = time.monotonic()
                return True
            except Exception:
                logger.debug('Could not renew E2B timeout for build %s; sandbox may have expired.', self.build_id)
                return False
        return True

    def can_reap(self) -> bool:
        return not self.terminal_session_ids and not self.preview_active

    def destroy(self) -> None:
        with self.lock:
            if self.sandbox is not None:
                try:
                    self.sandbox.kill()
                except Exception:
                    logger.debug('Error stopping E2B sandbox for build %s.', self.build_id, exc_info=True)
                self.sandbox = None
            if self.docker_container:
                try:
                    subprocess.run(
                        ['docker', 'rm', '-f', self.docker_container],
                        capture_output=True,
                        timeout=10,
                    )
                except Exception:
                    pass
                self.docker_container = None


# --------------------------------------------------------------------------- #
# Persistent Terminal Session & Active WebSocket Attachment
# --------------------------------------------------------------------------- #

@dataclass
class _WsAttachment:
    attachment_id: str
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[Optional[dict[str, Any]]]
    protocol_version: int = 2
    closed: bool = False


class TerminalSession:
    """Server-side persistent terminal session decoupled from WebSocket lifetimes."""

    def __init__(
        self,
        *,
        session_id: str,
        build_id: str,
        owner_id: str,
        runtime: SharedBuildRuntime,
        backend: BasePtyBackend,
        cwd: str,
        revision_hash: str,
        cols: int,
        rows: int,
    ):
        self.session_id = session_id
        self.build_id = build_id
        self.owner_id = owner_id
        self.runtime = runtime
        self.backend = backend
        self.cwd = cwd
        self.revision_hash = revision_hash
        self.cols = cols
        self.rows = rows
        self.scrollback = ScrollbackRing(DEFAULT_SCROLLBACK_BYTES)
        self.created_at = _utc_iso()
        self.updated_at = self.created_at
        self.last_io_at: float = time.monotonic()
        self.detached_at: Optional[float] = None
        self.status: str = 'active'  # active | detached | reconnecting | idle | expired | stopped | failed
        self.exit_code: Optional[int] = None
        self.failure_reason: Optional[str] = None
        self._lock = threading.RLock()
        self._attachment: Optional[_WsAttachment] = None

    @property
    def alive(self) -> bool:
        return self.status in ('active', 'detached', 'reconnecting', 'idle') and self.backend.alive

    def effective_status(
        self,
        *,
        now: Optional[float] = None,
        idle_ttl_seconds: int = DEFAULT_IDLE_TTL_SECONDS,
        detached_ttl_seconds: int = DEFAULT_DETACHED_TTL_SECONDS,
    ) -> str:
        cur = now if now is not None else time.monotonic()
        if self.status in ('stopped', 'expired', 'failed'):
            return self.status
        if self.status == 'killed':
            return 'stopped'
        if not self.backend.alive:
            return 'failed' if (self.exit_code is not None and self.exit_code != 0) else 'stopped'
        if self._attachment is None or self._attachment.closed:
            if self.detached_at is not None and (cur - self.detached_at) >= detached_ttl_seconds:
                return 'expired'
            return 'reconnecting' if self.status == 'reconnecting' else 'detached'
        if (cur - self.last_io_at) >= idle_ttl_seconds:
            return 'idle'
        return 'active'

    def _on_output(self, text: str) -> None:
        if not text:
            return
        seq = self.scrollback.append(text)
        self.last_io_at = time.monotonic()
        self.runtime.touch()
        self.updated_at = _utc_iso()
        with self._lock:
            att = self._attachment
        if att is not None and not att.closed:
            frame = {'type': 'output', 'seq': seq, 'data': text}
            try:
                att.loop.call_soon_threadsafe(self._enqueue_bounded, att, frame)
            except RuntimeError:
                pass

    def _on_exit(self, exit_code: Optional[int]) -> None:
        with self._lock:
            self.exit_code = exit_code
            if self.status not in ('stopped', 'killed', 'expired', 'failed'):
                self.status = 'failed' if (exit_code is not None and exit_code != 0) else 'stopped'
            att = self._attachment
        if att is not None and not att.closed:
            frame = {'type': 'exit', 'code': exit_code}
            try:
                att.loop.call_soon_threadsafe(self._enqueue_bounded, att, frame)
            except RuntimeError:
                pass

    @staticmethod
    def _enqueue_bounded(att: _WsAttachment, frame: Optional[dict[str, Any]]) -> None:
        if att.closed and (not frame or frame.get('type') not in ('superseded', 'exit')):
            return
        try:
            att.queue.put_nowait(frame)
        except asyncio.QueueFull:
            # Drop oldest output frame for slow client rather than blocking the PTY thread.
            try:
                att.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                att.queue.put_nowait(frame)
            except asyncio.QueueFull:
                pass

    def attach(
        self,
        loop: asyncio.AbstractEventLoop,
        *,
        protocol_version: int = 2,
    ) -> _WsAttachment:
        new_att = _WsAttachment(
            attachment_id=secrets.token_hex(8),
            loop=loop,
            queue=asyncio.Queue(maxsize=256),
            protocol_version=protocol_version,
        )
        old_att: Optional[_WsAttachment] = None
        with self._lock:
            old_att = self._attachment
            self._attachment = new_att
            self.detached_at = None
            self.last_io_at = time.monotonic()
            if self.backend.alive:
                self.status = 'active'
            self.runtime.touch()
        # Close any stale previous attachment cleanly without killing the PTY!
        if old_att is not None and not old_att.closed:
            old_att.closed = True
            try:
                old_att.loop.call_soon_threadsafe(
                    self._enqueue_bounded,
                    old_att,
                    {'type': 'superseded', 'reason': 'Attached from another terminal connection.'},
                )
            except RuntimeError:
                pass
        return new_att

    def detach(self, att: _WsAttachment) -> None:
        with self._lock:
            att.closed = True
            if self._attachment is att:
                self._attachment = None
                if self.backend.alive and self.status in ('active', 'idle', 'reconnecting'):
                    self.status = 'detached'
                    self.detached_at = time.monotonic()

    def write(self, data: bytes) -> None:
        self.last_io_at = time.monotonic()
        self.runtime.touch()
        self.backend.write(data)

    def resize(self, rows: int, cols: int) -> None:
        self.rows = max(5, min(200, rows))
        self.cols = max(20, min(400, cols))
        self.backend.resize(self.rows, self.cols)

    def kill(self, *, final_status: str = 'stopped') -> None:
        with self._lock:
            self.status = final_status if final_status in ('stopped', 'expired', 'failed') else 'stopped'
            att = self._attachment
            self._attachment = None
        if att is not None and not att.closed:
            att.closed = True
            try:
                att.loop.call_soon_threadsafe(
                    self._enqueue_bounded,
                    att,
                    {'type': 'exit', 'code': 0, 'killed': True},
                )
            except RuntimeError:
                pass
        self.backend.kill()

    def to_dict(
        self,
        *,
        idle_ttl_seconds: int = DEFAULT_IDLE_TTL_SECONDS,
        detached_ttl_seconds: int = DEFAULT_DETACHED_TTL_SECONDS,
    ) -> dict[str, Any]:
        now = time.monotonic()
        eff = self.effective_status(
            now=now,
            idle_ttl_seconds=idle_ttl_seconds,
            detached_ttl_seconds=detached_ttl_seconds,
        )
        return {
            'session_id': self.session_id,
            'build_id': self.build_id,
            'owner_id': self.owner_id,
            'runtime_kind': self.backend.runtime_kind,
            'sandbox_id': self.backend.sandbox_id or self.runtime.sandbox_id,
            'pid': self.backend.pid,
            'cwd': self.cwd,
            'status': eff,
            'alive': self.alive,
            'attached': self._attachment is not None and not self._attachment.closed,
            'idle_seconds': max(0, int(now - self.last_io_at)),
            'detached_seconds': max(0, int(now - self.detached_at)) if self.detached_at is not None else 0,
            'preview_active': bool(self.runtime.preview_active),
            'revision_hash': self.revision_hash,
            'last_seq': self.scrollback.last_seq,
            'cols': self.cols,
            'rows': self.rows,
            'created_at': self.created_at,
            'updated_at': self.updated_at,
        }


# --------------------------------------------------------------------------- #
# Central TerminalSessionManager & Shared Runtime Coordinator
# --------------------------------------------------------------------------- #

class TerminalSessionManager:
    """Manages persistent PTY sessions, shared build sandboxes, quotas, and reaping."""

    def __init__(
        self,
        detached_ttl_seconds: int = DEFAULT_DETACHED_TTL_SECONDS,
        idle_ttl_seconds: int = DEFAULT_IDLE_TTL_SECONDS,
    ):
        self.detached_ttl_seconds = detached_ttl_seconds
        self.idle_ttl_seconds = idle_ttl_seconds
        self.sync = WorkspaceSyncCoordinator()
        self._lock = threading.RLock()
        self._owner_locks: dict[str, threading.RLock] = {}
        self._build_locks: dict[str, threading.RLock] = {}
        self._runtimes: dict[tuple[str, str], SharedBuildRuntime] = {}  # (owner_id, build_id)
        self._sessions: dict[str, TerminalSession] = {}  # session_id -> TerminalSession
        self._rate_limiter = SlidingWindowRateLimiter(max_requests=40, window_seconds=60)
        self._stop_reaper = threading.Event()
        self._reconciled_startup = False
        self._reaper_thread = threading.Thread(
            target=self._reap_loop,
            name='briefmind-terminal-reaper',
            daemon=True,
        )
        self._reaper_thread.start()

    def _owner_lock(self, owner_id: str) -> threading.RLock:
        with self._lock:
            return self._owner_locks.setdefault(owner_id, threading.RLock())

    def _build_lock(self, build_id: str) -> threading.RLock:
        with self._lock:
            return self._build_locks.setdefault(build_id, threading.RLock())

    def _reconcile_db_rows(self, owner_id: Optional[str] = None) -> int:
        """Mark stale persisted rows from dead workers or expired leases as expired."""
        try:
            ensure_db_initialized()
            now_str = _utc_iso()
            with self._lock:
                live_ids = {sid for sid, s in self._sessions.items() if s.alive}
            with db_session() as db:
                if owner_id:
                    rows = db.execute(
                        """
                        SELECT session_id, lease_owner, lease_expires_at
                        FROM terminal_sessions
                        WHERE owner_id = ? AND status IN ('active', 'detached', 'reconnecting', 'idle')
                        """,
                        (owner_id,),
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT session_id, lease_owner, lease_expires_at
                        FROM terminal_sessions
                        WHERE status IN ('active', 'detached', 'reconnecting', 'idle')
                        """
                    ).fetchall()
                stale_ids = [
                    r['session_id']
                    for r in rows
                    if r['session_id'] not in live_ids
                    and (
                        r['lease_owner'] != WORKER_LEASE_OWNER
                        or (r['lease_expires_at'] and r['lease_expires_at'] <= now_str)
                        or True
                    )
                ]
                for sid in stale_ids:
                    db.execute(
                        'UPDATE terminal_sessions SET status = ?, updated_at = ? WHERE session_id = ?',
                        ('expired', now_str, sid),
                    )
                if stale_ids:
                    db.commit()
                return len(stale_ids)
        except Exception:
            logger.debug('DB terminal session reconciliation skipped.', exc_info=True)
            return 0

    def _persist_session(self, session: TerminalSession) -> None:
        try:
            ensure_db_initialized()
            lease_exp = _utc_iso(_utc_now() + timedelta(seconds=self.detached_ttl_seconds))
            detached_iso = _utc_iso() if session.detached_at is not None else None
            meta = json.dumps({
                'cols': session.cols,
                'rows': session.rows,
                'last_seq': session.scrollback.last_seq,
            })
            with db_session() as db:
                db.execute(
                    """
                    INSERT INTO terminal_sessions
                        (session_id, build_id, owner_id, runtime_kind, sandbox_id, pid, cwd,
                         status, revision_hash, lease_owner, lease_expires_at, detached_at,
                         created_at, updated_at, metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        pid = excluded.pid,
                        cwd = excluded.cwd,
                        status = excluded.status,
                        revision_hash = excluded.revision_hash,
                        lease_owner = excluded.lease_owner,
                        lease_expires_at = excluded.lease_expires_at,
                        detached_at = excluded.detached_at,
                        updated_at = excluded.updated_at,
                        metadata_json = excluded.metadata_json
                    """,
                    (
                        session.session_id,
                        session.build_id,
                        session.owner_id,
                        session.backend.runtime_kind,
                        session.backend.sandbox_id or session.runtime.sandbox_id,
                        session.backend.pid,
                        session.cwd,
                        session.status,
                        session.revision_hash,
                        WORKER_LEASE_OWNER,
                        lease_exp,
                        detached_iso,
                        session.created_at,
                        _utc_iso(),
                        meta,
                    ),
                )
                db.commit()
        except Exception:
            logger.debug('Could not persist terminal session %s metadata.', session.session_id, exc_info=True)

    def _lookup_db_session(self, session_id: str, build_id: str, owner_id: str) -> Optional[dict[str, Any]]:
        try:
            ensure_db_initialized()
            with db_session() as db:
                row = db.execute(
                    """
                    SELECT * FROM terminal_sessions
                    WHERE session_id = ? AND build_id = ? AND owner_id = ?
                    """,
                    (session_id, build_id, owner_id),
                ).fetchone()
                return dict(row) if row else None
        except Exception:
            return None

    def _mark_db_session_status(self, session_id: str, status: str) -> None:
        try:
            ensure_db_initialized()
            with db_session() as db:
                db.execute(
                    'UPDATE terminal_sessions SET status = ?, updated_at = ? WHERE session_id = ?',
                    (status, _utc_iso(), session_id),
                )
                db.commit()
        except Exception:
            pass

    def get_shared_runtime(self, build_id: str, owner_id: str) -> Optional[SharedBuildRuntime]:
        with self._lock:
            return self._runtimes.get((owner_id, build_id))

    def get_any_runtime_for_build(self, build_id: str) -> list[SharedBuildRuntime]:
        with self._lock:
            return [rt for (_, bid), rt in self._runtimes.items() if bid == build_id]

    def get_or_create_build_runtime(
        self,
        *,
        build_id: str,
        owner_id: str,
        workspace: AgentWorkspace,
        purpose: str = 'workspace',
    ) -> SharedBuildRuntime:
        """Return or provision the single isolated runtime shared by terminal and preview."""
        from .sandbox_runtime import _sandbox_metadata, runtime_isolation_status

        with self._build_lock(build_id):
            key = (owner_id, build_id)
            with self._lock:
                existing = self._runtimes.get(key)
            if existing is not None:
                if existing.runtime_kind == 'e2b' and existing.sandbox is not None:
                    if existing.renew_e2b_lease():
                        existing.touch()
                        return existing
                    # Cached E2B sandbox expired on E2B side -> evict cleanly and provision a fresh one
                    logger.info('Evicting expired E2B runtime for build %s; provisioning fresh sandbox.', build_id)
                    with self._lock:
                        self._runtimes.pop(key, None)
                    existing.sandbox = None
                elif existing.runtime_kind == 'docker' and existing.docker_container:
                    existing.touch()
                    return existing
                elif existing.runtime_kind == 'local':
                    existing.touch()
                    return existing

            iso = runtime_isolation_status()
            if not iso['terminal_available']:
                raise TerminalRuntimeUnavailableError(
                    'Interactive terminal execution is disabled because no isolated E2B or Docker runtime is available.'
                )

            if iso.get('e2b_configured'):
                try:
                    from e2b import Sandbox
                except ImportError as exc:
                    raise TerminalRuntimeUnavailableError(
                        'E2B is configured, but the e2b Python SDK is not installed.'
                    ) from exc

                template_id = (os.getenv('E2B_PREVIEW_TEMPLATE_ID') or '').strip()
                create_kwargs: dict[str, Any] = {
                    'timeout': 3600,
                    'metadata': _sandbox_metadata(build_id, purpose, None if owner_id == 'local-dev' else owner_id),
                    'network': {
                        'allow_public_traffic': False,
                        'expose_localhost_ports': False,
                    },
                }
                if template_id:
                    sandbox = Sandbox.create(template=template_id, **create_kwargs)
                else:
                    sandbox = Sandbox.create(**create_kwargs)
                try:
                    workspace.sync_to_database(replace=True)
                    self.sync.push_workspace(build_id, workspace.root, sandbox, full=True)
                except Exception:
                    try:
                        sandbox.kill()
                    except Exception:
                        pass
                    raise
                rt = SharedBuildRuntime(
                    build_id=build_id,
                    owner_id=owner_id,
                    runtime_kind='e2b',
                    sandbox=sandbox,
                    sandbox_id=getattr(sandbox, 'sandbox_id', None),
                )
                with self._lock:
                    self._runtimes[key] = rt
                return rt

            if iso.get('docker_ready'):
                cname = f'bm-ws-{build_id[-10:]}-{secrets.token_hex(3)}'.lower()
                net_mode = os.getenv('DOCKER_TERMINAL_NETWORK', 'bridge').strip() or 'bridge'
                image = os.getenv('BRIEFMIND_DOCKER_WORKSPACE_IMAGE', 'node:22-bookworm-slim').strip() or 'node:22-bookworm-slim'
                # Start one long-lived hardened container per workspace (non-root node user,
                # dropped caps, no privilege escalation, safe workspace mount, no Docker socket!).
                docker_cmd = [
                    'docker', 'run', '-d', '--rm', '--init',
                    '--name', cname,
                    '--user', 'node',
                    '--cap-drop=ALL',
                    '--security-opt=no-new-privileges',
                    f'--network={net_mode}',
                    '--memory=1024m',
                    '--cpus=1.5',
                    '--pids-limit=256',
                    '-e', 'TERM=xterm-256color',
                    '-e', 'HOME=/tmp',
                    '-w', '/workspace',
                    '-v', f'{workspace.root.resolve()}:/workspace:rw',
                    image,
                    'sleep', 'infinity',
                ]
                res = subprocess.run(docker_cmd, capture_output=True, text=True, timeout=60)
                if res.returncode != 0:
                    raise TerminalRuntimeUnavailableError(
                        f'Unable to start isolated Docker workspace container: {(res.stderr or res.stdout).strip()[:240]}'
                    )
                rt = SharedBuildRuntime(
                    build_id=build_id,
                    owner_id=owner_id,
                    runtime_kind='docker',
                    docker_container=cname,
                )
                with self._lock:
                    self._runtimes[key] = rt
                return rt

            if _allow_unsafe_local_dev():
                rt = SharedBuildRuntime(
                    build_id=build_id,
                    owner_id=owner_id,
                    runtime_kind='local',
                )
                with self._lock:
                    self._runtimes[key] = rt
                return rt

            raise TerminalRuntimeUnavailableError(
                'No isolated runtime is available. Configure E2B_API_KEY or Docker Desktop.'
            )

    def list_sessions(self, build_id: str, owner_id: str) -> list[dict[str, Any]]:
        self.reconcile_and_reap(owner_id=owner_id)
        with self._lock:
            live = [
                s.to_dict(
                    idle_ttl_seconds=self.idle_ttl_seconds,
                    detached_ttl_seconds=self.detached_ttl_seconds,
                )
                for s in self._sessions.values()
                if s.build_id == build_id and s.owner_id == owner_id and s.alive
            ]
        return sorted(live, key=lambda item: item['created_at'])

    def list_owner_sessions(self, owner_id: str, build_id: Optional[str] = None) -> dict[str, Any]:
        """Return accurate session accounting across all builds for an owner."""
        reaped = self.reconcile_and_reap(owner_id=owner_id)
        with self._lock:
            all_live = [
                s.to_dict(
                    idle_ttl_seconds=self.idle_ttl_seconds,
                    detached_ttl_seconds=self.detached_ttl_seconds,
                )
                for s in self._sessions.values()
                if s.owner_id == owner_id and s.alive
            ]
        all_live.sort(key=lambda item: item['created_at'])
        filtered = [s for s in all_live if build_id is None or s['build_id'] == build_id]
        attached_count = sum(1 for s in all_live if s['attached'])
        detached_count = sum(1 for s in all_live if s['status'] in ('detached', 'reconnecting'))
        idle_count = sum(1 for s in all_live if s['status'] == 'idle')
        return {
            'sessions': filtered,
            'active_count': len(all_live),
            'attached_count': attached_count,
            'detached_count': detached_count,
            'idle_count': idle_count,
            'max_sessions': MAX_SESSIONS_PER_USER,
            'max_build_sessions': MAX_SESSIONS_PER_BUILD,
            'detached_ttl_seconds': self.detached_ttl_seconds,
            'idle_ttl_seconds': self.idle_ttl_seconds,
            'reaped': reaped,
        }

    def get_session(self, session_id: str, build_id: str, owner_id: str) -> Optional[TerminalSession]:
        with self._lock:
            session = self._sessions.get(session_id)
            if session and session.build_id == build_id and session.owner_id == owner_id:
                return session
            return None

    def kill_session_by_owner(self, session_id: str, owner_id: str) -> bool:
        with self._lock:
            session = self._sessions.get(session_id)
            build_id = session.build_id if (session and session.owner_id == owner_id) else None
        if build_id:
            return self.kill_session(session_id, build_id, owner_id)
        # Reconcile persisted DB record owned by owner_id even if runtime handle already gone.
        try:
            ensure_db_initialized()
            with db_session() as db:
                row = db.execute(
                    'SELECT build_id FROM terminal_sessions WHERE session_id = ? AND owner_id = ?',
                    (session_id, owner_id),
                ).fetchone()
                if row:
                    self._mark_db_session_status(session_id, 'stopped')
                    return True
        except Exception:
            pass
        return False

    def create_or_reattach(
        self,
        *,
        build_id: str,
        owner_id: str,
        workspace: AgentWorkspace,
        requested_session_id: Optional[str] = None,
        cols: int = 120,
        rows: int = 28,
        force_new: bool = False,
    ) -> tuple[TerminalSession, bool, Optional[str]]:
        """Return (session, reattached, expired_notice).

        Atomically serializes per-owner and per-build creation, reconciles expired/dead
        sessions before checking quotas, reuses live detached sessions on same build unless
        force_new=True, and never silently pretends a new shell is an expired one.
        """
        if not self._rate_limiter.allow(f'{owner_id}:{build_id}'):
            raise TerminalQuotaExceededError('Too many terminal session requests. Try again shortly.')

        # Strict lock order: owner_lock -> build_lock (prevents concurrent cross-build quota races)
        with self._owner_lock(owner_id), self._build_lock(build_id):
            self.reconcile_and_reap(owner_id=owner_id, check_e2b=True)
            expired_notice: Optional[str] = None

            if requested_session_id:
                existing = self.get_session(requested_session_id, build_id, owner_id)
                if existing is not None and existing.alive:
                    existing.resize(rows, cols)
                    if existing.runtime.runtime_kind == 'e2b' and existing.runtime.sandbox is not None:
                        try:
                            self.sync.push_workspace(build_id, workspace.root, existing.runtime.sandbox)
                        except Exception:
                            pass
                    self._persist_session(existing)
                    return existing, True, None

                # Check if this session existed in DB prior to restart / sandbox expiry.
                db_row = self._lookup_db_session(requested_session_id, build_id, owner_id)
                if db_row is not None:
                    self._mark_db_session_status(requested_session_id, 'expired')
                    expired_notice = (
                        'Previous terminal session ended after server or sandbox expiry. '
                        'Started a fresh shell in your saved workspace.'
                    )

            # Reuse an existing live detached session in the SAME workspace when not explicitly
            # asking for a brand-new extra tab (prevents refresh / StrictMode / project-switch leaks!).
            if not force_new and not requested_session_id:
                with self._lock:
                    detached_candidates = [
                        s for s in self._sessions.values()
                        if s.owner_id == owner_id
                        and s.build_id == build_id
                        and s.alive
                        and (s._attachment is None or s._attachment.closed)
                    ]
                if detached_candidates:
                    detached_candidates.sort(key=lambda s: s.last_io_at, reverse=True)
                    reused = detached_candidates[0]
                    reused.resize(rows, cols)
                    if reused.runtime.runtime_kind == 'e2b' and reused.runtime.sandbox is not None:
                        try:
                            self.sync.push_workspace(build_id, workspace.root, reused.runtime.sandbox)
                        except Exception:
                            pass
                    self._persist_session(reused)
                    return reused, True, expired_notice

            # Enforce per-user and per-build active session quotas AFTER reconciliation.
            with self._lock:
                user_active = [
                    s for s in self._sessions.values()
                    if s.owner_id == owner_id and s.alive
                ]
                build_active = [s for s in user_active if s.build_id == build_id]
                quota_meta = {
                    'active_count': len(user_active),
                    'max_sessions': MAX_SESSIONS_PER_USER,
                    'build_active_count': len(build_active),
                    'max_build_sessions': MAX_SESSIONS_PER_BUILD,
                    'detached_count': sum(1 for s in user_active if s._attachment is None or s._attachment.closed),
                    'sessions': [
                        s.to_dict(
                            idle_ttl_seconds=self.idle_ttl_seconds,
                            detached_ttl_seconds=self.detached_ttl_seconds,
                        )
                        for s in sorted(user_active, key=lambda item: item.created_at)
                    ],
                }
            if len(build_active) >= MAX_SESSIONS_PER_BUILD:
                raise TerminalQuotaExceededError(
                    f'Maximum active terminal tabs ({MAX_SESSIONS_PER_BUILD}) reached for this workspace ({len(build_active)}/{MAX_SESSIONS_PER_BUILD}).',
                    meta=quota_meta,
                )
            if len(user_active) >= MAX_SESSIONS_PER_USER:
                raise TerminalQuotaExceededError(
                    f'Maximum active terminal sessions ({MAX_SESSIONS_PER_USER}) reached for your account ({len(user_active)}/{MAX_SESSIONS_PER_USER}). Close an unused terminal or clean up detached sessions.',
                    meta=quota_meta,
                )

            runtime = self.get_or_create_build_runtime(
                build_id=build_id,
                owner_id=owner_id,
                workspace=workspace,
                purpose='workspace',
            )
            session_id = f'ts-{secrets.token_hex(12)}'
            revision_hash = compute_workspace_revision(workspace.root)
            cols = max(20, min(400, cols))
            rows = max(5, min(200, rows))

            # Build session shell holder first so PTY callbacks wire cleanly into it.
            session_box: list[TerminalSession] = []
            startup_lock = threading.Lock()
            initial_output = ScrollbackRing(max_bytes=DEFAULT_SCROLLBACK_BYTES)

            def _on_out(text: str) -> None:
                with startup_lock:
                    if not session_box:
                        initial_output.append(text)
                        return
                    session_box[0]._on_output(text)

            def _on_exit(code: Optional[int]) -> None:
                if session_box:
                    sess = session_box[0]
                    sess._on_exit(code)
                    self._persist_session(sess)
                    # Automatically drop exited session handle so dead PTYs never leak quota slots!
                    with self._lock:
                        self._sessions.pop(sess.session_id, None)
                        sess.runtime.terminal_session_ids.discard(sess.session_id)
                        if sess.runtime.can_reap():
                            self._runtimes.pop((sess.owner_id, sess.build_id), None)
                            threading.Thread(target=sess.runtime.destroy, daemon=True).start()

            if runtime.runtime_kind == 'e2b':
                cwd = E2B_WORKSPACE_PATH
                backend: BasePtyBackend = E2BPtyBackend(
                    runtime.sandbox,
                    cwd=cwd,
                    rows=rows,
                    cols=cols,
                    on_output=_on_out,
                    on_exit=_on_exit,
                )
            elif runtime.runtime_kind == 'docker':
                assert runtime.docker_container is not None
                cwd = '/workspace'
                backend = DockerPtyBackend(
                    container_name=runtime.docker_container,
                    cwd=workspace.root,
                    rows=rows,
                    cols=cols,
                    on_output=_on_out,
                    on_exit=_on_exit,
                )
            else:
                cwd = str(workspace.root.resolve())
                if os.name == 'nt':
                    backend = LocalConPtyBackend(
                        cwd=workspace.root.resolve(),
                        rows=rows,
                        cols=cols,
                        on_output=_on_out,
                        on_exit=_on_exit,
                    )
                else:
                    backend = LocalPosixPtyBackend(
                        cwd=workspace.root.resolve(),
                        rows=rows,
                        cols=cols,
                        on_output=_on_out,
                        on_exit=_on_exit,
                    )

            session = TerminalSession(
                session_id=session_id,
                build_id=build_id,
                owner_id=owner_id,
                runtime=runtime,
                backend=backend,
                cwd=cwd,
                revision_hash=revision_hash,
                cols=cols,
                rows=rows,
            )
            with startup_lock:
                session_box.append(session)
                for _, text in initial_output.since(0):
                    session._on_output(text)
            with self._lock:
                self._sessions[session_id] = session
                runtime.terminal_session_ids.add(session_id)
            self._persist_session(session)
            return session, False, expired_notice

    def sync_build_workspace(self, build_id: str, owner_id: str, direction: str = 'both') -> dict[str, Any]:
        """Synchronize files between local workspace and active E2B runtime."""
        workspace = AgentWorkspace(build_id, persist=True)
        rt = self.get_shared_runtime(build_id, owner_id)
        if rt is None or rt.runtime_kind != 'e2b' or rt.sandbox is None:
            return {'runtime': rt.runtime_kind if rt else 'local', 'synced': True, 'revision_hash': compute_workspace_revision(workspace.root)}
        result: dict[str, Any] = {'runtime': 'e2b', 'synced': True}
        if direction in ('pull', 'both'):
            result['pulled'] = self.sync.pull_workspace(build_id, workspace, rt.sandbox)
        if direction in ('push', 'both'):
            result['pushed'] = self.sync.push_workspace(build_id, workspace.root, rt.sandbox)
        result['revision_hash'] = compute_workspace_revision(workspace.root)
        return result

    def notify_local_file_write(self, build_id: str, rel_path: str, content: bytes) -> None:
        """Ordered push of an agent/editor file write to every active E2B runtime for build_id."""
        runtimes = self.get_any_runtime_for_build(build_id)
        for rt in runtimes:
            if rt.runtime_kind == 'e2b' and rt.sandbox is not None:
                try:
                    self.sync.push_single_file(build_id, rel_path, content, rt.sandbox)
                except Exception:
                    logger.debug('Incremental E2B sync skipped for %s/%s.', build_id, rel_path)

    def notify_local_file_delete(self, build_id: str, rel_path: str) -> None:
        runtimes = self.get_any_runtime_for_build(build_id)
        for rt in runtimes:
            if rt.runtime_kind == 'e2b' and rt.sandbox is not None:
                try:
                    self.sync.delete_single_file(build_id, rel_path, rt.sandbox)
                except Exception:
                    pass

    def notify_local_workspace_bulk_sync(self, build_id: str, workspace_root: Path) -> None:
        runtimes = self.get_any_runtime_for_build(build_id)
        for rt in runtimes:
            if rt.runtime_kind == 'e2b' and rt.sandbox is not None:
                try:
                    self.sync.push_workspace(build_id, workspace_root, rt.sandbox)
                except Exception:
                    logger.debug('Bulk E2B sync skipped for %s.', build_id)

    def kill_session(
        self,
        session_id: str,
        build_id: str,
        owner_id: str,
        *,
        final_status: str = 'stopped',
    ) -> bool:
        with self._owner_lock(owner_id), self._build_lock(build_id):
            session = self.get_session(session_id, build_id, owner_id)
            if session is None:
                db_row = self._lookup_db_session(session_id, build_id, owner_id)
                if db_row:
                    self._mark_db_session_status(session_id, final_status)
                    return True
                return False

            # Flush E2B edits back to local workspace before tearing down
            if session.runtime.runtime_kind == 'e2b' and session.runtime.sandbox is not None:
                try:
                    ws = AgentWorkspace(build_id, persist=True)
                    self.sync.pull_workspace(build_id, ws, session.runtime.sandbox)
                except Exception:
                    logger.debug('Flush before kill failed for session %s.', session_id)

            session.kill(final_status=final_status)
            self._persist_session(session)
            with self._lock:
                self._sessions.pop(session_id, None)
                session.runtime.terminal_session_ids.discard(session_id)
                if session.runtime.can_reap():
                    self._runtimes.pop((owner_id, build_id), None)
                    session.runtime.destroy()
            return True

    def close_user_sessions(self, owner_id: str) -> int:
        with self._lock:
            targets = [
                (s.session_id, s.build_id)
                for s in self._sessions.values()
                if s.owner_id == owner_id
            ]
        count = 0
        for sid, bid in targets:
            if self.kill_session(sid, bid, owner_id):
                count += 1
        return count

    def release_preview_lease(self, build_id: str, owner_id: Optional[str] = None) -> None:
        """Mark preview stopped on shared runtime; destroy runtime only if no terminals remain."""
        with self._lock:
            keys = [
                k for k in self._runtimes
                if k[1] == build_id and (owner_id is None or k[0] == owner_id)
            ]
        for key in keys:
            with self._build_lock(build_id):
                with self._lock:
                    rt = self._runtimes.get(key)
                    if rt is None:
                        continue
                    rt.preview_active = False
                    if rt.can_reap():
                        self._runtimes.pop(key, None)
                        rt.destroy()

    def _reap_loop(self) -> None:
        while not self._stop_reaper.wait(30.0):
            try:
                self.reap_expired_sessions()
                # One renewal per shared sandbox, never one network request per keystroke.
                with self._lock:
                    active = {id(s.runtime): s.runtime for s in self._sessions.values()
                              if s.alive and s._attachment and not s._attachment.closed}
                    active.update({id(rt): rt for rt in self._runtimes.values()
                                   if rt.preview_active and time.monotonic() - rt.last_activity_at < 90})
                for rt in active.values():
                    if rt.runtime_kind == 'e2b' and time.monotonic() - rt.last_renewal > 300:
                        rt.renew_e2b_lease()
            except Exception:
                logger.debug('Terminal reaper cycle error.', exc_info=True)

    def reconcile_and_reap(
        self,
        owner_id: Optional[str] = None,
        *,
        close_detached: bool = False,
        check_e2b: bool = False,
    ) -> dict[str, int]:
        """Reconcile in-memory PTYs, detached TTLs, idle timeouts, orphaned runtimes, and DB rows."""
        now = time.monotonic()
        targets: list[tuple[str, str, str, str]] = []  # (sid, build_id, owner_id, final_status)
        e2b_probes: list[TerminalSession] = []

        with self._lock:
            for sid, sess in list(self._sessions.items()):
                if owner_id is not None and sess.owner_id != owner_id:
                    continue
                is_detached = sess._attachment is None or sess._attachment.closed
                if not sess.alive:
                    targets.append((sid, sess.build_id, sess.owner_id, 'stopped'))
                elif close_detached and is_detached:
                    targets.append((sid, sess.build_id, sess.owner_id, 'stopped'))
                elif (
                    sess.detached_at is not None
                    and (now - sess.detached_at) >= self.detached_ttl_seconds
                ):
                    targets.append((sid, sess.build_id, sess.owner_id, 'expired'))
                elif (
                    is_detached
                    and (now - sess.last_io_at) >= self.idle_ttl_seconds
                ):
                    targets.append((sid, sess.build_id, sess.owner_id, 'expired'))
                elif (
                    check_e2b
                    and is_detached
                    and sess.runtime.runtime_kind == 'e2b'
                    and sess.detached_at is not None
                    and (now - sess.detached_at) >= 90.0
                ):
                    e2b_probes.append(sess)

        # Verify detached E2B sandboxes outside the global lock so dead VMs are immediately released.
        for sess in e2b_probes:
            if not sess.runtime.renew_e2b_lease():
                targets.append((sess.session_id, sess.build_id, sess.owner_id, 'expired'))

        reaped_sessions = 0
        seen: set[str] = set()
        for sid, bid, oid, final_status in targets:
            if sid in seen:
                continue
            seen.add(sid)
            if self.kill_session(sid, bid, oid, final_status=final_status):
                reaped_sessions += 1

        # Reap orphaned SharedBuildRuntimes that have zero live terminals AND no active preview.
        orphaned_runtimes: list[tuple[tuple[str, str], SharedBuildRuntime]] = []
        with self._lock:
            for key, rt in list(self._runtimes.items()):
                if owner_id is not None and key[0] != owner_id:
                    continue
                # Prune any dead session IDs still referenced by the runtime
                rt.terminal_session_ids = {
                    sid for sid in rt.terminal_session_ids
                    if sid in self._sessions and self._sessions[sid].alive
                }
                if rt.can_reap():
                    orphaned_runtimes.append((key, rt))
                    self._runtimes.pop(key, None)
        for _, rt in orphaned_runtimes:
            try:
                rt.destroy()
            except Exception:
                pass

        reconciled_db = self._reconcile_db_rows(owner_id=owner_id)
        return {
            'sessions_reaped': reaped_sessions,
            'runtimes_released': len(orphaned_runtimes),
            'db_reconciled': reconciled_db,
        }

    def reap_expired_sessions(self) -> int:
        res = self.reconcile_and_reap(owner_id=None, close_detached=False, check_e2b=False)
        return int(res['sessions_reaped'])

    def shutdown_all(self) -> None:
        self._stop_reaper.set()
        with self._lock:
            all_sessions = [(s.session_id, s.build_id, s.owner_id) for s in self._sessions.values()]
        for sid, bid, oid in all_sessions:
            try:
                self.kill_session(sid, bid, oid)
            except Exception:
                pass
        with self._lock:
            remaining = list(self._runtimes.values())
            self._runtimes.clear()
        for rt in remaining:
            try:
                rt.destroy()
            except Exception:
                pass


terminal_manager = TerminalSessionManager()


# --------------------------------------------------------------------------- #
# Atomic Single-Use Ticket Verification & WebSocket Handler
# --------------------------------------------------------------------------- #

def verify_and_consume_terminal_ticket(
    ticket: str,
    build_id: str,
    client_id: Optional[str] = None,
) -> tuple[Optional[str], Optional[int], Optional[str]]:
    """Atomically verify & consume a single-use terminal ticket.

    Returns (owner_id, close_code, close_reason). owner_id is None on failure.
    """
    auth_required = os.getenv('AUTH_REQUIRED', 'false').strip().lower() in ('1', 'true', 'yes')
    if not auth_required and not _is_production():
        # In unauthenticated local dev, optionally validate ticket if supplied, otherwise scope
        # cleanly to per-browser client_id so separate local tabs do not exhaust one shared quota.
        if not ticket:
            return resolve_local_owner_id(None, client_id), None, None

    if not ticket:
        return None, 4401, 'Terminal access ticket required.'
    try:
        token_payload = decode_terminal_token(ticket, build_id)
    except Exception:
        return None, 4401, 'Invalid or expired terminal ticket.'

    user_id = token_payload.get('sub')
    auth_session_id = token_payload.get('sid')
    ticket_id = token_payload.get('jti')
    if not isinstance(user_id, str) or not isinstance(auth_session_id, str) or not isinstance(ticket_id, str):
        return None, 4403, 'Build access denied.'

    ensure_db_initialized()
    db = get_connection()
    try:
        ts = now_iso()
        ticket_row = db.execute(
            """
            SELECT used_at, expires_at FROM terminal_tickets
            WHERE id = ? AND build_id = ? AND user_id = ? AND session_id = ?
            """,
            (ticket_id, build_id, user_id, auth_session_id),
        ).fetchone()
        if not ticket_row or ticket_row['used_at'] is not None or ticket_row['expires_at'] <= ts:
            return None, 4401, 'Terminal ticket has already been used or expired.'
        user_row = db.execute(
            """
            SELECT u.id FROM users u
            JOIN auth_sessions s ON s.user_id = u.id
            WHERE u.id = ? AND s.id = ? AND s.revoked_at IS NULL
              AND s.expires_at > ?
            """,
            (user_id, auth_session_id, ts),
        ).fetchone()
        build = get_agent_build(db, build_id)
        if not user_row or not build:
            return None, 4403, 'Build access denied or session revoked.'
        if token_payload.get('role') != 'admin' and not agent_build_access_allowed(db, build, user_id):
            return None, 4403, 'You do not have access to this build.'

        consumed = db.execute(
            """
            UPDATE terminal_tickets SET used_at = ?
            WHERE id = ? AND build_id = ? AND user_id = ? AND session_id = ?
              AND used_at IS NULL AND expires_at > ?
            """,
            (ts, ticket_id, build_id, user_id, auth_session_id, ts),
        )
        if consumed.rowcount != 1:
            return None, 4401, 'Terminal ticket has already been used or expired.'
        db.commit()
        return user_id, None, None
    finally:
        db.close()


def _format_startup_banner(
    session: TerminalSession,
    workspace: AgentWorkspace,
    reattached: bool,
    expired_notice: Optional[str],
) -> str:
    plan = detect_workspace_launch_plan(workspace.root)
    lines: list[str] = []
    if expired_notice:
        lines.append(f'\x1b[33m[{expired_notice}]\x1b[0m')
    mode_tag = f'{session.backend.runtime_kind} · {session.session_id[:11]}'
    if reattached:
        lines.append(f'\x1b[36m[Reattached to live shell ({mode_tag}) — cwd & processes preserved]\x1b[0m')
    else:
        lines.append(f'\x1b[36mBriefMind Interactive Terminal ({mode_tag}) — {session.build_id}\x1b[0m')
        lines.append(f'\x1b[90mProject root: {session.cwd} (revision {plan.revision_hash})\x1b[0m')
        if plan.selected:
            lines.append(f'\x1b[90mDetected app: {plan.selected.label} — {plan.selected.description}\x1b[0m')
    return '\r\n'.join(lines) + '\r\n'


async def handle_terminal_websocket(websocket: Any, build_id: str) -> None:
    """Authenticated, Origin-checked, persistent PTY WebSocket endpoint.

    Supports both:
    - Versioned JSON protocol (`?protocol=v2`) with first-message ticket auth,
      monotonic replay cursors, resize, ping/pong heartbeat, sync, and kill.
    - Legacy raw stream mode (default when `protocol` omitted) for compatibility.
    """
    origin = websocket.headers.get('origin')
    if not is_origin_allowed(origin):
        await websocket.close(code=4403, reason='WebSocket origin is not allowed.')
        return

    protocol_param = (websocket.query_params.get('protocol') or '').strip().lower()
    is_v2 = protocol_param in ('v2', '2', 'json')
    query_ticket = websocket.query_params.get('ticket') or ''
    requested_session_id = (websocket.query_params.get('session_id') or '').strip() or None
    client_id = (websocket.query_params.get('client_id') or websocket.headers.get('x-briefmind-client-id') or '').strip() or None
    force_new = (websocket.query_params.get('force_new') or '').strip().lower() in ('1', 'true', 'yes')
    last_seq = 0
    try:
        last_seq = max(0, int(websocket.query_params.get('last_seq') or '0'))
    except ValueError:
        last_seq = 0
    cols = 120
    rows = 28

    owner_id: Optional[str] = None
    if not is_v2:
        # Legacy mode authenticates prior to accept using query ticket.
        owner_id, close_code, close_reason = verify_and_consume_terminal_ticket(query_ticket, build_id, client_id=client_id)
        if owner_id is None:
            await websocket.close(code=close_code or 4401, reason=close_reason or 'Unauthorized')
            return
        await websocket.accept()
    else:
        # Versioned v2 mode accepts WS and enforces first-message auth within short deadline
        # so tickets do not have to travel in URLs (while still permitting legacy query fallback).
        await websocket.accept()
        if query_ticket:
            owner_id, close_code, close_reason = verify_and_consume_terminal_ticket(query_ticket, build_id, client_id=client_id)
            if owner_id is None:
                await websocket.send_json({'type': 'error', 'code': close_code or 4401, 'message': close_reason or 'Unauthorized'})
                await websocket.close(code=close_code or 4401, reason=close_reason or 'Unauthorized')
                return
        else:
            try:
                raw_auth = await asyncio.wait_for(websocket.receive_text(), timeout=WS_AUTH_DEADLINE_SECONDS)
            except asyncio.TimeoutError:
                await websocket.send_json({'type': 'error', 'code': 4401, 'message': 'Authentication timed out.'})
                await websocket.close(code=4401, reason='Authentication timed out.')
                return
            except WebSocketDisconnect:
                return
            if len(raw_auth.encode('utf-8', errors='ignore')) > WS_MAX_FRAME_BYTES:
                await websocket.close(code=1009, reason='Auth payload too large.')
                return
            try:
                auth_msg = json.loads(raw_auth)
            except json.JSONDecodeError:
                await websocket.send_json({'type': 'error', 'code': 4401, 'message': 'First frame must be JSON auth.'})
                await websocket.close(code=4401, reason='Invalid auth frame.')
                return
            if not isinstance(auth_msg, dict) or auth_msg.get('type') != 'auth':
                await websocket.send_json({'type': 'error', 'code': 4401, 'message': 'First frame must be type="auth".'})
                await websocket.close(code=4401, reason='Auth frame required.')
                return

            ticket = str(auth_msg.get('ticket') or '')
            if auth_msg.get('session_id'):
                requested_session_id = str(auth_msg['session_id']).strip() or None
            if auth_msg.get('client_id'):
                client_id = str(auth_msg['client_id']).strip() or client_id
            if auth_msg.get('force_new') is not None:
                force_new = bool(auth_msg.get('force_new'))
            try:
                last_seq = max(0, int(auth_msg.get('last_seq', last_seq) or 0))
            except (TypeError, ValueError):
                last_seq = 0
            try:
                cols = max(20, min(400, int(auth_msg.get('cols', cols) or cols)))
                rows = max(5, min(200, int(auth_msg.get('rows', rows) or rows)))
            except (TypeError, ValueError):
                pass

            owner_id, close_code, close_reason = verify_and_consume_terminal_ticket(ticket, build_id, client_id=client_id)
            if owner_id is None:
                await websocket.send_json({'type': 'error', 'code': close_code or 4401, 'message': close_reason or 'Unauthorized'})
                await websocket.close(code=close_code or 4401, reason=close_reason or 'Unauthorized')
                return

    workspace = AgentWorkspace(build_id, persist=True)
    try:
        session, reattached, expired_notice = await asyncio.to_thread(
            terminal_manager.create_or_reattach,
            build_id=build_id,
            owner_id=owner_id,
            workspace=workspace,
            requested_session_id=requested_session_id,
            cols=cols,
            rows=rows,
            force_new=force_new,
        )
    except TerminalRuntimeUnavailableError as exc:
        msg = str(exc)
        if is_v2:
            await websocket.send_json({'type': 'error', 'code': 1008, 'message': msg})
        else:
            await websocket.send_text(f'\x1b[33m[Runtime Isolation Blocker]\x1b[0m\r\n{msg}\r\n')
        await websocket.close(code=1008, reason=msg[:120])
        return
    except TerminalQuotaExceededError as exc:
        msg = str(exc)
        if is_v2:
            await websocket.send_json({
                'type': 'error',
                'code': 4429,
                'message': msg,
                **(exc.meta or {}),
            })
        else:
            await websocket.send_text(f'\x1b[31m{msg}\x1b[0m\r\n')
        await websocket.close(code=4429, reason=msg[:120])
        return
    except Exception as exc:
        logger.exception('Unable to initialize terminal session for build %s.', build_id)
        msg = f'Unable to start terminal runtime: {exc}'
        if is_v2:
            await websocket.send_json({'type': 'error', 'code': 1011, 'message': msg})
        else:
            await websocket.send_text(f'\x1b[31m{msg}\x1b[0m\r\n')
        await websocket.close(code=1011, reason=msg[:120])
        return

    loop = asyncio.get_running_loop()
    attachment = session.attach(loop, protocol_version=2 if is_v2 else 1)

    try:
        banner = _format_startup_banner(session, workspace, reattached, expired_notice)
        if is_v2:
            if expired_notice:
                await websocket.send_json({
                    'type': 'expired',
                    'previous_session_id': requested_session_id,
                    'message': expired_notice,
                })
            owner_summary = terminal_manager.list_owner_sessions(owner_id)
            await websocket.send_json({
                'type': 'ready',
                'session_id': session.session_id,
                'reattached': reattached,
                'runtime_kind': session.backend.runtime_kind,
                'sandbox_id': session.runtime.sandbox_id,
                'pid': session.backend.pid,
                'cwd': session.cwd,
                'revision_hash': session.revision_hash,
                'seq': session.scrollback.last_seq,
                'active_count': owner_summary['active_count'],
                'max_sessions': owner_summary['max_sessions'],
                'banner': banner,
            })
            missed = session.scrollback.since(last_seq if reattached else 0)
            if missed:
                await websocket.send_json({
                    'type': 'replay',
                    'chunks': [{'seq': seq, 'data': txt} for seq, txt in missed],
                })
        else:
            await websocket.send_text(banner)
            if reattached:
                for _, txt in session.scrollback.since(last_seq):
                    await websocket.send_text(txt)

        receive_task = asyncio.create_task(websocket.receive_text())
        output_task = asyncio.create_task(attachment.queue.get())

        try:
            while True:
                done, _ = await asyncio.wait(
                    {receive_task, output_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )

                if output_task in done:
                    frame = output_task.result()
                    if frame is None:
                        break
                    ftype = frame.get('type')
                    if ftype == 'superseded':
                        if is_v2:
                            await websocket.send_json(frame)
                        await websocket.close(code=4000, reason=frame.get('reason', 'Superseded'))
                        break
                    if is_v2:
                        await websocket.send_json(frame)
                    elif ftype == 'output':
                        await websocket.send_text(frame['data'])
                    elif ftype == 'exit':
                        await websocket.send_text(f"\r\n\x1b[90m[Process exited ({frame.get('code')})]\x1b[0m\r\n")
                        break
                    if ftype == 'exit':
                        break
                    output_task = asyncio.create_task(attachment.queue.get())

                if receive_task in done:
                    raw = receive_task.result()
                    if len(raw.encode('utf-8', errors='ignore')) > WS_MAX_FRAME_BYTES:
                        if is_v2:
                            await websocket.send_json({'type': 'error', 'message': 'Input frame exceeds maximum size.'})
                        receive_task = asyncio.create_task(websocket.receive_text())
                        continue

                    if is_v2:
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            # Never misinterpret non-JSON text; reject malformed v2 control frame.
                            await websocket.send_json({'type': 'error', 'message': 'Malformed JSON frame.'})
                            receive_task = asyncio.create_task(websocket.receive_text())
                            continue
                        if not isinstance(msg, dict):
                            receive_task = asyncio.create_task(websocket.receive_text())
                            continue
                        mtype = msg.get('type')
                        if mtype == 'input':
                            data_str = msg.get('data')
                            if isinstance(data_str, str) and data_str:
                                await asyncio.to_thread(session.write, data_str.encode('utf-8'))
                        elif mtype == 'resize':
                            try:
                                r_cols = int(msg.get('cols', session.cols))
                                r_rows = int(msg.get('rows', session.rows))
                                await asyncio.to_thread(session.resize, r_rows, r_cols)
                            except (TypeError, ValueError):
                                pass
                        elif mtype == 'ping':
                            session.runtime.touch()
                            await websocket.send_json({'type': 'pong', 'ts': msg.get('ts')})
                        elif mtype == 'sync':
                            sync_res = await asyncio.to_thread(
                                terminal_manager.sync_build_workspace,
                                build_id,
                                owner_id,
                                'both',
                            )
                            await websocket.send_json({'type': 'synced', **sync_res})
                        elif mtype == 'signal':
                            sig_name = str(msg.get('signal') or 'SIGINT')
                            await asyncio.to_thread(session.backend.send_signal, sig_name)
                        elif mtype == 'kill':
                            await asyncio.to_thread(terminal_manager.kill_session, session.session_id, build_id, owner_id)
                            await websocket.send_json({'type': 'exit', 'code': 0, 'killed': True})
                            break
                    else:
                        # Legacy raw stream mode: pass pasted JSON verbatim to stdin!
                        await asyncio.to_thread(session.write, raw.encode('utf-8'))

                    receive_task = asyncio.create_task(websocket.receive_text())
        finally:
            for t in (receive_task, output_task):
                if not t.done():
                    t.cancel()
    except WebSocketDisconnect:
        # Normal disconnect: detach cleanly WITHOUT killing the persistent PTY!
        pass
    except Exception as exc:
        logger.debug('Terminal WebSocket attachment ended for %s: %s', session.session_id, exc)
    finally:
        session.detach(attachment)
        terminal_manager._persist_session(session)
