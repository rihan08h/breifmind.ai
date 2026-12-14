from __future__ import annotations

import asyncio
import base64
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv

from .agent_orchestrator import (
    BACKEND_ROOT,
    MAX_HISTORY_MESSAGES,
    MAX_MESSAGE_LENGTH,
    build_safe_subprocess_env,
    format_history,
    run_langgraph_direct_agent,
)
from .file_events import notify
from .gemini_client import AIServiceError

# Keep generated projects outside `backend/` so `uvicorn --reload` inside `backend/`
# never restarts the FastAPI server mid-request when the coding agent writes `.py`/`.js` files.
PROJECTS_ROOT = Path(__file__).resolve().parents[2] / 'generated_projects'
load_dotenv(BACKEND_ROOT / '.env', override=False)

MAX_FILES = 120
MAX_FILE_BYTES = 200_000
MAX_PROJECT_BYTES = 2_000_000

SYSTEM_INSTRUCTION = """\
You are BriefMind Code Builder, an agentic software engineer integrated into BriefMind AI.
Build and modify complete, runnable web applications from the user's requests and verified BriefMind project briefs.

You have access to:
1. Code Workspace tools (`list_project_files`, `read_project_file`, `write_project_file`, `delete_project_file`, `search_project_files`) scoped to this generated project. Publish each complete file immediately using write_project_file. Start with the entry page when scaffolding. After that, group up to four small related configuration files with write_multiple_project_files.
2. BriefMind Intelligence MCP tools (`list_briefmind_projects`, `get_project_context`, `get_brief_sections`, `search_project_knowledge`) to read verified requirements, user roles, workflows, data entities, and 12-section Engineering Briefs.

WORKFLOW RULES:
- When a BriefMind project ID is linked or referenced and approved context is absent, inspect it with `get_project_context` and `get_brief_sections` FIRST so your implementation faithfully satisfies every confirmed requirement, workflow, role, data entity, and acceptance criterion.
- Use the workspace file tools to inspect and create/update project files; never claim a file was created unless a tool confirms it.
- Prefer clean, modular, visually polished, fast-booting web applications (modern HTML/CSS/JS, Vite + React, or lightweight pure-JS Node/Express) with complete end-to-end interactive flows, realistic seed data, and zero stubbed buttons or TODOs.
- NEVER use native C++ npm packages like `sqlite3`, `better-sqlite3`, or `bcrypt` (use localStorage, in-memory/JSON storage, or Node built-in `crypto`/`bcryptjs`), NEVER put `"install": "npm install"` in `package.json`, and NEVER `require()` a `.sql` file.
- If building a Node/Express server, always bind `process.env.PORT || 3000` on `0.0.0.0`, and create every view template and asset referenced by your routes/HTML.
- If building a Vite application, always set `server: { host: '0.0.0.0', allowedHosts: true }` in `vite.config.js` so isolated cloud previews never return HTTP 403.
- When a request is actionable (build, complete, implement, add, update, fix, full-stack), IMMEDIATELY write complete, runnable source files into the workspace using `write_project_file` / `write_multiple_project_files`. NEVER reply with pasted code blocks in chat or a "What would you like to build next?" menu instead of writing actual workspace files. Ask a concise question only when a missing decision prevents safe implementation.
- Work only inside the provided project workspace. Never create secrets, `.env` files, or API keys in source files, access data outside the workspace, or claim to have run commands or tests.
- Finish with a concise summary listing the generated files and how they map to the requirements.
"""

_PROJECT_ID_RE = re.compile(r'^[a-zA-Z0-9_-]{1,80}$')
_BLOCKED_PARTS = {'.git', '.venv', 'node_modules', '__pycache__'}
_WINDOWS_RESERVED_NAMES = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{number}' for number in range(1, 10)),
    *(f'LPT{number}' for number in range(1, 10)),
}


class CodeAgentError(RuntimeError):
    """Raised when the coding agent cannot safely complete a request."""

    def __init__(self, message: str, *, status_code: int = 500):
        super().__init__(message)
        self.status_code = status_code


def new_project_id() -> str:
    return f'build-{uuid4().hex[:16]}'


