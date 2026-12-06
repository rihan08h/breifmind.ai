import sqlite3
from typing import List, Optional

from .schemas import ProjectRecord, ProjectSummary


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


def list_projects(db: sqlite3.Connection) -> List[ProjectSummary]:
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
    cur = db.execute('DELETE FROM projects WHERE id = ?', (project_id,))
    db.commit()
    return cur.rowcount > 0


def compute_clarity_score(project: ProjectRecord) -> int:
    """Deterministic score helper based on requirement coverage and unresolved conflicts."""
    total = len(project.requirements)
    if total == 0:
        return 0
    confirmed = sum(1 for r in project.requirements if r.status == 'CONFIRMED')
    unresolved_conflicts = sum(1 for c in project.conflicts if not c.resolved)
    base_pct = round((confirmed / total) * 100)
    penalty = unresolved_conflicts * 15
    return max(5, min(100, base_pct - penalty))
