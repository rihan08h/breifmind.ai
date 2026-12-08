from io import BytesIO
import asyncio
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app import coding_agent  # noqa: E402


class CodingAgentTests(unittest.TestCase):
    def test_agent_writes_only_project_files_and_exports_zip(self):
        with TemporaryDirectory() as temp_dir:
            async def fake_agent(workspace, _message, _history):
                workspace.write_file('index.html', '<main>Generated app</main>')
                workspace.write_file('README.md', '# Generated app')
                return 'Created the app and README.'

            with (
                patch.object(coding_agent, 'PROJECTS_ROOT', Path(temp_dir)),
                patch.object(coding_agent, '_invoke_agent', side_effect=fake_agent),
                patch.dict(
                    os.environ,
                    {'BRIEFMIND_DB_PATH': str(Path(temp_dir) / 'agent-workspace.sqlite')},
                    clear=False,
                ),
            ):
                result = coding_agent.answer_with_agent(
                    message='Create a simple web app.',
                    project_id='build-test123',
                )
                archive_bytes, filename = coding_agent.create_project_zip(result['project_id'])

            self.assertEqual(result['files'], ['README.md', 'index.html'])
            self.assertEqual(filename, 'build-test123.zip')
            with ZipFile(BytesIO(archive_bytes)) as archive:
                self.assertEqual(
                    archive.read('index.html'),
                    b'<main>Generated app</main>',
                )
                self.assertEqual(archive.read('README.md'), b'# Generated app')

    def test_workspace_rejects_traversal_and_windows_special_paths(self):
        with TemporaryDirectory() as temp_dir:
            with patch.object(coding_agent, 'PROJECTS_ROOT', Path(temp_dir)):
                workspace = coding_agent.AgentWorkspace('build-safe')
                for path in ('../outside.txt', 'folder\\outside.txt', 'file.txt:secret', 'NUL'):
                    with self.subTest(path=path):
                        result = workspace.write_file(path, 'not allowed')
                        self.assertIn('error', result)
                self.assertEqual(workspace.list_files(), [])

    def test_bad_project_ids_are_rejected(self):
        with TemporaryDirectory() as temp_dir:
            with patch.object(coding_agent, 'PROJECTS_ROOT', Path(temp_dir)):
                with self.assertRaises(coding_agent.CodeAgentError):
                    coding_agent.AgentWorkspace('../outside')

    def test_persisted_workspace_restores_files_after_local_directory_is_lost(self):
        from app import database

        with TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / 'workspace.sqlite')
            first_root = Path(temp_dir) / 'first'
            replacement_root = Path(temp_dir) / 'replacement'
            with patch.dict(os.environ, {'BRIEFMIND_DB_PATH': db_path}, clear=False):
                database.init_db()
                with patch.object(coding_agent, 'PROJECTS_ROOT', first_root):
                    workspace = coding_agent.AgentWorkspace('build-durable', persist=True)
                    source = 'console.log("durable");'
                    self.assertEqual(
                        workspace.write_file('src/app.js', source),
                        {'written': 'src/app.js', 'bytes': len(source.encode('utf-8'))},
                    )
                    self.assertEqual(workspace.write_file('assets/logo.bin', 'binary'), {
                        'written': 'assets/logo.bin',
                        'bytes': 6,
                    })
                with patch.object(coding_agent, 'PROJECTS_ROOT', replacement_root):
                    restored = coding_agent.AgentWorkspace('build-durable', persist=True)
                    self.assertEqual(
                        restored.read_file('src/app.js')['content'],
                        'console.log("durable");',
                    )
                    self.assertEqual(restored.read_file('assets/logo.bin')['content'], 'binary')
                    self.assertEqual(
                        restored.rename_path('src/app.js', 'src/main.js'),
                        {'old_path': 'src/app.js', 'new_path': 'src/main.js'},
                    )
                    self.assertEqual(restored.delete_file('assets/logo.bin'), {'deleted': 'assets/logo.bin'})
                    with database.db_session() as db:
                        persisted_paths = [
                            row['file_path']
                            for row in db.execute(
                                'SELECT file_path FROM workspace_files WHERE build_id = ? ORDER BY file_path',
                                ('build-durable',),
                            ).fetchall()
                        ]
                    self.assertEqual(persisted_paths, ['src/main.js'])

    def test_static_project_preview_skips_unneeded_npm_install(self):
        from app.sandbox_runtime import _detect_preview_command

        with TemporaryDirectory() as temp_dir:
            project = Path(temp_dir)
            (project / 'index.html').write_text('<main>Calculator</main>', encoding='utf-8')
            (project / 'package.json').write_text(
                '{"scripts":{"dev":"live-server"}}',
                encoding='utf-8',
            )

            command, mode = _detect_preview_command(project, 8080)

        self.assertEqual(mode, 'static-http')
        self.assertEqual(command[:3], [sys.executable, '-m', 'http.server'])
        self.assertIn('--bind', command)

    def test_node_project_preview_keeps_its_dev_server(self):
        from app.sandbox_runtime import _detect_preview_command

        with TemporaryDirectory() as temp_dir:
            project = Path(temp_dir)
            (project / 'index.html').write_text('<main>Calculator</main>', encoding='utf-8')
            (project / 'package.json').write_text(
                '{"scripts":{"dev":"vite"},"devDependencies":{"vite":"^6.0.0"}}',
                encoding='utf-8',
            )

            command, mode = _detect_preview_command(project, 8080)

        self.assertEqual(mode, 'vite-hmr')
        self.assertIn('run', command)
        self.assertIn('dev', command)

    def test_mcp_file_tools_are_scoped_to_the_project_workspace(self):
        from langchain_mcp_adapters.tools import load_mcp_tools
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with TemporaryDirectory() as temp_dir:
            project_id = 'build-mcp-test'
            workspace_root = Path(temp_dir) / project_id
            server_env = coding_agent.build_safe_subprocess_env({
                'BRIEFMIND_AGENT_PROJECT_ID': project_id,
                'BRIEFMIND_AGENT_PROJECT_ROOT': temp_dir,
            })
            server_params = StdioServerParameters(
                command=sys.executable,
                args=['-m', 'app.coding_agent_mcp_server'],
                cwd=str(BACKEND_ROOT),
                env=server_env,
            )

            async def exercise_mcp_tools():
                async with stdio_client(server_params) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        tools = await load_mcp_tools(session)
                        tool_by_name = {tool.name: tool for tool in tools}
                        await tool_by_name['write_project_file'].ainvoke(
                            {'path': 'index.html', 'content': '<main>Safe</main>'}
                        )
                        await tool_by_name['write_project_file'].ainvoke(
                            {'path': '../outside.txt', 'content': 'blocked'}
                        )

            asyncio.run(exercise_mcp_tools())

            self.assertEqual(
                (workspace_root / 'index.html').read_text(encoding='utf-8'),
                '<main>Safe</main>',
            )
            self.assertFalse((Path(temp_dir) / 'outside.txt').exists())

    def test_briefmind_mcp_server_tools_over_stdio(self):
        from langchain_mcp_adapters.tools import load_mcp_tools
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from app import database
        from app.repository import save_project
        from app.schemas import ProjectRecord, RequirementNode

        with TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / 'mcp_stdio.db')
            with patch.dict(os.environ, {'BRIEFMIND_DB_PATH': db_path}, clear=False):
                database.init_db()
                with database.db_session() as db:
                    save_project(
                        db,
                        ProjectRecord(
                            id='proj-mcptest',
                            title='MCP Stdio Project',
                            domain='Developer Tools',
                            original_prompt='Build a CI/CD dashboard.',
                            requirements=[
                                RequirementNode(
                                    id='req-stdio-1',
                                    code='REQ-1',
                                    category='Dashboard',
                                    statement='Display live build pipelines.',
                                    status='CONFIRMED',
                                    approved=True,
                                )
                            ],
                            created_at='2026-12-06T00:00:00+00:00',
                            updated_at='2026-12-06T00:00:00+00:00',
                        ),
                    )

            server_env = coding_agent.build_safe_subprocess_env({
                'BRIEFMIND_DB_PATH': db_path,
                'BRIEFMIND_PROJECT_ID': 'proj-mcptest',
                'BRIEFMIND_MCP_MODE': 'readwrite',
            })
            server_params = StdioServerParameters(
                command=sys.executable,
                args=['-m', 'app.briefmind_mcp_server'],
                cwd=str(BACKEND_ROOT),
                env=server_env,
            )

            async def exercise_briefmind_mcp():
                async with stdio_client(server_params) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        tools = await load_mcp_tools(session)
                        tool_by_name = {tool.name: tool for tool in tools}
                        ctx = await tool_by_name['get_project_context'].ainvoke({})
                        added = await tool_by_name['add_project_requirement'].ainvoke({
                            'category': 'Auth',
                            'statement': 'Support GitHub OAuth sign-in.',
                            'status': 'CONFIRMED',
                        })
                        return ctx, added

            ctx_res, added_res = asyncio.run(exercise_briefmind_mcp())
            self.assertIn('MCP Stdio Project', str(ctx_res))
            self.assertIn('REQ-2', str(added_res))

    def test_ai_interface_routes_discovery_through_langgraph_mcp_agent(self):
        from app import ai_interface
        from LLM.providers import ProviderError

        expected = ai_interface.InitialAnalysisDraft(
            title='Agentic Extracted App',
            domain='FinTech',
            summary='Extracted via LangGraph MCP agent.',
            requirements=[
                ai_interface.RequirementDraft(
                    category='Core',
                    statement='Users can transfer funds.',
                    status='CONFIRMED',
                )
            ],
            questions=[],
        )

        router = Mock()
        router.generate_structured.return_value = SimpleNamespace(parsed=expected)
        with patch.object(
            ai_interface,
            '_get_model_router',
            return_value=(router, ProviderError),
        ):
            result = ai_interface.extract_initial_requirements('Build a money transfer app.')

        router.generate_structured.assert_called_once()
        self.assertEqual(router.generate_structured.call_args.kwargs['task'], 'discovery')
        self.assertEqual(result.title, 'Agentic Extracted App')
        self.assertEqual(result.requirements[0].statement, 'Users can transfer funds.')


if __name__ == '__main__':
    unittest.main()