def _project_root(project_id: str) -> Path:
    if not _PROJECT_ID_RE.fullmatch(project_id):
        raise CodeAgentError('Invalid generated project ID.')

    root = PROJECTS_ROOT.resolve()
    project_dir = (root / project_id).resolve()
    try:
        project_dir.relative_to(root)
    except ValueError as exc:
        raise CodeAgentError('Project path is outside the generated-project area.') from exc

    project_dir.mkdir(parents=True, exist_ok=True)
    return project_dir


class AgentWorkspace:
    """File tools scoped to one generated project directory."""

    def __init__(
        self,
        project_id: str,
        linked_project_id: str | None = None,
        *,
        persist: bool = False,
    ):
        self.project_id = project_id
        self.linked_project_id = linked_project_id
        self.approved_context_supplied = False
        self.persist = persist
        self.root = _project_root(project_id)
        if self.persist:
            from .database import ensure_db_initialized

            ensure_db_initialized()
            self._restore_persisted_files()

    def _restore_persisted_files(self) -> None:
        from .database import db_session

        with db_session() as db:
            rows = db.execute(
                'SELECT file_path, content_base64 FROM workspace_files WHERE build_id = ?',
                (self.project_id,),
            ).fetchall()
        if not rows:
            self.sync_to_database(replace=True)
            return
        for row in rows:
            target = self._target(row['file_path'])
            try:
                content = base64.b64decode(row['content_base64'], validate=True)
            except (ValueError, TypeError) as exc:
                raise CodeAgentError(
                    f'Durable workspace file {row["file_path"]} is corrupted.'
                ) from exc
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)

    def _store_file(self, path: str, content: bytes) -> None:
        from .database import db_session
        from .repository import now_iso

        with db_session() as db:
            db.execute(
                """
                INSERT INTO workspace_files (build_id, file_path, content_base64, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(build_id, file_path) DO UPDATE SET
                    content_base64 = excluded.content_base64,
                    updated_at = excluded.updated_at
                """,
                (
                    self.project_id,
                    path,
                    base64.b64encode(content).decode('ascii'),
                    now_iso(),
                ),
            )
            db.commit()
        notify(self.project_id)

    def _remove_persisted_path(self, path: str, *, recursive: bool = False) -> None:
        from .database import db_session

        with db_session() as db:
            if recursive:
                prefix = f'{path.rstrip("/")}/'
                db.execute(
                    """
                    DELETE FROM workspace_files
                    WHERE build_id = ? AND
                      (file_path = ? OR substr(file_path, 1, ?) = ?)
                    """,
                    (self.project_id, path, len(prefix), prefix),
                )
            else:
                db.execute(
                    'DELETE FROM workspace_files WHERE build_id = ? AND file_path = ?',
                    (self.project_id, path),
                )
            db.commit()
        notify(self.project_id)

    def sync_to_database(self, *, replace: bool = False) -> None:
        if not self.persist:
            return
        from .database import db_session
        from .repository import now_iso

        paths = self._all_file_paths()
        if len(paths) > MAX_FILES:
            raise CodeAgentError(f'Project file limit is {MAX_FILES}.')
        total_bytes = 0
        file_data = []
        for path in paths:
            content = self._target(path).read_bytes()
            if len(content) > MAX_FILE_BYTES:
                raise CodeAgentError(f'File size limit is {MAX_FILE_BYTES} bytes: {path}')
            total_bytes += len(content)
            if total_bytes > MAX_PROJECT_BYTES:
                raise CodeAgentError(f'Project size limit is {MAX_PROJECT_BYTES} bytes.')
            file_data.append((
                self.project_id,
                path,
                base64.b64encode(content).decode('ascii'),
                now_iso(),
            ))
        with db_session() as db:
            if replace:
                db.execute('DELETE FROM workspace_files WHERE build_id = ?', (self.project_id,))
            for entry in file_data:
                db.execute(
                    """
                    INSERT INTO workspace_files (build_id, file_path, content_base64, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(build_id, file_path) DO UPDATE SET
                        content_base64 = excluded.content_base64,
                        updated_at = excluded.updated_at
                    """,
                    entry,
                )
            db.commit()

    def _target(self, path: str) -> Path:
        if not path or '\\' in path or ':' in path or len(path) > 240:
            raise CodeAgentError('Use a relative project file path.')

        relative = PurePosixPath(path)
        if relative.is_absolute() or any(
            part in ('', '.', '..')
            or part in _BLOCKED_PARTS
            or part.endswith(('.', ' '))
            or any(character in part for character in '<>:"|?*')
            or part.split('.')[0].upper() in _WINDOWS_RESERVED_NAMES
            for part in relative.parts
        ):
            raise CodeAgentError('That project file path is not allowed.')
        if relative.name.lower() == '.env':
            raise CodeAgentError('Do not write secrets or .env files into generated projects.')

        target = (self.root / Path(*relative.parts)).resolve()
        try:
            target.relative_to(self.root)
        except ValueError as exc:
            raise CodeAgentError('File path is outside the project workspace.') from exc
        return target

    @staticmethod
    def visible_file(path: PurePosixPath) -> bool:
        name = path.name.lower()
        return (
            not path.is_absolute() and '..' not in path.parts
            and not any(part in {'.git', '.venv', '__pycache__', 'node_modules', 'dist', '.next'} for part in path.parts)
            and name not in {'.env', '.npmrc', '.netrc', 'id_rsa', 'id_ed25519'}
            and not name.startswith('.env.') and not name.endswith(('.pem', '.key'))
        )

    def _all_file_paths(self) -> list[str]:
        files = []
        for path in self.root.rglob('*'):
            if path.is_symlink() or not path.is_file() or not self.visible_file(path.relative_to(self.root)):
                continue
            try:
                path.resolve().relative_to(self.root)
            except ValueError:
                continue
            files.append(path.relative_to(self.root).as_posix())
        return sorted(files)

    def list_files(self) -> list[str]:
        return self._all_file_paths()[:MAX_FILES]

    def list_folders(self) -> list[str]:
        folders = []
        skip_dirs = {'node_modules', '.git', '__pycache__', '.venv', 'dist', '.next'}
        for path in self.root.rglob('*'):
            if path.is_symlink() or not path.is_dir():
                continue
            rel_parts = path.relative_to(self.root).parts
            if any(part in skip_dirs for part in rel_parts):
                continue
            try:
                path.resolve().relative_to(self.root)
            except ValueError:
                continue
            folders.append(path.relative_to(self.root).as_posix())
        return sorted(folders)[:MAX_FILES]

    def read_file(self, path: str) -> dict[str, Any]:
        try:
            target = self._target(path)
            if not target.is_file() or target.stat().st_size > MAX_FILE_BYTES:
                return {'error': 'File does not exist or is too large to read.'}
            return {'path': path, 'content': target.read_text(encoding='utf-8')}
        except (CodeAgentError, OSError, UnicodeError) as exc:
            return {'error': str(exc)}

    def write_file(self, path: str, content: str) -> dict[str, Any]:
        if not isinstance(content, str):
            return {'error': 'File content must be text.'}
        return self.write_bytes(path, content.encode('utf-8'))

    def write_bytes(self, path: str, content: bytes) -> dict[str, Any]:
        try:
            target = self._target(path)
            if not isinstance(content, bytes):
                return {'error': 'File content must be bytes.'}
            content_bytes = content
            existing_files = self.list_files()
            is_new_file = not target.exists()
            if is_new_file and len(existing_files) >= MAX_FILES:
                return {'error': f'Project file limit is {MAX_FILES}.'}
            if len(content_bytes) > MAX_FILE_BYTES:
                return {'error': f'File size limit is {MAX_FILE_BYTES} bytes.'}

            existing_total = sum(
                (self.root / file).stat().st_size
                for file in existing_files
                if (self.root / file) != target
            )
            if existing_total + len(content_bytes) > MAX_PROJECT_BYTES:
                return {'error': f'Project size limit is {MAX_PROJECT_BYTES} bytes.'}

            previous_content = target.read_bytes() if target.is_file() else None
            target.parent.mkdir(parents=True, exist_ok=True)
            if self.persist:
                self._store_file(path, content_bytes)
            try:
                target.write_bytes(content_bytes)
            except OSError:
                if self.persist:
                    if previous_content is None:
                        self._remove_persisted_path(path)
                    else:
                        self._store_file(path, previous_content)
                raise
            try:
                from .sandbox_runtime import push_file_to_active_e2b_sandboxes
                push_file_to_active_e2b_sandboxes(self.project_id, path, content_bytes)
            except Exception:
                pass
            return {'written': path, 'bytes': len(content_bytes)}
        except (CodeAgentError, OSError, UnicodeError) as exc:
            return {'error': str(exc)}

    def delete_file(self, path: str) -> dict[str, Any]:
        try:
            target = self._target(path)
            if target.is_dir():
                shutil.rmtree(target)
                if self.persist:
                    self.sync_to_database(replace=True)
                try:
                    from .terminal_manager import terminal_manager

                    terminal_manager.notify_local_workspace_bulk_sync(self.project_id, self.root)
                except Exception:
                    pass
                return {'deleted': path}
            if not target.is_file():
                return {'error': 'File does not exist.'}
            target.unlink()
            if self.persist:
                self.sync_to_database(replace=True)
            try:
                from .terminal_manager import terminal_manager

                terminal_manager.notify_local_file_delete(self.project_id, path)
            except Exception:
                pass
            return {'deleted': path}
        except (CodeAgentError, OSError) as exc:
            return {'error': str(exc)}

    def create_folder(self, path: str) -> dict[str, Any]:
        try:
            target = self._target(path)
            target.mkdir(parents=True, exist_ok=True)
            # Keep a tiny .gitkeep only if needed? No — expose folders cleanly via list_entries or create empty dir
            return {'created_folder': path}
        except (CodeAgentError, OSError) as exc:
            return {'error': str(exc)}

    def rename_path(self, old_path: str, new_path: str) -> dict[str, Any]:
        try:
            src = self._target(old_path)
            dst = self._target(new_path)
            if not src.exists():
                return {'error': 'Source path does not exist.'}
            if dst.exists():
                return {'error': 'Destination path already exists.'}
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
            try:
                from .terminal_manager import terminal_manager

                terminal_manager.notify_local_workspace_bulk_sync(self.project_id, self.root)
            except Exception:
                pass
            if self.persist:
                self.sync_to_database(replace=True)
            return {'old_path': old_path, 'new_path': new_path}
        except (CodeAgentError, OSError) as exc:
            return {'error': str(exc)}

    def search_files(self, query: str) -> dict[str, Any]:
        needle = (query or '').strip().lower()
        if not needle:
            return {'query': query, 'matches': []}
        matches: list[dict[str, Any]] = []
        for rel in self.list_files():
            if needle in rel.lower():
                matches.append({'path': rel, 'match': 'filename'})
                continue
            read_res = self.read_file(rel)
            content = read_res.get('content', '')
            if content and needle in content.lower():
                idx = content.lower().find(needle)
                start = max(0, idx - 60)
                end = min(len(content), idx + 140)
                matches.append({'path': rel, 'match': 'content', 'snippet': content[start:end]})
        return {'query': query, 'matches': matches[:20]}


