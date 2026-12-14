"""Regression tests for Express/Node preview detection, broken workspace validation,
E2B fail-fast crash logging, and automatic preview failure repair.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import coding_agent, database, main, sandbox_runtime
from app.schemas import BriefSection, ProjectRecord, RequirementNode
from app.repository import save_project
from app.tasks_and_artifacts import (
    create_agent_task,
    get_agent_task,
    save_artifact,
    update_agent_task_status,
)


class TestPreviewDetectionAndRepair(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = database.DB_PATH
        self._orig_projects_root = coding_agent.PROJECTS_ROOT
        database.DB_PATH = Path(self._tmpdir.name) / 'test_preview_repair.db'
        database._INITIALIZED_DATABASES.clear()
        database.init_db()
        coding_agent.PROJECTS_ROOT = Path(self._tmpdir.name) / 'generated_projects'
        coding_agent.PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
        self.db = database.get_connection()

    def tearDown(self) -> None:
        self.db.close()
        database.DB_PATH = self._orig_db_path
        coding_agent.PROJECTS_ROOT = self._orig_projects_root
        database._INITIALIZED_DATABASES.clear()
        self._tmpdir.cleanup()

    def test_express_project_detected_as_node_server_not_vite(self) -> None:
        root = Path(self._tmpdir.name) / 'express_app'
        root.mkdir()
        (root / 'package.json').write_text(
            json.dumps({
                'name': 'student-management',
                'scripts': {
                    'start': 'node server.js',
                    'dev': 'nodemon server.js',
                    'install': 'npm install',
                },
                'dependencies': {'express': '^4.18.2'},
            }),
            encoding='utf-8',
        )
        (root / 'server.js').write_text('console.log("hi")', encoding='utf-8')

        cmd, mode = sandbox_runtime._detect_preview_command(root, 3000)
        self.assertEqual(mode, 'node-server')
        self.assertIn('start', cmd)
        self.assertNotIn('--strictPort', cmd)

        sandbox_runtime._sanitize_workspace_package_json(root)
        cleaned = json.loads((root / 'package.json').read_text(encoding='utf-8'))
        self.assertNotIn('install', cleaned['scripts'])
        self.assertEqual(cleaned['scripts']['start'], 'node server.js')

    def test_validator_catches_recursive_install_sql_require_and_missing_ejs_views(self) -> None:
        ws = coding_agent.AgentWorkspace('build-broken-express', persist=True)
        ws.write_file(
            'package.json',
            json.dumps({
                'main': 'server.js',
                'scripts': {'start': 'node server.js', 'install': 'npm install'},
                'dependencies': {'express': '^4.18.2', 'ejs': '^3.1.9'},
            }),
        )
        ws.write_file(
            'server.js',
            """
