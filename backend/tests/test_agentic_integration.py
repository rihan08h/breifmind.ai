import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import BaseModel

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app import agent_orchestrator, coding_agent, database, gemini_client, main  # noqa: E402
from app.knowledge_store import search_projects_knowledge  # noqa: E402
from app.repository import save_agent_build, save_project  # noqa: E402
from app.schemas import (  # noqa: E402
    AgentBuildRecord,
    BriefSection,
    CompileBriefRequest,
    ConflictItem,
    ProjectRecord,
    RequirementNode,
    SmartQuestion,
    UpdateGeneratedFileRequest,
)


class _DummyDraft(BaseModel):
    value: str


class AgenticIntegrationTests(unittest.TestCase):
    def _sample_project(self, project_id: str = 'proj-agenttest') -> ProjectRecord:
        return ProjectRecord(
            id=project_id,
            title='Clinic Triage Portal',
            domain='Healthcare SaaS',
            original_prompt='Build a clinic triage portal with nurse intake and doctor queue.',
            discovery_summary='Supports patient intake, vitals, and clinician priority queue.',
            pm_owner='Maya',
            eng_lead='Sam',
            stage='VALIDATION',
            clarity_score=65,
            turn_count=2,
            requirements=[
                RequirementNode(
                    id='req-1',
                    code='REQ-1',
                    category='Workflow',
                    statement='Nurses log patient vitals and chief complaint.',
                    status='CONFIRMED',
                    provenance='Client Stated',
                    approved=True,
                ),
                RequirementNode(
                    id='req-2',
                    code='REQ-2',
                    category='Security',
                    statement='Session timeout and audit logging policy is unspecified.',
                    status='MISSING',
                    provenance='Unresolved Gap',
                    is_blocker=True,
                ),
            ],
            questions=[
                SmartQuestion(
                    id='q-1',
                    target_req_id='req-2',
                    category='Security',
                    prompt='How long before an idle clinician session locks?',
                    options=['15 minutes', '30 minutes'],
                )
            ],
            conflicts=[
                ConflictItem(
                    id='conf-1',
                    node_a_id='req-1',
                    node_b_id='req-2',
                    node_a_statement='Require MFA for all staff.',
                    node_b_statement='Allow kiosk PIN-only login.',
                    description='Login policy conflict between MFA and kiosk PIN.',
                    resolution_options=['Require MFA', 'Allow kiosk PIN'],
                )
            ],
            sections=[
                BriefSection(
                    number=1,
                    key='overview',
                    title='Executive & System Overview',
                    content='Triage portal for outpatient clinics.',
                )
            ],
            created_at='2026-12-06T00:00:00+00:00',
            updated_at='2026-12-06T00:00:00+00:00',
        )

    def test_safe_subprocess_env_keeps_runtime_paths_and_excludes_secrets(self):
        with patch.dict(
            os.environ,
            {
                'GEMINI_API_KEY': 'secret-key-do-not-leak',
                'LLM_API_KEY': 'another-secret',
                'APPDATA': 'C:\\Users\\Test\\AppData\\Roaming',
            },
            clear=False,
        ):
            env = agent_orchestrator.build_safe_subprocess_env({'BRIEFMIND_MCP_MODE': 'readwrite'})
        self.assertNotIn('GEMINI_API_KEY', env)
        self.assertNotIn('LLM_API_KEY', env)
        self.assertEqual(env['APPDATA'], 'C:\\Users\\Test\\AppData\\Roaming')
        self.assertEqual(env['BRIEFMIND_MCP_MODE'], 'readwrite')
        self.assertEqual(env['PYTHONUTF8'], '1')

    def test_gemini_fallback_cascades_on_503_and_429(self):
        calls = []

        class _FakeResponse:
            parsed = _DummyDraft(value='ok-fallback')
            text = None

        class _FakeModels:
            def generate_content(self, *, model, **_kwargs):
                calls.append(model)
                if len(calls) == 1:
                    raise RuntimeError('503 UNAVAILABLE: high demand')
                if len(calls) == 2:
                    raise RuntimeError('429 RESOURCE_EXHAUSTED')
                return _FakeResponse()

        class _FakeClient:
            def __init__(self, api_key, **_kwargs):
                self.models = _FakeModels()

        with (
            patch.object(gemini_client, '_ACTIVE_MODEL', None),
            patch.dict(
                os.environ,
                {
                    'GEMINI_API_KEY': 'test-key-value',
                    'GEMINI_MODEL': 'model-primary',
                    'GEMINI_FALLBACK_MODELS': 'model-fallback-1,model-fallback-2',
                },
                clear=False,
            ),
            patch('google.genai.Client', _FakeClient),
            patch('time.sleep', return_value=None),
        ):
            result = gemini_client.generate_structured_with_fallback(
                'test prompt',
                _DummyDraft,
                max_retries=0,
            )
            self.assertEqual(gemini_client._ACTIVE_MODEL, calls[-1])

        self.assertEqual(result.value, 'ok-fallback')
        self.assertGreaterEqual(len(calls), 3)

    def test_slow_structured_model_falls_back_to_fast_model_without_long_chain(self):
        calls = []

        class _FakeResponse:
            parsed = _DummyDraft(value='fast-fallback')
            text = None

        class _FakeModels:
            def generate_content(self, *, model, **_kwargs):
                calls.append(model)
                if model == 'gemini-3.6-flash':
                    raise RuntimeError('504 DEADLINE_EXCEEDED: request timed out')
                return _FakeResponse()

        class _FakeClient:
            def __init__(self, api_key, **_kwargs):
                self.models = _FakeModels()

        with (
            patch.object(gemini_client, '_ACTIVE_MODEL', None),
            patch.object(
                gemini_client,
                'candidate_models',
                return_value=[
                    'gemini-3.6-flash',
                    'gemini-2.0-pro',
                    'gemini-3.5-flash-lite',
                    'gemini-3.7-flash',
                ],
            ),
            patch.dict(os.environ, {'GEMINI_API_KEY': 'test-key-value'}, clear=False),
            patch('google.genai.Client', _FakeClient),
        ):
            result = gemini_client.generate_structured_with_fallback(
                'test prompt',
                _DummyDraft,
                max_retries=0,
            )

        self.assertEqual(result.value, 'fast-fallback')
        self.assertEqual(calls, ['gemini-3.6-flash', 'gemini-3.5-flash-lite'])

    def test_knowledge_store_and_briefmind_mcp_tools(self):
        with TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / 'test_briefmind.db')
            with patch.dict(os.environ, {'BRIEFMIND_DB_PATH': db_path}, clear=False):
                database.init_db()
                with database.db_session() as db:
                    save_project(db, self._sample_project())
                    hits = search_projects_knowledge(db, 'nurse vitals clinic')
                    self.assertTrue(hits)
                    self.assertEqual(hits[0]['project_id'], 'proj-agenttest')

                # Import MCP server in readwrite mode scoped to temp DB
                with patch.dict(
                    os.environ,
                    {
                        'BRIEFMIND_DB_PATH': db_path,
                        'BRIEFMIND_PROJECT_ID': 'proj-agenttest',
                        'BRIEFMIND_MCP_MODE': 'readwrite',
                    },
                    clear=False,
                ):
                    import importlib
                    from app import briefmind_mcp_server

                    importlib.reload(briefmind_mcp_server)

                    ctx = briefmind_mcp_server.get_project_context()
                    self.assertEqual(ctx['title'], 'Clinic Triage Portal')
                    self.assertEqual(len(ctx['requirements']), 2)

                    added = briefmind_mcp_server.add_project_requirement(
                        category='Non-Functional',
                        statement='System shall encrypt patient vitals at rest using AES-256.',
                        status='CONFIRMED',
                    )
                    self.assertEqual(added['total_requirements'], 3)

                    updated_sec = briefmind_mcp_server.update_brief_section(
                        section_key='data_entities',
                        content='- Patient\n- VitalsRecord\n- TriageAssessment',
                    )
                    self.assertEqual(updated_sec['updated_section_key'], 'data_entities')

                    sections = briefmind_mcp_server.get_brief_sections(section_key='data_entities')
                    self.assertEqual(len(sections['sections']), 1)
                    self.assertIn('VitalsRecord', sections['sections'][0]['content'])

                    resolved = briefmind_mcp_server.resolve_project_conflict(
                        conflict_id='conf-1',
                        resolution_choice='Require MFA',
                    )
                    self.assertEqual(resolved['resolved_conflict_id'], 'conf-1')

    def test_workspace_search_delete_and_build_endpoints(self):
        with TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / 'test_builds.db')
            with (
                patch.dict(os.environ, {'BRIEFMIND_DB_PATH': db_path}, clear=False),
                patch.object(coding_agent, 'PROJECTS_ROOT', Path(temp_dir)),
            ):
                database.init_db()
                ws = coding_agent.AgentWorkspace('build-demo1')
                ws.write_file('index.html', '<h1>Clinic Triage</h1>')
                ws.write_file('app.js', 'console.log("triage ready");')

                search_res = ws.search_files('triage')
                self.assertEqual(len(search_res['matches']), 2)
                del_res = ws.delete_file('app.js')
                self.assertEqual(del_res, {'deleted': 'app.js'})
                self.assertEqual(ws.list_files(), ['index.html'])

                with database.db_session() as db:
                    save_project(db, self._sample_project())
                    save_agent_build(
                        db,
                        AgentBuildRecord(
                            id='build-demo1',
                            linked_project_id='proj-agenttest',
                            title='Clinic Triage Build',
                            files=['index.html'],
                            messages=[],
                            tool_trace=[],
                            model_used='gemini-3.7-flash',
                            created_at='2026-12-06T00:00:00+00:00',
                            updated_at='2026-12-06T00:00:00+00:00',
                        ),
                    )
                    builds = main.api_list_agent_builds(linked_project_id='proj-agenttest', db=db)
                    self.assertEqual(len(builds), 1)
                    self.assertEqual(builds[0].id, 'build-demo1')

                    read_res = main.api_read_generated_file('build-demo1', 'index.html')
                    self.assertEqual(read_res['content'], '<h1>Clinic Triage</h1>')

                    write_res = main.api_write_generated_file(
                        'build-demo1',
                        'README.md',
                        UpdateGeneratedFileRequest(content='# Clinic Triage MVP'),
                        db=db,
                    )
                    self.assertIn('README.md', write_res['files'])

                    search_http = main.api_agent_search(q='nurse', project_id='proj-agenttest', db=db)
                    self.assertTrue(search_http['results'])

                    del_http = main.api_delete_agent_build('build-demo1', db=db)
                    self.assertTrue(del_http['deleted'])

    def test_compile_endpoint_maps_ai_service_error_to_http(self):
        with TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / 'test_err.db')
            with patch.dict(os.environ, {'BRIEFMIND_DB_PATH': db_path}, clear=False):
                database.init_db()
                project = self._sample_project()
                project.conflicts = []
                with database.db_session() as db:
                    save_project(db, project)
                    with patch(
                        'app.main.compile_12_section_brief',
                        side_effect=main.AIServiceError('Gemini key missing', status_code=503),
                    ):
                        with self.assertRaises(HTTPException) as ctx:
                            main.api_compile_brief(
                                project.id,
                                CompileBriefRequest(allow_open_gaps=True),
                                db=db,
                            )
                        self.assertEqual(ctx.exception.status_code, 503)

    def test_tool_trace_extraction_attributes_mcp_servers(self):
        from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

        msgs = [
            HumanMessage(content='Build the app'),
            AIMessage(
                content='',
                tool_calls=[
                    {
                        'id': 'call_1',
                        'name': 'get_project_context',
                        'args': {'project_id': 'proj-1'},
                    },
                    {
                        'id': 'call_2',
                        'name': 'write_project_file',
                        'args': {'path': 'index.html', 'content': '<h1>Hi</h1>'},
                    },
                ],
            ),
            ToolMessage(content='{"id":"proj-1"}', tool_call_id='call_1', name='get_project_context'),
            ToolMessage(content='{"written":"index.html"}', tool_call_id='call_2', name='write_project_file'),
            AIMessage(content='Built the application using the project brief.'),
        ]
        answer, trace = agent_orchestrator._extract_answer_and_trace(
            msgs,
            initial_count=1,
            tool_server_map={
                'get_project_context': 'briefmind-intelligence',
                'write_project_file': 'briefmind-code-workspace',
            },
            ai_message_cls=AIMessage,
            tool_message_cls=ToolMessage,
        )
        self.assertEqual(answer, 'Built the application using the project brief.')
        self.assertEqual(len(trace), 2)
        self.assertEqual(trace[0]['server'], 'briefmind-intelligence')
        self.assertEqual(trace[1]['server'], 'briefmind-code-workspace')
        self.assertEqual(trace[1]['status'], 'ok')


if __name__ == '__main__':
    unittest.main()
