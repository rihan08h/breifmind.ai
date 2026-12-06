from pathlib import Path
import sys

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database import get_connection  # noqa: E402
from app.main import (  # noqa: E402
    api_analyze_prompt,
    api_answer_question,
    api_compile_brief,
    api_delete_project,
    api_export_html,
    api_export_markdown,
    api_export_pdf,
    api_update_requirement,
    health_check,
)
from app.schemas import (  # noqa: E402
    AnalyzePromptRequest,
    AnswerQuestionRequest,
    CompileBriefRequest,
    UpdateRequirementRequest,
)


def main():
    assert health_check()['status'] == 'ok'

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


if __name__ == '__main__':
    main()
