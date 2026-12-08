import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import database
from app.intelligence import (
    analyze_project_intelligence,
    build_dependency_graph,
    normalize_unicode_text,
    record_requirement_review,
)
from app.schemas import ConflictItem, ProjectRecord, RequirementNode, SmartQuestion


class IntelligenceAndAuditTests(unittest.TestCase):
    def test_explicit_temporary_database_path_bypasses_configured_postgres(self):
        with TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / 'isolated.db')
            with patch.dict(
                os.environ,
                {
                    'BRIEFMIND_DB_PATH': db_path,
                    'DATABASE_URL': 'postgresql://test:unused@invalid.example/test',
                },
                clear=False,
            ):
                self.assertEqual(database.get_active_db_backend(), 'sqlite')
                db = database.get_connection()
                try:
                    database.init_db()
                    self.assertIsNotNone(
                        db.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name='projects'"
                        ).fetchone()
                    )
                finally:
                    db.close()

    def test_explicit_database_path_patch_takes_precedence_over_suite_override(self):
        with TemporaryDirectory() as tmp:
            explicit_path = Path(tmp) / 'fixture.sqlite'
            suite_path = Path(tmp) / 'suite.sqlite'
            with (
                patch.dict(
                    os.environ,
                    {'BRIEFMIND_DB_PATH': str(suite_path)},
                    clear=False,
                ),
                patch.object(database, 'DB_PATH', explicit_path),
            ):
                self.assertEqual(database.get_db_path(), str(explicit_path))
                self.assertEqual(database.get_active_db_backend(), 'sqlite')
                db = database.get_connection()
                try:
                    self.assertTrue(explicit_path.is_file())
                    self.assertFalse(suite_path.exists())
                finally:
                    db.close()

    def _sample_project(self, *, cyclic: bool = False) -> ProjectRecord:
        reqs = [
            RequirementNode(
                id='r1',
                code='REQ-1',
                category='Auth',
                statement='Clinicians must sign in with MFA.',
                status='CONFIRMED',
                approved=True,
                depends_on=['r2'] if cyclic else [],
            ),
            RequirementNode(
                id='r2',
                code='REQ-2',
                category='Workflow',
                statement='Triage nurses record patient vitals.',
                status='CONFIRMED',
                approved=True,
                depends_on=['r1'],
            ),
            RequirementNode(
                id='r3',
                code='REQ-3',
                category='Security',
                statement='Session timeout duration is undecided.',
                status='MISSING',
                provenance='Unresolved Gap',
                is_blocker=True,
                approved=False,
                depends_on=['r1'],
            ),
        ]
        return ProjectRecord(
            id='proj-intel-1',
            title='Clinic Triage',
            domain='Healthcare',
            original_prompt='Clinicians must sign in with MFA. Triage nurses record patient vitals.',
            requirements=reqs,
            questions=[
                SmartQuestion(
                    id='q1',
                    target_req_id='r3',
                    category='Security',
                    prompt='Idle timeout?',
                    options=['15m', '30m'],
                    answered=False,
                )
            ],
            conflicts=[],
            sections=[],
            created_at='2026-12-07T00:00:00+00:00',
            updated_at='2026-12-07T00:00:00+00:00',
        )

    def test_unicode_normalization_handles_smart_quotes_and_spaces(self):
        raw = '  Clinicians\u00a0must\u2014sign in with \u201cMFA\u201d.  '
        self.assertEqual(normalize_unicode_text(raw), 'Clinicians must-sign in with "MFA".')

    def test_networkx_dag_and_cycle_detection(self):
        dag = build_dependency_graph(self._sample_project(cyclic=False))
        self.assertTrue(dag['is_dag'])
        self.assertEqual(dag['cycles'], [])
        self.assertEqual(dag['topological_order'][0], 'REQ-1')
        r1_impact = next(i for i in dag['impact_analysis'] if i['code'] == 'REQ-1')
        self.assertEqual(r1_impact['downstream_count'], 2)

        cyclic = build_dependency_graph(self._sample_project(cyclic=True))
        self.assertFalse(cyclic['is_dag'])
        self.assertGreaterEqual(len(cyclic['cycles']), 1)

    def test_intelligence_gate_and_review_audit_trail(self):
        with TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / 'intel.db')
            with patch.dict(os.environ, {'BRIEFMIND_DB_PATH': db_path}, clear=False):
                database.init_db()
                project = self._sample_project(cyclic=False)
                with database.db_session() as db:
                    intel = analyze_project_intelligence(project, db=db)
                    # Exact literal match on REQ-1 and REQ-2
                    ev_map = {e['code']: e for e in intel['evidence']}
                    self.assertEqual(ev_map['REQ-1']['match'], 'exact_literal')
                    self.assertEqual(ev_map['REQ-2']['match'], 'exact_literal')
                    # Gate blocked because REQ-3 is an unapproved blocker
                    self.assertEqual(intel['validation_gate']['status'], 'blocked')

                    # Record a human review decision and verify audit log persistence
                    review = record_requirement_review(
                        db,
                        project_id=project.id,
                        requirement_id='r3',
                        decision='approve',
                        reviewer='pm@clinic.org',
                        note='Approved 15m timeout.',
                    )
                    self.assertEqual(review['decision'], 'approve')
                    intel_after = analyze_project_intelligence(project, db=db)
                    self.assertEqual(len(intel_after['recent_reviews']), 1)
                    self.assertEqual(intel_after['recent_reviews'][0]['reviewer'], 'pm@clinic.org')


if __name__ == '__main__':
    unittest.main()