def _format_history(history: list[dict[str, str]]) -> list[tuple[str, str]]:
    if len(history) > MAX_HISTORY_MESSAGES:
        raise CodeAgentError(f'Conversation history is limited to {MAX_HISTORY_MESSAGES} messages.')
    return format_history(history)


async def _invoke_agent(
    workspace: AgentWorkspace,
    message: str,
    history: list[dict[str, str]],
    task: str = 'coding',
    preferred_model: str | None = None,
) -> dict[str, Any] | str:
    from .inprocess_mcp_tools import build_intelligence_tools, build_workspace_tools

    linked_project_id = getattr(workspace, 'linked_project_id', None)
    system_prompt = SYSTEM_INSTRUCTION
    if workspace.approved_context_supplied:
        system_prompt += '\nApproved context is supplied. Skip project lookups and start implementing.'
    elif linked_project_id:
        system_prompt += (
            f'\n\nLinked BriefMind Project ID: "{linked_project_id}". '
            f'Inspect it first using `get_project_context(project_id="{linked_project_id}")` '
            f'and `get_brief_sections(project_id="{linked_project_id}")`.'
        )

    ws_tools, ws_map = build_workspace_tools(workspace)
    intel_tools, intel_map = [], {}
    if not workspace.approved_context_supplied:
        intel_tools, intel_map = build_intelligence_tools(
            default_project_id=linked_project_id,
            mode='readonly',
        )
    clean_pref = (preferred_model or '').strip()
    if clean_pref.lower() == 'auto':
        clean_pref = ''
    try:
        return await run_langgraph_direct_agent(
            all_tools=[*ws_tools, *intel_tools],
            tool_server_map={**ws_map, **intel_map},
            system_instruction=system_prompt,
            message=message,
            history=history,
            recursion_limit=48,
            temperature=0.2,
            preferred_model=clean_pref or None,
            task=task,
        )
    except AIServiceError as exc:
        raise CodeAgentError(str(exc), status_code=exc.status_code) from exc


