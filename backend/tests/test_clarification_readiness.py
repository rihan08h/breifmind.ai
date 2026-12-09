import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
for root in (BACKEND_ROOT, REPO_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from app import ai_interface
from app.ai_interface import AIAnswerResult
from app.coding_agent import AgentWorkspace, CodeAgentError
from app.intelligence import build_dependency_graph, evaluate_readiness_gate
from app.main import (
    ApproveSummaryRequest,
    _autonomous_build_prompt,
    _generate_with_timeout_recovery,
    api_approve_requirement_summary,
    _validate_generated_workspace,
    api_answer_question,
)
from app.schemas import AnswerQuestionRequest, ProjectRecord, RequirementNode, SmartQuestion
from fastapi import HTTPException


class ClarificationReadinessTests(unittest.TestCase):
    def test_summary_question_is_saved_as_an_actionable_discovery_question(self):
        draft = ai_interface.InitialAnalysisDraft(
            title='Birthday Greeting',
            domain='Celebration',
            summary='A birthday greeting. What format should it use?',
            requirements=[
                ai_interface.RequirementDraft(
                    category='Delivery',
                    statement='The greeting delivery format is undecided.',
                    status='MISSING',
                    is_blocker=True,
                )
            ],
        )
        with patch.object(ai_interface, '_generate_structured', return_value=draft):
            result = ai_interface.extract_initial_requirements('Create a birthday greeting.')

        self.assertEqual(len(result.questions), 1)
        self.assertIn('What format should it use?', result.questions[0].prompt)
        self.assertEqual(result.questions[0].target_req_id, result.requirements[0].id)

    def test_each_uncovered_missing_requirement_gets_a_question(self):
        draft = ai_interface.InitialAnalysisDraft(
            title='Booking App',
            domain='Bookings',
            summary='A booking application.',
            requirements=[
                ai_interface.RequirementDraft(
                    category='Availability',
                    statement='Available booking hours are undecided.',
                    status='MISSING',
                ),
                ai_interface.RequirementDraft(
                    category='Cancellation',
                    statement='The cancellation policy is undecided.',
                    status='MISSING',
                ),
            ],
        )
        with patch.object(ai_interface, '_generate_structured', return_value=draft):
            result = ai_interface.extract_initial_requirements('Create a booking app.')

        self.assertEqual(len(result.questions), 2)
        self.assertEqual(
            {question.target_req_id for question in result.questions},
            {requirement.id for requirement in result.requirements},
        )

    def test_unanswered_question_blocks_requirement_approval_and_build_readiness(self):
        project = ProjectRecord(
            id='proj-readiness',
            title='Birthday Greeting',
            domain='Celebration',
            original_prompt='Create a birthday greeting.',
            requirements=[
                RequirementNode(
                    id='req-greeting',
                    code='REQ-1',
                    category='Greeting',
                    statement='Show a birthday greeting.',
                    status='CONFIRMED',
                    approved=True,
                )
            ],
            questions=[
                SmartQuestion(
                    id='q-format',
                    category='Format',
                    prompt='What format should it use?',
                )
            ],
            created_at='2026-01-01T00:00:00+00:00',
            updated_at='2026-01-01T00:00:00+00:00',
        )

        gate = evaluate_readiness_gate(project, build_dependency_graph(project))

        self.assertFalse(gate['development_ready'])
        self.assertTrue(any('unanswered clarification' in item for item in gate['blocking_reasons']))

    def test_explicit_approval_endpoint_rejects_unanswered_questions(self):
        project = ProjectRecord(
            id='proj-approval',
            title='Birthday Greeting',
            domain='Celebration',
            original_prompt='Create a birthday greeting.',
            requirements=[
                RequirementNode(
                    id='req-greeting',
                    code='REQ-1',
                    category='Greeting',
                    statement='Show a birthday greeting.',
                    status='CONFIRMED',
                    approved=True,
                )
            ],
            questions=[
                SmartQuestion(
                    id='q-format',
                    category='Format',
                    prompt='What format should it use?',
                )
            ],
            created_at='2026-01-01T00:00:00+00:00',
            updated_at='2026-01-01T00:00:00+00:00',
        )
        with patch('app.main.get_project', return_value=project):
            with self.assertRaises(HTTPException) as raised:
                api_approve_requirement_summary(
                    project.id,
                    ApproveSummaryRequest(confirmed_by_user=True),
                    user=None,
                    db=Mock(),
                )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn('open clarification question', raised.exception.detail)

    def test_unresolved_requirement_without_model_followup_gets_another_question(self):
        requirement = RequirementNode(
            id='req-format',
            code='REQ-1',
            category='Format',
            statement='The greeting format is undecided.',
            status='MISSING',
            is_blocker=True,
        )
        question = SmartQuestion(
            id='q-format',
            target_req_id=requirement.id,
            category='Format',
            prompt='What format should the greeting use?',
        )
        project = ProjectRecord(
            id='proj-followup',
            title='Birthday Greeting',
            domain='Celebration',
            original_prompt='Create a birthday greeting.',
            requirements=[requirement],
            questions=[question],
            created_at='2026-01-01T00:00:00+00:00',
            updated_at='2026-01-01T00:00:00+00:00',
        )
        analysis = AIAnswerResult(
            new_requirements=[],
            resolved_req_id=None,
            resolved_statement=None,
            detected_conflicts=[],
            next_question=None,
        )
        with (
            patch('app.main.get_project', return_value=project),
            patch('app.main.process_interview_answer', return_value=analysis),
            patch('app.main._save_answer_revision'),
        ):
            updated = api_answer_question(
                project.id,
                AnswerQuestionRequest(question_id=question.id, answer='I have not decided yet.'),
                db=Mock(),
            )

        unanswered = [item for item in updated.questions if not item.answered]
        self.assertEqual(len(unanswered), 1)
        self.assertEqual(unanswered[0].target_req_id, requirement.id)
        self.assertIn('specific choice', unanswered[0].prompt)

    def test_build_prompt_preserves_the_original_clarification_answer(self):
        project = ProjectRecord(
            id='proj-answer',
            title='Birthday Greeting',
            domain='Celebration',
            original_prompt='Create a birthday greeting.',
            requirements=[
                RequirementNode(
                    id='req-greeting',
                    code='REQ-1',
                    category='Greeting',
                    statement='Show a birthday greeting.',
                    status='CONFIRMED',
                    approved=True,
                )
            ],
            questions=[
                SmartQuestion(
                    id='q-format',
                    category='Format',
                    prompt='What format should it use?',
                    answered=True,
                    selected_option='A printable greeting card.',
                )
            ],
            created_at='2026-01-01T00:00:00+00:00',
            updated_at='2026-01-01T00:00:00+00:00',
        )

        prompt = _autonomous_build_prompt(project, None)

        self.assertIn('A printable greeting card.', prompt)
        self.assertIn('What format should it use?', prompt)

    def test_timed_out_generation_resumes_only_when_partial_files_were_saved(self):
        workspace = Mock()
        workspace.list_files.return_value = ['index.html', 'styles.css']
        resume = Mock()

        async def resume_generation(reason, files):
            resume(reason, files)
            return {'build_id': 'build-1', 'files': files}

        with (
            patch(
                'app.main.answer_with_agent_async',
                side_effect=CodeAgentError('Agentic AI request exceeded its time limit.', status_code=504),
            ),
            patch('app.main.AgentWorkspace', return_value=workspace),
        ):
            result, resumed = asyncio.run(
                _generate_with_timeout_recovery(
                    prompt='Original build request',
                    build_id='build-1',
                    project_id='proj-1',
                    on_resume=resume_generation,
                )
            )

        self.assertTrue(resumed)
        self.assertEqual(result['files'], ['index.html', 'styles.css'])
        resume.assert_called_once_with(
            'the model request timed out',
            ['index.html', 'styles.css'],
        )

    def test_timed_out_generation_without_saved_files_is_not_reported_as_recovered(self):
        workspace = Mock()
        workspace.list_files.return_value = []
        with (
            patch(
                'app.main.answer_with_agent_async',
                side_effect=CodeAgentError('Agentic AI request exceeded its time limit.', status_code=504),
            ),
            patch('app.main.AgentWorkspace', return_value=workspace),
        ):
            with self.assertRaises(CodeAgentError):
                asyncio.run(
                    _generate_with_timeout_recovery(
                        prompt='Original build request',
                        build_id='build-1',
                        project_id='proj-1',
                        on_resume=Mock(),
                    )
                )

    def test_generated_node_entrypoint_must_exist_before_build_can_proceed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch('app.coding_agent.PROJECTS_ROOT', Path(temp_dir)):
                workspace = AgentWorkspace('build-entrypoint')
                workspace.write_file(
                    'package.json',
                    '{"scripts":{"start":"node server.js"}}',
                )
                workspace.write_file(
                    'index.html',
                    '<link rel="stylesheet" href="styles.css">'
                    '<script src="app.js"></script><main>App</main>',
                )

                errors = _validate_generated_workspace(workspace)
                self.assertIn(
                    'package.json start script references missing file server.js.',
                    errors,
                )
                self.assertIn('index.html references missing local asset styles.css.', errors)
                self.assertIn('index.html references missing local asset app.js.', errors)

                workspace.write_file('server.js', 'require("http").createServer().listen(3000);')
                workspace.write_file('styles.css', 'main { color: red; }')
                workspace.write_file('app.js', 'document.querySelector("main");')
                self.assertEqual(_validate_generated_workspace(workspace), [])


if __name__ == '__main__':
    unittest.main()
