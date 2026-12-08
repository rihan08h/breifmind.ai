from __future__ import annotations

import json
import os
from typing import Optional

from mcp.server.fastmcp import FastMCP

from .ai_interface import BRIEF_SECTIONS
from .database import db_session, init_db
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

DEFAULT_PROJECT_ID = os.getenv('BRIEFMIND_PROJECT_ID', '').strip()
MCP_MODE = os.getenv('BRIEFMIND_MCP_MODE', 'readonly').strip().lower()

mcp = FastMCP('BriefMind Project Intelligence')


def _resolve_project_id(project_id: str = '') -> str:
    return (project_id or '').strip() or DEFAULT_PROJECT_ID


def _project_snapshot(project_id: str = '') -> dict:
    resolved_id = _resolve_project_id(project_id)
    if not resolved_id:
        return {'error': 'No project_id supplied and no active BriefMind project selected.'}
    with db_session() as db:
        project = get_project(db, resolved_id)
        if not project:
            return {'error': f'BriefMind project "{resolved_id}" was not found.'}
        return {
            'id': project.id,
            'title': project.title,
            'domain': project.domain,
            'stage': project.stage,
            'clarity_score': project.clarity_score,
            'turn_count': project.turn_count,
            'pm_owner': project.pm_owner,
            'eng_lead': project.eng_lead,
            'original_prompt': project.original_prompt,
            'discovery_summary': project.discovery_summary,
            'requirements': [item.model_dump() for item in project.requirements],
            'questions': [item.model_dump() for item in project.questions],
            'conflicts': [item.model_dump() for item in project.conflicts],
            'compiled_section_keys': [sec.key for sec in project.sections],
        }


@mcp.tool()
def list_briefmind_projects() -> dict:
    """List all saved BriefMind projects with stage, domain, clarity score, and counts."""
    with db_session() as db:
        summaries = list_projects(db)
        return {'projects': [item.model_dump() for item in summaries]}


@mcp.tool()
def get_project_context(project_id: str = '') -> dict:
    """Get full BriefMind project context: prompt, requirements, questions, conflicts, and compiled brief overview."""
    return _project_snapshot(project_id)


@mcp.tool()
def list_brief_section_schema() -> dict:
    """List the canonical 12-section Engineering Brief keys and titles."""
    return {
        'sections': [
            {'number': idx, 'key': key, 'title': title}
            for idx, (key, title) in enumerate(BRIEF_SECTIONS, start=1)
        ]
    }


@mcp.tool()
def get_brief_sections(project_id: str = '', section_key: str = '') -> dict:
    """Read compiled 12-section Engineering Brief content for a project (all sections or one specific section_key)."""
    resolved_id = _resolve_project_id(project_id)
    if not resolved_id:
        return {'error': 'No project_id supplied and no active BriefMind project selected.'}
    with db_session() as db:
        project = get_project(db, resolved_id)
        if not project:
            return {'error': f'BriefMind project "{resolved_id}" was not found.'}
        sections = project.sections
        if section_key.strip():
            sections = [s for s in sections if s.key == section_key.strip()]
            if not sections:
                return {'error': f'Brief section "{section_key}" not found or not compiled yet.'}
        return {
            'project_id': project.id,
            'title': project.title,
            'stage': project.stage,
            'sections': [s.model_dump() for s in sections],
        }


@mcp.tool()
def search_project_knowledge(query: str, project_id: str = '') -> dict:
    """Search requirements, questions, conflicts, and 12-section brief content across one or all BriefMind projects."""
    resolved_id = (project_id or '').strip() or None
    with db_session() as db:
        results = search_projects_knowledge(db, query, project_id=resolved_id, top_k=8)
        return {'query': query, 'results': results, 'count': len(results)}