_WRITE_TOOLS = frozenset({'write_project_file', 'write_multiple_project_files', 'delete_project_file'})
_READ_ONLY_QUESTION_RE = re.compile(
    r'^\s*(?:what|why|how|where|which|who|explain|describe|summarize|list|show\s+me|tell\s+me|inspect|review|check|audit)\b',
    re.IGNORECASE,
)
_ACTIONABLE_CODE_RE = re.compile(
    r'\b(?:build|create|implement|complete|full[\s-]?stack|add|update|modify|change|fix|repair|refactor|generate|write|make|convert|upgrade|integrate|wire|connect|style|redesign)\b',
    re.IGNORECASE,
)
_SUGGESTION_MENU_RE = re.compile(
    r'what\s+would\s+you\s+like\s+to\s+(?:build|do|implement|work\s+on)\s+next|let\s+me\s+know\s+(?:what|which)\s+(?:part|feature|option)|which\s+part\s+of\s+the\s+stack',
    re.IGNORECASE,
)


def _is_actionable_code_request(message: str) -> bool:
    text = (message or '').strip()
    if not text:
        return False
    if _READ_ONLY_QUESTION_RE.match(text) and not _ACTIONABLE_CODE_RE.search(text):
        return False
    return bool(_ACTIONABLE_CODE_RE.search(text))


