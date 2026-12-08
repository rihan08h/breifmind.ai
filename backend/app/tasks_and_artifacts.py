"""Persistent Agent Manager Tasks, Versioned Artifacts, and Real Workspace Diff/Changes."""
from __future__ import annotations

import difflib
import json
import sqlite3
import uuid
from typing import Any, Literal, Optional

from .coding_agent import AgentWorkspace
from .repository import now_iso

TaskStatus = Literal[
    'QUEUED',
    'PLANNING',
    'AWAITING_REVIEW',
    'RUNNING',
    'BUILDING',
    'TESTING',
    'REPAIRING',
    'COMPLETED',
    'PARTIAL',
    'FAILED',
    'CANCELLED',
]

ArtifactKind = Literal[
    'requirement_report',
    'engineering_brief',
    'implementation_plan',
    'task_checklist',
    'changes_overview',
    'file_diff',
    'build_report',
    'test_report',
    'browser_verification',
    'traceability_matrix',
    'deployment_guide',
]


# --------------------------------------------------------------------------- #
# Persistent Agent Tasks
# --------------------------------------------------------------------------- #

def create_agent_task(
    db: sqlite3.Connection,
    *,
    project_id: Optional[str],
    build_id: Optional[str],
    title: str,
    mode: Literal['planning', 'execution'] = 'planning',
    model_preference: str = 'auto',
    prompt: str = '',
    created_by: str = 'workspace-user',
) -> dict[str, Any]:
    task_id = f'task-{uuid.uuid4().hex[:10]}'
    ts = now_iso()
    status: TaskStatus = 'PLANNING' if mode == 'planning' else 'QUEUED'
    payload = {
        'prompt': prompt.strip(),
        'events': [{'stage': status, 'message': 'Task created', 'timestamp': ts}],
        'error': None,
    }
    db.execute(
        """
        INSERT INTO agent_tasks
            (id, project_id, build_id, title, mode, model_preference, status,
             plan_artifact_id, payload_json, created_by, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            task_id,
            project_id,
            build_id,
            title.strip() or 'Untitled agent task',
            mode,
            model_preference or 'auto',
            status,
            None,
            json.dumps(payload, ensure_ascii=False),
            created_by,
            ts,
            ts,
        ),
    )
    db.commit()
    return get_agent_task(db, task_id)  # type: ignore[return-value]


def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
    payload = json.loads(row['payload_json'])
    return {
        'id': row['id'],
        'project_id': row['project_id'],
        'build_id': row['build_id'],
        'title': row['title'],
        'mode': row['mode'],
        'model_preference': row['model_preference'],
        'status': row['status'],
        'plan_artifact_id': row['plan_artifact_id'],
        'prompt': payload.get('prompt', ''),
        'events': payload.get('events', []),
        'error': payload.get('error'),
        'result': payload.get('result'),
        'created_by': row['created_by'],
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
    }


def list_agent_tasks(
    db: sqlite3.Connection,
    *,
    project_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    if project_id:
        rows = db.execute(
            'SELECT * FROM agent_tasks WHERE project_id = ? ORDER BY updated_at DESC',
            (project_id,),
        ).fetchall()
    else:
        rows = db.execute('SELECT * FROM agent_tasks ORDER BY updated_at DESC LIMIT 100').fetchall()
    return [_row_to_task(r) for r in rows]


def list_active_build_tasks(db: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = db.execute(
        """
        SELECT * FROM agent_tasks
        WHERE mode = 'execution'
          AND title LIKE 'Build %'
          AND status IN ('QUEUED', 'PLANNING', 'RUNNING', 'BUILDING', 'TESTING', 'REPAIRING')
        ORDER BY updated_at DESC
        """
    ).fetchall()
    return [_row_to_task(row) for row in rows]


def get_agent_task(db: sqlite3.Connection, task_id: str) -> Optional[dict[str, Any]]:
    row = db.execute('SELECT * FROM agent_tasks WHERE id = ?', (task_id,)).fetchone()
    return _row_to_task(row) if row else None


def update_agent_task_status(
    db: sqlite3.Connection,
    task_id: str,
    *,
    status: TaskStatus,
    message: str = '',
    plan_artifact_id: Optional[str] = None,
    build_id: Optional[str] = None,
    error: Optional[str] = None,
    result: Optional[dict[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    row = db.execute('SELECT * FROM agent_tasks WHERE id = ?', (task_id,)).fetchone()
    if not row:
        return None
    ts = now_iso()
    payload = json.loads(row['payload_json'])
    payload.setdefault('events', []).append({
        'stage': status,
        'message': message or f'Transitioned to {status}',
        'timestamp': ts,
    })
    if error is not None:
        payload['error'] = error
    if result is not None:
        payload['result'] = result
    db.execute(
        """
        UPDATE agent_tasks
        SET status = ?,
            plan_artifact_id = COALESCE(?, plan_artifact_id),
            build_id = COALESCE(?, build_id),
            payload_json = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (status, plan_artifact_id, build_id, json.dumps(payload, ensure_ascii=False), ts, task_id),
    )
    db.commit()
    return get_agent_task(db, task_id)


def recover_interrupted_build_tasks(db: sqlite3.Connection) -> int:
    """Mark in-process build tasks left active by a backend restart as failed."""
    interrupted = list_active_build_tasks(db)
    for task in interrupted:
        update_agent_task_status(
            db,
            task['id'],
            status='FAILED',
            message='Build interrupted because the backend restarted.',
            error='The backend restarted before this in-process build completed.',
        )
    return len(interrupted)


# --------------------------------------------------------------------------- #
# Versioned Artifacts
# --------------------------------------------------------------------------- #

