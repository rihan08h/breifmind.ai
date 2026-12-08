import unittest
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import database
from app.schemas import BriefSection, ConflictItem, ProjectRecord, RequirementNode
from app.system_info import collect_diagnostics_sync, get_capabilities, suggest_project_actions


class SystemInfoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.database_env = patch.dict(
            os.environ,
            {'BRIEFMIND_DB_PATH': str(Path(self.tmp.name) / 'diagnostics.sqlite')},
            clear=False,
        )
        self.database_env.start()
        database.init_db()

    def tearDown(self):
        self.database_env.stop()
        self.tmp.cleanup()

    def test_capabilities_derive_from_schemas_and_registry(self):
        cap = get_capabilities()
        self.assertEqual(cap['service'], 'briefmind-backend')
        self.assertEqual(len(cap['brief_sections']), 12)
        self.assertIn('CONFIRMED', cap['requirement_statuses'])
        self.assertIn('COMPILED', [s['key'] for s in cap['workflow_stages']])
        self.assertGreaterEqual(len(cap['mcp_servers']), 2)

    def test_diagnostics_non_blocking_by_default(self):
        diag = collect_diagnostics_sync()
        self.assertEqual(diag['database']['engine'], 'SQLite')
        self.assertEqual(diag['database']['status'], 'query_ok')
        self.assertIn('packages', diag)
        self.assertIn('mcp', diag)
        self.assertNotIn('key_prefix', diag['provider'])

    def test_suggested_actions_adapt_to_project_state(self):
        project = ProjectRecord(
            id='proj-test',
            title='Clinic Portal',
            domain='Healthcare',
            original_prompt='Build a clinic portal.',
            requirements=[
                RequirementNode(
                    id='r1',
                    code='REQ-1',
                    category='Functional',
                    statement='Patients book visits.',
                    status='CONFIRMED',
                    approved=True,
                ),
                RequirementNode(
                    id='r2',
                    code='REQ-2',
                    category='Data',
                    statement='Retention policy is unspecified.',
                    status='MISSING',
                    provenance='Unresolved Gap',
                    is_blocker=True,
                ),
            ],
            conflicts=[
                ConflictItem(
                    id='c1',
                    node_a_id='r1',
                    node_b_id='r2',
                    node_a_statement='A',
                    node_b_statement='B',
                    description='Conflict',
                    resolved=False,
                )
            ],
            sections=[
                BriefSection(number=1, key='overview', title='Overview', content='Short.')
            ],
            created_at='2026-12-07T00:00:00+00:00',
            updated_at='2026-12-07T00:00:00+00:00',
        )
        actions = suggest_project_actions(project)
        ids = [a['id'] for a in actions]
        self.assertEqual(ids[0], 'conflicts')
        self.assertIn('gaps', ids)
        self.assertIn('nfr', ids)
        self.assertIn('thin_sections', ids)


if __name__ == '__main__':
    unittest.main()
