from pathlib import Path
import sys
import unittest
from unittest.mock import patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app import ai_interface  # noqa: E402
from app.schemas import ProjectRecord, RequirementNode, SmartQuestion  # noqa: E402


class AIInterfaceTests(unittest.TestCase):
    def test_initial_analysis_uses_model_fields_and_maps_requirement_targets(self):
        draft = ai_interface.InitialAnalysisDraft(
            title='Library Lending Portal',
            domain='Library Services',
            summary='Members borrow books and track due dates.',
            requirements=[
                ai_interface.RequirementDraft(
                    category='Catalog',
                    statement='Members can search the catalog.',
                    status='CONFIRMED',
                ),
                ai_interface.RequirementDraft(
                    category='Notifications',
                    statement='Reminder delivery channel is undecided.',
                    status='MISSING',
                    is_blocker=True,
                    depends_on=[0],
                ),
            ],
            questions=[
                ai_interface.InitialQuestionDraft(
                    category='Notifications',
                    prompt='How should due-date reminders be sent?',
                    options=['Email', 'SMS'],
                    target_requirement_index=1,
                )
            ],
        )
        with patch.object(ai_interface, '_generate_structured', return_value=draft):
            result = ai_interface.extract_initial_requirements(
                'Members search books.',
            )

        self.assertEqual(result.title, 'Library Lending Portal')
        self.assertEqual(result.summary, 'Members borrow books and track due dates.')
        self.assertEqual(result.requirements[0].status, 'CONFIRMED')
        self.assertEqual(result.requirements[1].depends_on, [result.requirements[0].id])
        self.assertEqual(result.questions[0].target_req_id, result.requirements[1].id)

    def test_interview_response_preserves_unresolved_target_and_next_question(self):
        requirement = RequirementNode(
            id='req-auth',
            code='REQ-1',
            category='Authentication',
            statement='Authentication choice is unresolved.',
            status='MISSING',
            provenance='Unresolved Gap',
            is_blocker=True,
        )
        question = SmartQuestion(
            id='q-auth',
            target_req_id=requirement.id,
            category='Authentication',
            prompt='Which authentication approach should be used?',
        )
        project = ProjectRecord(
            id='proj-test',
            title='Project',
            domain='Testing',
            original_prompt='Build a portal.',
            requirements=[requirement],
            questions=[question],
            created_at='2026-01-01T00:00:00+00:00',
            updated_at='2026-01-01T00:00:00+00:00',
        )
        draft = ai_interface.InterviewAnalysisDraft(
            target_requirement_resolved=False,
            new_requirements=[],
            next_question=ai_interface.NextQuestionDraft(
                category='Data retention',
                prompt='How long should user data be retained?',
                target_requirement_id=requirement.id,
            ),
        )
        with patch.object(ai_interface, '_generate_structured', return_value=draft):
            result = ai_interface.process_interview_answer(
                project,
                question,
                'We have not decided yet.',
            )

        self.assertIsNone(result.resolved_req_id)
        self.assertEqual(result.next_question.target_req_id, requirement.id)

    def test_brief_sections_are_model_generated_and_must_match_required_outline(self):
        draft = ai_interface.BriefDraft(
            sections=[
                ai_interface.BriefSectionDraft(
                    key=key,
                    content=f'Project-specific generated details for {key}.',
                )
                for key, _ in ai_interface.BRIEF_SECTIONS
            ]
        )
        project = ProjectRecord(
            id='proj-test',
            title='Project',
            domain='Testing',
            original_prompt='Build a portal.',
            discovery_summary='Members manage their own profiles.',
            created_at='2026-01-01T00:00:00+00:00',
            updated_at='2026-01-01T00:00:00+00:00',
        )
        with patch.object(ai_interface, '_generate_structured', return_value=draft):
            sections = ai_interface.compile_12_section_brief(project)

        self.assertEqual(len(sections), 12)
        self.assertIn('Project-specific generated details', sections[0].content)

        invalid = ai_interface.BriefDraft(
            sections=[
                ai_interface.BriefSectionDraft(key='unknown', content='Invalid section.')
                for _ in ai_interface.BRIEF_SECTIONS
            ]
        )
        with patch.object(ai_interface, '_generate_structured', return_value=invalid):
            with self.assertRaises(ai_interface.AIServiceError):
                ai_interface.compile_12_section_brief(project)


if __name__ == '__main__':
    unittest.main()
