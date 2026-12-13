"""Fast in-process LangChain tools exposing BriefMind Intelligence and Code Workspace
capabilities without Windows stdio_client subprocess pipe teardown crashes (ExceptionGroup).

The standalone FastMCP stdio servers (`briefmind_mcp_server.py` and `coding_agent_mcp_server.py`)
remain intact for external MCP clients and live protocol diagnostics.
"""
from __future__ import annotations

import json
from typing import Any, Literal, Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from .ai_interface import BRIEF_SECTIONS
from .coding_agent import AgentWorkspace
from .database import db_session
from .knowledge_store import search_projects_knowledge
from .pdf_exporter import render_brief_markdown
from .repository import (
    add_question_to_project,
    add_requirement_to_project,
    get_project,
    list_projects,
    resolve_conflict_in_project,
    update_requirement_in_project,
    update_section_in_project,
)


class NoArgs(BaseModel):
    pass


class FilePath(BaseModel):
    path: str


class SearchInput(BaseModel):
    query: str


class FileWriteItem(BaseModel):
    path: str = Field(..., description='Relative POSIX file path inside workspace, e.g. src/App.jsx')
    content: str = Field(..., description='Complete text content of the file')


class BatchWriteInput(BaseModel):
    files: list[FileWriteItem] = Field(
        ...,
        min_length=1, max_length=4,
        description='Up to four small related files',
    )


def build_intelligence_tools(
    *,
    default_project_id: Optional[str] = None,
    mode: Literal['readonly', 'readwrite'] = 'readonly',
) -> tuple[list[Any], dict[str, str]]:
    """Build LangChain tools backed directly by the BriefMind SQLite/Postgres repository."""
    server_name = 'briefmind-intelligence'

    def _resolve_pid(project_id: str = '') -> str:
        return (project_id or '').strip() or (default_project_id or '').strip()

    def list_briefmind_projects() -> str:
        """List all BriefMind product-discovery projects with domain, stage, and clarity score."""
        with db_session() as db:
            items = [item.model_dump() for item in list_projects(db)]
        return json.dumps({'count': len(items), 'projects': items}, ensure_ascii=False)

    def get_project_context(project_id: str = '') -> str:
        """Fetch full structured context (prompt, requirements, questions, conflicts) for a project."""
        pid = _resolve_pid(project_id)
        if not pid:
            return json.dumps({'error': 'No project_id supplied.'})
        with db_session() as db:
            project = get_project(db, pid)
            if not project:
                return json.dumps({'error': f'Project "{pid}" not found.'})
            data = {
                'id': project.id,
                'title': project.title,
                'domain': project.domain,
                'stage': project.stage,
                'clarity_score': project.clarity_score,
                'original_prompt': project.original_prompt,
                'discovery_summary': project.discovery_summary,
                'requirements': [r.model_dump() for r in project.requirements],
                'questions': [q.model_dump() for q in project.questions],
                'conflicts': [c.model_dump() for c in project.conflicts],
                'compiled_section_keys': [s.key for s in project.sections],
            }
        return json.dumps(data, ensure_ascii=False)

    def list_brief_section_schema() -> str:
        """Return the canonical 12-section Engineering Brief keys and titles."""
        return json.dumps({
            'sections': [
                {'number': idx, 'key': key, 'title': title}
                for idx, (key, title) in enumerate(BRIEF_SECTIONS, start=1)
            ]
        })

    def get_brief_sections(project_id: str = '', section_key: str = '') -> str:
        """Read compiled 12-section Engineering Brief sections (or a specific section_key)."""
        pid = _resolve_pid(project_id)
        if not pid:
            return json.dumps({'error': 'No project_id supplied.'})
        with db_session() as db:
            project = get_project(db, pid)
            if not project:
                return json.dumps({'error': f'Project "{pid}" not found.'})
            sections = project.sections
            if section_key.strip():
                sections = [s for s in sections if s.key == section_key.strip()]
            return json.dumps(
                {
                    'project_id': project.id,
                    'title': project.title,
                    'sections': [s.model_dump() for s in sections],
                    'markdown': render_brief_markdown(project) if not section_key.strip() else None,
                },
                ensure_ascii=False,
            )

    def search_project_knowledge(query: str, project_id: str = '') -> str:
        """Semantic/BM25 search across requirements, Q&A, conflicts, and brief sections."""
        pid = _resolve_pid(project_id) or None
        with db_session() as db:
            hits = search_projects_knowledge(db, query, project_id=pid, top_k=8)
        return json.dumps({'query': query, 'results': hits}, ensure_ascii=False)

    funcs: list[Any] = [
        list_briefmind_projects,
        get_project_context,
        list_brief_section_schema,
        get_brief_sections,
        search_project_knowledge,
    ]

    if mode == 'readwrite':
        def add_project_requirement(
            statement: str,
            category: str = 'Functional',
            rationale: str = '',
            status: str = 'UNVERIFIED',
            is_blocker: bool = False,
            project_id: str = '',
        ) -> str:
            """Add a new requirement node (CONFIRMED, MISSING, or UNVERIFIED) to the active project."""
            pid = _resolve_pid(project_id)
            valid_status = status if status in ('CONFIRMED', 'MISSING', 'UNVERIFIED') else 'UNVERIFIED'
            with db_session() as db:
                project = get_project(db, pid)
                if not project:
                    return json.dumps({'error': f'Project "{pid}" not found.'})
                updated, created = add_requirement_to_project(
                    db,
                    project,
                    category=category,
                    statement=statement,
                    rationale=rationale,
                    status=valid_status,  # type: ignore[arg-type]
                    is_blocker=is_blocker,
                )
            return json.dumps({'requirement': created.model_dump(), 'clarity_score': updated.clarity_score})

        def update_project_requirement(
            requirement_id: str,
            statement: Optional[str] = None,
            category: Optional[str] = None,
            status: Optional[str] = None,
            approved: Optional[bool] = None,
            rationale: Optional[str] = None,
            project_id: str = '',
        ) -> str:
            """Update an existing requirement's statement, category, status, or rationale."""
            pid = _resolve_pid(project_id)
            with db_session() as db:
                updated = update_requirement_in_project(
                    db,
                    pid,
                    requirement_id,
                    statement=statement,
                    category=category,
                    status=status,  # type: ignore[arg-type]
                    approved=False,
                    rationale=rationale,
                    allow_human_approval=False,
                )
                if not updated:
                    return json.dumps({'error': f'Requirement "{requirement_id}" not found.'})
            return json.dumps({'ok': True, 'clarity_score': updated.clarity_score})

        def add_clarification_question(
            prompt: str,
            category: str = 'General',
            options: Optional[list[str]] = None,
            target_req_id: Optional[str] = None,
            project_id: str = '',
        ) -> str:
            """Add a smart clarification question with answer options for the client."""
            pid = _resolve_pid(project_id)
            with db_session() as db:
                project = get_project(db, pid)
                if not project:
                    return json.dumps({'error': f'Project "{pid}" not found.'})
                updated, q = add_question_to_project(
                    db,
                    project,
                    prompt=prompt,
                    category=category,
                    options=options or [],
                    target_req_id=target_req_id,
                )
            return json.dumps({'question': q.model_dump(), 'total_questions': len(updated.questions)})

        def resolve_project_conflict(
            conflict_id: str,
            resolution_choice: str,
            keep_statement: Optional[str] = None,
            project_id: str = '',
        ) -> str:
            """Resolve an open requirement conflict."""
            pid = _resolve_pid(project_id)
            with db_session() as db:
                project = get_project(db, pid)
                if not project:
                    return json.dumps({'error': f'Project "{pid}" not found.'})
                updated = resolve_conflict_in_project(
                    db,
                    project,
                    conflict_id,
                    resolution_choice=resolution_choice,
                    keep_statement=keep_statement,
                )
                if not updated:
                    return json.dumps({'error': f'Conflict "{conflict_id}" not found.'})
            return json.dumps({'ok': True, 'clarity_score': updated.clarity_score})

        def update_brief_section(section_key: str, content: str, project_id: str = '') -> str:
            """Write or update Markdown content for one of the 12 Engineering Brief sections."""
            pid = _resolve_pid(project_id)
            with db_session() as db:
                project = get_project(db, pid)
                if not project:
                    return json.dumps({'error': f'Project "{pid}" not found.'})
                updated = update_section_in_project(
                    db,
                    project,
                    section_key,
                    content,
                    section_definitions=BRIEF_SECTIONS,
                )
                if not updated:
                    return json.dumps({'error': f'Invalid section_key "{section_key}".'})
            return json.dumps({'ok': True, 'section_key': section_key})

        funcs.extend([
            add_project_requirement,
            update_project_requirement,
            add_clarification_question,
            resolve_project_conflict,
            update_brief_section,
        ])

    tools = [StructuredTool.from_function(fn) for fn in funcs]
    server_map = {t.name: server_name for t in tools}
    return tools, server_map


