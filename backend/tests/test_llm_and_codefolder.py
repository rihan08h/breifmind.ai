import asyncio
import io
import json
import os
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from CodeFolder.delivery import package_delivery_zip
from CodeFolder.pipeline import PipelineReport
from CodeFolder.templates import init_fastapi_scaffold, init_react_vite_scaffold
from CodeFolder.workspace import IsolatedWorkspace, WorkspaceError, new_build_id
from LLM.evaluation import score_labeled_cases
from LLM.health import HealthTracker
from LLM.providers import LLMResponse, ProviderError
from LLM.registry import ModelRegistry, ModelSpec, ProviderSpec
from LLM.router import ModelRouter
from pydantic import BaseModel
from app.security import (
    SlidingWindowRateLimiter,
    create_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.system_info import collect_diagnostics_sync, get_capabilities


class LLMAndCodeFolderTests(unittest.TestCase):
    def _router_models(self):
        registry = ModelRegistry()
        primary = ModelSpec(
            id='gemini-test',
            provider='gemini',
            model_name='gemini-test-model',
            capabilities=('general', 'discovery'),
            complexity='high',
        )
        fallback = ModelSpec(
            id='nvidia-test',
            provider='nvidia',
            model_name='nvidia-test-model',
            capabilities=('general', 'discovery'),
            complexity='high',
        )
        registry.providers = {
            'gemini': ProviderSpec(
                name='gemini',
                display_name='Gemini',
                protocol='gemini',
                api_key_env=('GEMINI_API_KEY',),
            ),
            'nvidia': ProviderSpec(
                name='nvidia',
                display_name='NVIDIA',
                protocol='openai_compatible',
                api_key_env=('NVIDIA_API_KEY',),
                default_base_url='https://example.invalid/v1',
            ),
        }
        registry.models = [primary, fallback]
        return registry, primary, fallback

    def test_router_retries_transient_outages_then_preserves_structured_fallback(self):
        transient_failures = [
            ProviderError('429 rate limited', status_code=429, retryable=True),
            ProviderError('500 server error', status_code=500, retryable=True),
            ProviderError('502 bad gateway', status_code=502, retryable=True),
            ProviderError('503 unavailable', status_code=503, retryable=True),
            ProviderError('504 gateway timeout', status_code=504, retryable=True),
            TimeoutError('request timed out'),
            ConnectionError('network connection failed'),
        ]

        class Draft(BaseModel):
            value: str

        for failure in transient_failures:
            with self.subTest(failure=str(failure)):
                registry, primary, fallback = self._router_models()
                primary_provider = Mock()
                primary_provider.generate_structured.side_effect = [failure, failure]
                fallback_provider = Mock()
                fallback_provider.generate_structured.return_value = LLMResponse(
                    text='{"value":"recovered"}',
                    provider='nvidia',
                    model=fallback.model_name,
                    latency_ms=1,
                    parsed=Draft(value='recovered'),
                )
                registry.build_provider = Mock(
                    side_effect=lambda name: {
                        'gemini': primary_provider,
                        'nvidia': fallback_provider,
                    }[name]
                )
                router = ModelRouter(
                    registry=registry,
                    verify_model_catalog=False,
                    max_retries_per_model=1,
                )
                with (
                    patch.object(
                        router,
                        'rank_candidates',
                        return_value=[(primary, 2.0), (fallback, 1.0)],
                    ),
                    patch.object(router, '_backoff_delay', return_value=0),
                    patch('LLM.router.time.sleep'),
                ):
                    response = router.generate_structured(
                        prompt='extract',
                        response_model=Draft,
                        task='discovery',
                    )

                # Quota exhaustion immediately switches providers. Other transient errors retry once.
                expected_calls = 1 if getattr(failure, "status_code", None) == 429 else 2
                self.assertEqual(primary_provider.generate_structured.call_count, expected_calls)
                fallback_provider.generate_structured.assert_called_once()
                self.assertEqual(response.parsed.value, 'recovered')
                self.assertEqual(router.status()['active_model'], 'nvidia:nvidia-test-model')

    def test_registry_only_routes_models_present_in_live_provider_catalogues(self):
        with patch.dict(
            os.environ,
            {
                'GEMINI_API_KEY': 'test-gemini-key',
                'NVIDIA_API_KEY': 'test-nvidia-key',
            },
            clear=True,
        ):
            registry = ModelRegistry()
            registry.models.append(
                ModelSpec(
                    id='gemini-unsupported-test',
                    provider='gemini',
                    model_name='gemini-not-in-catalogue',
                    capabilities=('general',),
                )
            )
            catalogues = {
                'gemini': ['gemini-3.7-flash'],
                'nvidia': ['nvidia/nemotron-3.5-lightning-30b-a3b'],
            }
            registry.build_provider = Mock(
                side_effect=lambda provider: Mock(
                    list_models=Mock(return_value=catalogues[provider])
                )
            )

            verified = registry.verified_configured_models(force_refresh=True)

        model_names = {model.model_name for model in verified}
        self.assertIn('gemini-3.7-flash', model_names)
        self.assertIn('nvidia/nemotron-3.5-lightning-30b-a3b', model_names)
        self.assertNotIn('gemini-not-in-catalogue', model_names)

    def test_langgraph_provider_fallback_executes_mcp_tool_once_and_keeps_state(self):
        from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
        from langchain_core.tools import tool
        from langgraph.prebuilt import create_react_agent

        registry, primary, fallback = self._router_models()
        router = ModelRouter(
            registry=registry,
            verify_model_catalog=False,
            max_retries_per_model=0,
        )
        tool_calls = []
        seen_message_counts = []

        @tool
        def record_tool() -> str:
            """Record a single execution."""
            tool_calls.append('called')
            return 'recorded'

        class _FailingGemini:
            def bind_tools(self, _tools):
                return self

            async def ainvoke(self, _messages, **_kwargs):
                raise RuntimeError('503 UNAVAILABLE: high model demand')

            def invoke(self, _messages, **_kwargs):
                raise RuntimeError('503 UNAVAILABLE: high model demand')

        class _NvidiaModel:
            def bind_tools(self, _tools):
                return self

            async def ainvoke(self, messages, **_kwargs):
                seen_message_counts.append(len(messages))
                if any(isinstance(item, ToolMessage) for item in messages):
                    return AIMessage(content='Tool completed.')
                return AIMessage(
                    content='',
                    tool_calls=[{
                        'name': 'record_tool',
                        'args': {},
                        'id': 'tool-call-1',
                        'type': 'tool_call',
                    }],
                )

            def invoke(self, messages, **_kwargs):
                return asyncio.run(self.ainvoke(messages))

        with (
            patch.dict(
                os.environ,
                {'GEMINI_API_KEY': 'test-gemini-key', 'NVIDIA_API_KEY': 'test-nvidia-key'},
                clear=False,
            ),
            patch.object(
                router,
                'rank_candidates',
                return_value=[(primary, 2.0), (fallback, 1.0)],
            ),
            patch('langchain_google_genai.ChatGoogleGenerativeAI', return_value=_FailingGemini()),
            patch('langchain_openai.ChatOpenAI', return_value=_NvidiaModel()),
        ):
            model, usage = router.build_agent_chat_model(
                tools=[record_tool],
                task='general',
                complexity='high',
            )
            agent = create_react_agent(model, [record_tool])
            result = asyncio.run(
                agent.ainvoke({'messages': [HumanMessage(content='Run the tool once.')]})
            )

        self.assertEqual(tool_calls, ['called'])
        self.assertEqual(len(seen_message_counts), 2)
        self.assertGreater(seen_message_counts[1], seen_message_counts[0])
        self.assertEqual(usage['model_used'], 'nvidia:nvidia-test-model')
        self.assertIn('Tool completed.', result['messages'][-1].content)

    def test_llm_registry_and_router_scoring_and_circuit_breaker(self):
        with patch.dict(
            os.environ,
            {
                'GEMINI_API_KEY': 'fake-gemini-key',
                'DEEPSEEK_API_KEY': 'fake-deepseek-key',
                'DASHSCOPE_API_KEY': '',
                'MISTRAL_API_KEY': '',
                'OPENAI_API_KEY': '',
            },
            clear=False,
        ):
            reg = ModelRegistry()
            configured_ids = {m.id for m in reg.configured_models()}
            self.assertIn('gemini-primary', configured_ids)
            self.assertIn('deepseek-chat', configured_ids)
            self.assertNotIn('qwen-max', configured_ids)

            health = HealthTracker(failure_threshold=2, cooldown_seconds=60)
            router = ModelRouter(
                registry=reg,
                health=health,
                verify_model_catalog=False,
            )

            ranked = router.rank_candidates(task='backend', complexity='high')
            self.assertGreaterEqual(len(ranked), 2)
            top_before = ranked[0][0].id

            # Trip circuit breaker on the top model
            health.record_failure(top_before, '503 unavailable')
            health.record_failure(top_before, '503 unavailable')
            ranked_after = router.rank_candidates(task='backend', complexity='high')
            self.assertNotEqual(ranked_after[0][0].id, top_before)

    def test_evaluation_precision_recall_f1(self):
        res = score_labeled_cases([
            {
                'id': 'c1',
                'task': 'extraction',
                'expected': ['REQ-1', 'REQ-2'],
                'predicted': ['REQ-1', 'REQ-3'],
            }
        ])
        ext = next(m for m in res['metrics'] if m['task'] == 'extraction')
        self.assertEqual(ext['precision'], 0.5)
        self.assertEqual(ext['recall'], 0.5)
        self.assertEqual(ext['f1'], 0.5)

    def test_codefolder_workspace_isolation_scaffolds_and_zip(self):
        with TemporaryDirectory() as tmp:
            ws = IsolatedWorkspace(new_build_id(), Path(tmp))
            with self.assertRaises(WorkspaceError):
                ws.write_file('../escape.txt', 'nope')
            with self.assertRaises(WorkspaceError):
                ws.write_file('.env', 'SECRET=1')

            fe = init_react_vite_scaffold(ws, title='Demo App')
            be = init_fastapi_scaffold(ws, title='Demo API')
            self.assertIn('package.json', fe)
            self.assertIn('backend/app/main.py', be)

            report = PipelineReport(
                build_id=ws.build_id,
                status='partial',
                files=ws.list_files(),
                traceability={'REQ-1': ['src/main.jsx']},
            )
            data, filename = package_delivery_zip(ws, report)
            self.assertTrue(filename.endswith('.zip'))
            with zipfile.ZipFile(io.BytesIO(data), 'r') as zf:
                names = set(zf.namelist())
                self.assertIn('package.json', names)
                self.assertIn('backend/app/main.py', names)
                self.assertIn('BRIEFMIND_BUILD_REPORT.json', names)
                parsed = json.loads(zf.read('BRIEFMIND_BUILD_REPORT.json').decode('utf-8'))
                self.assertEqual(parsed['traceability']['REQ-1'], ['src/main.jsx'])

    def test_security_jwt_bcrypt_and_rate_limiter(self):
        pw_hash = hash_password('super-secret-pass')
        self.assertTrue(verify_password('super-secret-pass', pw_hash))
        self.assertFalse(verify_password('wrong-password', pw_hash))

        access = create_token(user_id='u1', email='pm@example.com', role='pm', token_type='access')
        decoded = decode_token(access, expected_type='access')
        self.assertEqual(decoded['sub'], 'u1')
        self.assertEqual(decoded['role'], 'pm')

        with self.assertRaises(Exception):
            decode_token(access, expected_type='refresh')

        limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60)
        self.assertTrue(limiter.allow('client-1'))
        self.assertTrue(limiter.allow('client-1'))
        self.assertFalse(limiter.allow('client-1'))

    def test_system_info_exposes_router_and_sandbox(self):
        cap = get_capabilities()
        self.assertIn('router', cap['ai'])
        diag = collect_diagnostics_sync()
        self.assertIn('router', diag)
        self.assertIn('sandbox', diag)


if __name__ == '__main__':
    unittest.main()