def save_artifact(
    db: sqlite3.Connection,
    *,
    project_id: str,
    kind: ArtifactKind,
    title: str,
    content: dict[str, Any],
    task_id: Optional[str] = None,
    created_by: str = 'system',
) -> dict[str, Any]:
    row = db.execute(
        'SELECT COALESCE(MAX(version), 0) AS max_v FROM artifacts WHERE project_id = ? AND kind = ?',
        (project_id, kind),
    ).fetchone()
    next_version = int(row['max_v']) + 1
    art_id = f'art-{uuid.uuid4().hex[:10]}'
    ts = now_iso()
    db.execute(
        """
        INSERT INTO artifacts (id, project_id, task_id, kind, title, version, content_json, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            art_id,
            project_id,
            task_id,
            kind,
            title.strip(),
            next_version,
            json.dumps(content, ensure_ascii=False),
            created_by,
            ts,
        ),
    )
    db.commit()
    return {
        'id': art_id,
        'project_id': project_id,
        'task_id': task_id,
        'kind': kind,
        'title': title.strip(),
        'version': next_version,
        'content': content,
        'created_by': created_by,
        'created_at': ts,
    }


def list_artifacts(db: sqlite3.Connection, project_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        'SELECT * FROM artifacts WHERE project_id = ? ORDER BY created_at DESC',
        (project_id,),
    ).fetchall()
    return [
        {
            'id': r['id'],
            'project_id': r['project_id'],
            'task_id': r['task_id'],
            'kind': r['kind'],
            'title': r['title'],
            'version': r['version'],
            'content': json.loads(r['content_json']),
            'created_by': r['created_by'],
            'created_at': r['created_at'],
        }
        for r in rows
    ]


# --------------------------------------------------------------------------- #
# Real Workspace Snapshots, Change Detection & Unified Diffs
# --------------------------------------------------------------------------- #

def capture_workspace_snapshot(
    db: sqlite3.Connection,
    build_id: str,
    *,
    label: str = 'checkpoint',
) -> dict[str, Any]:
    ws = AgentWorkspace(build_id)
    files_map: dict[str, str] = {}
    for path in ws.list_files():
        res = ws.read_file(path)
        if 'content' in res:
            files_map[path] = res['content']
    snap_id = f'snap-{uuid.uuid4().hex[:10]}'
    ts = now_iso()
    db.execute(
        'INSERT INTO workspace_snapshots (id, build_id, label, files_json, created_at) VALUES (?, ?, ?, ?, ?)',
        (snap_id, build_id, label, json.dumps(files_map, ensure_ascii=False), ts),
    )
    db.commit()
    return {'id': snap_id, 'build_id': build_id, 'label': label, 'file_count': len(files_map), 'created_at': ts}


def compute_workspace_changes(db: sqlite3.Connection, build_id: str) -> dict[str, Any]:
    """Compare current workspace files against the latest checkpoint snapshot (real unified diffs)."""
    ws = AgentWorkspace(build_id)
    current: dict[str, str] = {}
    for path in ws.list_files():
        res = ws.read_file(path)
        if 'content' in res:
            current[path] = res['content']

    row = db.execute(
        'SELECT id, label, files_json, created_at FROM workspace_snapshots WHERE build_id = ? ORDER BY created_at DESC LIMIT 1',
        (build_id,),
    ).fetchone()
    baseline: dict[str, str] = json.loads(row['files_json']) if row else {}

    changes: list[dict[str, Any]] = []
    all_paths = sorted(set(current.keys()) | set(baseline.keys()))
    for path in all_paths:
        in_base = path in baseline
        in_curr = path in current
        if not in_base and in_curr:
            diff_lines = list(
                difflib.unified_diff(
                    [],
                    current[path].splitlines(),
                    fromfile='/dev/null',
                    tofile=f'b/{path}',
                    lineterm='',
                )
            )
            changes.append({'path': path, 'status': 'added', 'diff': '\n'.join(diff_lines)})
        elif in_base and not in_curr:
            diff_lines = list(
                difflib.unified_diff(
                    baseline[path].splitlines(),
                    [],
                    fromfile=f'a/{path}',
                    tofile='/dev/null',
                    lineterm='',
                )
            )
            changes.append({'path': path, 'status': 'deleted', 'diff': '\n'.join(diff_lines)})
        elif baseline[path] != current[path]:
            diff_lines = list(
                difflib.unified_diff(
                    baseline[path].splitlines(),
                    current[path].splitlines(),
                    fromfile=f'a/{path}',
                    tofile=f'b/{path}',
                    lineterm='',
                )
            )
            changes.append({'path': path, 'status': 'modified', 'diff': '\n'.join(diff_lines)})

    return {
        'build_id': build_id,
        'baseline_snapshot_id': row['id'] if row else None,
        'baseline_label': row['label'] if row else None,
        'baseline_created_at': row['created_at'] if row else None,
        'total_changes': len(changes),
        'changes': changes,
    }


def revert_workspace_file(db: sqlite3.Connection, build_id: str, file_path: str) -> dict[str, Any]:
    row = db.execute(
        'SELECT files_json FROM workspace_snapshots WHERE build_id = ? ORDER BY created_at DESC LIMIT 1',
        (build_id,),
    ).fetchone()
    if not row:
        raise ValueError('No baseline checkpoint exists for this workspace.')
    baseline: dict[str, str] = json.loads(row['files_json'])
    ws = AgentWorkspace(build_id)
    if file_path in baseline:
        ws.write_file(file_path, baseline[file_path])
        return {'path': file_path, 'action': 'restored'}
    ws.delete_file(file_path)
    return {'path': file_path, 'action': 'deleted'}