if MCP_MODE == 'readwrite':

    @mcp.tool()
    def add_project_requirement(
        category: str,
        statement: str,
        rationale: str = '',
        status: str = 'CONFIRMED',
        is_blocker: bool = False,
        project_id: str = '',
    ) -> dict:
        """Add a new requirement node to the BriefMind project and recalculate clarity score."""
        resolved_id = _resolve_project_id(project_id)
        if not resolved_id:
            return {'error': 'No project_id supplied.'}
        allowed_status = status if status in ('CONFIRMED', 'MISSING', 'CONFLICT', 'UNVERIFIED') else 'UNVERIFIED'
        with db_session() as db:
            project = get_project(db, resolved_id)
            if not project:
                return {'error': f'BriefMind project "{resolved_id}" was not found.'}
            updated, node = add_requirement_to_project(
                db,
                project,
                category=category,
                statement=statement,
                rationale=rationale,
                status=allowed_status,  # type: ignore[arg-type]
                is_blocker=is_blocker,
            )
            return {
                'added': node.model_dump(),
                'clarity_score': updated.clarity_score,
                'total_requirements': len(updated.requirements),
            }

    @mcp.tool()
    def update_project_requirement(
        req_id: str,
        statement: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
        approved: Optional[bool] = None,
        rationale: Optional[str] = None,
        project_id: str = '',
    ) -> dict:
        """Update, confirm, or flag an existing requirement node in the BriefMind project."""
        resolved_id = _resolve_project_id(project_id)
        if not resolved_id:
            return {'error': 'No project_id supplied.'}
        valid_status = (
            status
            if status in ('CONFIRMED', 'MISSING', 'CONFLICT', 'UNVERIFIED')
            else None
        )
        with db_session() as db:
            project = get_project(db, resolved_id)
            if not project:
                return {'error': f'BriefMind project "{resolved_id}" was not found.'}
            updated = update_requirement_in_project(
                db,
                project,
                req_id,
                statement=statement,
                category=category,
                rationale=rationale,
                status=valid_status,  # type: ignore[arg-type]
                approved=False,
                allow_human_approval=False,
            )
            if not updated:
                return {'error': f'Requirement "{req_id}" not found.'}
            node = next((r for r in updated.requirements if r.id == req_id), None)
            return {
                'updated': node.model_dump() if node else {'id': req_id},
                'clarity_score': updated.clarity_score,
            }

    @mcp.tool()
    def add_clarification_question(
        category: str,
        prompt: str,
        options: Optional[list[str]] = None,
        target_req_id: Optional[str] = None,
        project_id: str = '',
    ) -> dict:
        """Add a targeted SmartQuestion to clarify an unresolved gap or requirement."""
        resolved_id = _resolve_project_id(project_id)
        if not resolved_id:
            return {'error': 'No project_id supplied.'}
        with db_session() as db:
            project = get_project(db, resolved_id)
            if not project:
                return {'error': f'BriefMind project "{resolved_id}" was not found.'}
            updated, question = add_question_to_project(
                db,
                project,
                category=category,
                prompt=prompt,
                options=options,
                target_req_id=target_req_id,
            )
            return {
                'added_question': question.model_dump(),
                'stage': updated.stage,
            }

    @mcp.tool()
    def resolve_project_conflict(
        conflict_id: str,
        resolution_choice: str,
        keep_statement: Optional[str] = None,
        project_id: str = '',
    ) -> dict:
        """Mark a requirement conflict resolved and confirm the chosen requirement rule."""
        resolved_id = _resolve_project_id(project_id)
        if not resolved_id:
            return {'error': 'No project_id supplied.'}
        with db_session() as db:
            project = get_project(db, resolved_id)
            if not project:
                return {'error': f'BriefMind project "{resolved_id}" was not found.'}
            updated = resolve_conflict_in_project(
                db,
                project,
                conflict_id,
                resolution_choice=resolution_choice,
                keep_statement=keep_statement,
            )
            if not updated:
                return {'error': f'Conflict "{conflict_id}" not found.'}
            return {
                'resolved_conflict_id': conflict_id,
                'clarity_score': updated.clarity_score,
            }

    @mcp.tool()
    def update_brief_section(
        section_key: str,
        content: str,
        project_id: str = '',
    ) -> dict:
        """Create or update a specific section (by canonical key) in the project's 12-Section Engineering Brief."""
        resolved_id = _resolve_project_id(project_id)
        if not resolved_id:
            return {'error': 'No project_id supplied.'}
        with db_session() as db:
            project = get_project(db, resolved_id)
            if not project:
                return {'error': f'BriefMind project "{resolved_id}" was not found.'}
            updated = update_section_in_project(
                db,
                project,
                section_key.strip(),
                content.strip(),
                section_definitions=BRIEF_SECTIONS,
            )
            if not updated:
                valid_keys = [key for key, _ in BRIEF_SECTIONS]
                return {'error': f'Invalid section_key "{section_key}". Expected one of: {valid_keys}'}
            return {
                'updated_section_key': section_key.strip(),
                'total_sections': len(updated.sections),
            }


@mcp.resource('briefmind://projects')
def resource_projects() -> str:
    with db_session() as db:
        summaries = list_projects(db)
        return json.dumps([item.model_dump() for item in summaries], indent=2)


@mcp.resource('briefmind://projects/{project_id}')
def resource_project_detail(project_id: str) -> str:
    return json.dumps(_project_snapshot(project_id), indent=2)


@mcp.resource('briefmind://projects/{project_id}/brief')
def resource_project_brief(project_id: str) -> str:
    with db_session() as db:
        project = get_project(db, project_id)
        if not project:
            return f'Project {project_id} not found.'
        return render_brief_markdown(project)


if __name__ == '__main__':
    init_db()
    mcp.run(transport='stdio')
