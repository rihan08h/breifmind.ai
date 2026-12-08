import asyncio
import json
import os
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from app import coding_agent, database
from app.intelligence import (
    analyze_project_intelligence,
    canonical_clarity_score,
    verify_requirement_evidence,
)
from app.repository import (
    add_requirement_to_project,
    get_project,
    save_project,
    update_requirement_in_project,
)
from app.sandbox_runtime import (
    SandboxProcessSupervisor,
    _terminal_dev_server,
    runtime_isolation_status,
    run_terminal_websocket,
    supervisor,
)
from app.schemas import ProjectRecord, RequirementNode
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
            patch.dict(os.environ, {'ALLOW_UNSAFE_LOCAL_DEV_RUNTIME': 'false'}, clear=False),
        ):
            iso = runtime_isolation_status()
            self.assertEqual(iso['mode'], 'disabled')
            self.assertFalse(iso['terminal_available'])
            with self.assertRaises(RuntimeError):
                supervisor.start('build-unsafe-check')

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
                    ws = coding_agent.AgentWorkspace('build-diff1')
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