def build_workspace_tools(workspace: AgentWorkspace) -> tuple[list[Any], dict[str, str]]:
    """Build LangChain tools scoped strictly to one isolated project workspace."""
    server_name = 'briefmind-code-workspace'

    def list_project_files() -> str:
        """List all files currently in the generated project workspace."""
        return json.dumps({'files': workspace.list_files()}, ensure_ascii=False)

    def read_project_file(path: str) -> str:
        """Read a text file from the generated project workspace."""
        return json.dumps(workspace.read_file(path), ensure_ascii=False)

    def write_project_file(path: str, content: str) -> str:
        """Create or overwrite a single text file in the generated project workspace. Prefer calling this one file at a time as each file is ready so the user sees live progress."""
        return json.dumps(workspace.write_file(path, content), ensure_ascii=False)

    def write_multiple_project_files(files: list[FileWriteItem]) -> str:
        """Create or overwrite multiple small config files in a single batch call."""
        written = []
        errors = []
        for item in files:
            p = item.path if isinstance(item, FileWriteItem) else item.get('path', '')
            c = item.content if isinstance(item, FileWriteItem) else item.get('content', '')
            res = workspace.write_file(p, c)
            if 'error' in res:
                errors.append({'path': p, 'error': res['error']})
            else:
                written.append(p)
        return json.dumps({'written': written, 'errors': errors, 'total_files': len(workspace.list_files())})

    def delete_project_file(path: str) -> str:
        """Delete a file from the generated project workspace."""
        return json.dumps(workspace.delete_file(path), ensure_ascii=False)

    def search_project_files(query: str) -> str:
        """Search filenames and file contents inside the generated project workspace."""
        return json.dumps(workspace.search_files(query), ensure_ascii=False)

    tools = [
        StructuredTool.from_function(list_project_files, args_schema=NoArgs),
        StructuredTool.from_function(read_project_file, args_schema=FilePath),
        StructuredTool.from_function(write_project_file, args_schema=FileWriteItem),
        StructuredTool.from_function(
            write_multiple_project_files,
            args_schema=BatchWriteInput,
        ),
        StructuredTool.from_function(delete_project_file, args_schema=FilePath),
        StructuredTool.from_function(search_project_files, args_schema=SearchInput),
    ]
    server_map = {t.name: server_name for t in tools}
    return tools, server_map
