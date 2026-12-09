"""Regression tests for asynchronous autonomous-build lifecycle:
- Atomic idempotency-key enforcement (no duplicate tasks)
- Stale / interrupted build recovery after server restart
- Cooperative cancellation detection
- Granular stage progress, model/provider, file count, and heartbeat persistence
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import database
from app.tasks_and_artifacts import (
    create_agent_task,
    get_agent_task,
    get_agent_task_by_idempotency_key,
    is_task_cancelled,
    list_active_build_tasks,
    mark_abandoned_build_tasks,
    update_agent_task_status,
)


class TestAsyncBuildLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = database.DB_PATH
        database.DB_PATH = Path(self._tmpdir.name) / 'test_async_build.db'
        database._INITIALIZED_DATABASES.clear()
        database.init_db()
        self.db = database.get_connection()

    def tearDown(self) -> None:
        self.db.close()
        database.DB_PATH = self._orig_db_path
        database._INITIALIZED_DATABASES.clear()
        self._tmpdir.cleanup()

    def test_idempotency_key_prevents_duplicate_tasks(self) -> None:
        key = 'proj-calc:idem-001'
        first = create_agent_task(
            self.db,
            project_id='proj-calc',
            build_id='build-calc',
            title='Build Calculator',
            mode='execution',
            prompt='Build calculator',
            idempotency_key=key,
        )
        second = create_agent_task(
            self.db,
            project_id='proj-calc',
            build_id='build-calc',
            title='Build Calculator',
            mode='execution',
            prompt='Build calculator',
            idempotency_key=key,
        )
        self.assertEqual(first['id'], second['id'])
        fetched = get_agent_task_by_idempotency_key(self.db, key)
        self.assertIsNotNone(fetched)
        assert fetched is not None
        self.assertEqual(fetched['id'], first['id'])

    def test_progress_stages_and_metadata_persisted(self) -> None:
        task = create_agent_task(
            self.db,
            project_id='proj-dash',
            build_id='build-dash',
            title='Build Task Dashboard',
            mode='execution',
            idempotency_key='proj-dash:idem-002',
        )
        updated = update_agent_task_status(
            self.db,
            task['id'],
            status='BUILDING',
            stage_code='generating_code',
            stage_label='Generating source code',
            model_used='gemini-3.5-flash-lite',
            provider='gemini',
            file_count=5,
            message='Generated 5 files',
        )
        assert updated is not None
        self.assertEqual(updated['stage_code'], 'generating_code')
        self.assertEqual(updated['stage_label'], 'Generating source code')
        self.assertEqual(updated['model_used'], 'gemini-3.5-flash-lite')
        self.assertEqual(updated['provider'], 'gemini')
        self.assertEqual(updated['file_count'], 5)
        self.assertIsNotNone(updated['heartbeat_at'])

    def test_cancellation_flag_and_interrupted_recovery(self) -> None:
        task = create_agent_task(
            self.db,
            project_id='proj-cancel',
            build_id='build-cancel',
            title='Build Cancel App',
            mode='execution',
        )
        self.assertFalse(is_task_cancelled(self.db, task['id']))
        update_agent_task_status(self.db, task['id'], status='CANCELLED', message='User cancelled')
        self.assertTrue(is_task_cancelled(self.db, task['id']))

        # Simulate orphaned active build interrupted by server restart
        orphan = create_agent_task(
            self.db,
            project_id='proj-orphan',
            build_id='build-orphan',
            title='Build Orphan App',
            mode='execution',
        )
        update_agent_task_status(self.db, orphan['id'], status='BUILDING', message='Mid-build')
        self.assertEqual(len(list_active_build_tasks(self.db)), 1)

        recovered = mark_abandoned_build_tasks(self.db, force_all=True)
        self.assertIn(orphan['id'], recovered)
        self.assertEqual(len(list_active_build_tasks(self.db)), 0)
        reloaded = get_agent_task(self.db, orphan['id'])
        assert reloaded is not None
        self.assertEqual(reloaded['status'], 'FAILED')
        self.assertIn('interrupted', (reloaded['error'] or '').lower())


if __name__ == '__main__':
    unittest.main()
