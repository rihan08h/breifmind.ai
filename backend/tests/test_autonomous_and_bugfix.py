"""Regression tests for:
1. 'str' object has no attribute 'sections' bug in update_section_in_project / update_brief_section.
2. Strict human-approval readiness gate (never auto-approves AI requirements).
3. Explicit user approval unlocking autonomous build readiness.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import Request, HTTPException

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import tempfile
from app import database
from app import main
from app.ai_interface import BRIEF_SECTIONS
from app.intelligence import analyze_project_intelligence
from app.schemas import BriefSection, ProjectRecord, RequirementNode
from app.repository import save_project, update_section_in_project
from app.tasks_and_artifacts import (
    create_agent_task,
    get_agent_task,
    list_active_build_tasks,
    recover_interrupted_build_tasks,
    save_artifact,
    update_agent_task_status,
)


class TestAutonomousAndBugfix(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = database.DB_PATH
        database.DB_PATH = Path(self._tmpdir.name) / 'test_briefmind.db'
        database.init_db()
        self.db = database.get_connection()

    def tearDown(self) -> None:
        self.db.close()
        database.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def _create_sample_project(self, pid: str = 'proj-test-sections') -> ProjectRecord:
        proj = ProjectRecord(
            id=pid,
            title='Expense Tracker',
            domain='Finance',
            stage='VALIDATION',
            clarity_score=75,
            original_prompt='Build a personal expense tracker with monthly budgets and CSV export.',
            discovery_summary='Personal expense tracker with monthly budgets and CSV export.',
            requirements=[
                RequirementNode(
                    id='req-1',
                    code='REQ-01',
                    category='Functional',
                    statement='Users can log daily expenses with category and amount.',
                    status='CONFIRMED',
                    approved=False,
                    provenance='Client Stated',
                    is_blocker=False,
                ),
                RequirementNode(
                    id='req-2',
                    code='REQ-02',
                    category='Functional',
                    statement='Users can export monthly expenses to CSV.',
                    status='CONFIRMED',
                    approved=False,
                    provenance='Client Stated',
                    is_blocker=False,
                ),
            ],
            questions=[],
            conflicts=[],
            sections=[],
            created_at='2026-01-01T00:00:00Z',
            updated_at='2026-01-01T00:00:00Z',
        )
        return save_project(self.db, proj)

    def test_update_section_in_project_accepts_str_project_id(self) -> None:
        proj = self._create_sample_project()
        # Previously raised: AttributeError: 'str' object has no attribute 'sections'
        updated = update_section_in_project(
            self.db,
            proj.id,
            'overview',
            '## Overview\nPersonal expense tracker.',
            section_definitions=BRIEF_SECTIONS,
        )
        self.assertIsNotNone(updated)
        assert updated is not None
        self.assertEqual(len(updated.sections), 1)
        self.assertEqual(updated.sections[0].key, 'overview')
        self.assertIn('Personal expense tracker', updated.sections[0].content)

    def test_readiness_gate_blocks_until_explicit_human_approval(self) -> None:
        proj = self._create_sample_project('proj-test-gate')
        intel_before = analyze_project_intelligence(proj, db=self.db)
        self.assertFalse(intel_before['validation_gate']['development_ready'])
        self.assertTrue(len(intel_before['validation_gate']['blocking_reasons']) > 0)

        # Explicitly approve requirements
        for r in proj.requirements:
            r.approved = True
        saved = save_project(self.db, proj)
        intel_after = analyze_project_intelligence(saved, db=self.db)
        self.assertTrue(intel_after['validation_gate']['development_ready'])
        self.assertEqual(intel_after['validation_gate']['blocking_reasons'], [])

    def test_autonomous_task_and_artifact_lifecycle_signatures(self) -> None:
        proj = self._create_sample_project('proj-test-task-sig')
        task = create_agent_task(
            self.db,
            project_id=proj.id,
            build_id=None,
            title=f'Build {proj.title}',
            mode='execution',
            prompt='Implement verified spec',
        )
        artifact = save_artifact(
            self.db,
            project_id=proj.id,
            task_id=task['id'],
            kind='implementation_plan',
            title=f'Implementation Plan — {proj.title}',
            content={'markdown': '# Plan'},
        )
        updated = update_agent_task_status(
            self.db,
            task['id'],
            status='COMPLETED',
            plan_artifact_id=artifact['id'],
            build_id='build-test123',
            message='Autonomous build completed',
            result={'build': {'id': 'build-test123', 'files': ['index.html']}},
        )
        self.assertIsNotNone(updated)
        assert updated is not None
        self.assertEqual(updated['status'], 'COMPLETED')
        self.assertEqual(updated['plan_artifact_id'], artifact['id'])
        self.assertEqual(
            updated['result'],
            {'build': {'id': 'build-test123', 'files': ['index.html']}},
        )

    def test_interrupted_build_recovery_preserves_task_and_releases_build_guard(self) -> None:
        project = self._create_sample_project('proj-test-recovery')
        task = create_agent_task(
            self.db,
            project_id=project.id,
            build_id='build-recovery-test',
            title=f'Build {project.title}',
            mode='execution',
            prompt='Build the project',
        )
        completed_task = create_agent_task(
            self.db,
            project_id=project.id,
            build_id='build-recovery-completed',
            title=f'Build {project.title}',
            mode='execution',
            prompt='Build the project',
        )
        update_agent_task_status(self.db, completed_task['id'], status='COMPLETED')

        recovered = recover_interrupted_build_tasks(self.db)

        self.assertEqual(recovered, 1)
        updated = get_agent_task(self.db, task['id'])
        self.assertIsNotNone(updated)
        assert updated is not None
        self.assertEqual(updated['status'], 'FAILED')
        self.assertIn('backend restarted', updated['error'])
        completed = get_agent_task(self.db, completed_task['id'])
        self.assertIsNotNone(completed)
        assert completed is not None
        self.assertEqual(completed['status'], 'COMPLETED')
        self.assertEqual(list_active_build_tasks(self.db), [])

    def test_autonomous_build_is_queued_before_agent_work_starts(self) -> None:
        project = self._create_sample_project('proj-test-async-build')
        for requirement in project.requirements:
            requirement.approved = True
        save_project(self.db, project)

        background_tasks = self.enterContext(patch('app.main._spawn_autonomous_build_worker'))
        with patch(
            'app.main.analyze_project_intelligence',
            return_value={
                'validation_gate': {
                    'development_ready': True,
                    'blocking_reasons': [],
                }
            },
        ):
            response = asyncio.run(
                main.api_autonomous_build(
                    project.id,
                    main.AutonomousBuildRequest(build_id='build-async-test'),
                    Request({'type': 'http', 'headers': []}),
                    user=None, db=self.db,
                )
            )

        self.assertEqual(response['status'], 'PLANNING')
        self.assertEqual(background_tasks.call_count, 1)
        task = get_agent_task(self.db, response['task_id'])
        self.assertIsNotNone(task)
        assert task is not None
        self.assertEqual(task['status'], 'PLANNING')

        duplicate_background_tasks = self.enterContext(patch('app.main._spawn_autonomous_build_worker'))
        with patch(
            'app.main.analyze_project_intelligence',
            return_value={
                'validation_gate': {
                    'development_ready': True,
                    'blocking_reasons': [],
                }
            },
        ):
            duplicate_response = asyncio.run(
                main.api_autonomous_build(
                    project.id,
                    main.AutonomousBuildRequest(build_id='build-async-test'),
                    Request({'type': 'http', 'headers': []}),
                    user=None, db=self.db,
                )
            )

        self.assertTrue(duplicate_response['reused'])
        self.assertEqual(duplicate_response['task_id'], response['task_id'])
        self.assertEqual(duplicate_background_tasks.call_count, 0)

    def test_autonomous_build_blocks_a_different_project_while_one_is_active(self) -> None:
        running_project = self._create_sample_project('proj-test-running-build')
        waiting_project = self._create_sample_project('proj-test-waiting-build')
        waiting_project.title = 'Todo App'
        for requirement in waiting_project.requirements:
            requirement.approved = True
        save_project(self.db, waiting_project)

        create_agent_task(
            self.db,
            project_id=running_project.id,
            build_id='build-running-test',
            title=f'Build {running_project.title}',
            mode='execution',
            prompt='Build the running project',
        )
        background_tasks = self.enterContext(patch('app.main._spawn_autonomous_build_worker'))
        with patch(
            'app.main.analyze_project_intelligence',
            return_value={
                'validation_gate': {
                    'development_ready': True,
                    'blocking_reasons': [],
                }
            },
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(
                    main.api_autonomous_build(
                        waiting_project.id,
                        main.AutonomousBuildRequest(build_id='build-waiting-test'),
                        Request({'type': 'http', 'headers': []}),
                        user=None, db=self.db,
                    )
                )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn('Expense Tracker', raised.exception.detail['message'])
        self.assertEqual(background_tasks.call_count, 0)

    def _queue_autonomous_task(self, project_id: str):
        project = self._create_sample_project(project_id)
        project.sections = [
            BriefSection(
                number=index,
                key=f'section-{index}',
                title=f'Section {index}',
                content='Verified project details.',
            )
            for index in range(1, 13)
        ]
        save_project(self.db, project)
        task = create_agent_task(
            self.db,
            project_id=project.id,
            build_id='build-autonomous-ready-test',
            title=f'Build {project.title}',
            mode='execution',
            prompt='Build the approved project',
        )
        artifact = save_artifact(
            self.db,
            project_id=project.id,
            task_id=task['id'],
            kind='implementation_plan',
            title='Implementation Plan',
            content={'markdown': '# Plan'},
        )
        return project, task, artifact

    def test_fast_agent_and_brief_overlap(self):
        import threading
        from uuid import uuid4
        project, task, artifact = self._queue_autonomous_task('proj-overlap')
        sections = project.sections
        project.sections = []
        for req in project.requirements:
            req.approved = True
        save_project(self.db, project)
        started = threading.Event()
        wrote = threading.Event()
        bid = 'build-' + uuid4().hex
        ws = main.AgentWorkspace(bid, persist=True, linked_project_id=project.id)

        def compile_brief(snapshot):
            started.set()
            assert wrote.wait(3)
            return sections

        async def generate(**kwargs):
            assert await asyncio.to_thread(started.wait, 3)
            ws.write_file('index.html', '<html><body>Test</body></html>')
            wrote.set()
            return dict(build_id=bid, answer='Done', files=['index.html'], model_used='test:code'), False

        try:
            with (patch.dict('os.environ', BRIEFMIND_PARALLEL_BRIEF='1'),
                  patch('app.main.compile_12_section_brief', side_effect=compile_brief) as compilation,
                  patch('app.main._generate_with_timeout_recovery', new=generate)):
                asyncio.run(main._run_autonomous_build_task(
                    project.id, task['id'], bid, None, False,
                    {'id': artifact['id']}, '# Plan', agent_mode='fast'))
            finished = get_agent_task(self.db, task['id'])
            self.assertEqual(finished['status'], 'COMPLETED', finished.get('error'))
            self.assertEqual(compilation.call_count, 1)
        finally:
            import shutil
            shutil.rmtree(ws.root, ignore_errors=True)

    def test_autonomous_build_fails_if_preview_http_health_is_not_verified(self) -> None:
        project, task, artifact = self._queue_autonomous_task('proj-preview-failed')

        test_root = Path(self._tmpdir.name)
        (test_root / 'index.html').write_text('<main>Test</main>', encoding='utf-8')

        class Workspace:
            root = test_root

            def __init__(self, _build_id, *, persist=False, linked_project_id=None):
                self.initial = linked_project_id is not None

            def list_files(self):
                return [] if self.initial else ['index.html']

            def sync_to_database(self, *, replace=False):
                return None

            def write_file(self, *_args):
                return {'written': 'docs/brief.md'}

        with (
            patch(
                'app.main.answer_with_agent_async',
                new_callable=AsyncMock,
                return_value={
                    'build_id': 'build-autonomous-ready-test',
                    'answer': 'Generated application.',
                    'files': ['index.html'],
                    'tool_trace': [],
                    'model_used': 'nvidia:nvidia-test-model',
                },
            ),
            patch('app.main.AgentWorkspace', Workspace),
            patch(
                'app.main._persist_agent_build',
                return_value=SimpleNamespace(
                    id='build-autonomous-ready-test',
                    files=['index.html'],
                ),
            ),
            patch('app.main.capture_workspace_snapshot'),
            patch(
                'app.main.live_preview_manager.start',
                return_value={
                    'running': True,
                    'workspace_synced': True,
                    'preview_healthy': False,
                    'preview_health_status': None,
                },
            ),
        ):
            asyncio.run(
                main._run_autonomous_build_task(
                    project.id,
                    task['id'],
                    'build-autonomous-ready-test',
                    None,
                    True,
                    {'id': artifact['id']},
                    '# Plan',
                )
            )

        failed = get_agent_task(self.db, task['id'])
        self.assertIsNotNone(failed)
        self.assertEqual(failed['status'], 'FAILED')
        self.assertIn('preview verification failed', failed['error'].lower())

    def test_autonomous_build_marks_ready_only_after_verified_preview(self) -> None:
        project, task, artifact = self._queue_autonomous_task('proj-preview-ready')

        test_root = Path(self._tmpdir.name)
        (test_root / 'index.html').write_text('<main>Test</main>', encoding='utf-8')

        class Workspace:
            root = test_root

            def __init__(self, _build_id, *, persist=False, linked_project_id=None):
                self.initial = linked_project_id is not None

            def list_files(self):
                return [] if self.initial else ['index.html']

            def sync_to_database(self, *, replace=False):
                return None

            def write_file(self, *_args):
                return {'written': 'docs/brief.md'}

        with (
            patch(
                'app.main.answer_with_agent_async',
                new_callable=AsyncMock,
                return_value={
                    'build_id': 'build-autonomous-ready-test',
                    'answer': 'Generated application.',
                    'files': ['index.html'],
                    'tool_trace': [],
                    'model_used': 'nvidia:nvidia-test-model',
                },
            ),
            patch('app.main.AgentWorkspace', Workspace),
            patch(
                'app.main._persist_agent_build',
                return_value=SimpleNamespace(
                    id='build-autonomous-ready-test',
                    files=['index.html'],
                ),
            ),
            patch('app.main.capture_workspace_snapshot'),
            patch(
                'app.main.live_preview_manager.start',
                return_value={
                    'running': True,
                    'workspace_synced': True,
                    'mode': 'e2b_private_browser', 'stage': 'preview_ready',
                    'ready': True, 'verified': True, 'viewer_available': True,
                    'preview_healthy': True,
                    'preview_health_status': 200,
                    'port': 5173,
                },
            ) as launch,
        ):
            asyncio.run(
                main._run_autonomous_build_task(
                    project.id,
                    task['id'],
                    'build-autonomous-ready-test',
                    None,
                    True,
                    {'id': artifact['id']},
                    '# Plan',
                    preview_owner='owner-123',
                )
            )

        launch.assert_called_once_with('build-autonomous-ready-test', owner_id='owner-123', force_restart=False)
        completed = get_agent_task(self.db, task['id'])
        self.assertIsNotNone(completed)
        self.assertEqual(completed['status'], 'COMPLETED')
        self.assertTrue(completed['result']['workspace_sync']['complete'])
        self.assertTrue(completed['result']['application_ready'])


if __name__ == '__main__':
    unittest.main()
