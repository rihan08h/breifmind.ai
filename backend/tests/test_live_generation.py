import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from app import database, main
from app.ai_interface import AIAnswerResult, AIServiceError
from app.coding_agent import AgentWorkspace
from app.repository import get_project, save_project
from app.schemas import AnswerQuestionRequest, ProjectRecord, SmartQuestion


class LiveGenerationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(os.environ, {'BRIEFMIND_DB_PATH': str(Path(temp.name) / 'test.db')}))
        self.enterContext(patch('app.coding_agent.PROJECTS_ROOT', Path(temp.name) / 'files'))
        database.init_db()
        self.db = database.get_connection()
        self.addCleanup(self.db.close)
        self.project = ProjectRecord(id='project', title='Shop', domain='retail',
            original_prompt='Chocolate shop', created_at='initial', updated_at='initial',
            questions=[SmartQuestion(id='q', prompt='Which payment methods?')])
        save_project(self.db, self.project)
        self.payload = AnswerQuestionRequest(question_id='q', answer='Invoice')

    def test_answer_survives_timeout_and_reanalysis_runs_once(self):
        with patch.object(main, 'process_interview_answer', side_effect=AIServiceError('timeout', status_code=504)) as infer:
            saved = main.api_answer_question('project', self.payload, db=self.db, save_only=True)
            self.assertFalse(saved.questions[0].answered)
            infer.assert_not_called()
            with self.assertRaises(HTTPException) as failure:
                main.api_answer_question('project', self.payload, db=self.db)
            self.assertEqual(failure.exception.status_code, 504)
        question = get_project(self.db, 'project').questions[0]
        self.assertEqual(question.selected_option, 'Invoice')
        self.assertFalse(question.answered)
        with patch.object(main, 'process_interview_answer', return_value=AIAnswerResult([], None, None, [], None)) as infer:
            done = main.api_answer_question('project', self.payload, db=self.db)
            replay = main.api_answer_question('project', self.payload, db=self.db)
        self.assertTrue(done.questions[0].answered)
        self.assertEqual(done.turn_count, 2)
        self.assertEqual(done, replay)
        infer.assert_called_once()

    def test_stale_analysis_cannot_replace_a_newer_answer(self):
        def change_answer(*args):
            other = AnswerQuestionRequest(question_id='q', answer='Card')
            main.api_answer_question('project', other, db=self.db, save_only=True)
            return AIAnswerResult([], None, None, [], None)
        with patch.object(main, 'process_interview_answer', side_effect=change_answer):
            with self.assertRaises(HTTPException) as failure:
                main.api_answer_question('project', self.payload, db=self.db)
        self.assertEqual(failure.exception.status_code, 409)
        self.assertEqual(get_project(self.db, 'project').questions[0].selected_option, 'Card')

    def test_single_post_persists_before_analysis(self):
        with patch.object(main, 'process_interview_answer', side_effect=AIServiceError('timeout', status_code=504)):
            with self.assertRaises(HTTPException) as failure:
                main.api_answer_question('project', self.payload, db=self.db, save_first=True)
        self.assertEqual(failure.exception.status_code, 504)
        question = get_project(self.db, 'project').questions[0]
        self.assertEqual(question.selected_option, 'Invoice')
        self.assertFalse(question.answered)

    def test_first_file_arrives_before_the_second_exists(self):
        async def run():
            workspace = AgentWorkspace('live', persist=True)
            request = AsyncMock()
            request.is_disconnected.return_value = False
            response = await main.api_file_updates('live', request)
            stream = response.body_iterator
            try:
                self.assertEqual(json.loads(await anext(stream))['files'], [])
                await asyncio.to_thread(workspace.write_file, 'index.html', '<main>Shop</main>')
                first = json.loads(await asyncio.wait_for(anext(stream), 0.75))
                self.assertEqual(first['updates'], [{'path': 'index.html', 'content': '<main>Shop</main>'}])
                workspace.write_file('app.js', 'start()')
                second = json.loads(await anext(stream))
                self.assertEqual(second['updates'], [{'path': 'app.js', 'content': 'start()'}])
                workspace.delete_file('index.html')
                third = json.loads(await anext(stream))
                self.assertEqual(third['files'], ['app.js'])
            finally:
                await stream.aclose()
        asyncio.run(run())
