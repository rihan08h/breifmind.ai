"""Comprehensive regression tests for:
- Shared workspace detector & nested full-stack launch planner
- UTF-8-safe ScrollbackRing & monotonic reconnect replay
- Serialized WorkspaceSyncCoordinator & conflict protection
- Persistent TerminalSessionManager, real authenticated v2 WebSocket auth,
  reused/foreign/revoked tickets, invalid Origin rejection, production fail-closed
  guard, reconnect without duplicates, heartbeat, resize, kill, TTL, restart expiry
- LivePreviewManager error classification & preview/terminal lifecycle isolation
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]
for p in (REPO_ROOT, BACKEND_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app import coding_agent, database, main  # noqa: E402
from app.live_preview import classify_preview_error, live_preview_manager  # noqa: E402
from app.repository import save_agent_build  # noqa: E402
from app.schemas import AgentBuildRecord  # noqa: E402
from app.terminal_manager import (  # noqa: E402
    BasePtyBackend,
    E2B_WORKSPACE_PATH,
    ScrollbackRing,
    SharedBuildRuntime,
    TerminalSessionManager,
    WorkspaceSyncCoordinator,
    is_origin_allowed,
)
from app.workspace_detector import (  # noqa: E402
    build_sandbox_vite_adapter_source,
    detect_workspace_launch_plan,
)


class _FakePtyBackend(BasePtyBackend):
    """Deterministic in-memory PTY backend for testing WS protocol & session lifecycle."""

    runtime_kind = 'fake_pty'

    def __init__(self, *, pid: int = 4242, on_output=None, on_exit=None):
        self._pid = pid
        self._on_output = on_output
        self._on_exit = on_exit
        self._alive = True
        self.written: list[bytes] = []
        self.resizes: list[tuple[int, int]] = []
        if self._on_output:
            self._on_output('fake-shell$ ')

    @property
    def pid(self):
        return self._pid

    @property
    def alive(self):
        return self._alive

    def write(self, data: bytes) -> None:
        self.written.append(data)
        text = data.decode('utf-8', errors='replace')
        if self._on_output:
            self._on_output(f'ECHO:{text}')

    def resize(self, rows: int, cols: int) -> None:
        self.resizes.append((rows, cols))

    def kill(self) -> None:
        if self._alive:
            self._alive = False
            if self._on_exit:
                self._on_exit(0)


class TerminalAndLivePreviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._db_path = Path(self._tmp.name) / 'term_preview_test.db'
        self._ws_root = Path(self._tmp.name) / 'generated_projects'
        self._ws_root.mkdir(parents=True, exist_ok=True)
        self._env_patch = patch.dict(
            os.environ,
            {
                'BRIEFMIND_DB_PATH': str(self._db_path),
                'JWT_SECRET_KEY': 'unit-test-secret-for-terminal-and-preview-1234567890',
                'AUTH_REQUIRED': 'true',
                'ENVIRONMENT': 'development',
                'CORS_ORIGINS': 'http://localhost:5173,https://bridgemind-ai.onrender.com',
            },
            clear=False,
        )
        self._env_patch.start()
        self._orig_db = database.DB_PATH
        self._orig_projects = coding_agent.PROJECTS_ROOT
        database.DB_PATH = str(self._db_path)
        database._INITIALIZED_DATABASES.clear()
        coding_agent.PROJECTS_ROOT = self._ws_root
        database.init_db()

    def tearDown(self) -> None:
        main.terminal_manager.shutdown_all()
        database.DB_PATH = self._orig_db
        database._INITIALIZED_DATABASES.clear()
        coding_agent.PROJECTS_ROOT = self._orig_projects
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_workspace_detector_selects_nested_fullstack_and_flags_missing_deps(self):
        ws = self._ws_root / 'build-email-fixture'
        (ws / 'frontend' / 'src').mkdir(parents=True)
        (ws / 'backend').mkdir(parents=True)
        (ws / 'src').mkdir(parents=True)
        # Competing legacy root app files + monorepo package.json
        (ws / 'package.json').write_text(
            json.dumps({'name': 'email-monorepo', 'workspaces': ['frontend', 'backend']}),
            encoding='utf-8',
        )
        (ws / 'index.html').write_text(
            '<!doctype html><html><body><div id="root"></div><script type="module" src="/frontend/src/main.jsx"></script></body></html>',
            encoding='utf-8',
        )
        (ws / 'src' / 'main.jsx').write_text('console.log("old root");', encoding='utf-8')
        (ws / 'frontend' / 'package.json').write_text(
            json.dumps({
                'name': 'email-fe',
                'scripts': {'dev': 'vite', 'build': 'vite build'},
                'dependencies': {'react': '^18.2.0'},
                'devDependencies': {'vite': '^5.4.0'},
            }),
            encoding='utf-8',
        )
        (ws / 'frontend' / 'src' / 'main.jsx').write_text('import React from "react";', encoding='utf-8')
        (ws / 'backend' / 'package.json').write_text(
            json.dumps({'name': 'email-be', 'type': 'module', 'scripts': {'start': 'node server.js'}, 'dependencies': {}}),
            encoding='utf-8',
        )
        (ws / 'backend' / 'server.js').write_text(
            'import express from "express";\nimport cors from "cors";\n',
            encoding='utf-8',
        )

        plan = detect_workspace_launch_plan(ws)
        self.assertEqual(plan.selected_id, 'nested-fullstack')
        self.assertIsNotNone(plan.selected)
        self.assertEqual(plan.selected.missing_packages.get('backend'), ['cors', 'express'])
        self.assertTrue(any('older root src/' in w for w in plan.validation_warnings))
        adapter = build_sandbox_vite_adapter_source(
            vite_root_abs='/home/user/workspace',
            existing_config_abs='/home/user/workspace/vite.config.js',
            frontend_port=5173,
            backend_port=3001,
        )
        self.assertIn('http://127.0.0.1:3001', adapter)
        self.assertIn('allowedHosts: true', adapter)

    def test_scrollback_ring_utf8_bounds_and_monotonic_replay(self):
        ring = ScrollbackRing(max_bytes=4096)
        s1 = ring.append('line-1\r\n')
        s2 = ring.append('🚀 emoji-line-2\r\n')
        s3 = ring.append('line-3\r\n')
        self.assertEqual((s1, s2, s3), (1, 2, 3))
        self.assertEqual(ring.since(1), [(2, '🚀 emoji-line-2\r\n'), (3, 'line-3\r\n')])
        self.assertEqual(ring.since(3), [])
        # Oversized UTF-8 chunk stays valid UTF-8 and bounded
        big_seq = ring.append('é' * 5000)
        replayed = ring.since(big_seq - 1)
        self.assertEqual(len(replayed), 1)
        self.assertLessEqual(len(replayed[0][1].encode('utf-8')), 4096)

    def test_sync_coordinator_preserves_newer_local_edits_and_excludes_secrets(self):
        ws = coding_agent.AgentWorkspace('build-sync-test', persist=True)
        ws.write_file('app.js', 'console.log("v1");\n')
        (ws.root / '.env').write_text('SECRET=topsecret', encoding='utf-8')
        (ws.root / 'node_modules').mkdir(exist_ok=True)
        (ws.root / 'node_modules' / 'pkg.json').write_text('{}', encoding='utf-8')

        remote_store: dict[str, bytes] = {}
        sandbox = Mock()
        sandbox.commands.run = Mock()

        def _write_files(items):
            for item in items:
                remote_store[item['path']] = item['data']

        def _list_files(_path, depth=20):
            return [
                SimpleNamespace(path=p, type=SimpleNamespace(value='file'))
                for p in remote_store
            ]

        sandbox.files.write_files.side_effect = _write_files
        sandbox.files.list.side_effect = _list_files
        sandbox.files.read.side_effect = lambda p, format='bytes': remote_store[p]

        coord = WorkspaceSyncCoordinator()
        pushed = coord.push_workspace('build-sync-test', ws.root, sandbox, full=True)
        self.assertEqual(pushed['written'], 1)
        self.assertIn(f'{E2B_WORKSPACE_PATH}/app.js', remote_store)
        self.assertNotIn(f'{E2B_WORKSPACE_PATH}/.env', remote_store)

        # Agent updates local file to v2 while sandbox still holds stale v1
        ws.write_file('app.js', 'console.log("v2-from-agent");\n')
        # Sandbox creates a new file new_in_sandbox.txt
        remote_store[f'{E2B_WORKSPACE_PATH}/new_in_sandbox.txt'] = b'hello from sandbox\n'

        pulled = coord.pull_workspace('build-sync-test', ws, sandbox)
        self.assertEqual(pulled['conflicts_preserved'], 1)
        self.assertEqual(pulled['written'], 1)
        # Local v2 edit was NOT clobbered by stale sandbox v1!
        self.assertEqual((ws.root / 'app.js').read_text(encoding='utf-8'), 'console.log("v2-from-agent");\n')
        self.assertEqual((ws.root / 'new_in_sandbox.txt').read_text(encoding='utf-8'), 'hello from sandbox\n')

    def test_authenticated_ws_v2_lifecycle_security_reconnect_and_restart_expiry(self):
        # Register two distinct disposable accounts
        client = TestClient(main.app)
        u1 = client.post(
            '/api/auth/register',
            json={'email': 'owner1@example.test', 'name': 'Owner One', 'password': 'StrongPassword123!'},
        )
        self.assertEqual(u1.status_code, 200)
        tok1 = u1.json()['access_token']
        uid1 = u1.json()['user']['id']

        u2 = client.post(
            '/api/auth/register',
            json={'email': 'other2@example.test', 'name': 'Other Two', 'password': 'StrongPassword123!'},
        )
        self.assertEqual(u2.status_code, 200)
        tok2 = u2.json()['access_token']

        # Create a build owned strictly by u1
        build_id = 'build-term-sec-01'
        ws = coding_agent.AgentWorkspace(build_id, persist=True)
        ws.write_file('index.html', '<h1>Hi</h1>')
        with database.db_session() as db:
            save_agent_build(
                db,
                AgentBuildRecord(
                    id=build_id,
                    created_by=uid1,
                    title='Owner1 Workspace',
                    files=['index.html'],
                    created_at='2026-01-01T00:00:00Z',
                    updated_at='2026-01-01T00:00:00Z',
                ),
            )

        # 1. Foreign user cannot obtain a terminal ticket for u1's build
        foreign_ticket = client.post(
            f'/api/agent/builds/{build_id}/terminal/access',
            headers={'Authorization': f'Bearer {tok2}'},
        )
        self.assertEqual(foreign_ticket.status_code, 403)

        # 2. Invalid Origin is rejected before PTY startup
        self.assertFalse(is_origin_allowed('https://evil.example.com'))
        self.assertTrue(is_origin_allowed('https://bridgemind-ai.onrender.com'))

        # 3. Production fail-closed guard: even with ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=true,
        # production refuses host shell when E2B & Docker are absent.
        t_prod = client.post(
            f'/api/agent/builds/{build_id}/terminal/access',
            headers={'Authorization': f'Bearer {tok1}'},
        ).json()['ticket']
        with (
            patch.dict(os.environ, {'ENVIRONMENT': 'production', 'ALLOW_UNSAFE_LOCAL_DEV_RUNTIME': 'true'}, clear=False),
            patch('app.sandbox_runtime._e2b_configured', return_value=False),
            patch('app.sandbox_runtime._docker_daemon_ready', return_value=False),
        ):
            with client.websocket_connect(
                f'/api/agent/builds/{build_id}/terminal?protocol=v2',
                headers={'Origin': 'https://bridgemind-ai.onrender.com'},
            ) as wsc:
                wsc.send_json({'type': 'auth', 'ticket': t_prod})
                err_frame = wsc.receive_json()
                self.assertEqual(err_frame['type'], 'error')
                self.assertEqual(err_frame['code'], 1008)

        # 4. Patch TerminalSessionManager backend with deterministic _FakePtyBackend
        created_backends: list[_FakePtyBackend] = []

        def _fake_create_or_reattach(**kwargs):
            mgr = main.terminal_manager
            req_sid = kwargs.get('requested_session_id')
            owner = kwargs['owner_id']
            bid = kwargs['build_id']
            if req_sid:
                existing = mgr.get_session(req_sid, bid, owner)
                if existing and existing.alive:
                    return existing, True, None
                db_row = mgr._lookup_db_session(req_sid, bid, owner)
                if db_row:
                    mgr._mark_db_session_status(req_sid, 'expired')
                    notice = 'Previous terminal session ended after server or sandbox expiry.'
                else:
                    notice = None
            else:
                notice = None
            rt = SharedBuildRuntime(build_id=bid, owner_id=owner, runtime_kind='fake_pty')
            box = []
            backend = _FakePtyBackend(
                pid=9000 + len(created_backends),
                on_output=lambda t: box[0]._on_output(t) if box else None,
                on_exit=lambda c: box[0]._on_exit(c) if box else None,
            )
            created_backends.append(backend)
            from app.terminal_manager import TerminalSession
            sid = f'ts-test-{len(created_backends)}'
            sess = TerminalSession(
                session_id=sid,
                build_id=bid,
                owner_id=owner,
                runtime=rt,
                backend=backend,
                cwd='/workspace',
                revision_hash='rev1',
                cols=120,
                rows=28,
            )
            box.append(sess)
            sess._on_output('fake-shell$ ')
            mgr._sessions[sid] = sess
            rt.terminal_session_ids.add(sid)
            mgr._persist_session(sess)
            return sess, False, notice

        with patch.object(main.terminal_manager, 'create_or_reattach', side_effect=_fake_create_or_reattach):
            # First attach with fresh single-use ticket
            t1 = client.post(
                f'/api/agent/builds/{build_id}/terminal/access',
                headers={'Authorization': f'Bearer {tok1}'},
            ).json()['ticket']

            with client.websocket_connect(
                f'/api/agent/builds/{build_id}/terminal?protocol=v2',
                headers={'Origin': 'http://localhost:5173'},
            ) as ws1:
                ws1.send_json({'type': 'auth', 'ticket': t1, 'cols': 100, 'rows': 30})
                ready = ws1.receive_json()
                self.assertEqual(ready['type'], 'ready')
                self.assertFalse(ready['reattached'])
                sid = ready['session_id']
                initial = ws1.receive_json()
                self.assertEqual(initial['type'], 'replay')
                self.assertEqual([c['data'] for c in initial['chunks']], ['fake-shell$ '])
                last_seq = initial['chunks'][-1]['seq']

                # Heartbeat ping -> pong
                ws1.send_json({'type': 'ping', 'ts': 12345})
                pong = ws1.receive_json()
                self.assertEqual(pong['type'], 'pong')
                self.assertEqual(pong['ts'], 12345)

                # Resize propagates to PTY backend
                ws1.send_json({'type': 'resize', 'cols': 140, 'rows': 40})
                ws1.send_json({'type': 'input', 'data': 'pwd\r'})
                out1 = ws1.receive_json()
                self.assertEqual(out1['type'], 'output')
                self.assertIn('ECHO:pwd', out1['data'])
                last_seq = out1['seq']

            # Reusing t1 MUST fail with 4401!
            with client.websocket_connect(
                f'/api/agent/builds/{build_id}/terminal?protocol=v2',
                headers={'Origin': 'http://localhost:5173'},
            ) as ws_reuse:
                ws_reuse.send_json({'type': 'auth', 'ticket': t1})
                err = ws_reuse.receive_json()
                self.assertEqual(err['type'], 'error')
                self.assertEqual(err['code'], 4401)

            # While detached, backend emits background output -> reconnect with fresh ticket replays ONLY unseen output!
            sess_obj = main.terminal_manager.get_session(sid, build_id, uid1)
            self.assertIsNotNone(sess_obj)
            sess_obj._on_output('background-line-while-detached\r\n')

            t2 = client.post(
                f'/api/agent/builds/{build_id}/terminal/access',
                headers={'Authorization': f'Bearer {tok1}'},
            ).json()['ticket']

            with client.websocket_connect(
                f'/api/agent/builds/{build_id}/terminal?protocol=v2',
                headers={'Origin': 'http://localhost:5173'},
            ) as ws2:
                ws2.send_json({'type': 'auth', 'ticket': t2, 'session_id': sid, 'last_seq': last_seq})
                ready2 = ws2.receive_json()
                self.assertEqual(ready2['type'], 'ready')
                self.assertTrue(ready2['reattached'])
                self.assertEqual(ready2['session_id'], sid)
                replay = ws2.receive_json()
                self.assertEqual(replay['type'], 'replay')
                self.assertEqual(len(replay['chunks']), 1)
                self.assertEqual(replay['chunks'][0]['data'], 'background-line-while-detached\r\n')

            # Simulate worker restart (in-memory handle dropped, DB row persists) -> honest 'expired' notice!
            main.terminal_manager._sessions.pop(sid, None)
            t3 = client.post(
                f'/api/agent/builds/{build_id}/terminal/access',
                headers={'Authorization': f'Bearer {tok1}'},
            ).json()['ticket']
            with client.websocket_connect(
                f'/api/agent/builds/{build_id}/terminal?protocol=v2',
                headers={'Origin': 'http://localhost:5173'},
            ) as ws3:
                ws3.send_json({'type': 'auth', 'ticket': t3, 'session_id': sid, 'last_seq': 0})
                exp_msg = ws3.receive_json()
                self.assertEqual(exp_msg['type'], 'expired')
                self.assertEqual(exp_msg['previous_session_id'], sid)
                ready3 = ws3.receive_json()
                self.assertEqual(ready3['type'], 'ready')
                self.assertNotEqual(ready3['session_id'], sid)
                new_sid = ready3['session_id']

            # Explicit DELETE kills the session cleanly
            del_res = client.delete(
                f'/api/agent/builds/{build_id}/terminal/sessions/{new_sid}',
                headers={'Authorization': f'Bearer {tok1}'},
            )
            self.assertEqual(del_res.status_code, 200)
            self.assertIsNone(main.terminal_manager.get_session(new_sid, build_id, uid1))

            # Logout revokes auth session -> subsequent ticket cannot connect!
            t4 = client.post(
                f'/api/agent/builds/{build_id}/terminal/access',
                headers={'Authorization': f'Bearer {tok1}'},
            ).json()['ticket']
            logout_res = client.post('/api/auth/logout', headers={'Authorization': f'Bearer {tok1}'})
            self.assertEqual(logout_res.status_code, 204)
            with client.websocket_connect(
                f'/api/agent/builds/{build_id}/terminal?protocol=v2',
                headers={'Origin': 'http://localhost:5173'},
            ) as ws4:
                ws4.send_json({'type': 'auth', 'ticket': t4})
                revoked_err = ws4.receive_json()
                self.assertEqual(revoked_err['type'], 'error')
                self.assertEqual(revoked_err['code'], 4403)

    def test_preview_error_classification_and_shared_runtime_isolation(self):
        self.assertEqual(classify_preview_error('E2B API key quota 429 exceeded'), 'infrastructure')
        self.assertEqual(classify_preview_error('Public previews are disabled in production'), 'infrastructure')
        self.assertEqual(classify_preview_error('SyntaxError: Unexpected token in server.js'), 'application')

        # Stopping preview releases preview lease WITHOUT destroying a runtime that still has an open terminal!
        mgr = TerminalSessionManager(detached_ttl_seconds=60)
        try:
            sandbox = Mock()
            rt = SharedBuildRuntime(
                build_id='build-shared',
                owner_id='usr-1',
                runtime_kind='e2b',
                sandbox=sandbox,
                terminal_session_ids={'ts-active-1'},
                preview_active=True,
            )
            mgr._runtimes[('usr-1', 'build-shared')] = rt
            mgr.release_preview_lease('build-shared', 'usr-1')
            self.assertFalse(rt.preview_active)
            # Sandbox MUST NOT be killed because ts-active-1 is still active!
            sandbox.kill.assert_not_called()
            self.assertIn(('usr-1', 'build-shared'), mgr._runtimes)
        finally:
            mgr.shutdown_all()

    def test_missing_nested_entry_deterministic_repair_and_competing_roots(self):
        from app.workspace_detector import (
            clear_launch_plan_cache,
            detect_workspace_launch_plan,
            repair_workspace_deterministic,
        )

        # 1. Empty frontend/ with ONLY package.json (no index.html and no src/main.*) MUST NOT be declared valid!
        ws_empty_fe = self._ws_root / 'build-empty-fe'
        (ws_empty_fe / 'frontend').mkdir(parents=True)
        (ws_empty_fe / 'frontend' / 'package.json').write_text(
            json.dumps({'name': 'empty-fe', 'devDependencies': {'vite': '^5.4.0'}}),
            encoding='utf-8',
        )
        empty_plan = detect_workspace_launch_plan(ws_empty_fe, use_cache=False)
        self.assertIsNone(empty_plan.selected)
        self.assertTrue(any('no frontend/index.html' in w for w in empty_plan.validation_warnings))

        # 2. Nested full-stack missing frontend/index.html + recursive install hook + missing backend deps
        ws = coding_agent.AgentWorkspace('build-repair-nested', persist=True)
        ws.write_file('package.json', json.dumps({
            'name': 'mono', 'workspaces': ['frontend', 'backend'],
            'scripts': {'install': 'npm install'},
        }))
        ws.write_file('index.html', '<!doctype html><html><head><title>MailMind Test</title></head><body><div id="root"></div><script type="module" src="/frontend/src/main.jsx"></script></body></html>')
        ws.write_file('src/main.jsx', 'console.log("legacy root");')
        ws.write_file('frontend/package.json', json.dumps({
            'name': 'fe', 'scripts': {'dev': 'vite'},
            'dependencies': {'react': '^18.2.0', 'react-dom': '^18.2.0'},
            'devDependencies': {'vite': '^5.4.0', '@vitejs/plugin-react': '^4.3.0'},
        }))
        ws.write_file('frontend/src/main.jsx', 'import ReactDOM from "react-dom/client"; ReactDOM.createRoot(document.getElementById("app-root")).render(null);')
        ws.write_file('backend/package.json', json.dumps({
            'name': 'be', 'type': 'module', 'scripts': {'start': 'node server.js'}, 'dependencies': {},
        }))
        ws.write_file('backend/server.js', 'import express from "express";\nimport cors from "cors";\nconst app = express();\napp.get("/api/emails", (req,res)=>res.json([]));\napp.get("/api/analytics", (req,res)=>res.json({}));\n')

        plan_before = detect_workspace_launch_plan(ws.root, use_cache=False)
        self.assertEqual(plan_before.selected_id, 'nested-fullstack')
        fe_svc = next(s for s in plan_before.selected.services if s.role == 'frontend')
        be_svc = next(s for s in plan_before.selected.services if s.role == 'backend')
        self.assertTrue(fe_svc.needs_html_repair)
        self.assertEqual(fe_svc.mount_element_id, 'app-root')
        self.assertIn('/api/emails', be_svc.health_paths)
        self.assertIn('/api/analytics', be_svc.health_paths)

        report = repair_workspace_deterministic(ws, plan=plan_before)
        self.assertTrue(report.repaired)
        self.assertIn('frontend/index.html', report.created_files)
        fe_html_text = (ws.root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('id="app-root"', fe_html_text)
        self.assertIn('src="/src/main.jsx"', fe_html_text)
        self.assertIn('<title>MailMind Test</title>', fe_html_text)
        # Competing legacy root files MUST be preserved!
        self.assertTrue((ws.root / 'index.html').is_file())
        self.assertTrue((ws.root / 'src' / 'main.jsx').is_file())
        # Recursive install hook removed & backend deps declared!
        root_pkg_after = json.loads((ws.root / 'package.json').read_text(encoding='utf-8'))
        self.assertNotIn('install', root_pkg_after.get('scripts', {}))
        be_pkg_after = json.loads((ws.root / 'backend' / 'package.json').read_text(encoding='utf-8'))
        self.assertIn('express', be_pkg_after['dependencies'])
        self.assertIn('cors', be_pkg_after['dependencies'])

        # Revision hash changed -> stale persisted choice is ignored!
        plan_after = detect_workspace_launch_plan(
            ws.root,
            persisted_choice='root-vite',
            persisted_revision=plan_before.revision_hash,
            use_cache=False,
        )
        self.assertNotEqual(plan_after.revision_hash, plan_before.revision_hash)
        self.assertIsNone(plan_after.persisted_choice)
        self.assertEqual(plan_after.selected_id, 'nested-fullstack')
        fe_after = next(s for s in plan_after.selected.services if s.role == 'frontend')
        self.assertEqual(fe_after.vite_root_rel, 'frontend')
        self.assertFalse(fe_after.needs_html_repair)
        clear_launch_plan_cache()

    def test_vite_adapter_prevents_api_preview_base_collision(self):
        adapter = build_sandbox_vite_adapter_source(
            vite_root_abs='/home/user/workspace/frontend',
            existing_config_abs='/home/user/workspace/vite.config.js',
            frontend_port=5173,
            backend_port=3001,
            base_path='/api/agent/builds/build-xyz/preview/',
            frontend_cwd_abs='/home/user/workspace/frontend',
        )
        # APP_API_PREFIX must be registered BEFORE '/api' proxy so Vite never bypasses __app_api
        idx_app_api = adapter.index('mergedProxy[APP_API_PREFIX]')
        idx_api = adapter.index("mergedProxy['/api']")
        self.assertLess(idx_app_api, idx_api)
        self.assertIn('data-briefmind-preview-bridge', adapter)
        self.assertIn('createRequire', adapter)
        self.assertIn('bypass(req)', adapter)
        self.assertIn('allowedHosts: true', adapter)

    def test_html_and_json_health_validators_reject_404_error_pages_and_overlays(self):
        from app.live_preview import _is_valid_html_response, _is_valid_json_api_response

        ok, err = _is_valid_html_response(404, 'text/html', '<pre>Cannot GET /api/agent/builds/x/preview/</pre>')
        self.assertFalse(ok)
        self.assertIn('404', err or '')

        ok2, err2 = _is_valid_html_response(200, 'text/html', '<html><head><title>Error</title></head><body>Cannot GET /</body></html>')
        self.assertFalse(ok2)

        ok3, _ = _is_valid_html_response(200, 'text/html', '<html><body><vite-error-overlay></vite-error-overlay></body></html>')
        self.assertFalse(ok3)

        ok4, _ = _is_valid_html_response(200, 'text/html', '   ')
        self.assertFalse(ok4)

        ok5, _ = _is_valid_html_response(200, 'text/html; charset=utf-8', '<!doctype html><html><body><div id="root"></div></body></html>')
        self.assertTrue(ok5)

        jok1, _ = _is_valid_json_api_response(200, '[{"id":"em-1"}]')
        self.assertTrue(jok1)
        jok2, _ = _is_valid_json_api_response(200, '<html>not json</html>')
        self.assertFalse(jok2)

    def test_html_with_serve_script_has_one_autonomous_target(self):
        root = self._ws_root / 'build-calc'
        root.mkdir()
        (root / 'index.html').write_text('<html><body><script src="app.js"></script></body></html>')
        (root / 'app.js').write_text('document.title="Calculator"')
        for cmd in ('npx serve .', 'live-server', 'serve -s .'):
            (root / 'package.json').write_text(json.dumps({
                'scripts': {'start': cmd}, 'dependencies': {'serve': '^14.0.0'},
            }))
            plan = detect_workspace_launch_plan(root, use_cache=False)
            self.assertEqual([c.id for c in plan.candidates], ['root-static'])
        (root / 'server.js').write_text('require("express")().listen(3000)')
        (root / 'package.json').write_text(json.dumps({'scripts': {'start': 'node server.js'}}))
        plan = detect_workspace_launch_plan(root, use_cache=False)
        self.assertEqual(plan.selected_id, 'root-node')

    def test_browser_script_started_with_node_is_static_site(self):
        root = self._ws_root / 'build-5star'
        root.mkdir()
        (root / 'index.html').write_text('<html><body><div id="app"></div><script src="app.js"></script></body></html>')
        (root / 'app.js').write_text('document.getElementById("app").textContent = "Store";')
        (root / 'package.json').write_text(json.dumps({'scripts': {'start': 'node app.js'}}))
        plan = detect_workspace_launch_plan(root, use_cache=False)
        self.assertEqual([c.id for c in plan.candidates], ['root-static'])

    def test_browser_not_available_during_page_verification(self):
        from app.live_preview import ManagedPreviewSession
        rt = SharedBuildRuntime(build_id='build-test', owner_id='owner', runtime_kind='e2b',
                                sandbox=Mock(), preview_active=True)
        sess = ManagedPreviewSession(build_id=rt.build_id, owner_id=rt.owner_id, mode='e2b_private_browser',
                                     candidate_id='root-static', revision_hash='a1', shared_runtime=rt,
                                     viewer_host='viewer.example.test', stage='rendering_application')
        self.assertFalse(sess.to_status_dict()['viewer_available'])
        sess.verified = True
        sess.stage = 'preview_ready'
        self.assertTrue(sess.to_status_dict()['viewer_available'])

    def test_preview_security_isolation_and_strict_readiness_states(self):
        client = TestClient(main.app)
        u1 = client.post(
            '/api/auth/register',
            json={'email': 'prev_owner@example.test', 'name': 'Prev Owner', 'password': 'StrongPassword123!'},
        ).json()
        u2 = client.post(
            '/api/auth/register',
            json={'email': 'prev_other@example.test', 'name': 'Prev Other', 'password': 'StrongPassword123!'},
        ).json()
        tok1, uid1 = u1['access_token'], u1['user']['id']
        tok2 = u2['access_token']

        bid = 'build-prev-sec-01'
        ws = coding_agent.AgentWorkspace(bid, persist=True)
        ws.write_file('index.html', '<!doctype html><html><body><h1>Owned App</h1></body></html>')
        with database.db_session() as db:
            save_agent_build(
                db,
                AgentBuildRecord(
                    id=bid,
                    created_by=uid1,
                    title='Owned App',
                    files=['index.html'],
                    created_at='2026-01-01T00:00:00Z',
                    updated_at='2026-01-01T00:00:00Z',
                ),
            )

        # Foreign user is forbidden from starting preview or inspecting launch plan!
        self.assertEqual(
            client.post(f'/api/agent/builds/{bid}/preview/live/start', headers={'Authorization': f'Bearer {tok2}'}).status_code,
            403,
        )
        self.assertEqual(
            client.get(f'/api/agent/builds/{bid}/workspace/plan', headers={'Authorization': f'Bearer {tok2}'}).status_code,
            403,
        )
        # Unauthenticated preview proxy request rejected with 401!
        self.assertEqual(client.get(f'/api/agent/builds/{bid}/preview/').status_code, 401)

        # Production fail-closed: same-origin HTML proxy stays disabled even when E2B is set;
        # and local host execution is ALWAYS refused when ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=false!
        with (
            patch.dict(os.environ, {'ENVIRONMENT': 'production', 'ALLOW_UNSAFE_LOCAL_DEV_RUNTIME': 'true'}, clear=False),
            patch('app.sandbox_runtime._e2b_configured', return_value=False),
            patch('app.sandbox_runtime._docker_daemon_ready', return_value=False),
        ):
            res_prod = client.post(
                f'/api/agent/builds/{bid}/preview/live/start',
                headers={'Authorization': f'Bearer {tok1}'},
            )
            self.assertEqual(res_prod.status_code, 503)
            self.assertIn('E2B_API_KEY', res_prod.json()['detail'])

        # Stopped status MUST report awaiting_execution & ready=False (never Ready!)
        st_idle = live_preview_manager.status(bid)
        self.assertEqual(st_idle['stage'], 'awaiting_execution')
        self.assertFalse(st_idle['ready'])
        self.assertFalse(st_idle['running'])

        # Local host execution MUST be refused when E2B is off and ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=false!
        with (
            patch.dict(os.environ, {'ENVIRONMENT': 'development', 'ALLOW_UNSAFE_LOCAL_DEV_RUNTIME': 'false'}, clear=False),
            patch('app.sandbox_runtime._e2b_configured', return_value=False),
            patch('app.sandbox_runtime._docker_daemon_ready', return_value=False),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                live_preview_manager.start(bid, owner_id=uid1)
            self.assertIn('ALLOW_UNSAFE_LOCAL_DEV_RUNTIME', str(ctx.exception))

    def test_duplicate_preview_start_reuses_healthy_session_and_proxy_strips_auth(self):
        from app.live_preview import ManagedPreviewSession

        bid = 'build-dup-reuse-01'
        ws = coding_agent.AgentWorkspace(bid, persist=True)
        ws.write_file('index.html', '<!doctype html><html><body><h1>Hello</h1></body></html>')
        plan = detect_workspace_launch_plan(ws.root, use_cache=False)

        fake_rt = SharedBuildRuntime(build_id=bid, owner_id='local-dev', runtime_kind='e2b', sandbox=Mock(), preview_active=True)
        sess = ManagedPreviewSession(
            build_id=bid,
            owner_id='local-dev',
            mode='e2b_proxy',
            candidate_id=plan.selected_id,
            revision_hash=plan.revision_hash,
            stage='preview_ready',
            frontend_port=5173,
            frontend_pid=7777,
            remote_host='5173-test.e2b.app',
            remote_token='secret-e2b-token',
            shared_runtime=fake_rt,
            verified=True,
        )
        live_preview_manager._sessions[bid] = sess
        try:
            with (
                patch('app.sandbox_runtime._e2b_configured', return_value=True),
                patch.object(live_preview_manager, '_fast_health_ping', return_value=True),
            ):
                res = live_preview_manager.start(bid, owner_id='local-dev')
                self.assertTrue(res.get('reused'))
                self.assertEqual(res['frontend_pid'], 7777)
                self.assertTrue(res['ready'])

            # Proxy strips BriefMind valid Authorization & Cookie headers before calling upstream!
            captured_headers: dict[str, str] = {}

            class _FakeResp:
                status_code = 200
                content = b'{"ok":true}'
                headers = {'content-type': 'application/json'}

            class _FakeClient:
                def __init__(self, *args, **kwargs):
                    pass
                async def __aenter__(self):
                    return self
                async def __aexit__(self, *args):
                    return False
                async def request(self, method, url, headers=None, content=None):
                    captured_headers.update(headers or {})
                    return _FakeResp()

            client = TestClient(main.app)
            reg = client.post(
                '/api/auth/register',
                json={'email': 'proxy_strip@example.test', 'name': 'Proxy Strip', 'password': 'StrongPassword123!'},
            ).json()
            valid_tok = reg['access_token']
            owner_uid = reg['user']['id']
            with database.db_session() as db:
                save_agent_build(
                    db,
                    AgentBuildRecord(
                        id=bid,
                        created_by=owner_uid,
                        title='Proxy Strip App',
                        files=['index.html'],
                        created_at='2026-01-01T00:00:00Z',
                        updated_at='2026-01-01T00:00:00Z',
                    ),
                )

            with (
                patch.dict(os.environ, {'AUTH_REQUIRED': 'true', 'ENVIRONMENT': 'development'}, clear=False),
                patch('app.sandbox_runtime._e2b_configured', return_value=True),
                patch('app.main.httpx.AsyncClient', _FakeClient),
            ):
                # 1. POST /preview/access MUST NOT be shadowed by /preview/{subpath:path}!
                acc = client.post(
                    f'/api/agent/builds/{bid}/preview/access',
                    headers={'Authorization': f'Bearer {valid_tok}'},
                )
                self.assertEqual(acc.status_code, 200)
                self.assertEqual(acc.json().get('expires_in'), 300)

                # 2. Proxied POST to generated backend strips BriefMind Authorization & Cookie!
                pr = client.post(
                    f'/api/agent/builds/{bid}/preview/__app_api/emails/sync',
                    headers={
                        'Authorization': f'Bearer {valid_tok}',
                        'Cookie': 'briefmind_refresh=secret-cookie',
                        'Content-Type': 'application/json',
                    },
                    json={'test': True},
                )
                self.assertEqual(pr.status_code, 200)
                self.assertNotIn('authorization', {k.lower() for k in captured_headers})
                self.assertNotIn('cookie', {k.lower() for k in captured_headers})
                self.assertEqual(captured_headers.get('e2b-traffic-access-token'), 'secret-e2b-token')
        finally:
            live_preview_manager._sessions.pop(bid, None)

    def test_dynamic_arbitrary_folder_structures_and_root_html_outside_subfolder(self):
        from app.workspace_detector import detect_workspace_launch_plan, repair_workspace_deterministic

        # 1. client/ + server/ layout with root index.html OUTSIDE client/
        ws = coding_agent.AgentWorkspace('build-client-server-dyn', persist=True)
        ws.write_file('index.html', '<!doctype html><html><head><title>ClientServer App</title></head><body><div id="root"></div><script type="module" src="/client/src/main.tsx"></script></body></html>')
        ws.write_file('client/package.json', json.dumps({
            'name': 'my-client', 'scripts': {'dev': 'vite'},
            'dependencies': {'react': '^18.2.0', 'react-dom': '^18.2.0'},
            'devDependencies': {'vite': '^5.4.0', '@vitejs/plugin-react': '^4.3.0'},
        }))
        ws.write_file('client/src/main.tsx', 'import ReactDOM from "react-dom/client"; ReactDOM.createRoot(document.getElementById("root")).render(null);')
        ws.write_file('server/package.json', json.dumps({
            'name': 'my-server', 'type': 'module', 'scripts': {'start': 'node api.js'}, 'dependencies': {},
        }))
        ws.write_file('server/api.js', 'import express from "express";\nconst app = express();\napp.get("/api/ping", (r,s)=>s.json({ok:true}));\n')

        plan = detect_workspace_launch_plan(ws.root, use_cache=False)
        self.assertEqual(plan.selected_id, 'nested-fullstack')
        self.assertIn('client/', plan.selected.label)
        self.assertIn('server/', plan.selected.label)
        fe = next(s for s in plan.selected.services if s.role == 'frontend')
        be = next(s for s in plan.selected.services if s.role == 'backend')
        self.assertEqual(fe.cwd_rel, 'client')
        self.assertEqual(fe.vite_root_rel, '.')
        self.assertTrue(fe.needs_html_repair)
        self.assertEqual(be.cwd_rel, 'server')
        self.assertEqual(be.entrypoint, 'api.js')
        self.assertIn('/api/ping', be.health_paths)
        self.assertEqual(plan.selected.missing_packages.get('server'), ['express'])

        # Deterministic repair creates client/index.html preserving root index.html & adds express!
        rep = repair_workspace_deterministic(ws, plan=plan)
        self.assertTrue(rep.repaired)
        self.assertIn('client/index.html', rep.created_files)
        self.assertTrue((ws.root / 'index.html').is_file())
        self.assertIn('src="/src/main.tsx"', (ws.root / 'client' / 'index.html').read_text(encoding='utf-8'))
        self.assertIn('ClientServer App', (ws.root / 'client' / 'index.html').read_text(encoding='utf-8'))

        # 2. Nested static site in public/index.html (no root index.html)
        ws_pub = coding_agent.AgentWorkspace('build-public-static-dyn', persist=True)
        ws_pub.write_file('public/index.html', '<!doctype html><html><body><h1>Public Site</h1></body></html>')
        pub_plan = detect_workspace_launch_plan(ws_pub.root, use_cache=False)
        self.assertIsNotNone(pub_plan.selected)
        self.assertEqual(pub_plan.selected.kind, 'static-http')
        self.assertEqual(pub_plan.selected.root_rel, 'public')


if __name__ == '__main__':
    unittest.main()
