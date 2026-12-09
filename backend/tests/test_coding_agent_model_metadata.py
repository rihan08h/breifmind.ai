"""Regression tests for coding_agent.answer_with_agent_async model_used handling.

Ensures successful code generation never fails with NameError('MODEL') when
model_used is present, missing, empty, or None.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import coding_agent, database


class TestCodingAgentModelMetadata(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = database.DB_PATH
        self._orig_projects_root = coding_agent.PROJECTS_ROOT
        database.DB_PATH = Path(self._tmpdir.name) / 'test_model_meta.db'
        database._INITIALIZED_DATABASES.clear()
        database.init_db()
        coding_agent.PROJECTS_ROOT = Path(self._tmpdir.name) / 'generated_projects'
        coding_agent.PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        database.DB_PATH = self._orig_db_path
        coding_agent.PROJECTS_ROOT = self._orig_projects_root
        database._INITIALIZED_DATABASES.clear()
        self._tmpdir.cleanup()

    def _run_with_mock_result(self, mock_raw_result):
        async def _fake_invoke(workspace, message, history, **kwargs):
            workspace.write_file('index.html', '<!doctype html><html><body>ok</body></html>')
            return mock_raw_result

        with patch.object(coding_agent, '_invoke_agent', new=AsyncMock(side_effect=_fake_invoke)):
            return asyncio.run(
                coding_agent.answer_with_agent_async(
                    message='Build test app',
                    project_id='build-meta-test',
                    linked_project_id='proj-meta-test',
                )
            )

    def test_preserves_valid_model_used(self) -> None:
        res = self._run_with_mock_result({
            'answer': 'Generated index.html',
            'tool_trace': [],
            'model_used': 'gemini:gemini-3.5-flash-lite',
        })
        self.assertEqual(res['model_used'], 'gemini:gemini-3.5-flash-lite')
        self.assertIn('index.html', res['files'])

    def test_handles_missing_model_used_without_name_error(self) -> None:
        res = self._run_with_mock_result({
            'answer': 'Generated index.html',
            'tool_trace': [],
        })
        self.assertEqual(res['model_used'], 'unknown')
        self.assertIn('index.html', res['files'])

    def test_handles_null_or_empty_model_used(self) -> None:
        res_none = self._run_with_mock_result({
            'answer': 'Generated index.html',
            'tool_trace': [],
            'model_used': None,
        })
        self.assertEqual(res_none['model_used'], 'unknown')
        self.assertIn('index.html', res_none['files'])

        res_empty = self._run_with_mock_result({
            'answer': 'Generated index.html',
            'tool_trace': [],
            'model_used': '',
        })
        self.assertEqual(res_empty['model_used'], 'unknown')

    def test_write_file_pushes_immediately_to_active_e2b_terminal(self) -> None:
        import threading
        from app import sandbox_runtime

        done = threading.Event()
        pushed = []

        class _FakeFiles:
            def write_files(self, items):
                pushed.extend(items)
                done.set()

            def list(self, path, depth=20):
                return []

        class _FakeSandbox:
            files = _FakeFiles()

        ws = coding_agent.AgentWorkspace('build-live-e2b', persist=True)
        sandbox = _FakeSandbox()
        synced = set()
        sandbox_runtime._register_e2b_terminal('build-live-e2b', sandbox, synced)
        try:
            ws.write_file('src/App.jsx', 'export default function App(){ return null; }')
            self.assertTrue(done.wait(timeout=3.0))
            self.assertEqual(len(pushed), 1)
            self.assertEqual(pushed[0]['path'], f'{sandbox_runtime.E2B_WORKSPACE_PATH}/src/App.jsx')
            self.assertIn('src/App.jsx', synced)
        finally:
            sandbox_runtime._unregister_e2b_terminal('build-live-e2b', sandbox)

    def test_closing_empty_e2b_terminal_preserves_newly_generated_files(self) -> None:
        from app import sandbox_runtime

        class _EmptyFiles:
            def list(self, path, depth=20):
                return []

        class _EmptySandbox:
            files = _EmptyFiles()

        ws = coding_agent.AgentWorkspace('build-preserve-e2b', persist=True)
        ws.write_file('src/App.jsx', 'export default function App(){ return <h1>Shop</h1>; }')
        # Simulate an older E2B terminal that started when the workspace was empty (synced_paths=set())
        sandbox_runtime._sync_e2b_workspace(_EmptySandbox(), ws, synced_paths=set())
        self.assertIn('src/App.jsx', ws.list_files())


if __name__ == '__main__':
    unittest.main()