def _did_write_workspace(tool_trace: list[dict[str, Any]]) -> bool:
    return any(
        isinstance(item, dict)
        and item.get('tool') in _WRITE_TOOLS
        and item.get('status') != 'error'
        for item in tool_trace
    )


def _response_looks_like_unapplied_code_or_menu(answer: str) -> bool:
    text = (answer or '').strip()
    if not text:
        return False
    return ('```' in text) or bool(_SUGGESTION_MENU_RE.search(text))


async def answer_with_agent_async(
    message: str,
    project_id: str | None = None,
    history: list[dict[str, str]] | None = None,
    linked_project_id: str | None = None,
    task: str = 'coding',
    approved_context_supplied: bool = False,
    preferred_model: str | None = None,
) -> dict[str, Any]:
    clean_message = (message or '').strip()
    if not clean_message or len(clean_message) > MAX_MESSAGE_LENGTH:
        raise CodeAgentError(f'Message must be between 1 and {MAX_MESSAGE_LENGTH} characters.')

    workspace = AgentWorkspace(
        project_id or new_project_id(),
        linked_project_id=linked_project_id,
        persist=True,
    )
    workspace.approved_context_supplied = approved_context_supplied
    formatted_history = _format_history_input(history)
    invoke_kwargs: dict[str, Any] = {}
    if task != 'coding':
        invoke_kwargs['task'] = task
    if preferred_model and preferred_model.strip().lower() != 'auto':
        invoke_kwargs['preferred_model'] = preferred_model.strip()
    raw_result = await _invoke_agent(workspace, clean_message, formatted_history, **invoke_kwargs)
    if isinstance(raw_result, str):
        answer = raw_result
        tool_trace: list[dict[str, Any]] = []
        model_used = 'unknown'
        fallback_from = ''
    else:
        answer = raw_result['answer']
        tool_trace = list(raw_result.get('tool_trace', []))
        model_used = raw_result.get('model_used') or 'unknown'
        fallback_from = raw_result.get('fallback_from') or ''

        # Enforce actual workspace writes when an actionable coding request returned pasted
        # code blocks / "what would you like to build next?" suggestions without editing files.
        non_doc_files = [f for f in workspace.list_files() if not f.startswith('docs/') and f != 'README.md']
        if (
            task in ('coding', 'repair')
            and _is_actionable_code_request(clean_message)
            and not _did_write_workspace(tool_trace)
            and (not non_doc_files or _response_looks_like_unapplied_code_or_menu(answer))
        ):
            retry_message = (
                f'{clean_message}\n\n'
                'IMPORTANT: Your previous response displayed code snippets or next-step suggestions in chat '
                'without writing files to the workspace. Do NOT paste code blocks in chat or ask '
                '"What would you like to build next?". Immediately call `write_project_file` or '
                '`write_multiple_project_files` to write the complete, runnable application files '
                f'(existing workspace files: {workspace.list_files()}), then concisely list the files you wrote.'
            )
            retry_raw = await _invoke_agent(workspace, retry_message, formatted_history, **invoke_kwargs)
            if isinstance(retry_raw, dict):
                retry_trace = list(retry_raw.get('tool_trace', []))
                if _did_write_workspace(retry_trace) or retry_raw.get('answer'):
                    answer = retry_raw.get('answer') or answer
                    tool_trace.extend(retry_trace)
                    model_used = retry_raw.get('model_used') or model_used
                    fallback_from = retry_raw.get('fallback_from') or fallback_from

    return {
        'build_id': workspace.project_id,
        'project_id': workspace.project_id,
        'linked_project_id': linked_project_id,
        'answer': answer,
        'files': workspace.list_files(),
        'tool_trace': tool_trace,
        'model_used': model_used,
        'fallback_from': fallback_from,
    }


