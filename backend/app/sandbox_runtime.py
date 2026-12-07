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
        workspace = AgentWorkspace(build_id)
        with self._lock:
            existing = self._procs.get(build_id)
            if existing and existing.running:
                return existing.status_dict()

            port = _find_free_port()
            cmd, mode = _detect_preview_command(workspace.root, port)
            env = build_safe_subprocess_env({'PORT': str(port), 'BROWSER': 'none'})

            # Install node dependencies automatically if package.json exists without node_modules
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
            self._procs[build_id] = managed
            t = threading.Thread(target=self._pump_logs, args=(managed,), daemon=True)
            t.start()

        # Brief readiness poll (up to 4s) so iframe loads cleanly
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and managed.running:
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.15)

        return managed.status_dict()

    def stop(self, build_id: str) -> dict[str, Any]:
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
        self.stop(build_id)
        return self.start(build_id)


supervisor = SandboxProcessSupervisor()


# --------------------------------------------------------------------------- #
# Interactive Terminal Session (PTY on Linux/Docker, Subprocess on Windows)
# --------------------------------------------------------------------------- #

async def run_terminal_websocket(websocket, build_id: str) -> None:
    """Bidirectional WebSocket terminal scoped strictly to the build workspace."""
    workspace = AgentWorkspace(build_id)
    env = build_safe_subprocess_env({'TERM': 'xterm-256color'})
    await websocket.accept()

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
                            )
                            assert running_proc.stdout is not None

                            def _read_chunk(stream):
                                return stream.read(1024)

                            while True:
                                data = await loop.run_in_executor(None, _read_chunk, running_proc.stdout)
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