const express = require('express');
const app = express();
const schema = require('./db.sql');
app.set('view engine', 'ejs');
app.get('/', (req, res) => res.render('index'));
app.get('/admin', (req, res) => res.render('admin/dashboard'));
app.listen(process.env.PORT || 3000);
""",
        )
        ws.write_file('db.sql', 'CREATE TABLE students (id INT);')

        errors = main._validate_generated_workspace(ws)
        joined = '\n'.join(errors)
        self.assertIn('recursively runs npm install', joined)
        self.assertIn('require("./db.sql")', joined)
        self.assertIn('views/index.ejs', joined)
        self.assertIn('views/admin/dashboard.ejs', joined)

    def test_e2b_health_check_fails_fast_with_process_logs_on_crash(self) -> None:
        class _FakeFiles:
            def read(self, path: str) -> str:
                if path.endswith('.exit'):
                    return '1\n'
                return 'SyntaxError: Unexpected identifier\n    at server.js:26\n'

        class _FakeSandbox:
            files = _FakeFiles()

        managed = sandbox_runtime.ManagedProcess(
            build_id='build-crash',
            port=3000,
            mode='e2b_node-server',
            command=['node server.js'],
            process=None,
            remote_sandbox=_FakeSandbox(),
            remote_host='localhost.invalid',
            remote_token='tok',
            workspace_synced=True,
        )
        sup = sandbox_runtime.SandboxProcessSupervisor()
        with patch('app.sandbox_runtime.time.sleep', return_value=None):
            with patch(
                'app.sandbox_runtime.build_opener',
                side_effect=OSError('HTTP 502'),
            ):
                healthy = sup._wait_for_preview_health(managed, timeout_seconds=30.0)

        self.assertFalse(healthy)
        self.assertIn('preview process exited (1)', managed.preview_health_error or '')
        self.assertIn('SyntaxError: Unexpected identifier', managed.preview_health_error or '')

    def test_autonomous_build_auto_repairs_failed_preview_and_succeeds(self) -> None:
        project = ProjectRecord(
            id='proj-repair-preview',
            title='Student Portal',
            domain='Education',
            stage='VALIDATION',
            clarity_score=90,
            original_prompt='Create a student management website.',
            discovery_summary='Student management app.',
            requirements=[
                RequirementNode(
                    id='req-1',
                    code='REQ-01',
                    category='Functional',
                    statement='Display and manage student records.',
                    status='CONFIRMED',
                    approved=True,
                    provenance='Client Stated',
                    is_blocker=False,
                ),
            ],
            questions=[],
            conflicts=[],
            sections=[
                BriefSection(
                    number=i,
                    key=f'section-{i}',
                    title=f'Section {i}',
                    content='Details',
                )
                for i in range(1, 13)
            ],
            created_at='2026-01-01T00:00:00Z',
            updated_at='2026-01-01T00:00:00Z',
        )
        save_project(self.db, project)

        build_id = 'build-auto-repair-test'
        ws = coding_agent.AgentWorkspace(build_id, linked_project_id=project.id, persist=True)
        ws.write_file('index.html', '<!doctype html><html><body>Initial</body></html>')

        # Simulate a prior failed build task whose error was a preview failure
        prior = create_agent_task(
            self.db,
            project_id=project.id,
            build_id=build_id,
            title='Prior Failed Build',
            mode='execution',
        )
        update_agent_task_status(
            self.db,
            prior['id'],
            status='FAILED',
            error='Application preview verification failed: preview returned HTTP 502',
        )

        task = create_agent_task(
            self.db,
            project_id=project.id,
            build_id=build_id,
            title='Retry Build',
            mode='execution',
        )
        artifact = save_artifact(
            self.db,
            project_id=project.id,
            task_id=task['id'],
            kind='implementation_plan',
            title='Plan',
            content={'markdown': '# Plan'},
        )

        restart_calls = {'count': 0}

        def _flaky_restart(_bid: str, **kwargs):
            restart_calls['count'] += 1
            if restart_calls['count'] == 1:
                raise RuntimeError('Preview health verification failed: preview returned HTTP 502')
            return {
                'running': True,
                'workspace_synced': True,
                'ready': True, 'stage': 'preview_ready', 'verified': True,
                'preview_healthy': True,
                'preview_health_status': 200,
                'port': 8000,
            }

        async def _fake_agent(**_kwargs):
            w = coding_agent.AgentWorkspace(build_id, persist=True)
            w.write_file('index.html', '<!doctype html><html><body>Fixed!</body></html>')
            return {
                'build_id': build_id,
                'project_id': build_id,
                'linked_project_id': project.id,
                'answer': 'Fixed the app.',
                'files': w.list_files(),
                'tool_trace': [],
                'model_used': 'gemini:gemini-3.5-flash-lite',
            }

        with (
            patch('app.main.answer_with_agent_async', new=AsyncMock(side_effect=_fake_agent)) as mock_agent,
            patch('app.main.live_preview_manager.start', side_effect=_flaky_restart),
            patch('app.main.capture_workspace_snapshot'),
        ):
            asyncio.run(
                main._run_autonomous_build_task(
                    project.id,
                    task['id'],
                    build_id,
                    None,
                    True,
                    {'id': artifact['id']},
                    '# Plan',
                )
            )

        final = get_agent_task(self.db, task['id'])
        self.assertIsNotNone(final)
        assert final is not None
        self.assertEqual(final['status'], 'COMPLETED')
        self.assertTrue(final['result']['application_ready'])
        # Agent was called once on retry (not skipped as preserved-workspace!) and once for preview auto-repair
        self.assertEqual(mock_agent.await_count, 2)
        self.assertEqual(restart_calls['count'], 2)

    def test_e2b_vite_preview_patches_allowed_hosts_and_sets_proxy_base_path(self) -> None:
        import json
        from types import SimpleNamespace
        from unittest.mock import Mock
        from app.sandbox_runtime import (
            SandboxProcessSupervisor,
            _ensure_vite_allowed_hosts,
            _parse_resize_control,
        )

        # 1. Verify resize frame parser handles control payloads safely without touching normal input
        self.assertEqual(_parse_resize_control('{"__briefmind_resize__": true, "cols": 132, "rows": 30}'), (30, 132))
        self.assertIsNone(_parse_resize_control('ls -la\r'))

        # 2. Verify Vite config patching + E2B --base path & health check URL
        ws_root = Path(self._tmpdir.name) / 'build-vite-e2b-test'
        ws_root.mkdir(parents=True, exist_ok=True)
        (ws_root / 'package.json').write_text(
            json.dumps({
                'name': 'demo-vite',
                'type': 'module',
                'scripts': {'dev': 'vite', 'build': 'vite build'},
                'devDependencies': {'vite': '^5.4.21'},
            }),
            encoding='utf-8',
        )
        (ws_root / 'vite.config.js').write_text(
            "import { defineConfig } from 'vite';\n"
            "export default defineConfig({\n"
            "  server: {\n"
            "    port: 3000,\n"
            "    host: '0.0.0.0'\n"
            "  }\n"
            "});\n",
            encoding='utf-8',
        )
        (ws_root / 'index.html').write_text('<!doctype html><html><body></body></html>', encoding='utf-8')

        sandbox = Mock()
        sandbox.get_host.return_value = '5173-vite-demo.e2b.app'
        sandbox.traffic_access_token = 'tok-vite'

        class _FakeSandbox:
            create = Mock(return_value=sandbox)

        captured_urls: list[str] = []

        def _fake_open(req, timeout=3.0):
            captured_urls.append(req.full_url)
            cm = Mock()
            cm.__enter__ = Mock(return_value=SimpleNamespace(status=200))
            cm.__exit__ = Mock(return_value=False)
            return cm

        sup = SandboxProcessSupervisor()
        with (
            patch.dict('sys.modules', {'e2b': SimpleNamespace(Sandbox=_FakeSandbox)}),
            patch(
                'app.sandbox_runtime.runtime_isolation_status',
                return_value={'preview_available': True, 'e2b_configured': True},
            ),
            patch('app.sandbox_runtime.AgentWorkspace', return_value=Mock(root=ws_root, list_files=Mock(return_value=['index.html', 'package.json', 'vite.config.js']))),
            patch('app.sandbox_runtime.build_opener') as mock_opener,
        ):
            mock_opener.return_value.open.side_effect = _fake_open
            status = sup.start('build-vite-e2b-test')

        patched_cfg = (ws_root / 'vite.config.js').read_text(encoding='utf-8')
        self.assertIn('allowedHosts: true', patched_cfg)
        # Idempotent on second call
        self.assertFalse(_ensure_vite_allowed_hosts(ws_root))
        self.assertTrue(status['preview_healthy'])
        self.assertEqual(
            sup.get_preview_target('build-vite-e2b-test'),
            'https://5173-vite-demo.e2b.app/api/agent/builds/build-vite-e2b-test/preview',
        )
        self.assertEqual(
            captured_urls,
            ['https://5173-vite-demo.e2b.app/api/agent/builds/build-vite-e2b-test/preview/'],
        )
        run_cmds = [call.args[0] for call in sandbox.commands.run.call_args_list if call.args]
        self.assertTrue(
            any('--base=/api/agent/builds/build-vite-e2b-test/preview/' in cmd for cmd in run_cmds),
            f'Expected --base flag in E2B vite command, got: {run_cmds}',
        )
        sup.stop('build-vite-e2b-test')


if __name__ == '__main__':
    unittest.main()
