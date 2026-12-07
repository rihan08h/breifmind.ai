"""Celery worker app backed by Redis for asynchronous Phase B/C engineering builds."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

REDIS_URL = os.getenv('REDIS_URL', 'redis://localhost:6379/0')

try:
    from celery import Celery
except ImportError:  # pragma: no cover - optional when running without Celery locally
    Celery = None  # type: ignore[assignment]

celery_app = (
    Celery('briefmind', broker=REDIS_URL, backend=REDIS_URL)
    if Celery is not None
    else None
)

if celery_app is not None:
    celery_app.conf.update(
        task_serializer='json',
        result_serializer='json',
        accept_content=['json'],
        task_track_started=True,
        task_time_limit=600,
        worker_prefetch_multiplier=1,
    )

    @celery_app.task(name='briefmind.run_engineering_pipeline')
    def run_engineering_pipeline_task(
        *,
        build_id: str,
        brief: dict[str, Any],
        execute_in_sandbox: bool = True,
        max_repair_attempts: int = 2,
    ) -> dict[str, Any]:
        from CodeFolder.pipeline import run_engineering_pipeline
        from CodeFolder.workspace import IsolatedWorkspace
        from .coding_agent import PROJECTS_ROOT

        ws = IsolatedWorkspace(build_id, PROJECTS_ROOT)
        report = run_engineering_pipeline(
            workspace=ws,
            brief=brief,
            execute_in_sandbox=execute_in_sandbox,
            max_repair_attempts=max_repair_attempts,
        )
        return {
            'build_id': report.build_id,
            'status': report.status,
            'files': report.files,
            'traceability': report.traceability,
            'attempts': report.attempts,
            'logs': report.logs,
            'error': report.error,
        }
