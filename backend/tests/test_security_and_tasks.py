import asyncio
import json
import os
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException

from app import coding_agent, database
from app.intelligence import (
    analyze_project_intelligence,
    canonical_clarity_score,
    verify_requirement_evidence,
)
from app.repository import (
    agent_build_access_allowed,
    add_requirement_to_project,
    get_agent_build,
    get_project,
    save_project,
    update_requirement_in_project,
)
from app.sandbox_runtime import (
    E2B_WORKSPACE_PATH,
    SandboxProcessSupervisor,
    _terminal_dev_server,
    _upload_workspace_to_e2b,
    runtime_isolation_status,
    run_terminal_websocket,
    supervisor,
)
from app.schemas import AgentBuildRecord, ProjectRecord, RequirementNode
from app.tasks_and_artifacts import (
    capture_workspace_snapshot,
    compute_workspace_changes,
    create_agent_task,
    list_agent_tasks,
    list_artifacts,
    revert_workspace_file,
    save_artifact,
    update_agent_task_status,
)


class SecurityApprovalAndTasksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.test_environment = patch.dict(
            os.environ,
            {
                'BRIEFMIND_DB_PATH': str(Path(self.tmp.name) / 'security-tests.sqlite'),
                'AUTH_REQUIRED': 'false',
                'JWT_SECRET_KEY': 'unit-test-secret-that-is-never-used-in-production',
                'ENVIRONMENT': 'development',
            },
            clear=False,
        )
        self.test_environment.start()
        database.init_db()

    def tearDown(self):
        self.test_environment.stop()
        self.tmp.cleanup()

    def test_preview_stop_does_not_deadlock_when_process_is_missing(self):
        process_supervisor = SandboxProcessSupervisor()
        completed = threading.Event()
        result = {}

        def stop_preview():
            try:
                result['status'] = process_supervisor.stop('build-no-process')
            except Exception as exc:
                result['error'] = exc
            finally:
                completed.set()

        threading.Thread(target=stop_preview, daemon=True).start()
        self.assertTrue(completed.wait(1), 'stop() deadlocked while reading the status')
        self.assertNotIn('error', result)
        self.assertFalse(result['status']['running'])

    def test_preview_status_remains_responsive_during_dependency_install(self):
        process_supervisor = SandboxProcessSupervisor()
        install_started = threading.Event()
        release_install = threading.Event()
        start_completed = threading.Event()
        status_completed = threading.Event()
        errors = []

        def blocking_install(*args, **kwargs):
            install_started.set()
            release_install.wait(2)
            raise RuntimeError('Simulated install failure')

        def start_preview():
            try:
                process_supervisor.start('build-install-test')
            except Exception as exc:
                errors.append(exc)
            finally:
                start_completed.set()

        def read_status():
            process_supervisor.status('build-install-test')
            status_completed.set()

        with TemporaryDirectory() as tmp:
            (Path(tmp) / 'package.json').write_text(
                json.dumps({'scripts': {'dev': 'vite'}, 'devDependencies': {'vite': '^6.0.0'}}),
                encoding='utf-8',
            )
            with (
                patch(
                    'app.sandbox_runtime.runtime_isolation_status',
                    return_value={'preview_available': True},
                ),
                patch('app.sandbox_runtime.AgentWorkspace', return_value=Mock(root=Path(tmp))),
                patch(
                    'app.sandbox_runtime._detect_preview_command',
                    return_value=(['npm', 'run', 'dev'], 'vite-hmr'),
                ),
                patch('app.sandbox_runtime.shutil.which', return_value='npm'),
                patch('app.sandbox_runtime.subprocess.run', side_effect=blocking_install),
            ):
                threading.Thread(target=start_preview, daemon=True).start()
                self.assertTrue(install_started.wait(1))
                threading.Thread(target=read_status, daemon=True).start()
                try:
                    self.assertTrue(status_completed.wait(1), 'status() waited for npm install')
                finally:
                    release_install.set()
                self.assertTrue(start_completed.wait(1))
        self.assertEqual(len(errors), 1)

    def test_terminal_dev_server_configures_static_and_node_projects(self):
        with TemporaryDirectory() as tmp:
            project_dir = Path(tmp)
            (project_dir / 'index.html').write_text('<html></html>', encoding='utf-8')
            static_config = _terminal_dev_server(project_dir)
            self.assertEqual(static_config[0:2], ('python:3.12-alpine', 8000))

            (project_dir / 'package.json').write_text(
                json.dumps({
                    'scripts': {'dev': 'vite'},
                    'devDependencies': {'vite': '^6.0.0'},
                }),
                encoding='utf-8',
            )
            node_config = _terminal_dev_server(project_dir)
            self.assertEqual(node_config[0:2], ('node:22-alpine', 5173))
            self.assertIn('npm run dev', node_config[2])

    def test_terminal_dev_command_maps_port_and_shows_workspace_path(self):
        with TemporaryDirectory() as tmp:
            workspace_root = Path(tmp)
            (workspace_root / 'index.html').write_text('<html></html>', encoding='utf-8')
            command_args = []
            processes = []
            command_finished = threading.Event()

            class FakeProcess:
                def __init__(self):
                    read_fd, write_fd = os.pipe()
                    os.close(write_fd)
                    self.stdout = os.fdopen(read_fd, 'rb', buffering=0)

                def poll(self):
                    return 0

                def wait(self):
                    command_finished.set()
                    return 0

            def fake_popen(args, **kwargs):
                command_args.extend(args)
                process = FakeProcess()
                processes.append(process)
                return process

            class FakeWebSocket:
                query_params = {}
                headers = {}

                def __init__(self):
                    self.messages = []
                    self.command_sent = False

                async def accept(self):
                    pass

                async def send_text(self, message):
                    self.messages.append(message)

                async def receive_text(self):
                    if not self.command_sent:
                        self.command_sent = True
                        return 'npm run dev\r'
                    await asyncio.to_thread(command_finished.wait, 2)
                    await asyncio.sleep(0.05)
                    return 'exit\r'

            websocket = FakeWebSocket()
            with (
                patch('app.sandbox_runtime.AgentWorkspace', return_value=Mock(root=workspace_root)),
                patch(
                    'app.sandbox_runtime.runtime_isolation_status',
                    return_value={
                        'docker_ready': True,
                        'terminal_available': True,
                    },
                ),
                patch('app.sandbox_runtime._find_free_port', return_value=45678),
                patch('app.sandbox_runtime.subprocess.Popen', side_effect=fake_popen),
            ):
                asyncio.run(run_terminal_websocket(websocket, 'build-terminal-test'))

            port_index = command_args.index('-p')
            self.assertEqual(command_args[port_index + 1], '127.0.0.1:45678:8000')
            terminal_output = ''.join(websocket.messages)
            self.assertIn('http://127.0.0.1:45678', terminal_output)
            self.assertIn(str(workspace_root.resolve()), terminal_output)
            for process in processes:
                process.stdout.close()

    def _empty_project(self) -> ProjectRecord:
        return ProjectRecord(
            id='proj-sec-1',
            title='Security Test Project',
            domain='SaaS',
            original_prompt='Clinicians must authenticate with MFA.',
            requirements=[],
            questions=[],
            conflicts=[],
            sections=[],
            created_at='2026-12-07T00:00:00+00:00',
            updated_at='2026-12-07T00:00:00+00:00',
        )

    def test_approval_bypass_prevention_and_edit_invalidation(self):
        with TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / 'sec.db')
            with (
                patch.dict(os.environ, {'BRIEFMIND_DB_PATH': db_path}, clear=False),
                patch.object(database, 'DB_PATH', Path(db_path)),
            ):
                database.init_db()
                with database.db_session() as db:
                    proj = save_project(db, self._empty_project())
                    self.assertEqual(canonical_clarity_score(proj), 0)

                    # Adding even a CONFIRMED requirement must NOT auto-approve
                    proj, created = add_requirement_to_project(
                        db,
                        proj,
                        statement='Clinicians must authenticate with MFA.',
                        status='CONFIRMED',
                    )
                    self.assertFalse(created.approved)

                    # Non-human update (e.g. PATCH or MCP) cannot grant approved=True
                    proj = update_requirement_in_project(
                        db,
                        proj,
                        created.id,
                        status='CONFIRMED',
                        approved=True,
                        allow_human_approval=False,
                    )
                    self.assertFalse(proj.requirements[0].approved)
                    # Unapproved project can NEVER reach 100% clarity
                    self.assertLess(proj.clarity_score, 100)

                    # Explicit human review CAN grant approval
                    proj = update_requirement_in_project(
                        db,
                        proj,
                        created.id,
                        status='CONFIRMED',
                        approved=True,
                        allow_human_approval=True,
                    )
                    self.assertTrue(proj.requirements[0].approved)

                    # Editing statement MUST invalidate prior human approval
                    proj = update_requirement_in_project(
                        db,
                        proj,
                        created.id,
                        statement='Clinicians must authenticate with hardware keys.',
                    )
                    self.assertFalse(proj.requirements[0].approved)

    def test_literal_evidence_distinguishes_exact_from_candidate_overlap(self):
        corpus = [
            {
                'turn': 1,
                'source': 'original_prompt',
                'raw': 'Users can export invoices as PDF files.',
                'norm': 'users can export invoices as pdf files.',
            }
        ]
        exact = RequirementNode(
            id='r1',
            code='REQ-1',
            category='Functional',
            statement='export invoices as PDF files',
            status='CONFIRMED',
            approved=False,
        )
        ev_exact = verify_requirement_evidence(exact, corpus)
        self.assertTrue(ev_exact['verified'])
        self.assertEqual(ev_exact['match'], 'exact_literal')

        paraphrase = RequirementNode(
            id='r2',
            code='REQ-2',
            category='Functional',
            statement='Allow exporting monthly billing invoices to PDF format with watermarks.',
            status='CONFIRMED',
            approved=False,
        )
        ev_para = verify_requirement_evidence(paraphrase, corpus)
        self.assertFalse(ev_para['verified'])
        self.assertIn(ev_para['match'], ('candidate_passage', 'unverified'))

    def test_runtime_isolation_refuses_host_shell_without_docker_or_explicit_opt_in(self):
        with (
            patch('app.sandbox_runtime._docker_daemon_ready', return_value=False),
            patch.dict(
                os.environ,
                {
                    'ALLOW_UNSAFE_LOCAL_DEV_RUNTIME': 'false',
                    'E2B_API_KEY': '',
                },
                clear=False,
            ),
        ):
            iso = runtime_isolation_status()
            self.assertEqual(iso['mode'], 'disabled')
            self.assertFalse(iso['terminal_available'])
            with self.assertRaises(RuntimeError):
                supervisor.start('build-unsafe-check')

    def test_runtime_isolation_prefers_configured_e2b_for_terminal(self):
        with (
            patch('app.sandbox_runtime._docker_daemon_ready', return_value=False),
            patch.dict(
                os.environ,
                {
                    'E2B_API_KEY': 'test-key',
                    'ALLOW_UNSAFE_LOCAL_DEV_RUNTIME': 'false',
                },
                clear=False,
            ),
        ):
            iso = runtime_isolation_status()
            self.assertEqual(iso['mode'], 'e2b_sandbox')
            self.assertTrue(iso['isolated'])
            self.assertTrue(iso['terminal_available'])
            self.assertTrue(iso['preview_available'])

    def test_production_preview_requires_isolated_domain_routing(self):
        with (
            patch('app.sandbox_runtime._docker_daemon_ready', return_value=False),
            patch.dict(
                os.environ,
                {
                    'ENVIRONMENT': 'production',
                    'E2B_API_KEY': 'test-key',
                    'PREVIEW_BASE_DOMAIN': '',
                    'ALLOW_UNSAFE_LOCAL_DEV_RUNTIME': 'false',
                },
                clear=False,
            ),
        ):
            iso = runtime_isolation_status()
            self.assertTrue(iso['terminal_available'])
            self.assertTrue(iso['preview_runtime_available'])
            self.assertFalse(iso['preview_origin_isolated'])
            self.assertFalse(iso['preview_available'])
            self.assertIn('routing and TLS', iso['preview_public_block_reason'])

            with self.assertRaisesRegex(RuntimeError, 'Public previews are disabled'):
                SandboxProcessSupervisor().start('build-production-preview-blocked')

    def test_terminal_uses_e2b_when_configured(self):
        class FakeWebSocket:
            query_params = {}
            headers = {}

            async def accept(self):
                pass

            async def send_text(self, message):
                pass

        with (
            patch.dict(os.environ, {'AUTH_REQUIRED': 'false'}, clear=False),
            patch('app.sandbox_runtime.AgentWorkspace', return_value=Mock(root=Path('.'))),
            patch(
                'app.sandbox_runtime.runtime_isolation_status',
                return_value={
                    'e2b_configured': True,
                    'terminal_available': True,
                },
            ),
            patch(
                'app.sandbox_runtime._run_e2b_terminal',
                new_callable=AsyncMock,
            ) as e2b_terminal,
        ):
            asyncio.run(run_terminal_websocket(FakeWebSocket(), 'build-e2b-terminal-test'))

        e2b_terminal.assert_awaited_once()

    def test_e2b_workspace_upload_excludes_secrets_and_dependency_folders(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'src').mkdir()
            (root / 'src' / 'app.py').write_text('print("hello")', encoding='utf-8')
            (root / '.env').write_text('SECRET=value', encoding='utf-8')
            (root / '.env.example').write_text('SECRET=', encoding='utf-8')
            (root / 'node_modules').mkdir()
            (root / 'node_modules' / 'package.json').write_text('{}', encoding='utf-8')
            sandbox = Mock()

            _upload_workspace_to_e2b(sandbox, root)

            sandbox.commands.run.assert_called_once_with(
                f'mkdir -p {E2B_WORKSPACE_PATH}'
            )
            uploaded = sandbox.files.write_files.call_args.args[0]
            self.assertEqual(
                uploaded,
                [{
                    'path': f'{E2B_WORKSPACE_PATH}/src/app.py',
                    'data': b'print("hello")',
                }],
            )

    def test_e2b_preview_runs_in_remote_sandbox_and_uses_remote_target(self):
        sandbox = Mock()
        sandbox.get_host.return_value = '8000-example.e2b.app'
        sandbox.traffic_access_token = 'test-access-token'
        create_sandbox = Mock(return_value=sandbox)

        class FakeSandbox:
            create = create_sandbox

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'index.html').write_text('<html></html>', encoding='utf-8')
            process_supervisor = SandboxProcessSupervisor()
            with (
                patch.dict('sys.modules', {'e2b': SimpleNamespace(Sandbox=FakeSandbox)}),
                patch(
                    'app.sandbox_runtime.runtime_isolation_status',
                    return_value={
                        'preview_available': True,
                        'e2b_configured': True,
                    },
                ),
                patch('app.sandbox_runtime.AgentWorkspace', return_value=Mock(root=root)),
                patch('app.sandbox_runtime.build_opener') as preview_opener,
            ):
                preview_opener.return_value.open.return_value.__enter__.return_value.status = 200
                status = process_supervisor.start('build-e2b-preview-test')
                self.assertEqual(status['mode'], 'e2b_static-http')
                self.assertTrue(status['running'])
                self.assertTrue(status['workspace_synced'])
                self.assertTrue(status['preview_healthy'])
                self.assertEqual(status['preview_health_status'], 200)
                create_sandbox.assert_called_once_with(
                    timeout=3600,
                    metadata={'build_id': 'build-e2b-preview-test', 'purpose': 'preview'},
                    network={
                        'allow_public_traffic': False,
                        'expose_localhost_ports': False,
                    },
                )
                self.assertEqual(
                    process_supervisor.get_preview_target('build-e2b-preview-test'),
                    'https://8000-example.e2b.app',
                )
                sandbox.commands.run.assert_any_call(
                    f'mkdir -p {E2B_WORKSPACE_PATH}'
                )
                sandbox.commands.run.assert_any_call(
                    'rm -f /tmp/briefmind-preview.log /tmp/briefmind-preview.exit && '
                    '(python3 -m http.server 8000 --bind 0.0.0.0) > /tmp/briefmind-preview.log 2>&1; '
                    'echo $? > /tmp/briefmind-preview.exit',
                    cwd=E2B_WORKSPACE_PATH,
                    background=True,
                )
                self.assertEqual(
                    process_supervisor.get_preview_headers('build-e2b-preview-test'),
                    {'e2b-traffic-access-token': sandbox.traffic_access_token},
                )
                self.assertEqual(
                    sandbox.traffic_access_token,
                    process_supervisor._procs['build-e2b-preview-test'].remote_token,
                )
                process_supervisor.stop('build-e2b-preview-test')
                sandbox.kill.assert_called_once_with()

    def test_e2b_preview_is_stopped_when_http_health_check_fails(self):
        sandbox = Mock()
        sandbox.get_host.return_value = '8000-example.e2b.app'
        sandbox.traffic_access_token = 'test-access-token'

        class FakeSandbox:
            create = Mock(return_value=sandbox)

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'index.html').write_text('<html></html>', encoding='utf-8')
            process_supervisor = SandboxProcessSupervisor()
            with (
                patch.dict('sys.modules', {'e2b': SimpleNamespace(Sandbox=FakeSandbox)}),
                patch(
                    'app.sandbox_runtime.runtime_isolation_status',
                    return_value={'preview_available': True, 'e2b_configured': True},
                ),
                patch('app.sandbox_runtime.AgentWorkspace', return_value=Mock(root=root)),
                patch('app.sandbox_runtime.build_opener') as preview_opener,
                patch('app.sandbox_runtime.time.monotonic', side_effect=[0.0, 0.0, 91.0]),
                patch('app.sandbox_runtime.time.sleep'),
            ):
                preview_opener.return_value.open.side_effect = HTTPError(
                    'https://preview.invalid/',
                    503,
                    'unavailable',
                    {},
                    None,
                )
                with self.assertRaisesRegex(RuntimeError, 'Preview health verification failed'):
                    process_supervisor.start('build-e2b-unhealthy-test')

        sandbox.kill.assert_called_once_with()
        self.assertFalse(process_supervisor.status('build-e2b-unhealthy-test')['running'])

    def test_build_owner_persists_without_being_exposed_in_api_payload(self):
        with TemporaryDirectory() as tmp:
            with patch.dict(
                os.environ,
                {'BRIEFMIND_DB_PATH': str(Path(tmp) / 'build-owner.db')},
                clear=False,
            ):
                database.init_db()
                with database.db_session() as db:
                    record = AgentBuildRecord(
                        id='build-owned',
                        title='Owned build',
                        created_by='user-owner',
                        created_at='2026-12-08T00:00:00+00:00',
                        updated_at='2026-12-08T00:00:00+00:00',
                    )
                    from app.repository import save_agent_build

                    save_agent_build(db, record)
                    loaded = get_agent_build(db, 'build-owned')
                    self.assertEqual(loaded.created_by, 'user-owner')
                    self.assertNotIn('created_by', loaded.model_dump())
                    self.assertTrue(agent_build_access_allowed(db, loaded, 'user-owner'))
                    self.assertFalse(agent_build_access_allowed(db, loaded, 'other-user'))

    def test_preview_access_cookie_is_scoped_to_owner_and_build(self):
        from fastapi import HTTPException
        from starlette.requests import Request

        from app.auth_routes import UserProfile
        from app.main import (
            _authorize_agent_build_access,
            _authorize_preview_access,
            _preview_cookie_name,
        )
        from app.security import create_preview_token

        with TemporaryDirectory() as tmp:
            with patch.dict(
                os.environ,
                {
                    'BRIEFMIND_DB_PATH': str(Path(tmp) / 'preview-access.db'),
                    'AUTH_REQUIRED': 'true',
                },
                clear=False,
            ):
                database.init_db()
                with database.db_session() as db:
                    now = '2026-12-08T00:00:00+00:00'
                    db.execute(
                        'INSERT INTO users (id, email, name, role, password_hash, created_at) '
                        'VALUES (?, ?, ?, ?, ?, ?)',
                        ('user-owner', 'owner@example.test', 'Owner', 'pm', 'hash', now),
                    )
                    record = AgentBuildRecord(
                        id='build-preview-owned',
                        title='Owned preview',
                        created_by='user-owner',
                        created_at=now,
                        updated_at=now,
                    )
                    from app.repository import save_agent_build

                    save_agent_build(db, record)
                    user = UserProfile(
                        id='user-owner',
                        email='owner@example.test',
                        name='Owner',
                        role='pm',
                        created_at=now,
                    )
                    _authorize_agent_build_access(
                        'build-preview-owned',
                        user=user,
                        db=db,
                    )
                    with self.assertRaises(HTTPException) as unauthorized:
                        _authorize_agent_build_access(
                            'build-preview-owned',
                            user=UserProfile(
                                id='other-user',
                                email='other@example.test',
                                name='Other',
                                role='pm',
                                created_at=now,
                            ),
                            db=db,
                        )
                    self.assertEqual(unauthorized.exception.status_code, 403)

                    token = create_preview_token(
                        user_id='user-owner',
                        build_id='build-preview-owned',
                    )
                    cookie = f'{_preview_cookie_name("build-preview-owned")}={token}'
                    request = Request({
                        'type': 'http',
                        'method': 'GET',
                        'path': '/api/agent/builds/build-preview-owned/preview/',
                        'query_string': b'',
                        'headers': [(b'cookie', cookie.encode('ascii'))],
                        'server': ('test', 443),
                        'client': ('127.0.0.1', 12345),
                        'scheme': 'https',
                        'http_version': '1.1',
                    })
                    _authorize_preview_access(
                        'build-preview-owned',
                        request,
                        user=None,
                        db=db,
                    )
                    with self.assertRaises(HTTPException) as wrong_build:
                        _authorize_preview_access(
                            'another-build',
                            request,
                            user=None,
                            db=db,
                        )
                    self.assertEqual(wrong_build.exception.status_code, 401)

    def test_preview_proxy_does_not_follow_upstream_redirects(self):
        from app import main
        from starlette.requests import Request

        upstream = Mock(
            status_code=302,
            headers={'location': 'http://169.254.169.254/latest/meta-data/'},
            content=b'',
        )
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.request = AsyncMock(return_value=upstream)
        request = Request({
            'type': 'http',
            'method': 'GET',
            'path': '/api/agent/builds/build-owned/preview/',
            'query_string': b'',
            'headers': [],
            'server': ('test', 443),
            'client': ('127.0.0.1', 12345),
            'scheme': 'https',
            'http_version': '1.1',
        })

        with (
            patch.object(main.supervisor, 'get_preview_target', return_value='https://preview.e2b.app'),
            patch.object(
                main.supervisor,
                'get_preview_headers',
                return_value={'e2b-traffic-access-token': 'scoped-test-token'},
            ),
            patch.object(
                main,
                'runtime_isolation_status',
                return_value={'preview_available': True},
            ),
            patch('app.main.httpx.AsyncClient', return_value=client) as client_factory,
        ):
            response = asyncio.run(main.api_build_preview_proxy('build-owned', request))

        self.assertEqual(response.status_code, 302)
        self.assertFalse(client_factory.call_args.kwargs['follow_redirects'])
        self.assertEqual(
            client.request.call_args.kwargs['headers'],
            {'e2b-traffic-access-token': 'scoped-test-token'},
        )

    def test_production_preview_proxy_is_blocked(self):
        from app import main
        from starlette.requests import Request

        request = Request({
            'type': 'http',
            'method': 'GET',
            'path': '/api/agent/builds/build-owned/preview/',
            'query_string': b'',
            'headers': [],
            'server': ('test', 443),
            'client': ('127.0.0.1', 12345),
            'scheme': 'https',
            'http_version': '1.1',
        })
        with (
            patch.object(
                main,
                'runtime_isolation_status',
                return_value={
                    'preview_available': False,
                    'preview_public_block_reason': 'Public previews are disabled in production.',
                },
            ),
            patch.object(main.supervisor, 'get_preview_target') as get_preview_target,
        ):
            with self.assertRaises(HTTPException) as blocked:
                asyncio.run(main.api_build_preview_proxy('build-owned', request))

        self.assertEqual(blocked.exception.status_code, 503)
        get_preview_target.assert_not_called()

    def test_persistent_agent_tasks_artifacts_and_workspace_diffs(self):
        with TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / 'tasks.db')
            ws_root = Path(tmp) / 'generated_projects'
            with (
                patch.dict(os.environ, {'BRIEFMIND_DB_PATH': db_path}, clear=False),
                patch.object(database, 'DB_PATH', Path(db_path)),
                patch.object(coding_agent, 'PROJECTS_ROOT', ws_root),
            ):
                database.init_db()
                with database.db_session() as db:
                    task = create_agent_task(
                        db,
                        project_id='proj-1',
                        build_id='build-diff1',
                        title='Generate invoice module',
                        mode='planning',
                    )
                    self.assertEqual(task['status'], 'PLANNING')
                    art = save_artifact(
                        db,
                        project_id='proj-1',
                        task_id=task['id'],
                        kind='implementation_plan',
                        title='Plan v1',
                        content={'objective': 'Invoice module'},
                    )
                    self.assertEqual(art['version'], 1)
                    updated = update_agent_task_status(
                        db,
                        task['id'],
                        status='AWAITING_REVIEW',
                        plan_artifact_id=art['id'],
                    )
                    self.assertEqual(updated['status'], 'AWAITING_REVIEW')
                    self.assertEqual(len(list_agent_tasks(db, project_id='proj-1')), 1)
                    self.assertEqual(len(list_artifacts(db, 'proj-1')), 1)

                    # Real workspace snapshot -> modify -> unified diff -> revert
                    ws = coding_agent.AgentWorkspace('build-diff1', persist=True)
                    ws.write_file('index.html', '<h1>v1</h1>\n')
                    capture_workspace_snapshot(db, 'build-diff1', label='base')
                    ws.write_file('index.html', '<h1>v2</h1>\n')
                    ws.write_file('app.js', 'console.log(1);\n')

                    diff_report = compute_workspace_changes(db, 'build-diff1')
                    by_path = {c['path']: c for c in diff_report['changes']}
                    self.assertEqual(by_path['index.html']['status'], 'modified')
                    self.assertIn('-<h1>v1</h1>', by_path['index.html']['diff'])
                    self.assertIn('+<h1>v2</h1>', by_path['index.html']['diff'])
                    self.assertEqual(by_path['app.js']['status'], 'added')

                    revert_workspace_file(db, 'build-diff1', 'index.html')
                    self.assertEqual(ws.read_file('index.html')['content'], '<h1>v1</h1>\n')


if __name__ == '__main__':
    unittest.main()
