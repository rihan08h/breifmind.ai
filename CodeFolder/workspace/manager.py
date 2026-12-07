"""Isolated per-build workspace manager with path traversal & secret-file guards."""
from __future__ import annotations

import re
import shutil
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

_BUILD_ID_RE = re.compile(r'^[a-zA-Z0-9_-]{1,80}$')
_BLOCKED_PARTS = {'.git', 'node_modules', '__pycache__', '.venv', 'venv'}
_RESERVED_WINDOWS_NAMES = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
}
MAX_FILE_BYTES = 512 * 1024


class WorkspaceError(RuntimeError):
    """Raised when a workspace file operation violates isolation boundaries."""


def new_build_id() -> str:
    return f'build-{uuid4().hex[:16]}'


class IsolatedWorkspace:
    def __init__(self, build_id: str, base_dir: Path):
        if not _BUILD_ID_RE.fullmatch(build_id):
            raise WorkspaceError('Invalid build ID.')
        self.build_id = build_id
        self.base_dir = base_dir.resolve()
        self.root = (self.base_dir / build_id).resolve()
        try:
            self.root.relative_to(self.base_dir)
        except ValueError as exc:
            raise WorkspaceError('Workspace escapes base directory.') from exc
        self.root.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, rel_path: str) -> Path:
        if not rel_path or '\\' in rel_path or ':' in rel_path or len(rel_path) > 240:
            raise WorkspaceError(f'Unsafe relative path: {rel_path!r}')
        posix = PurePosixPath(rel_path)
        if posix.is_absolute() or any(
            part in ('', '.', '..')
            or part in _BLOCKED_PARTS
            or part.endswith(('.', ' '))
            or any(ch in part for ch in '<>:"|?*')
            or part.split('.')[0].upper() in _RESERVED_WINDOWS_NAMES
            for part in posix.parts
        ):
            raise WorkspaceError(f'Disallowed path segment in: {rel_path!r}')
        if posix.name.lower() == '.env' or posix.name.lower().startswith('.env.'):
            raise WorkspaceError('Writing .env or secret files into generated builds is blocked.')

        target = (self.root / Path(*posix.parts)).resolve()
        try:
            target.relative_to(self.root)
        except ValueError as exc:
            raise WorkspaceError('Path escapes isolated build workspace.') from exc
        return target

    def write_file(self, rel_path: str, content: str) -> dict[str, Any]:
        encoded = content.encode('utf-8')
        if len(encoded) > MAX_FILE_BYTES:
            raise WorkspaceError(f'File exceeds {MAX_FILE_BYTES} byte limit.')
        target = self._safe_path(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(encoded)
        return {'path': rel_path, 'bytes': len(encoded)}

    def read_file(self, rel_path: str) -> str:
        target = self._safe_path(rel_path)
        if not target.is_file():
            raise WorkspaceError(f'File not found: {rel_path}')
        return target.read_text(encoding='utf-8', errors='replace')

    def list_files(self) -> list[str]:
        result: list[str] = []
        for path in sorted(self.root.rglob('*')):
            if not path.is_file():
                continue
            rel = path.relative_to(self.root)
            if any(part in _BLOCKED_PARTS for part in rel.parts):
                continue
            result.append(rel.as_posix())
        return result

    def delete(self) -> None:
        if self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)
