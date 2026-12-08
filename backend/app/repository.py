from __future__ import annotations

from datetime import datetime, timezone
import json
import sqlite3
from typing import List, Optional
import uuid

from .schemas import (
    AgentBuildRecord,
    BriefSection,
    ProjectAgentMessage,
    ProjectRecord,
    ProjectSummary,
    RequirementNode,
    RequirementStatus,
    SmartQuestion,
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_summary(project: ProjectRecord) -> ProjectSummary:
    confirmed = sum(1 for r in project.requirements if r.status == 'CONFIRMED')
    missing = sum(1 for r in project.requirements if r.status == 'MISSING')
    conflicts = sum(1 for c in project.conflicts if not c.resolved)
    return ProjectSummary(
        id=project.id,
        title=project.title,
        domain=project.domain,
        original_prompt=project.original_prompt,
        stage=project.stage,
        clarity_score=project.clarity_score,
        confirmed_count=confirmed,
        missing_count=missing,
        conflict_count=conflicts,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def list_projects(
    db: sqlite3.Connection,
    *,
    user_id: Optional[str] = None,
) -> List[ProjectSummary]:
    if user_id:
        rows = db.execute(
            """
            SELECT p.payload_json FROM projects p
            JOIN project_members m ON m.project_id = p.id
            WHERE m.user_id = ?
            ORDER BY p.updated_at DESC
            """,
            (user_id,),
        ).fetchall()
    else:
        rows = db.execute(
            'SELECT payload_json FROM projects ORDER BY updated_at DESC'
        ).fetchall()
    summaries: List[ProjectSummary] = []
    for row in rows:
        record = ProjectRecord.model_validate_json(row['payload_json'])
        summaries.append(_to_summary(record))
    return summaries


def get_project(db: sqlite3.Connection, project_id: str) -> Optional[ProjectRecord]:
    row = db.execute(
        'SELECT payload_json FROM projects WHERE id = ?', (project_id,)
    ).fetchone()
    if not row:
        return None
    return ProjectRecord.model_validate_json(row['payload_json'])


def save_project(db: sqlite3.Connection, project: ProjectRecord) -> ProjectRecord:
    payload = project.model_dump_json()
    db.execute(
        """
        INSERT INTO projects (id, title, domain, stage, payload_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title,
            domain = excluded.domain,
            stage = excluded.stage,
            payload_json = excluded.payload_json,
            updated_at = excluded.updated_at
        """,
        (
            project.id,
            project.title,
            project.domain,
            project.stage,
            payload,
            project.created_at,
            project.updated_at,
        ),
    )
    db.commit()
    return project


def delete_project(db: sqlite3.Connection, project_id: str) -> bool:
    build_ids = [
        row['id']
        for row in db.execute(
            'SELECT id FROM agent_builds WHERE linked_project_id = ?',
            (project_id,),
        ).fetchall()
    ]
    for build_id in build_ids:
        db.execute('DELETE FROM workspace_files WHERE build_id = ?', (build_id,))
        db.execute('DELETE FROM workspace_snapshots WHERE build_id = ?', (build_id,))
    db.execute('DELETE FROM artifacts WHERE project_id = ?', (project_id,))
    db.execute('DELETE FROM agent_tasks WHERE project_id = ?', (project_id,))
    db.execute('DELETE FROM requirement_reviews WHERE project_id = ?', (project_id,))
    db.execute('DELETE FROM brief_versions WHERE project_id = ?', (project_id,))
    db.execute('DELETE FROM project_members WHERE project_id = ?', (project_id,))
    db.execute('DELETE FROM agent_builds WHERE linked_project_id = ?', (project_id,))
    cur = db.execute('DELETE FROM projects WHERE id = ?', (project_id,))
    db.execute('DELETE FROM agent_conversations WHERE project_id = ?', (project_id,))
    db.commit()
    return cur.rowcount > 0


def compute_clarity_score(project: ProjectRecord) -> int:
    """Delegate to the single canonical clarity engine in app.intelligence."""
    from .intelligence import canonical_clarity_score

    return canonical_clarity_score(project)


# ── Shared Domain Mutation Helpers (used by REST API and MCP Server) ─────────


def add_requirement_to_project(
    db: sqlite3.Connection,
    project: ProjectRecord,
    *,
    category: str = 'Functional',
    statement: str,
    rationale: str = '',
    status: RequirementStatus = 'CONFIRMED',
    is_blocker: bool = False,
    code: Optional[str] = None,
    provenance: Optional[str] = None,
) -> tuple[ProjectRecord, RequirementNode]:
    resolved_provenance = provenance or (
        'Client Stated'
        if status == 'CONFIRMED'
        else 'AI Assumption'
        if status == 'UNVERIFIED'
        else 'Unresolved Gap'
    )
    new_node = RequirementNode(
        id=f'req-{uuid.uuid4().hex[:8]}',
        code=code or f'REQ-{len(project.requirements) + 1}',
        category=category.strip() or 'Functional',
        statement=statement.strip(),
        rationale=rationale.strip(),
        status=status,
        provenance=resolved_provenance,  # type: ignore[arg-type]
        source_turn=project.turn_count,
        is_blocker=is_blocker,
        approved=False,
    )
    project.requirements.append(new_node)
    project.clarity_score = compute_clarity_score(project)
    project.updated_at = now_iso()
    return save_project(db, project), new_node


def update_requirement_in_project(
    db: sqlite3.Connection,
    project: ProjectRecord | str,
    req_id: str,
    *,
    statement: Optional[str] = None,
    category: Optional[str] = None,
    rationale: Optional[str] = None,
    status: Optional[RequirementStatus] = None,
    approved: Optional[bool] = None,
    allow_human_approval: bool = False,
) -> Optional[ProjectRecord]:
    if isinstance(project, str):
        loaded = get_project(db, project)
        if not loaded:
            return None
        project = loaded

    target = next((r for r in project.requirements if r.id == req_id), None)
    if not target:
        return None

    statement_changed = False
    if statement is not None:
        cleaned = statement.strip()
        if cleaned != target.statement:
            target.statement = cleaned
            statement_changed = True
            # Editing requirement meaning always invalidates prior human approval
            target.approved = False
    if category is not None:
        target.category = category.strip()
    if rationale is not None:
        target.rationale = rationale.strip()
    if status is not None:
        target.status = status
        if status == 'CONFIRMED':
            target.is_blocker = False
        elif status in ('MISSING', 'CONFLICT', 'UNVERIFIED'):
            target.approved = False
    if approved is not None:
        if approved is True and not allow_human_approval:
            # Non-review endpoints and MCP tools cannot grant human approval
            pass
        elif not statement_changed or allow_human_approval:
            target.approved = approved
            if approved and target.status in ('UNVERIFIED', 'MISSING'):
                target.status = 'CONFIRMED'
                target.is_blocker = False

    project.clarity_score = compute_clarity_score(project)
    project.updated_at = now_iso()
    return save_project(db, project)


def add_question_to_project(
    db: sqlite3.Connection,
    project: ProjectRecord,
    *,
    category: str,
    prompt: str,
    options: Optional[List[str]] = None,
    target_req_id: Optional[str] = None,
) -> tuple[ProjectRecord, SmartQuestion]:
    question = SmartQuestion(
        id=f'q-{uuid.uuid4().hex[:8]}',
        target_req_id=target_req_id,
        category=category.strip() or 'General',
        prompt=prompt.strip(),
        options=[opt.strip() for opt in (options or []) if opt and opt.strip()],
        allow_custom=True,
    )
    project.questions.append(question)
    if project.stage in ('VALIDATION', 'COMPILED'):
        project.stage = 'INTERVIEW'
    project.updated_at = now_iso()
    return save_project(db, project), question


def resolve_conflict_in_project(
    db: sqlite3.Connection,
    project: ProjectRecord,
    conflict_id: str,
    *,
    resolution_choice: str,
    keep_statement: Optional[str] = None,
) -> Optional[ProjectRecord]:
    conflict = next((c for c in project.conflicts if c.id == conflict_id), None)
    if not conflict:
        return None

    conflict.resolved = True
    conflict.resolution_choice = resolution_choice

    for req in project.requirements:
        if req.id in (conflict.node_a_id, conflict.node_b_id) and req.status == 'CONFLICT':
            req.status = 'CONFIRMED'
            req.approved = False
            req.is_blocker = False
            if keep_statement:
                req.statement = keep_statement

    project.clarity_score = compute_clarity_score(project)
    project.updated_at = now_iso()
    return save_project(db, project)


def update_section_in_project(
    db: sqlite3.Connection,
    project: ProjectRecord | str,
    section_key: str,
    content: str,
    *,
    section_definitions: Optional[tuple[tuple[str, str], ...]] = None,
) -> Optional[ProjectRecord]:
    if isinstance(project, str):
        loaded = get_project(db, project)
        if not loaded:
            return None
        project = loaded
    target = next((s for s in project.sections if s.key == section_key), None)
    if not target and section_definitions:
        for number, (key, title) in enumerate(section_definitions, start=1):
            if key == section_key:
                target = BriefSection(number=number, key=key, title=title, content='')
                project.sections.append(target)
                project.sections.sort(key=lambda item: item.number)
                break
    if not target:
        return None

    target.content = content
    project.updated_at = now_iso()
    return save_project(db, project)


# ── Project Agent Conversation Persistence ───────────────────────────────────


def get_project_agent_messages(
    db: sqlite3.Connection,
    project_id: str,
) -> List[ProjectAgentMessage]:
    row = db.execute(
        'SELECT messages_json FROM agent_conversations WHERE project_id = ?',
        (project_id,),
    ).fetchone()
    if not row:
        return []
    raw_items = json.loads(row['messages_json'])
    return [ProjectAgentMessage.model_validate(item) for item in raw_items]


def save_project_agent_messages(
    db: sqlite3.Connection,
    project_id: str,
    messages: List[ProjectAgentMessage],
) -> List[ProjectAgentMessage]:
    trimmed = messages[-40:]
    payload = json.dumps([msg.model_dump() for msg in trimmed], ensure_ascii=False)
    db.execute(
        """
        INSERT INTO agent_conversations (project_id, messages_json, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(project_id) DO UPDATE SET
            messages_json = excluded.messages_json,
            updated_at = excluded.updated_at
        """,
        (project_id, payload, now_iso()),
    )
    db.commit()
    return trimmed


# ── Code Builder Build Persistence ───────────────────────────────────────────


def list_agent_builds(
    db: sqlite3.Connection,
    linked_project_id: Optional[str] = None,
) -> List[AgentBuildRecord]:
    if linked_project_id:
        rows = db.execute(
            'SELECT payload_json FROM agent_builds WHERE linked_project_id = ? ORDER BY updated_at DESC',
            (linked_project_id,),
        ).fetchall()
    else:
        rows = db.execute(
            'SELECT payload_json FROM agent_builds ORDER BY updated_at DESC'
        ).fetchall()
    return [AgentBuildRecord.model_validate_json(row['payload_json']) for row in rows]


def get_agent_build(
    db: sqlite3.Connection,
    build_id: str,
) -> Optional[AgentBuildRecord]:
    row = db.execute(
        'SELECT payload_json FROM agent_builds WHERE id = ?',
        (build_id,),
    ).fetchone()
    if not row:
        return None
    return AgentBuildRecord.model_validate_json(row['payload_json'])


def agent_build_access_allowed(
    db: sqlite3.Connection,
    record: AgentBuildRecord,
    user_id: str,
) -> bool:
    if record.created_by == user_id:
        return True
    if not record.linked_project_id:
        return False
    membership = db.execute(
        'SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?',
        (record.linked_project_id, user_id),
    ).fetchone()
    return membership is not None


def save_agent_build(
    db: sqlite3.Connection,
    record: AgentBuildRecord,
) -> AgentBuildRecord:
    payload_data = record.model_dump(mode='json')
    payload_data['created_by'] = record.created_by
    payload = json.dumps(payload_data)
    db.execute(
        """
        INSERT INTO agent_builds (id, linked_project_id, title, payload_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            linked_project_id = excluded.linked_project_id,
            title = excluded.title,
            payload_json = excluded.payload_json,
            updated_at = excluded.updated_at
        """,
        (
            record.id,
            record.linked_project_id,
            record.title,
            payload,
            record.created_at,
            record.updated_at,
        ),
    )
    db.commit()
    return record


def delete_agent_build(db: sqlite3.Connection, build_id: str) -> bool:
    cur = db.execute('DELETE FROM agent_builds WHERE id = ?', (build_id,))
    db.commit()
    return cur.rowcount > 0


# ── Versioned 12-Section Brief Snapshots ─────────────────────────────────────


def create_brief_version(
    db: sqlite3.Connection,
    project: ProjectRecord,
    *,
    created_by: str = 'system',
    note: str = '',
) -> dict:
    row = db.execute(
        'SELECT COALESCE(MAX(version_number), 0) AS max_v FROM brief_versions WHERE project_id = ?',
        (project.id,),
    ).fetchone()
    next_version = int(row['max_v']) + 1
    version_id = f'bv-{uuid.uuid4().hex[:10]}'
    created_at = now_iso()
    sections_json = json.dumps(
        [sec.model_dump() for sec in project.sections],
        ensure_ascii=False,
    )
    db.execute(
        """
        INSERT INTO brief_versions
            (id, project_id, version_number, clarity_score, created_by, note, sections_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            version_id,
            project.id,
            next_version,
            project.clarity_score,
            created_by,
            note.strip(),
            sections_json,
            created_at,
        ),
    )
    db.commit()
    return {
        'id': version_id,
        'project_id': project.id,
        'version_number': next_version,
        'clarity_score': project.clarity_score,
        'created_by': created_by,
        'note': note.strip(),
        'section_count': len(project.sections),
        'created_at': created_at,
    }


def list_brief_versions(db: sqlite3.Connection, project_id: str) -> list[dict]:
    rows = db.execute(
        """
        SELECT id, project_id, version_number, clarity_score, created_by, note, sections_json, created_at
        FROM brief_versions
        WHERE project_id = ?
        ORDER BY version_number DESC
        """,
        (project_id,),
    ).fetchall()
    result = []
    for row in rows:
        sections = json.loads(row['sections_json'])
        result.append({
            'id': row['id'],
            'project_id': row['project_id'],
            'version_number': row['version_number'],
            'clarity_score': row['clarity_score'],
            'created_by': row['created_by'],
            'note': row['note'],
            'section_count': len(sections),
            'created_at': row['created_at'],
        })
    return result


def restore_brief_version(
    db: sqlite3.Connection,
    project_id: str,
    version_id: str,
) -> Optional[ProjectRecord]:
    project = get_project(db, project_id)
    if not project:
        return None
    row = db.execute(
        'SELECT sections_json FROM brief_versions WHERE id = ? AND project_id = ?',
        (version_id, project_id),
    ).fetchone()
    if not row:
        return None
    raw_sections = json.loads(row['sections_json'])
    project.sections = [BriefSection.model_validate(item) for item in raw_sections]
    project.updated_at = now_iso()
    return save_project(db, project)
