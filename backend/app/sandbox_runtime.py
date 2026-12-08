"""Sandbox Process Supervisor, Interactive Terminal (PTY on Linux / Subprocess on Windows),
and Live Application Preview Proxy for generated BriefMind builds.
"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Optional

from .agent_orchestrator import build_safe_subprocess_env
from .coding_agent import AgentWorkspace
from .repository import now_iso


def _allow_unsafe_local_dev_runtime() -> bool:
    return os.getenv('ALLOW_UNSAFE_LOCAL_DEV_RUNTIME', 'false').strip().lower() in ('1', 'true', 'yes')


def _docker_daemon_ready() -> bool:
    if not shutil.which('docker'):
        return False
    try:
        res = subprocess.run(
            ['docker', 'info', '--format', '{{.ServerVersion}}'],
            capture_output=True,
            text=True,
            timeout=4,
        )
        return res.returncode == 0
    except Exception:
        return False


def runtime_isolation_status() -> dict[str, Any]:
    docker_ok = _docker_daemon_ready()
    local_opt_in = _allow_unsafe_local_dev_runtime()
    mode = 'docker_sandbox' if docker_ok else ('local_dev_opt_in' if local_opt_in else 'disabled')
    return {
        'mode': mode,
        'isolated': docker_ok,
        'docker_ready': docker_ok,
        'unsafe_local_dev_enabled': local_opt_in,
        'terminal_available': docker_ok or local_opt_in,
        'preview_available': docker_ok or local_opt_in,
    }


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return int(sock.getsockname()[1])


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
        except Exception:
            pass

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
    process: subprocess.Popen[str]
    started_at: str = field(default_factory=now_iso)
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=250))

    @property
    def running(self) -> bool:
        return self.process.poll() is None

    def status_dict(self) -> dict[str, Any]:
        return {
            'build_id': self.build_id,
            'running': self.running,
            'pid': self.process.pid if self.running else None,
            'exit_code': self.process.poll(),
            'port': self.port,
            'mode': self.mode,
            'preview_url': f'/api/agent/builds/{self.build_id}/preview/',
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
        stream = managed.process.stdout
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

    def start(self, build_id: str) -> dict[str, Any]:
        with self._build_lock(build_id):
            iso = runtime_isolation_status()
            if not iso['preview_available']:
                raise RuntimeError(
                    'Isolated preview runtime is unavailable: Docker daemon is not running and '
                    'ALLOW_UNSAFE_LOCAL_DEV_RUNTIME is disabled. Start Docker Desktop or explicitly opt in for local development.'
                )
            workspace = AgentWorkspace(build_id)
            with self._lock:
                existing = self._procs.get(build_id)
                if existing and existing.running:
                    return existing.status_dict()

            port = _find_free_port()
            cmd, mode = _detect_preview_command(workspace.root, port)
            env = build_safe_subprocess_env({'PORT': str(port), 'BROWSER': 'none'})

            if mode.startswith('vite') and not (workspace.root / 'node_modules').exists():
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
            )
            with self._lock:
                self._procs[build_id] = managed
            t = threading.Thread(target=self._pump_logs, args=(managed,), daemon=True)
            t.start()

            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline and managed.running:
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.15)

            return managed.status_dict()

    def stop(self, build_id: str) -> dict[str, Any]:
        with self._build_lock(build_id):
            with self._lock:
                managed = self._procs.get(build_id)
            if managed and managed.running:
                managed.process.terminate()
                try:
                    managed.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    managed.process.kill()
            return self.status(build_id)

    def restart(self, build_id: str) -> dict[str, Any]:
        with self._build_lock(build_id):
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
    if auth_required:
        token = websocket.query_params.get('token') or ''
        auth_header = websocket.headers.get('authorization') or ''
        if not token and auth_header.lower().startswith('bearer '):
            token = auth_header.split(' ', 1)[1].strip()
        if not token:
            await websocket.close(code=4401, reason='Authentication token required.')
            return
        try:
            from .security import decode_token

            decode_token(token, expected_type='access')
        except Exception:
            await websocket.close(code=4401, reason='Invalid or expired token.')
            return

    workspace = AgentWorkspace(build_id)
    env = build_safe_subprocess_env({'TERM': 'xterm-256color'})
    await websocket.accept()

    iso = runtime_isolation_status()
    if not iso['terminal_available']:
        await websocket.send_text(
            '\x1b[33m[Runtime Isolation Blocker]\x1b[0m\r\n'
            'Interactive terminal execution is disabled because no hardened Docker sandbox daemon is running.\r\n'
            'BriefMind refuses to fall back silently to an unrestricted host shell.\r\n'
            'Start Docker Desktop (recommended) or explicitly set ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=true in backend/.env for local-only development.\r\n'
        )
        await websocket.close(code=1008)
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
