import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app import main, database, coding_agent
from app.quick_page import Page, page_request
from app.intelligence import analyze_project_intelligence
from app.schemas import ProjectRecord, RequirementNode
from LLM.registry import ModelRegistry
from LLM.router import ModelRouter
from LLM.providers.gemini import GeminiProvider
from LLM.providers.openai_compat import OpenAICompatibleProvider
from LLM.resources import shutdown

HTML = ('<!doctype html><html><head><style>body{font-family:sans-serif}</style></head>'
        '<body><button>1</button><script>document.title="Calculator"</script></body></html>')


class LatencyTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(shutdown)
        self.enterContext(patch.object(OpenAICompatibleProvider, 'list_models',
                                       return_value=['openai/gpt-oss-120b', 'openai/gpt-oss-20b']))
        self.project = ProjectRecord(
            id='demo', title='Demo', domain='math', original_prompt='Build a simple calculator',
            created_at='t', updated_at='t', requirements=[RequirementNode(
                id='x', code='R1', category='UI', statement='Add numbers', approved=True)])

    def test_groq_selection_and_credential_absence(self):
        with patch.dict(os.environ, {'GROQ_API_KEY': 'test', 'GEMINI_API_KEY': 'test'}, clear=True):
            router = ModelRouter()
            for task, expected in [('coding', 'groq-code'), ('discovery', 'groq-fast'),
                                   ('clarification', 'groq-fast'), ('debugging', 'groq-code')]:
                ranked = router.rank_candidates(task=task)
                self.assertEqual(ranked[0][0].id, expected)
                if expected == 'groq-code':
                    self.assertNotIn('groq-fast', [m.id for m, _ in ranked])
            del os.environ['GROQ_API_KEY']
            self.assertFalse(any(m.provider == 'groq' for m, _ in router.rank_candidates()))

    def test_lazy_groq_tool_binding_and_no_fallback_construction(self):
        with (patch.dict(os.environ, {'GROQ_API_KEY': 'unit', 'GEMINI_API_KEY': 'unit'}, clear=True),
              patch('langchain_groq.ChatGroq') as chat,
              patch('langchain_google_genai.ChatGoogleGenerativeAI') as unused):
            chat.return_value.bind_tools.return_value.invoke.return_value = 'ok'
            model, used = ModelRouter().build_agent_chat_model(task='coding', tools=[])
            chat.assert_not_called()
            self.assertEqual(model.invoke('first'), 'ok')
            self.assertEqual(model.invoke('second'), 'ok')
            chat.assert_called_once()
            self.assertEqual(chat.call_args.kwargs['max_retries'], 0)
            self.assertTrue(used['model_used'].startswith('groq:'))
            unused.assert_not_called()

    def test_clients_and_timeouts(self):
        with patch('openai.OpenAI') as sdk:
            provider = OpenAICompatibleProvider(provider_name='groq', api_key='unit', base_url='https://example.org')
            with ThreadPoolExecutor(8) as pool:
                clients = list(pool.map(provider._client, range(1, 33)))
            sdk.assert_called_once()
            self.assertTrue(all(c is clients[0] for c in clients))
            create = clients[0].chat.completions.create
            create.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='ok'))])
            for timeout in (5, 2):
                provider.generate_text(prompt='test', model='model', timeout_seconds=timeout)
                self.assertEqual(create.call_args.kwargs['timeout'], timeout)
            OpenAICompatibleProvider(provider_name='groq', api_key='new', base_url='https://example.org')._client()
            self.assertEqual(sdk.call_count, 2)
            shutdown()
            clients[0].close.assert_called_once()

    def test_gemini_clients_use_per_call_deadlines(self):
        with patch('google.genai.Client') as sdk:
            client = sdk.return_value
            client.models.generate_content.return_value = SimpleNamespace(text='ok')
            for seconds in (2, 7):
                GeminiProvider('fake').generate_text(model='model', prompt='test', timeout_seconds=seconds)
                config = client.models.generate_content.call_args.kwargs['config']
                self.assertEqual(config.http_options.timeout, seconds * 1000)
            sdk.assert_called_once()

    def test_catalogue_coalesces_and_expires(self):
        reg = ModelRegistry()
        provider = Mock()
        provider.list_models.return_value = ['test']
        with patch.object(reg, 'build_provider', return_value=provider):
            with ThreadPoolExecutor(8) as pool:
                list(pool.map(reg._provider_model_names, ['groq'] * 20))
            provider.list_models.assert_called_once()
            with patch('LLM.registry.MODEL_CATALOG_TTL_SECONDS', 0):
                reg._provider_model_names('groq')
            self.assertEqual(provider.list_models.call_count, 2)

    def test_graph_cache_isolated_from_changes(self):
        project = self.project
        info = analyze_project_intelligence(project)
        info['dependency_graph']['topological_order'].clear()
        self.assertEqual(analyze_project_intelligence(project)['dependency_graph']['topological_order'], ['R1'])
        project.requirements[0].depends_on = ['x']
        project.requirements[0].approved = False
        updated = analyze_project_intelligence(project)
        self.assertFalse(updated['dependency_graph']['is_dag'])
        self.assertFalse(updated['validation_gate']['development_ready'])

    def test_simple_and_complex_are_separate(self):
        self.assertTrue(page_request(self.project, None))
        self.assertIsNone(page_request(self.project, 'change the title'))
        for request in ('Build a marketplace', 'Simple calculator with login', 'One HTML file with an API'):
            self.project.original_prompt = request
            self.assertIsNone(page_request(self.project, None))
        with self.assertRaises(ValueError):
            Page(html=HTML[:-10])

    def test_one_page_persistence_and_cancel(self):
        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(coding_agent, 'PROJECTS_ROOT', Path(tmp)),
              patch.object(main, 'generate_page', return_value=SimpleNamespace(
                  parsed=Page(html=HTML), provider='groq', model='openai/gpt-oss-120b')) as generate,
              patch.object(main, 'is_task_cancelled', return_value=False) as cancelled,
              patch.dict(os.environ, {'BRIEFMIND_QUICK_PAGE': '1'})):
            workspace = coding_agent.AgentWorkspace('build')
            result = asyncio.run(main._quick_page_result(self.project, None, workspace, None, 't'))
            generate.assert_called_once()
            self.assertEqual(main._model_provider(result['model_used']), 'groq')
            self.assertEqual((workspace.root / 'index.html').read_text(), HTML)
            cancelled.return_value = True
            other = coding_agent.AgentWorkspace('different')
            self.assertIsNone(asyncio.run(main._quick_page_result(self.project, None, other, None, 't')))
            self.assertEqual(other.list_files(), [])

    def test_pool_release_and_reacquire(self):
        pool = Mock()
        first, second = Mock(closed=False), Mock(closed=False)
        pool.getconn.side_effect = [first, second]
        db = database.PostgresConnectionAdapter(None, pool)
        db.execute('SELECT 1')
        database.release_read(db)
        pool.putconn.assert_called_once_with(first)
        db.execute('SELECT 1')
        db.close()
        db.close()
        self.assertEqual(pool.putconn.call_count, 2)
        pool.putconn.assert_called_with(second)

    def test_groq_langgraph_local_transport(self):
        import httpx
        from langchain_groq import ChatGroq
        from app import agent_orchestrator
        from app.inprocess_mcp_tools import build_workspace_tools

        calls = []

        def respond(request):
            self.assertEqual(str(request.url), 'https://api.groq.com/openai/v1/chat/completions')
            body = json.loads(request.content)
            calls.append(body)
            self.assertEqual(body['model'], 'openai/gpt-oss-120b')
            self.assertEqual(body['reasoning_effort'], 'low')
            self.assertIn('write_project_file', [t['function']['name'] for t in body['tools']])
            if len(calls) == 1:
                message = {'role': 'assistant', 'content': None, 'tool_calls': [{
                    'id': 'test_call', 'type': 'function', 'function': {
                        'name': 'write_project_file',
                        'arguments': json.dumps({'path': 'index.html', 'content': HTML}),
                    },
                }]}
            else:
                self.assertEqual(body['messages'][-1]['role'], 'tool')
                message = {'role': 'assistant', 'content': 'Created index.html'}
            return httpx.Response(200, json={
                'id': 'test', 'model': body['model'], 'object': 'chat.completion', 'created': 1,
                'choices': [{'index': 0, 'message': message,
                             'finish_reason': 'tool_calls' if len(calls) == 1 else 'stop'}],
            })

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
                with (tempfile.TemporaryDirectory() as tmp,
                      patch.object(coding_agent, 'PROJECTS_ROOT', Path(tmp)),
                      patch.dict(os.environ, {'GROQ_API_KEY': 'test'}, clear=True),
                      patch('langchain_groq.ChatGroq', side_effect=lambda **opts: ChatGroq(
                          http_async_client=transport, **opts))):
                    ws = coding_agent.AgentWorkspace('wire')
                    tools, mapping = build_workspace_tools(ws)
                    result = await agent_orchestrator.run_langgraph_direct_agent(
                        all_tools=tools, tool_server_map=mapping,
                        system_instruction='Write the file', message='Build a page')
                    self.assertEqual(result['model_used'], 'groq:openai/gpt-oss-120b')
                    self.assertEqual(ws.list_files(), ['index.html'])
                    self.assertEqual(len(calls), 2)
        asyncio.run(run())


class CatalogueRoutingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {'GROQ_API_KEY': 'unit-key', 'GEMINI_API_KEY': 'unit'}, clear=True))
        self.addCleanup(shutdown)

    def test_authenticated_models_request_filters_missing_inactive_and_unknown(self):
        import httpx
        from openai import OpenAI
        calls = []

        def serve(req):
            calls.append((req.method, str(req.url), req.headers['authorization']))
            return httpx.Response(200, json={'object': 'list', 'data': [
                {'id': 'openai/gpt-oss-20b', 'active': False},
                {'id': 'openai/gpt-oss-120b', 'active': True},
                {'id': 'not-configured', 'active': True},
            ]})

        with httpx.Client(transport=httpx.MockTransport(serve)) as transport:
            with patch('openai.OpenAI', side_effect=lambda **kw: OpenAI(http_client=transport, **kw)):
                router = ModelRouter()
                for _ in range(2):
                    ranked = router.rank_candidates(task='coding')
                    self.assertEqual(ranked[0][0].id, 'groq-code')
                    self.assertEqual([m.id for m, _ in router.rank_candidates(task='discovery')
                                      if m.provider == 'groq'], ['groq-code'])
                self.assertEqual(calls, [('GET', 'https://api.groq.com/openai/v1/models', 'Bearer unit-key')])
                os.environ['GROQ_BASE_URL'] = 'https://example.invalid/proxy/openai/v1'
                router.rank_candidates()
                self.assertEqual(calls[-1][1], 'https://example.invalid/proxy/openai/v1/models')
                os.environ['GROQ_API_KEY'] = 'rotated'
                router.rank_candidates()
                self.assertEqual(calls[-1][2], 'Bearer rotated')
                self.assertEqual(len(calls), 3)

    def test_catalog_failure_skips_groq_and_retries_after_cooldown(self):
        router = ModelRouter()
        with patch.object(OpenAICompatibleProvider, 'list_models', side_effect=[
            TimeoutError(), ['openai/gpt-oss-120b']]) as lookup:
            for _ in range(2):
                self.assertEqual(router.rank_candidates(task='coding')[0][0].provider, 'gemini')
            lookup.assert_called_once()
            from time import monotonic
            with patch('LLM.registry.time.monotonic', return_value=monotonic() + 11):
                self.assertEqual(router.rank_candidates(task='coding')[0][0].provider, 'groq')
            self.assertEqual(lookup.call_count, 2)

    def test_rejected_model_excluded_until_refresh(self):
        from LLM import ProviderError
        router = ModelRouter()
        with patch.object(OpenAICompatibleProvider, 'list_models', return_value=['openai/gpt-oss-120b']):
            first = router.rank_candidates(task='coding')[0][0]
            router._record_failure(first, ProviderError('unavailable', status_code=404))
            self.assertEqual(router.rank_candidates(task='coding')[0][0].provider, 'gemini')
            router.registry._provider_model_names('groq', force_refresh=True)
            self.assertEqual(router.rank_candidates(task='coding')[0][0].provider, 'groq')

    def test_health_is_cache_only(self):
        router = ModelRouter()
        with patch('LLM.get_router', return_value=router), patch.object(
                OpenAICompatibleProvider, 'list_models', return_value=['openai/gpt-oss-20b']) as lookup:
            self.assertEqual(main.health_check()['ai']['groq_verified_models'], [])
            lookup.assert_not_called()
            router.rank_candidates(task='discovery')
            self.assertEqual(main.health_check()['ai']['groq_verified_models'], ['openai/gpt-oss-20b'])
            lookup.assert_called_once()

    def test_no_lookup_for_disallowed_provider(self):
        with patch.object(OpenAICompatibleProvider, 'list_models') as lookup:
            router = ModelRouter(allowed_providers={'gemini'})
            self.assertEqual(router.rank_candidates()[0][0].provider, 'gemini')
            lookup.assert_not_called()
