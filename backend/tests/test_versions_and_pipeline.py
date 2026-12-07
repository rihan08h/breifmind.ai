import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import database
from app.pipeline_jobs import PipelineJob
from app.repository import (
    create_brief_version,
    get_project,
    list_brief_versions,
    restore_brief_version,
    save_project,
)
from app.schemas import BriefSection, ProjectRecord


class BriefVersionsAndPipelineTests(unittest.TestCase):
    def test_brief_version_snapshot_and_restore(self):
        with TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / 'versions.db')
            with patch.dict(os.environ, {'BRIEFMIND_DB_PATH': db_path}, clear=False):
                database.init_db()
                project = ProjectRecord(
                    id='proj-v1',
                    title='Versioned Brief',
                    domain='SaaS',
                    original_prompt='Build a SaaS dashboard.',
                    clarity_score=75,
                    sections=[
                        BriefSection(number=1, key='overview', title='Overview', content='Version 1 content'),
                    ],
                    created_at='2026-12-07T00:00:00+00:00',
                    updated_at='2026-12-07T00:00:00+00:00',
                )
                with database.db_session() as db:
                    save_project(db, project)
                    v1 = create_brief_version(db, project, created_by='pm@test.com', note='Initial compile')
                    self.assertEqual(v1['version_number'], 1)

                    # Mutate active brief and save v2
                    project.sections[0].content = 'Version 2 content'
                    save_project(db, project)
                    v2 = create_brief_version(db, project, created_by='pm@test.com', note='Edited overview')
                    self.assertEqual(v2['version_number'], 2)

                    versions = list_brief_versions(db, project.id)
                    self.assertEqual([v['version_number'] for v in versions], [2, 1])

                    # Restore v1
                    restored = restore_brief_version(db, project.id, v1['id'])
                    self.assertIsNotNone(restored)
                    self.assertEqual(restored.sections[0].content, 'Version 1 content')
                    reloaded = get_project(db, project.id)
                    self.assertEqual(reloaded.sections[0].content, 'Version 1 content')

    def test_pipeline_job_event_tracking_and_completion(self):
        job = PipelineJob(job_id='job-test', project_id='proj-1', build_id='build-1')
        job.emit('architect', {'message': 'Planning'})
        job.emit('agent', {'role': 'frontend'})
        job.finish(status='verified')
        payload = job.to_dict()
        self.assertEqual(payload['status'], 'verified')
        self.assertEqual([e['stage'] for e in payload['events']], ['architect', 'agent', 'done'])


if __name__ == '__main__':
    unittest.main()
