"""Background Phase B/C Engineering Pipeline job manager with live SSE event streaming."""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Optional

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from CodeFolder.delivery import package_delivery_zip
from CodeFolder.pipeline import PipelineReport, run_engineering_pipeline
from CodeFolder.workspace import IsolatedWorkspace, new_build_id

from .coding_agent import AgentWorkspace, PROJECTS_ROOT
from .database import db_session
from .repository import now_iso, save_agent_build
from .schemas import AgentBuildRecord, ProjectAgentMessage, ProjectRecord


@dataclass
class PipelineJob:
    job_id: str
    project_id: str
    build_id: str
    status: str = 'queued'  # queued | running | verified | partial | failed
    events: list[dict[str, Any]] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    traceability: dict[str, list[str]] = field(default_factory=dict)
    logs: list[dict[str, Any]] = field(default_factory=list)
    error: Optional[str] = None
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    report: Optional[PipelineReport] = None
    _condition: threading.Condition = field(default_factory=threading.Condition, repr=False)

    def emit(self, stage: str, data: dict[str, Any]) -> None:
        event = {
            'seq': len(self.events) + 1,
            'stage': stage,
            'timestamp': now_iso(),
            'data': data,
        }
        with self._condition:
            self.events.append(event)
            self.updated_at = event['timestamp']
            self._condition.notify_all()

    def finish(
        self,
        *,
        status: str,
        report: Optional[PipelineReport] = None,
        error: Optional[str] = None,
    ) -> None:
        with self._condition:
            self.status = status
            self.report = report
            self.error = error
            if report:
                self.files = report.files
                self.traceability = report.traceability
                self.logs = report.logs
            self.updated_at = now_iso()
            self.events.append({
                'seq': len(self.events) + 1,
                'stage': 'done',
                'timestamp': self.updated_at,
                'data': {
                    'status': status,
                    'build_id': self.build_id,
                    'file_count': len(self.files),
                    'error': error,
                },
            })
            self._condition.notify_all()

    def to_dict(self) -> dict[str, Any]:
        return {
            'job_id': self.job_id,
            'project_id': self.project_id,
            'build_id': self.build_id,
            'status': self.status,
            'files': self.files,
            'traceability': self.traceability,
            'logs': self.logs,
            'events': self.events,
            'error': self.error,
            'created_at': self.created_at,
            'updated_at': self.updated_at,
        }


_JOBS: dict[str, PipelineJob] = {}
_JOBS_LOCK = threading.Lock()


def get_job(job_id: str) -> Optional[PipelineJob]:
    with _JOBS_LOCK:
        return _JOBS.get(job_id)


def start_pipeline_job(
    project: ProjectRecord,
    *,
    execute_in_sandbox: bool = True,
    max_repair_attempts: int = 2,
) -> PipelineJob:
    job_id = f'job-{uuid.uuid4().hex[:12]}'
    build_id = new_build_id()
    job = PipelineJob(job_id=job_id, project_id=project.id, build_id=build_id)
    with _JOBS_LOCK:
        _JOBS[job_id] = job

    brief_payload = project.model_dump()

    def _worker() -> None:
        job.status = 'running'
        job.emit('started', {'project_id': project.id, 'build_id': build_id})
        ws = IsolatedWorkspace(build_id, PROJECTS_ROOT)
        try:
            report = run_engineering_pipeline(
                workspace=ws,
                brief=brief_payload,
                max_repair_attempts=max_repair_attempts,
                execute_in_sandbox=execute_in_sandbox,
                on_progress=job.emit,
            )
            AgentWorkspace(build_id, persist=True).sync_to_database(replace=True)
            timestamp = now_iso()
            with db_session() as db:
                save_agent_build(
                    db,
                    AgentBuildRecord(
                        id=build_id,
                        linked_project_id=project.id,
                        title=f'{project.title} (Pipeline)',
                        files=report.files,
                        messages=[
                            ProjectAgentMessage(
                                role='assistant',
                                content=(
                                    f'Phase B/C engineering pipeline finished with status **{report.status}** '
                                    f'({len(report.files)} files generated).'
                                ),
                                created_at=timestamp,
                            )
                        ],
                        model_used='LLM.router',
                        created_at=timestamp,
                        updated_at=timestamp,
                    ),
                )
            job.finish(status=report.status, report=report, error=report.error)
        except Exception as exc:  # noqa: BLE001
            job.finish(status='failed', error=str(exc)[:300])

    thread = threading.Thread(target=_worker, name=f'briefmind-{job_id}', daemon=True)
    thread.start()
    return job


async def stream_job_events(job: PipelineJob) -> AsyncIterator[dict[str, str]]:
    """Yield SSE event dicts for sse-starlette until the job reaches a terminal state."""
    cursor = 0
    while True:
        while cursor < len(job.events):
            ev = job.events[cursor]
            cursor += 1
            yield {
                'id': str(ev['seq']),
                'event': ev['stage'],
                'data': json.dumps(ev, ensure_ascii=False),
            }
            if ev['stage'] == 'done':
                return
        if job.status in ('verified', 'partial', 'failed'):
            return
        await asyncio.sleep(0.25)


def build_job_delivery_zip(job: PipelineJob) -> tuple[bytes, str]:
    ws = IsolatedWorkspace(job.build_id, PROJECTS_ROOT)
    return package_delivery_zip(ws, job.report)
