"""Regression tests for:
1. Terminal session exhaustion (4429), lifecycle states, reuse, concurrent creation,
   multi-user & local client isolation, detached TTL expiry, preview independence, and recovery.
2. Non-repetitive AI clarification, semantic deduplication, delegation, deferral, and stage progression.
3. Requirement-to-code-to-test traceability, change-impact analysis, and Engineering Verification Report.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.database as database
import app.main as main_mod
from app.ai_interface import AIAnswerResult
from app.clarification_engine import (
    DELEGATE_OPTION_LABEL,
    apply_clarification_answer_resolution,
    deduplicate_requirements,
    normalize_initial_discovery,
)
from app.coding_agent import AgentWorkspace
from app.engineering_verification import (
    analyze_change_impact,
    render_verification_report_markdown,
    run_engineering_verification,
)
from app.live_preview import ManagedPreviewSession, live_preview_manager
from app.repository import now_iso, save_project
from app.schemas import ProjectRecord, RequirementNode, SmartQuestion
from app.terminal_manager import (
    BasePtyBackend,
    MAX_SESSIONS_PER_USER,
    SharedBuildRuntime,
    TerminalQuotaExceededError,
    TerminalSessionManager,
    resolve_local_owner_id,
)


class _FakePty(BasePtyBackend):
    runtime_kind = 'fake_pty'
    _pid_seq = 5000

    def __init__(self, on_exit=None):
        _FakePty._pid_seq += 1
        self._pid = _FakePty._pid_seq
        self._alive = True
        self._on_exit = on_exit
        self.written: list[bytes] = []

    @property
    def pid(self):
        return self._pid

    @property
    def alive(self):
        return self._alive

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def kill(self) -> None:
        self._alive = False

    def simulate_exit(self, code: int = 0) -> None:
        self._alive = False
        if self._on_exit:
            self._on_exit(code)


class TestTerminalLifecycleAnd4429(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix='bm-r3-term-'))
        self._old_db_path = database.DB_PATH
        self._old_env_db = os.environ.get('BRIEFMIND_DB_PATH')
        database.DB_PATH = str(self.tmp_dir / 'test.db')
        os.environ['BRIEFMIND_DB_PATH'] = database.DB_PATH
        database._INITIALIZED_DATABASES.clear()
        database.init_db()

        self.mgr = TerminalSessionManager(detached_ttl_seconds=2, idle_ttl_seconds=4)
        self.workspaces: dict[str, AgentWorkspace] = {}

    def tearDown(self) -> None:
        self.mgr.shutdown_all()
        database.DB_PATH = self._old_db_path
        if self._old_env_db is None:
            os.environ.pop('BRIEFMIND_DB_PATH', None)
        else:
            os.environ['BRIEFMIND_DB_PATH'] = self._old_env_db
        database._INITIALIZED_DATABASES.clear()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _ws(self, build_id: str) -> AgentWorkspace:
        if build_id not in self.workspaces:
            ws = AgentWorkspace(build_id, persist=False)
            ws.write_file('index.html', '<html><body>Hi</body></html>')
            self.workspaces[build_id] = ws
        return self.workspaces[build_id]

    def _patch_manager_runtime(self):
        def _fake_runtime(build_id: str, owner_id: str, workspace: AgentWorkspace, purpose: str = 'workspace'):
            key = (owner_id, build_id)
            with self.mgr._lock:
                if key not in self.mgr._runtimes:
                    self.mgr._runtimes[key] = SharedBuildRuntime(
                        build_id=build_id,
                        owner_id=owner_id,
                        runtime_kind='local',
                    )
                return self.mgr._runtimes[key]

        return patch.object(self.mgr, 'get_or_create_build_runtime', side_effect=_fake_runtime)

    def test_open_and_close_ten_sessions_sequentially_never_hits_4429(self) -> None:
        with self._patch_manager_runtime(), patch('app.terminal_manager.LocalConPtyBackend', side_effect=lambda **kw: _FakePty(kw.get('on_exit'))), patch('app.terminal_manager.LocalPosixPtyBackend', side_effect=lambda **kw: _FakePty(kw.get('on_exit'))):
            for idx in range(10):
                bid = f'build-seq-{idx:02d}'
                sess, reattached, _ = self.mgr.create_or_reattach(
                    build_id=bid,
                    owner_id='user-seq',
                    workspace=self._ws(bid),
                )
                self.assertFalse(reattached)
                killed = self.mgr.kill_session(sess.session_id, bid, 'user-seq')
                self.assertTrue(killed)

            summary = self.mgr.list_owner_sessions('user-seq')
            self.assertEqual(summary['active_count'], 0)
            self.assertEqual(len(summary['sessions']), 0)

    def test_browser_refresh_and_reconnect_reuse_detached_session_without_leaking_quota(self) -> None:
        with self._patch_manager_runtime(), patch('app.terminal_manager.LocalConPtyBackend', side_effect=lambda **kw: _FakePty(kw.get('on_exit'))), patch('app.terminal_manager.LocalPosixPtyBackend', side_effect=lambda **kw: _FakePty(kw.get('on_exit'))):
            ws = self._ws('build-refresh-01')
            first, reattached, _ = self.mgr.create_or_reattach(
                build_id='build-refresh-01',
                owner_id='user-refresh',
                workspace=ws,
            )
            self.assertFalse(reattached)
            # Simulate browser refresh: WS detaches (no attachment) and reconnects with session_id=None
            first.status = 'detached'
            first.detached_at = time.monotonic()

            for _ in range(10):
                reused, was_reattached, _ = self.mgr.create_or_reattach(
                    build_id='build-refresh-01',
                    owner_id='user-refresh',
                    workspace=ws,
                    requested_session_id=None,
                    force_new=False,
                )
                self.assertTrue(was_reattached)
                self.assertEqual(reused.session_id, first.session_id)
                reused.status = 'detached'
                reused.detached_at = time.monotonic()

            summary = self.mgr.list_owner_sessions('user-refresh')
            self.assertEqual(summary['active_count'], 1)

    def test_genuine_limit_4429_recovery_and_multi_user_isolation(self) -> None:
        with self._patch_manager_runtime(), patch('app.terminal_manager.LocalConPtyBackend', side_effect=lambda **kw: _FakePty(kw.get('on_exit'))), patch('app.terminal_manager.LocalPosixPtyBackend', side_effect=lambda **kw: _FakePty(kw.get('on_exit'))):
            created_ids = []
            for idx in range(MAX_SESSIONS_PER_USER):
                bid = f'build-lim-{idx}'
                sess, _, _ = self.mgr.create_or_reattach(
                    build_id=bid,
                    owner_id='user-a',
                    workspace=self._ws(bid),
                    force_new=True,
                )
                sess.detached_at = time.monotonic()
                created_ids.append((sess.session_id, bid))

            # 7th session for user-a MUST raise TerminalQuotaExceededError with accurate metadata
            with self.assertRaises(TerminalQuotaExceededError) as ctx:
                self.mgr.create_or_reattach(
                    build_id='build-lim-extra',
                    owner_id='user-a',
                    workspace=self._ws('build-lim-extra'),
                    force_new=True,
                )
            self.assertEqual(ctx.exception.meta.get('active_count'), MAX_SESSIONS_PER_USER)
            self.assertEqual(ctx.exception.meta.get('max_sessions'), MAX_SESSIONS_PER_USER)

            # Reconnecting to an EXISTING session still succeeds even when at quota limit!
            existing_sid, existing_bid = created_ids[0]
            reconnected, was_reattached, _ = self.mgr.create_or_reattach(
                build_id=existing_bid,
                owner_id='user-a',
                workspace=self._ws(existing_bid),
                requested_session_id=existing_sid,
            )
            self.assertTrue(was_reattached)
            self.assertEqual(reconnected.session_id, existing_sid)

            # User B is completely isolated from User A's quota and cannot kill User A's session
            self.assertFalse(self.mgr.kill_session_by_owner(existing_sid, 'user-b'))
            sess_b, _, _ = self.mgr.create_or_reattach(
                build_id='build-user-b',
                owner_id='user-b',
                workspace=self._ws('build-user-b'),
            )
            self.assertEqual(sess_b.owner_id, 'user-b')

            # Cleanup detached sessions for User A frees quota and allows new session creation
            reaped = self.mgr.reconcile_and_reap(owner_id='user-a', close_detached=True)
            self.assertGreaterEqual(reaped['sessions_reaped'], 1)
            new_a, _, _ = self.mgr.create_or_reattach(
                build_id='build-lim-recovered',
                owner_id='user-a',
                workspace=self._ws('build-lim-recovered'),
            )
            self.assertTrue(new_a.alive)

    def test_concurrent_terminal_creation_respects_atomic_user_quota(self) -> None:
        with self._patch_manager_runtime(), patch('app.terminal_manager.LocalConPtyBackend', side_effect=lambda **kw: _FakePty(kw.get('on_exit'))), patch('app.terminal_manager.LocalPosixPtyBackend', side_effect=lambda **kw: _FakePty(kw.get('on_exit'))):
            def _attempt(i: int):
                bid = f'build-conc-{i}'
                return self.mgr.create_or_reattach(
                    build_id=bid,
                    owner_id='user-conc',
                    workspace=self._ws(bid),
                    force_new=True,
                )

            successes = 0
            quota_errors = 0
            with ThreadPoolExecutor(max_workers=10) as pool:
                futs = [pool.submit(_attempt, i) for i in range(10)]
                for f in futs:
                    try:
                        f.result()
                        successes += 1
                    except TerminalQuotaExceededError:
                        quota_errors += 1

            self.assertEqual(successes, MAX_SESSIONS_PER_USER)
            self.assertEqual(quota_errors, 10 - MAX_SESSIONS_PER_USER)
            self.assertEqual(self.mgr.list_owner_sessions('user-conc')['active_count'], MAX_SESSIONS_PER_USER)

    def test_detached_ttl_expiration_and_preview_runtime_preservation(self) -> None:
        with self._patch_manager_runtime(), patch('app.terminal_manager.LocalConPtyBackend', side_effect=lambda **kw: _FakePty(kw.get('on_exit'))), patch('app.terminal_manager.LocalPosixPtyBackend', side_effect=lambda **kw: _FakePty(kw.get('on_exit'))):
            ws = self._ws('build-ttl-prev')
            sess, _, _ = self.mgr.create_or_reattach(
                build_id='build-ttl-prev',
                owner_id='user-ttl',
                workspace=ws,
            )
            # Mark preview active on shared runtime
            rt = self.mgr.get_shared_runtime('build-ttl-prev', 'user-ttl')
            assert rt is not None
            rt.preview_active = True

            # Expire detached terminal session past detached_ttl_seconds
            sess.status = 'detached'
            sess.detached_at = time.monotonic() - 10.0
            reaped = self.mgr.reconcile_and_reap(owner_id='user-ttl')
            self.assertEqual(reaped['sessions_reaped'], 1)
            self.assertEqual(self.mgr.list_owner_sessions('user-ttl')['active_count'], 0)
            # Preview runtime MUST remain alive!
            self.assertIsNotNone(self.mgr.get_shared_runtime('build-ttl-prev', 'user-ttl'))
            self.assertTrue(rt.preview_active)

    def test_local_anonymous_client_id_isolation_blocked_in_production(self) -> None:
        with patch.dict(os.environ, {'ENVIRONMENT': 'development', 'AUTH_REQUIRED': 'false'}, clear=False):
            owner_a = resolve_local_owner_id(None, 'cli_tabA_123456')
            owner_b = resolve_local_owner_id(None, 'cli_tabB_654321')
            self.assertNotEqual(owner_a, owner_b)
            self.assertEqual(owner_a, 'local-dev:cli_tabA_123456')
        with patch.dict(os.environ, {'ENVIRONMENT': 'production', 'AUTH_REQUIRED': 'true'}, clear=False):
            self.assertEqual(resolve_local_owner_id(None, 'cli_tabA_123456'), 'local-dev')
            self.assertEqual(resolve_local_owner_id('usr-real', 'cli_tabA_123456'), 'usr-real')

    def test_runtime_status_never_returns_undefined_port_or_label(self) -> None:
        st_idle = live_preview_manager.status('build-nonexistent-999')
        self.assertEqual(st_idle['runtime_label'], 'Not initialized')
        self.assertIn('port', st_idle)
        sess = ManagedPreviewSession(
            build_id='build-status-check',
            owner_id='user-1',
            mode='e2b_proxy',
            candidate_id='nested_fullstack',
            revision_hash='abc123',
            stage='preview_ready',
            frontend_port=5174,
            backend_port=3000,
            verified=True,
        )
        d = sess.to_status_dict()
        self.assertEqual(d['port'], 5174)
        self.assertEqual(d['runtime_provider'], 'e2b')
        self.assertEqual(d['runtime_label'], 'E2B Sandbox')


class TestNonRepetitiveClarification(unittest.TestCase):
    def test_ecommerce_overlapping_payment_questions_consolidate_and_never_repeat(self) -> None:
        reqs = [
            RequirementNode(id='req-1', code='REQ-1', category='Catalog', statement='Display product catalog with search and category filters', status='CONFIRMED'),
            RequirementNode(id='req-2', code='REQ-2', category='Payments', statement='Select credit/debit card processing provider', status='MISSING', is_blocker=True),
            RequirementNode(id='req-3', code='REQ-3', category='Payments', statement='Choose payment gateway integration for checkout', status='MISSING', is_blocker=True),
            RequirementNode(id='req-4', code='REQ-4', category='Payments', statement='Decide payment processor for additional payment methods', status='MISSING'),
            RequirementNode(id='req-5', code='REQ-5', category='Cart', statement='Define shopping cart persistence behavior', status='MISSING', is_blocker=True),
        ]
        questions = [
            SmartQuestion(id='q-1', target_req_id='req-2', category='Payments', prompt='Which provider should handle credit/debit card processing?', options=['Stripe', 'PayPal']),
            SmartQuestion(id='q-2', target_req_id='req-3', category='Payments', prompt='Which payment gateway should be integrated?', options=['Stripe', 'Braintree']),
            SmartQuestion(id='q-3', target_req_id='req-4', category='Payments', prompt='What additional payment methods and payment processor should checkout support?', options=['Apple Pay', 'Razorpay']),
            SmartQuestion(id='q-4', target_req_id='req-5', category='Cart', prompt='How should the shopping cart persist items?', options=['Browser localStorage', 'Backend DB']),
        ]
        dedup_reqs, clean_qs = normalize_initial_discovery(reqs, questions)

        # All 3 overlapping payment requirements must collapse into ONE coherent payment requirement + ONE question!
        payment_qs = [q for q in clean_qs if q.topic_key == 'payment_integration']
        self.assertEqual(len(payment_qs), 1)
        self.assertTrue(any('mock' in opt.lower() or 'demo' in opt.lower() for opt in payment_qs[0].options))
        self.assertIn(DELEGATE_OPTION_LABEL, payment_qs[0].options)

        project = ProjectRecord(
            id='proj-ecom-test',
            title='E-Commerce App',
            domain='E-Commerce',
            original_prompt='Build an e-commerce store with catalog, cart, and checkout',
            stage='INTERVIEW',
            requirements=dedup_reqs,
            questions=clean_qs,
            created_at=now_iso(),
            updated_at=now_iso(),
        )

        # Answer payment question with mock checkout, while a misbehaving LLM STILL tries to propose
        # another redundant payment processor question!
        pay_q = payment_qs[0]
        redundant_llm_next = SmartQuestion(
            id='q-dup',
            target_req_id=None,
            category='Payments',
            prompt='Which payment processor should process credit and debit cards?',
            options=['Stripe', 'Square'],
        )
        apply_clarification_answer_resolution(
            project,
            pay_q,
            'Demo / mock checkout (no real payments)',
            resolved_req_id=pay_q.target_req_id,
            resolved_statement='Use a demo/mock checkout flow without real payment processing.',
            new_requirements=[],
            detected_conflicts=[],
            proposed_next_question=redundant_llm_next,
        )
        # Redundant payment question MUST be rejected!
        open_qs = [q for q in project.questions if not q.answered]
        self.assertFalse(any(q.topic_key == 'payment_integration' for q in open_qs))

        # Now delegate the shopping cart decision to BriefMind
        cart_q = next(q for q in open_qs if q.topic_key == 'shopping_cart')
        apply_clarification_answer_resolution(
            project,
            cart_q,
            DELEGATE_OPTION_LABEL,
            resolved_req_id=cart_q.target_req_id,
            resolved_statement=None,
            new_requirements=[],
            detected_conflicts=[],
            proposed_next_question=None,
        )

        # All critical questions resolved -> stage MUST progress to VALIDATION without fabricating approval!
        self.assertEqual(project.stage, 'VALIDATION')
        self.assertTrue(all(q.answered for q in project.questions))
        cart_req = next(r for r in project.requirements if r.id == cart_q.target_req_id)
        self.assertTrue(cart_req.delegated)
        self.assertEqual(cart_req.provenance, 'Delegated to Agent')
        self.assertFalse(cart_req.approved)


class TestTraceabilityImpactAndVerification(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix='bm-r3-ver-'))
        self._old_db_path = database.DB_PATH
        self._old_env_db = os.environ.get('BRIEFMIND_DB_PATH')
        database.DB_PATH = str(self.tmp_dir / 'test.db')
        os.environ['BRIEFMIND_DB_PATH'] = database.DB_PATH
        database._INITIALIZED_DATABASES.clear()
        database.init_db()

    def tearDown(self) -> None:
        database.DB_PATH = self._old_db_path
        if self._old_env_db is None:
            os.environ.pop('BRIEFMIND_DB_PATH', None)
        else:
            os.environ['BRIEFMIND_DB_PATH'] = self._old_env_db
        database._INITIALIZED_DATABASES.clear()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_traceability_never_fabricates_pass_before_runtime_and_verifies_real_http(self) -> None:
        db = database.get_connection()
        build_id = f'build-ver-{int(time.time() * 1000) % 100000}'
        try:
            ws = AgentWorkspace(build_id, persist=True)
            ws.write_file(
                'index.html',
                '<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Calc</title></head>'
                '<body><div id="root"><input id="display"><button id="add">+</button></div></body></html>',
            )
            ws.write_file('server.js', "app.get('/api/history', (req, res) => res.json({ items: [] }));")

            req1 = RequirementNode(id='req-calc-1', code='REQ-1', category='UI', statement='Interactive calculator display and add button', status='CONFIRMED', approved=True)
            req2 = RequirementNode(id='req-calc-2', code='REQ-2', category='API', statement='History API endpoint returning calculation history JSON', status='CONFIRMED', approved=True, depends_on=['req-calc-1'])
            req3 = RequirementNode(id='req-calc-3', code='REQ-3', category='Optional', statement='Export calculations to PDF', status='DEFERRED', approved=False)
            project = ProjectRecord(
                id='proj-ver-1',
                title='Calculator Pro',
                domain='Productivity',
                original_prompt='Build a calculator with history API',
                stage='VALIDATION',
                requirements=[req1, req2, req3],
                created_at=now_iso(),
                updated_at=now_iso(),
            )
            save_project(db, project)

            # 1. Before runtime runs: requirements are ONLY 'implemented'/'deferred', NEVER 'passed' (0% coverage)!
            pre_report = run_engineering_verification(db, project, build_id=build_id, ensure_running=False)
            self.assertEqual(pre_report['summary']['passed_count'], 0)
            self.assertEqual(pre_report['summary']['requirement_coverage_pct'], 0.0)
            by_code = {r['code']: r for r in pre_report['traceability']}
            self.assertEqual(by_code['REQ-1']['verification_status'], 'implemented')
            self.assertEqual(by_code['REQ-3']['verification_status'], 'deferred')

            # 2. Spin up a real local HTTP server to execute actual functional probes
            class _Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    if self.path == '/api/history':
                        payload = json.dumps({'items': [{'expr': '2+2', 'result': 4}]}).encode()
                        self.send_response(200)
                        self.send_header('Content-Type', 'application/json')
                        self.end_headers()
                        self.wfile.write(payload)
                    else:
                        html = (ws.root / 'index.html').read_bytes()
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/html')
                        self.end_headers()
                        self.wfile.write(html)

                def log_message(self, format, *args):
                    return

            server = HTTPServer(('127.0.0.1', 0), _Handler)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                fake_proc = type('P', (), {'poll': lambda self: None})()
                sess = ManagedPreviewSession(
                    build_id=build_id,
                    owner_id='local-dev',
                    mode='local_single',
                    candidate_id='static_root',
                    revision_hash='rev1',
                    stage='preview_ready',
                    frontend_port=port,
                    backend_port=port,
                    local_processes=[fake_proc],
                    preview_base_path='/',
                    verified=True,
                )
                with live_preview_manager._lock:
                    live_preview_manager._sessions[build_id] = sess

                live_report = run_engineering_verification(db, project, build_id=build_id, ensure_running=False)
                self.assertEqual(live_report['status'], 'passed')
                self.assertEqual(live_report['summary']['passed_count'], 2)
                self.assertEqual(live_report['summary']['deferred_count'], 1)
                self.assertEqual(live_report['summary']['requirement_coverage_pct'], 100.0)
                md = render_verification_report_markdown(live_report)
                self.assertIn('Engineering Verification Report — Calculator Pro', md)
                self.assertIn('100.0%', md)
            finally:
                with live_preview_manager._lock:
                    live_preview_manager._sessions.pop(build_id, None)
                server.shutdown()
                server.server_close()

            # 3. Change-Impact Analysis must identify direct requirement, downstream dependent, files, APIs & approval need!
            impact = analyze_change_impact(
                db,
                project,
                'Replace the calculator display UI and migrate history API to PostgreSQL database',
                build_id=build_id,
            )
            codes = {r['code'] for r in impact['affected_requirements']}
            self.assertIn('REQ-1', codes)
            self.assertIn('REQ-2', codes)
            self.assertTrue(impact['material_scope_change'])
            self.assertTrue(impact['requires_approval'])
            self.assertTrue(any(a['path'] == '/api/history' for a in impact['affected_apis']))
            self.assertTrue(len(impact['affected_tests']) >= 2)
        finally:
            db.close()
            shutil.rmtree(Path(__file__).resolve().parents[2] / 'generated_projects' / build_id, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
