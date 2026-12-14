from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app import coding_agent, database, live_preview, main, security


class ProductionReadinessTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix='bm-prod-ready-'))
        self._prev_db = database.DB_PATH
        self._prev_projects_root = coding_agent.PROJECTS_ROOT
        database.DB_PATH = str(self._tmp / 'test.db')
        coding_agent.PROJECTS_ROOT = self._tmp / 'generated_projects'
        coding_agent.PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
        database._INITIALIZED_DATABASES.clear()
        database.init_db()
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def tearDown(self) -> None:
        live_preview.live_preview_manager.stop('build-static-dedup')
        database.DB_PATH = self._prev_db
        coding_agent.PROJECTS_ROOT = self._prev_projects_root
        database._INITIALIZED_DATABASES.clear()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_supabase_transaction_pooler_rewrite_pool_bounds_and_prepare_threshold(self) -> None:
        raw = 'postgresql://postgres.abc:p%40ss@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require'
        rewritten = database._normalize_postgres_url(raw)
        self.assertIn(':6543/postgres', rewritten)

        with patch.dict(os.environ, {'BRIEFMIND_SUPABASE_SESSION_POOLER': '1'}, clear=False):
            kept = database._normalize_postgres_url(raw)
            self.assertIn(':5432/postgres', kept)

        non_supa = 'postgresql://user:pass@db.example.com:5432/app'
        self.assertIn(':5432/app', database._normalize_postgres_url(non_supa))

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('BRIEFMIND_DB_POOL_MIN', None)
            os.environ.pop('BRIEFMIND_DB_POOL_MAX', None)
            self.assertEqual(database._pool_bounds(), (1, 5))

        # Verify fallback direct psycopg.connect also passes prepare_threshold=None
        fake_psycopg = MagicMock()
        fake_conn = MagicMock()
        fake_psycopg.connect.return_value = fake_conn
        with patch.dict('sys.modules', {'psycopg': fake_psycopg, 'psycopg_pool': None}):
            adapter = database._connect_postgres(raw)
            self.assertIsNotNone(adapter)
            _, kwargs = fake_psycopg.connect.call_args
            self.assertIsNone(kwargs['prepare_threshold'])
            self.assertIn(':6543/', fake_psycopg.connect.call_args[0][0])

    def test_production_never_silently_falls_back_to_sqlite(self) -> None:
        # Simulate production with default DB_PATH (not a test override) and missing DATABASE_URL
        with (
            patch.dict(
                os.environ,
                {'ENVIRONMENT': 'production', 'DATABASE_URL': '', 'BRIEFMIND_DB_PATH': '', 'AUTH_REQUIRED': 'false'},
                clear=False,
            ),
            patch.object(database, '_is_explicit_test_sqlite_override', return_value=False),
        ):
            with self.assertRaises(RuntimeError) as ctx1:
                database.get_connection()
            self.assertIn('SQLite fallback is disabled', str(ctx1.exception))

            with self.assertRaises(RuntimeError) as ctx2:
                security.validate_security_configuration()
            self.assertIn('DATABASE_URL', str(ctx2.exception))

    def test_liveness_and_readiness_endpoints_separated(self) -> None:
        with patch('app.main.check_database_readiness', side_effect=RuntimeError('DB offline')):
            # Liveness endpoints MUST succeed even when DB is down
            r_health = self.client.get('/api/health')
            self.assertEqual(r_health.status_code, 200)
            self.assertEqual(r_health.json()['check'], 'liveness')

            r_live = self.client.get('/api/health/live')
            self.assertEqual(r_live.status_code, 200)
            self.assertEqual(r_live.json()['status'], 'ok')

            # Readiness endpoint MUST return 503 when DB is down
            r_ready_fail = self.client.get('/api/health/ready')
            self.assertEqual(r_ready_fail.status_code, 503)
            self.assertEqual(r_ready_fail.json()['status'], 'not_ready')

        # Readiness endpoint returns 200 with DB telemetry when healthy
        r_ready_ok = self.client.get('/api/health/ready')
        self.assertEqual(r_ready_ok.status_code, 200)
        body = r_ready_ok.json()
        self.assertEqual(body['status'], 'ready')
        self.assertEqual(body['database']['status'], 'ok')
        self.assertIn('latency_ms', body['database'])

    def test_unhandled_exception_handler_classifies_errors_cleanly(self) -> None:
        class PoolTimeout(Exception):
            pass

        with patch('app.main.list_projects', side_effect=PoolTimeout('pool exhausted')):
            res = self.client.get('/api/projects')
            self.assertEqual(res.status_code, 503)
            data = res.json()
            self.assertEqual(data['error_type'], 'PoolTimeout')
            self.assertIn('Database connection is temporarily busy', data['detail'])
            self.assertTrue(data.get('request_id'))

    def test_empty_project_idempotency_and_duplicate_register_handling(self) -> None:
        # Duplicate register returns 400 (never 500)
        p1 = self.client.post(
            '/api/auth/register',
            json={'email': 'dup@example.test', 'name': 'Dup User', 'password': 'Password123!'},
        )
        self.assertEqual(p1.status_code, 200)
        token = p1.json()['access_token']
        headers = {'Authorization': f'Bearer {token}'}

        p2 = self.client.post(
            '/api/auth/register',
            json={'email': 'dup@example.test', 'name': 'Dup User', 'password': 'Password123!'},
        )
        self.assertEqual(p2.status_code, 400)

        # Retrying POST /api/projects/empty with same Idempotency-Key creates only 1 project
        idem_headers = {**headers, 'Idempotency-Key': 'retry-test-key-001'}
        c1 = self.client.post('/api/projects/empty', json={'name': 'Retry App'}, headers=idem_headers)
        c2 = self.client.post('/api/projects/empty', json={'name': 'Retry App'}, headers=idem_headers)
        self.assertEqual(c1.status_code, 200)
        self.assertEqual(c2.status_code, 200)
        self.assertEqual(c1.json()['id'], c2.json()['id'])

        listed = self.client.get('/api/projects', headers=headers)
        self.assertEqual(listed.status_code, 200)
        matching = [p for p in listed.json() if p['title'] == 'Retry App']
        self.assertEqual(len(matching), 1)

    def test_static_preview_skips_backend_and_deduplicates_concurrent_starts(self) -> None:
        bid = 'build-static-dedup'
        ws = coding_agent.AgentWorkspace(bid, persist=True)
        ws.write_file('index.html', '<!doctype html><html><body><h1>Static Calc</h1><script src="app.js"></script></body></html>')
        ws.write_file('app.js', 'document.querySelector("h1").dataset.ready = "1";')

        launch_calls = 0
        launch_lock = threading.Lock()

        def fake_run_local(sess, _ws, _chosen, _t0):
            nonlocal launch_calls
            with launch_lock:
                launch_calls += 1
            sess.record_check('workspace_sync', 'passed', detail='Synced')
            sess.record_check('dependency_install', 'skipped', detail='None')
            sess.record_check('backend_process', 'skipped', detail='Single-service app.')
            sess.record_check('backend_api', 'skipped', detail='Single-service app.')
            sess.record_check('frontend_process', 'passed', detail='Static HTTP server')
            sess.record_check('frontend_html', 'passed', detail='HTTP 200', http_status=200)
            sess.record_check('js_rendering', 'passed', detail='Loaded app.js', http_status=200)
            sess.record_check('frontend_backend_comm', 'skipped', detail='None')
            sess.record_check('preview_transport', 'passed', detail='Local proxy', http_status=200)
            sess.record_check('interactive_browser', 'passed', detail='Ready')
            sess.frontend_port = 41234
            sess.verified = True
            sess.set_stage('preview_ready')

        mgr = live_preview.LivePreviewManager()
        results: list[dict] = []
        errors: list[Exception] = []

        def worker():
            try:
                res = mgr.start(bid, owner_id='owner-1')
                results.append(res)
            except Exception as exc:
                errors.append(exc)

        with (
            patch('app.sandbox_runtime.runtime_isolation_status', return_value={
                'e2b_configured': False,
                'unsafe_local_dev_enabled': True,
            }),
            patch.object(mgr, '_run_local_preview', side_effect=fake_run_local),
            patch.object(mgr, '_fast_health_ping', return_value=True),
        ):
            t1 = threading.Thread(target=worker)
            t2 = threading.Thread(target=worker)
            t1.start()
            t2.start()
            t1.join(timeout=10)
            t2.join(timeout=10)

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(launch_calls, 1)
        self.assertTrue(any(r.get('reused') for r in results))
        self.assertEqual(results[0]['checks']['backend_process']['status'], 'skipped')
        self.assertEqual(results[0]['checks']['backend_api']['status'], 'skipped')

    def test_coding_agent_retries_when_model_outputs_suggestions_instead_of_writing_files(self) -> None:
        bid = 'build-write-enforce'
        ws = coding_agent.AgentWorkspace(bid, persist=True)
        ws.write_file('index.html', '<html><body>Old</body></html>')

        call_count = 0

        async def fake_invoke(workspace, message, history, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {
                    'answer': '```js\napp.get("/api/orders", ...)\n```\nWhat would you like to build next? 1. Frontend UI 2. Admin API',
                    'tool_trace': [],
                    'model_used': 'groq:openai/gpt-oss-20b',
                    'fallback_from': '',
                }
            workspace.write_file('server.js', 'console.log("real server");')
            return {
                'answer': 'Wrote server.js into the workspace.',
                'tool_trace': [{'tool': 'write_project_file', 'server': 'code_workspace', 'args': {'path': 'server.js'}, 'status': 'ok'}],
                'model_used': 'groq:openai/gpt-oss-20b',
                'fallback_from': '',
            }

        with patch('app.coding_agent._invoke_agent', new=AsyncMock(side_effect=fake_invoke)):
            res = asyncio.run(coding_agent.answer_with_agent_async('complete full stack', project_id=bid))

        self.assertEqual(call_count, 2)
        self.assertIn('server.js', res['files'])

        # Read-only explanation questions should NOT trigger a forced write retry
        call_count = 0
        with patch('app.coding_agent._invoke_agent', new=AsyncMock(side_effect=fake_invoke)):
            asyncio.run(coding_agent.answer_with_agent_async('explain how index.html works', project_id=bid))
        self.assertEqual(call_count, 1)

    def test_force_restart_preserves_shared_e2b_sandbox_lease(self) -> None:
        bid = 'build-static-dedup'
        ws = coding_agent.AgentWorkspace(bid, persist=True)
        ws.write_file('index.html', '<!doctype html><html><body><h1>Hi</h1></body></html>')

        fake_runtime = MagicMock()
        fake_runtime.sandbox = MagicMock()
        fake_runtime.sandbox_id = 'sbx-reuse-123'
        fake_runtime.preview_active = True

        existing = live_preview.ManagedPreviewSession(
            build_id=bid,
            owner_id='owner-1',
            mode='e2b_private_browser',
            candidate_id='root-static',
            revision_hash='rev1',
            shared_runtime=fake_runtime,
            viewer_host='viewer.example.test',
            stage='preview_ready',
            verified=True,
        )
        mgr = live_preview.LivePreviewManager()
        mgr._sessions[bid] = existing

        def fake_run_e2b(sess, _ws, _chosen, _t0):
            sess.shared_runtime = fake_runtime
            sess.verified = True
            sess.set_stage('preview_ready')

        with (
            patch('app.sandbox_runtime.runtime_isolation_status', return_value={
                'e2b_configured': True,
                'unsafe_local_dev_enabled': False,
            }),
            patch.dict(os.environ, {'BRIEFMIND_PRIVATE_BROWSER': '1'}, clear=False),
            patch('app.live_preview._e2b_run', return_value=(0, '', '')),
            patch('app.live_preview.terminal_manager.release_preview_lease') as mock_release,
            patch.object(mgr, '_run_e2b_preview', side_effect=fake_run_e2b),
        ):
            res = mgr.start(bid, owner_id='owner-1', force_restart=True)
            self.assertEqual(res['stage'], 'preview_ready')
            # Force restart for the same owner/mode must NOT release & destroy the E2B sandbox!
            mock_release.assert_not_called()

            # Explicit stop() MUST release the preview lease.
            mgr.stop(bid)
            mock_release.assert_called_once_with(bid, 'owner-1')

    def test_recursive_src_missing_dep_and_broken_relative_import_detection(self) -> None:
        from app.workspace_detector import detect_workspace_launch_plan, find_broken_relative_imports

        root = self._tmp / 'shopping-repro'
        (root / 'src' / 'hooks').mkdir(parents=True)
        (root / 'package.json').write_text(json.dumps({
            'name': 'shopping',
            'scripts': {'dev': 'vite'},
            'dependencies': {'react': '^18.3.1', 'react-dom': '^18.3.1'},
            'devDependencies': {'vite': '^5.4.11'},
        }))
        (root / 'index.html').write_text('<!doctype html><html><body><div id="root"></div><script type="module" src="/src/main.tsx"></script></body></html>')
        (root / 'src' / 'main.tsx').write_text('import App from "./App"; console.log(App);')
        (root / 'src' / 'App.tsx').write_text('import { Cart } from "./components/Cart"; export default function App(){ return null; }')
        (root / 'src' / 'hooks' / 'useCart.ts').write_text('import axios from "axios";\nimport {\n  ShoppingBag,\n} from "lucide-react";\nexport const x = [axios, ShoppingBag];')

        plan = detect_workspace_launch_plan(root, use_cache=False)
        self.assertIsNotNone(plan.selected)
        missing = plan.selected.missing_packages.get('.') or []
        self.assertIn('axios', missing)
        self.assertIn('lucide-react', missing)

        broken = find_broken_relative_imports(root)
        self.assertTrue(any('src/App.tsx' in b and './components/Cart' in b for b in broken), broken)

    def test_preview_start_auto_repairs_vite_app_compile_error(self) -> None:
        bid = 'build-static-dedup'
        ws = coding_agent.AgentWorkspace(bid, persist=True)
        ws.write_file('package.json', json.dumps({
            'name': 'shopping',
            'scripts': {'dev': 'vite'},
            'dependencies': {'react': '^18.3.1', 'react-dom': '^18.3.1'},
            'devDependencies': {'vite': '^5.4.11'},
        }))
        ws.write_file('index.html', '<!doctype html><html><body><div id="root"></div><script type="module" src="/src/main.tsx"></script></body></html>')
        ws.write_file('src/main.tsx', 'import App from "./App"; console.log(App);')
        ws.write_file('src/App.tsx', 'import { Missing } from "./components/Missing"; export default function App(){ return <Missing />; }')

        # 1. Preflight auto-repair heals missing relative import BEFORE launching runtime (1 launch only!)
        preflight_launches = 0

        def fake_run_clean(sess, workspace, _chosen, _t0):
            nonlocal preflight_launches
            preflight_launches += 1
            sess.frontend_port = 41235
            sess.local_processes = [MagicMock(poll=MagicMock(return_value=None))]
            sess.verified = True
            sess.set_stage('preview_ready')

        async def fake_preflight_repair(message, project_id=None, **kwargs):
            self.assertIn('./components/Missing', message)
            target_ws = coding_agent.AgentWorkspace(project_id, persist=True)
            target_ws.write_file('src/App.tsx', 'export default function App(){ return <h1>Fixed Store</h1>; }')
            return {'files': target_ws.list_files(), 'model_used': 'groq:test-repair', 'tool_trace': []}

        mgr = live_preview.LivePreviewManager()
        with (
            patch('app.sandbox_runtime.runtime_isolation_status', return_value={
                'e2b_configured': False,
                'unsafe_local_dev_enabled': True,
            }),
            patch.object(mgr, '_run_local_preview', side_effect=fake_run_clean),
            patch('app.coding_agent.answer_with_agent_async', new=AsyncMock(side_effect=fake_preflight_repair)),
        ):
            res = mgr.start(bid, owner_id='owner-1', auto_repair=True)

        self.assertEqual(preflight_launches, 1)
        self.assertTrue(res['ready'])
        self.assertTrue(any('AI auto-repaired' in r for r in res['repairs_applied']))

        # 2. Runtime auto-repair heals a syntax/runtime error caught in Chromium and relaunches cleanly
        runtime_attempts = 0

        def fake_run_runtime_err(sess, workspace, _chosen, _t0):
            nonlocal runtime_attempts
            runtime_attempts += 1
            if runtime_attempts == 1:
                raise RuntimeError('Interactive browser verification failed: Vite compile error: SyntaxError in src/App.tsx')
            sess.frontend_port = 41236
            sess.local_processes = [MagicMock(poll=MagicMock(return_value=None))]
            sess.verified = True
            sess.set_stage('preview_ready')

        async def fake_runtime_repair(message, project_id=None, **kwargs):
            self.assertIn('SyntaxError in src/App.tsx', message)
            target_ws = coding_agent.AgentWorkspace(project_id, persist=True)
            target_ws.write_file('src/App.tsx', 'export default function App(){ return <h1>Runtime Fixed</h1>; }')
            return {'files': target_ws.list_files(), 'model_used': 'groq:test-repair', 'tool_trace': []}

        with (
            patch('app.sandbox_runtime.runtime_isolation_status', return_value={
                'e2b_configured': False,
                'unsafe_local_dev_enabled': True,
            }),
            patch.object(mgr, '_run_local_preview', side_effect=fake_run_runtime_err),
            patch('app.coding_agent.answer_with_agent_async', new=AsyncMock(side_effect=fake_runtime_repair)),
        ):
            res2 = mgr.start(bid, owner_id='owner-1', force_restart=True, auto_repair=True)

        self.assertEqual(runtime_attempts, 2)
        self.assertTrue(res2['ready'])
        self.assertTrue(any('AI auto-repaired' in r for r in res2['repairs_applied']))

    def test_guest_session_works_with_auth_required_and_enforces_isolation(self) -> None:
        with patch.dict(os.environ, {'AUTH_REQUIRED': 'true'}, clear=False):
            cfg = self.client.get('/api/auth/config')
            self.assertEqual(cfg.status_code, 200)
            self.assertTrue(cfg.json()['guest_enabled'])

            g1 = self.client.post('/api/auth/guest')
            g2 = self.client.post('/api/auth/guest')
            self.assertEqual(g1.status_code, 200, g1.text)
            self.assertEqual(g2.status_code, 200, g2.text)
            u1, u2 = g1.json()['user'], g2.json()['user']
            self.assertTrue(u1['id'].startswith('usr-guest-'))
            self.assertNotEqual(u1['id'], u2['id'])

            # Guest cannot be logged into via password endpoint
            bad_pw = self.client.post('/api/auth/login', json={'email': u1['email'], 'password': 'Password123!'})
            self.assertEqual(bad_pw.status_code, 401)

            # Guest 1 creates a project; Guest 2 cannot access it (403)
            hdr1 = {'Authorization': f"Bearer {g1.json()['access_token']}"}
            hdr2 = {'Authorization': f"Bearer {g2.json()['access_token']}"}
            proj = self.client.post('/api/projects/empty', json={'name': 'Guest App'}, headers=hdr1)
            self.assertEqual(proj.status_code, 200, proj.text)
            pid = proj.json()['id']

            own_get = self.client.get(f'/api/projects/{pid}', headers=hdr1)
            self.assertEqual(own_get.status_code, 200)
            other_get = self.client.get(f'/api/projects/{pid}', headers=hdr2)
            self.assertEqual(other_get.status_code, 403)

            # Kill switch disables guest access cleanly
            with patch.dict(os.environ, {'BRIEFMIND_ALLOW_GUEST_ACCESS': 'false'}, clear=False):
                blocked = self.client.post('/api/auth/guest')
                self.assertEqual(blocked.status_code, 403)


if __name__ == '__main__':
    unittest.main()
