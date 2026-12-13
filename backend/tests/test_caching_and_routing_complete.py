"""Comprehensive regression tests for:
- Provider client reuse & credential-rotation invalidation
- Single-flight concurrent model catalogue discovery & TTL expiry
- Requirement graph cache hit + invalidation on mutation
- Database performance indexes
- Request-correlated latency profiling (X-Request-ID + Server-Timing, no secret leaks)
- Verified Groq model gating in capabilities & fallback_from reporting
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]
for p in (REPO_ROOT, BACKEND_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from LLM import resources
from LLM.providers import LLMResponse, ProviderError
from LLM.registry import ModelRegistry, ModelSpec, ProviderSpec
from LLM.router import ModelRouter
from app import database, intelligence, main
from app.schemas import ProjectRecord, RequirementNode


class CachingAndRoutingRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db = database.DB_PATH
        database.DB_PATH = Path(self._tmpdir.name) / 'test_perf.db'
        database._INITIALIZED_DATABASES.clear()
        database.init_db()
        resources.shutdown()

    def tearDown(self) -> None:
        resources.shutdown()
        database.DB_PATH = self._orig_db
        database._INITIALIZED_DATABASES.clear()
        self._tmpdir.cleanup()

    def test_provider_client_reused_and_invalidated_on_credential_rotation(self) -> None:
        created = []

        class _FakeClient:
            def __init__(self, tag):
                self.tag = tag
                self.closed = False

            def close(self):
                self.closed = True

        def factory(tag):
            def _make():
                c = _FakeClient(tag)
                created.append(c)
                return c
            return _make

        c1 = resources.client_for('groq', 'https://api.groq.com/openai/v1', 'key-1', factory('first'))
        c2 = resources.client_for('groq', 'https://api.groq.com/openai/v1', 'key-1', factory('second'))
        self.assertIs(c1, c2)
        self.assertEqual(len(created), 1)

        # Rotate API key -> new client constructed
        c3 = resources.client_for('groq', 'https://api.groq.com/openai/v1', 'key-2', factory('rotated'))
        self.assertIsNot(c1, c3)
        self.assertEqual(len(created), 2)

        resources.shutdown()
        self.assertTrue(c3.closed)

    def test_concurrent_model_discovery_is_single_flight_and_respects_ttl(self) -> None:
        with patch.dict(os.environ, {'GROQ_API_KEY': 'test-groq-key'}, clear=False):
            reg = ModelRegistry()
            calls = {'count': 0}

            def slow_list():
                calls['count'] += 1
                time.sleep(0.05)
                return ['openai/gpt-oss-20b', 'openai/gpt-oss-120b']

            reg.build_provider = Mock(return_value=Mock(list_models=slow_list))

            results = []
            barrier = threading.Barrier(8)

            def worker():
                barrier.wait()
                results.append(reg._provider_model_names('groq'))

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(calls['count'], 1)
            self.assertEqual(len(results), 8)
            self.assertTrue(all('openai/gpt-oss-20b' in r for r in results))

            # Simulate TTL expiry -> refreshes once more
            entry = reg._catalog_cache['groq']
            reg._catalog_cache['groq'] = (entry[0], entry[1] - 400.0, entry[2])
            reg._provider_model_names('groq')
            self.assertEqual(calls['count'], 2)

    def test_requirement_graph_cache_hits_and_invalidates_on_change(self) -> None:
        intelligence._graph_json.cache_clear()
        proj = ProjectRecord(
            id='proj-graph-cache',
            title='Cache Test',
            domain='SaaS',
            original_prompt='Build a task tracker.',
            requirements=[
                RequirementNode(
                    id='r1',
                    code='REQ-1',
                    category='Core',
                    statement='Create tasks.',
                    status='CONFIRMED',
                    provenance='Client Stated',
                ),
            ],
            created_at='2026-01-01T00:00:00Z',
            updated_at='2026-01-01T00:00:00Z',
        )
        g1 = intelligence.build_dependency_graph(proj)
        info_after_first = intelligence._graph_json.cache_info()
        g2 = intelligence.build_dependency_graph(proj)
        info_after_second = intelligence._graph_json.cache_info()
        self.assertEqual(g1, g2)
        self.assertEqual(info_after_second.hits, info_after_first.hits + 1)

        # Mutate requirements -> cache miss produces updated graph
        proj.requirements.append(
            RequirementNode(
                id='r2',
                code='REQ-2',
                category='Core',
                statement='Delete tasks.',
                status='CONFIRMED',
                provenance='Client Stated',
                depends_on=['r1'],
            )
        )
        g3 = intelligence.build_dependency_graph(proj)
        self.assertEqual(g3['node_count'], 2)
        self.assertEqual(g3['edge_count'], 1)
        self.assertEqual(intelligence._graph_json.cache_info().misses, info_after_second.misses + 1)

    def test_database_performance_indexes_created(self) -> None:
        conn = database.get_connection()
        try:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
            index_names = {r['name'] for r in rows}
        finally:
            conn.close()

        expected = {
            'idx_auth_sessions_user_id',
            'idx_reviews_project_time',
            'idx_agent_builds_linked_project',
            'idx_agent_tasks_project_updated',
            'idx_agent_tasks_status_mode',
            'idx_project_members_user_id',
            'idx_artifacts_project_created',
            'idx_snapshots_build_created',
            'idx_brief_versions_project_num',
        }
        self.assertTrue(expected.issubset(index_names), f'Missing indexes: {expected - index_names}')

    def test_request_correlated_headers_and_verified_models_gating(self) -> None:
        client = TestClient(main.app)
        resp = client.get('/api/health', headers={'X-Request-ID': 'bench-req-001'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get('x-request-id'), 'bench-req-001')
        self.assertIn('headers;dur=', resp.headers.get('server-timing', ''))

        cap = client.get('/api/system/capabilities')
        self.assertEqual(cap.status_code, 200)
        ai = cap.json()['ai']
        self.assertIn('verified_models', ai)
        self.assertIsInstance(ai['verified_models'], list)
        # Unverified Groq models must never appear in verified_models
        if not ai.get('groq_verified_models'):
            self.assertFalse(any(m['provider'] == 'groq' for m in ai['verified_models']))

    def test_structured_fallback_reports_fallback_from_and_preferred_model(self) -> None:
        class _Draft(BaseModel):
            ok: bool

        registry = ModelRegistry()
        primary = ModelSpec(
            id='groq-fast',
            provider='groq',
            model_name='openai/gpt-oss-20b',
            capabilities=('discovery',),
            complexity='medium',
        )
        backup = ModelSpec(
            id='gemini-primary',
            provider='gemini',
            model_name='gemini-test',
            capabilities=('discovery',),
            complexity='high',
        )
        registry.providers = {
            'groq': ProviderSpec(
                name='groq',
                display_name='Groq LPU',
                protocol='openai_compatible',
                api_key_env=('GROQ_API_KEY',),
                default_base_url='https://api.groq.com/openai/v1',
            ),
            'gemini': ProviderSpec(
                name='gemini',
                display_name='Gemini',
                protocol='gemini',
                api_key_env=('GEMINI_API_KEY',),
            ),
        }
        registry.models = [primary, backup]

        failing_groq = Mock()
        failing_groq.generate_structured.side_effect = ProviderError(
            '429 rate limited', provider='groq', model=primary.model_name, status_code=429, retryable=True
        )
        working_gemini = Mock()
        working_gemini.generate_structured.return_value = LLMResponse(
            text='{"ok": true}',
            provider='gemini',
            model=backup.model_name,
            latency_ms=12.0,
            parsed=_Draft(ok=True),
        )
        registry.build_provider = Mock(
            side_effect=lambda name: failing_groq if name == 'groq' else working_gemini
        )

        router = ModelRouter(registry=registry, request_timeout_seconds=10.0)
        with patch.object(router, 'rank_candidates', return_value=[(primary, 70.0), (backup, 55.0)]):
            res = router.generate_structured(
                prompt='test',
                response_model=_Draft,
                task='discovery',
                max_retries=0,
            )

        self.assertTrue(res.parsed.ok)
        self.assertEqual(res.provider, 'gemini')
        self.assertEqual(res.raw_meta.get('fallback_from'), 'groq:openai/gpt-oss-20b')

        # Verify 'auto' sentinel does not distort ranking while explicit preferred_model_id boosts target
        fresh_router = ModelRouter(registry=registry, request_timeout_seconds=10.0)
        with patch.object(fresh_router, '_configured_models', return_value=[primary, backup]):
            auto_rank = fresh_router.rank_candidates(task='discovery', preferred_model_id='auto')
            manual_rank = fresh_router.rank_candidates(task='discovery', preferred_model_id='gemini-primary')
        self.assertEqual(auto_rank[0][0].id, 'groq-fast')
        self.assertEqual(manual_rank[0][0].id, 'gemini-primary')

    def test_trace_llm_call_propagates_exceptions_without_generator_throw_error(self):
        from LLM.observability import trace_llm_call

        exited_with = []

        class _FakeTraceCM:
            def __enter__(self):
                return {'run_id': 'fake-run'}

            def __exit__(self, exc_type, exc_val, exc_tb):
                exited_with.append((exc_type, exc_val))
                return False

        fake_langsmith = types.SimpleNamespace(trace=lambda **_kw: _FakeTraceCM())
        with patch.dict(
            os.environ,
            {'LANGSMITH_API_KEY': 'test-ls-key', 'LANGSMITH_TRACING': 'true'},
            clear=False,
        ), patch.dict(sys.modules, {'langsmith': fake_langsmith}):
            # 1. Caller exception MUST propagate directly (never RuntimeError: generator didn't stop after throw())
            with self.assertRaises(ProviderError) as ctx:
                with trace_llm_call('briefmind.test.failover') as bag:
                    self.assertTrue(bag['traced'])
                    raise ProviderError('upstream 429', provider='groq', status_code=429, retryable=True)
            self.assertIn('upstream 429', str(ctx.exception))
            self.assertEqual(len(exited_with), 1)
            self.assertIs(exited_with[0][0], ProviderError)

            # 2. Telemetry __enter__ failure falls back cleanly without breaking the caller
            broken_ls = types.SimpleNamespace(trace=Mock(side_effect=RuntimeError('langsmith unreachable')))
            with patch.dict(sys.modules, {'langsmith': broken_ls}):
                with trace_llm_call('briefmind.test.broken_telemetry') as bag:
                    self.assertFalse(bag['traced'])

    def test_tpm_429_and_queue_503_failover_immediately_and_cooldown(self):
        class _Draft(BaseModel):
            ok: bool

        registry = ModelRegistry()
        groq_spec = ModelSpec(
            id='groq-code',
            provider='groq',
            model_name='openai/gpt-oss-120b',
            capabilities=('backend', 'frontend', 'brief'),
            complexity='high',
        )
        nv_overloaded = ModelSpec(
            id='nvidia-kimi-k3-pro',
            provider='nvidia',
            model_name='moonshotai/kimi-k3.1-pro',
            capabilities=('backend', 'frontend'),
            complexity='high',
        )
        fast_backup = ModelSpec(
            id='nvidia-nemotron-lightning',
            provider='nvidia',
            model_name='nvidia/nemotron-3.5-lightning-30b-a3b',
            capabilities=('backend', 'frontend', 'brief'),
            complexity='medium',
        )
        registry.models = [groq_spec, nv_overloaded, fast_backup]

        groq_mock = Mock()
        groq_mock.generate_structured.side_effect = ProviderError(
            'Error code: 429 - Rate limit reached on tokens per minute (TPM): Limit 8000',
            provider='groq',
            model=groq_spec.model_name,
            status_code=429,
            retryable=True,
        )
        nv_mock = Mock()
        nv_mock.generate_structured.side_effect = [
            ProviderError(
                'Error code: 503 - router policy queue max_wait_ms limit reached Overloaded',
                provider='nvidia',
                model=nv_overloaded.model_name,
                status_code=503,
                retryable=True,
            ),
            LLMResponse(
                text='{"ok": true}',
                provider='nvidia',
                model=fast_backup.model_name,
                latency_ms=800.0,
                parsed=_Draft(ok=True),
            ),
        ]
        registry.build_provider = Mock(
            side_effect=lambda name: groq_mock if name == 'groq' else nv_mock
        )

        router = ModelRouter(registry=registry, request_timeout_seconds=15.0, max_retries_per_model=2)
        with patch.object(
            router,
            'rank_candidates',
            return_value=[(groq_spec, 70.0), (nv_overloaded, 56.0), (fast_backup, 40.0)],
        ):
            res = router.generate_structured(
                prompt='build app',
                response_model=_Draft,
                task='brief',
                max_retries=2,
            )

        self.assertTrue(res.parsed.ok)
        self.assertEqual(res.model, fast_backup.model_name)
        # Neither the 429 TPM model nor the 503 overloaded queue model should be retried locally.
        self.assertEqual(groq_mock.generate_structured.call_count, 1)
        self.assertEqual(nv_mock.generate_structured.call_count, 2)
        # Both failing endpoints immediately entered cooldown so subsequent turns skip them.
        self.assertFalse(router.health.is_available(groq_spec.id))
        self.assertFalse(router.health.is_available(nv_overloaded.id))
        self.assertTrue(router.health.is_available(fast_backup.id))


if __name__ == '__main__':
    unittest.main()
