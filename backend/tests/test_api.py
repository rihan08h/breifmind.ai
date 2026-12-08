from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database import get_connection, init_db  # noqa: E402
from app.ai_interface import AIAnswerResult, AIExtractionResult, BRIEF_SECTIONS  # noqa: E402
from app.main import (  # noqa: E402
    api_analyze_prompt,
    api_answer_question,
    api_compile_brief,
    api_delete_project,
    api_export_html,
    api_export_markdown,
    api_export_pdf,
    api_update_requirement,
    api_update_project_meta,
    health_check,
)
from app.schemas import (  # noqa: E402
    AnalyzePromptRequest,
    AnswerQuestionRequest,
    CompileBriefRequest,
    BriefSection,
    RequirementNode,
    SmartQuestion,
    UpdateRequirementRequest,
    UpdateProjectMetaRequest,
)


def main():
    assert health_check()['status'] == 'ok'

    requirement = RequirementNode(
        id='req-api-auth',
        code='REQ-1',
        category='Authentication',
        statement='Authentication method needs clarification.',
        status='MISSING',
        provenance='Unresolved Gap',
        is_blocker=True,
    )
    confirmed_requirement = RequirementNode(
        id='req-api-core',
        code='REQ-2',
        category='Core workflow',
        statement='Users can complete the primary workflow.',
        status='CONFIRMED',
        provenance='Client Stated',
        approved=True,
    )
    assumption = RequirementNode(
        id='req-api-assumption',
        code='REQ-3',
        category='Administration',
        statement='An operator may need a management dashboard.',
        status='UNVERIFIED',
        provenance='AI Assumption',
    )
    question = SmartQuestion(
        id='q-api-auth',
        target_req_id=requirement.id,
        category=requirement.category,
        prompt='Which authentication approach should the product use?',
        options=['Email login', 'OAuth'],
    )
    extraction = AIExtractionResult(
        title='Test API project',
        domain='Testing',
        summary='A test project extracted by the mocked Gemini adapter.',
        requirements=[requirement, confirmed_requirement, assumption],
        questions=[question],
    )
    answer_result = AIAnswerResult(
        new_requirements=[],
        resolved_req_id=requirement.id,
        resolved_statement='Authentication: Google OAuth',
        detected_conflicts=[],
        next_question=None,
    )
    sections = [
        BriefSection(
            number=index,
            key=key,
            title=title,
            content=f'Generated test content for {title}.',
        )
        for index, (key, title) in enumerate(BRIEF_SECTIONS, start=1)
    ]
    patches = [
        patch('app.main.extract_initial_requirements', return_value=extraction),
        patch('app.main.process_interview_answer', return_value=answer_result),
        patch('app.main.compile_12_section_brief', return_value=sections),
    ]
    for mocked_call in patches:
        mocked_call.start()

    with TemporaryDirectory() as test_db_dir:
        with patch.dict(
            os.environ,
            {'BRIEFMIND_DB_PATH': str(Path(test_db_dir) / 'api-test.db')},
            clear=False,
        ):
            init_db()
            db = get_connection()
            pid = None
            try:
                proj = api_analyze_prompt(
                    AnalyzePromptRequest(
                        prompt='Build a food ordering app where customers order food, pay online & track deliveries.'
                    ),
                    db=db,
                )
                pid = proj.id
                assert len(proj.requirements) >= 3
                assert len(proj.questions) >= 1
                renamed = api_update_project_meta(
                    pid,
                    UpdateProjectMetaRequest(title='Updated API Test Project'),
                    db=db,
                )
                assert renamed.title == 'Updated API Test Project'

                qid = proj.questions[0].id
                updated = api_answer_question(
                    pid,
                    AnswerQuestionRequest(
                        question_id=qid,
                        answer='Google OAuth + Email/Password',
                    ),
                    db=db,
                )
                assert updated.turn_count == 2

                unverified = [r for r in updated.requirements if r.status == 'UNVERIFIED']
                if unverified:
                    updated = api_update_requirement(
                        pid,
                        unverified[0].id,
                        UpdateRequirementRequest(approved=True),
                        db=db,
                    )

                compiled = api_compile_brief(
                    pid,
                    CompileBriefRequest(allow_open_gaps=True),
                    db=db,
                )
                assert compiled.stage == 'COMPILED'
                assert len(compiled.sections) == 12

                pdf_resp = api_export_pdf(pid, db=db)
                assert pdf_resp.body.startswith(b'%PDF')

                md_resp = api_export_markdown(pid, db=db)
                assert b'01. Executive & System Overview' in md_resp.body

                html_resp = api_export_html(pid, db=db)
                assert b'BriefMind' in html_resp.body

                print(f'BACKEND_TEST_OK sections=12 pdf_bytes={len(pdf_resp.body)}')
            finally:
                if pid:
                    api_delete_project(pid, db=db)
                db.close()
                for mocked_call in patches:
                    mocked_call.stop()


if __name__ == '__main__':
    main()