def _format_history_input(history: list[dict[str, str]] | None) -> list[dict[str, str]]:
    items = history or []
    if len(items) > MAX_HISTORY_MESSAGES:
        raise CodeAgentError(f'Conversation history is limited to {MAX_HISTORY_MESSAGES} messages.')
    return items


def answer_with_agent(
    message: str,
    project_id: str | None = None,
    history: list[dict[str, str]] | None = None,
    linked_project_id: str | None = None,
) -> dict[str, Any]:
    return asyncio.run(
        answer_with_agent_async(
            message=message,
            project_id=project_id,
            history=history,
            linked_project_id=linked_project_id,
        )
    )


def delete_project_workspace(project_id: str) -> bool:
    import shutil
    from .database import db_session, ensure_db_initialized

    if not _PROJECT_ID_RE.fullmatch(project_id):
        raise CodeAgentError('Invalid generated project ID.')
    root = PROJECTS_ROOT.resolve()
    target = (root / project_id).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise CodeAgentError('Project path is outside the generated-project area.') from exc
    ensure_db_initialized()
    existed_on_disk = target.exists()
    if existed_on_disk:
        shutil.rmtree(target)
    with db_session() as db:
        removed = db.execute(
            'DELETE FROM workspace_files WHERE build_id = ?',
            (project_id,),
        ).rowcount
        db.commit()
    return existed_on_disk or removed > 0


def create_project_zip(project_id: str) -> tuple[bytes, str]:
    from io import BytesIO
    from zipfile import ZIP_DEFLATED, ZipFile

    workspace = AgentWorkspace(project_id, persist=True)
    files = workspace.list_files()
    if not files:
        raise CodeAgentError('This project has no generated files to download yet.')

    archive = BytesIO()
    with ZipFile(archive, 'w', compression=ZIP_DEFLATED) as project_zip:
        for relative_path in files:
            target = workspace._target(relative_path)
            if target.is_file() and not target.is_symlink():
                project_zip.write(target, arcname=relative_path)
    return archive.getvalue(), f'{project_id}.zip'
