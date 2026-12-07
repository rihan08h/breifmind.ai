"""Hardened Docker execution sandbox for Phase C dependency install, build, and tests."""
from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class SandboxResult:
    command: str
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: float
    timed_out: bool = False
    sandbox_available: bool = True

    @property
    def ok(self) -> bool:
        return self.sandbox_available and not self.timed_out and self.exit_code == 0


def docker_available() -> bool:
    if not shutil.which('docker'):
        return False
    try:
        res = subprocess.run(
            ['docker', 'info', '--format', '{{.ServerVersion}}'],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return res.returncode == 0
    except Exception:
        return False


def run_in_sandbox(
    *,
    workspace_dir: Path,
    image: str,
    command: str,
    allow_network: bool = False,
    timeout_seconds: int = 120,
    memory_limit: str = '1g',
    cpu_limit: str = '1.0',
    pids_limit: int = 128,
) -> SandboxResult:
    """Execute a shell command inside a hardened, isolated Docker container."""
    if not shutil.which('docker'):
        return SandboxResult(
            command=command,
            exit_code=-1,
            stdout='',
            stderr='Docker CLI is not installed on this host.',
            duration_ms=0.0,
            sandbox_available=False,
        )

    docker_cmd = [
        'docker', 'run', '--rm',
        '--cap-drop=ALL',
        '--security-opt=no-new-privileges:true',
        f'--memory={memory_limit}',
        f'--cpus={cpu_limit}',
        f'--pids-limit={pids_limit}',
        '--workdir=/workspace',
        '-v', f'{workspace_dir.resolve()}:/workspace:rw',
    ]
    if not allow_network:
        docker_cmd.append('--network=none')

    docker_cmd.extend([image, 'sh', '-lc', command])

    started = time.perf_counter()
    try:
        proc = subprocess.run(
            docker_cmd,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
        return SandboxResult(
            command=command,
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
    except subprocess.TimeoutExpired as exc:
        return SandboxResult(
            command=command,
            exit_code=-1,
            stdout=(exc.stdout or '') if isinstance(exc.stdout, str) else '',
            stderr=f'Command timed out after {timeout_seconds}s.',
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            timed_out=True,
        )
    except Exception as exc:  # noqa: BLE001
        return SandboxResult(
            command=command,
            exit_code=-1,
            stdout='',
            stderr=str(exc),
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            sandbox_available=False,
        )
