from datetime import datetime, timezone
import os
import sqlite3
from typing import List
import uuid

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

from .ai_interface import (
    compile_12_section_brief,
    extract_initial_requirements,
    process_interview_answer,
)
from .database import get_connection, init_db
from .pdf_exporter import (
    render_brief_html,
    render_brief_markdown,
    render_brief_pdf_bytes,
)
from .repository import (
    compute_clarity_score,
    delete_project,
    get_project,
    list_projects,
    save_project,
)
from .schemas import (
    AnalyzePromptRequest,
    AnswerQuestionRequest,
    CompileBriefRequest,
    CreateRequirementRequest,
    ProjectRecord,
    ProjectSummary,
    RequirementNode,
    ResolveConflictRequest,
    UpdateRequirementRequest,
    UpdateSectionRequest,
)

init_db()

app = FastAPI(
    title='BriefMind AI — Development Backend',
    version='0.1.0',
    description='REST API, typed requirement state persistence, Validation Gate, and 12-section PDF exporter.',
)

raw_origins = os.getenv(
    'CORS_ORIGINS',
    'http://localhost:5173,http://127.0.0.1:5173',
)
allow_origins = [o.strip() for o in raw_origins.split(',') if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)


def get_db():
    db = get_connection()
    try:
        yield db
    finally:
        db.close()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@app.get('/api/health')
def health_check():
    return {'status': 'ok', 'service': 'briefmind-backend'}


@app.get('/api/projects', response_model=List[ProjectSummary])
def api_list_projects(db: sqlite3.Connection = Depends(get_db)):
    return list_projects(db)


@app.post('/api/projects/analyze', response_model=ProjectRecord)
def api_analyze_prompt(payload: AnalyzePromptRequest, db: sqlite3.Connection = Depends(get_db)):
    extracted = extract_initial_requirements(
        prompt=payload.prompt,
        title=payload.title,
        domain_hint=payload.domain_hint,
    )
    now = _now_iso()
    project = ProjectRecord(
        id=f'proj-{uuid.uuid4().hex[:8]}',
        title=extracted.title,
        domain=extracted.domain,
        original_prompt=payload.prompt.strip(),
        pm_owner=payload.pm_owner,
        eng_lead=payload.eng_lead,
        stage='INTERVIEW' if extracted.questions else 'VALIDATION',
        clarity_score=0,
        turn_count=1,
        requirements=extracted.requirements,
        questions=extracted.questions,
        conflicts=[],
        sections=[],
        created_at=now,
        updated_at=now,
    )
    project.clarity_score = compute_clarity_score(project)
    return save_project(db, project)


@app.get('/api/projects/{project_id}', response_model=ProjectRecord)
def api_get_project(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    return project


@app.delete('/api/projects/{project_id}')
def api_delete_project(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    deleted = delete_project(db, project_id)
    if not deleted:
        raise HTTPException(status_code=404, detail='Project brief not found')
    return {'deleted': True, 'id': project_id}


@app.post('/api/projects/{project_id}/answer', response_model=ProjectRecord)
def api_answer_question(
    project_id: str,
    payload: AnswerQuestionRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    target_q = next((q for q in project.questions if q.id == payload.question_id), None)
    if not target_q:
        raise HTTPException(status_code=404, detail='Question not found')

    result = process_interview_answer(project, target_q, payload.answer)

    target_q.answered = True
    target_q.selected_option = payload.answer.strip()
    project.turn_count += 1

    if result.resolved_req_id and not result.detected_conflicts:
        for req in project.requirements:
            if req.id == result.resolved_req_id:
                req.statement = result.resolved_statement or payload.answer.strip()
                req.status = 'CONFIRMED'
                req.provenance = 'Clarified in Q&A'
                req.source_turn = project.turn_count
                req.is_blocker = False
                req.approved = True

    if result.new_requirements:
        project.requirements.extend(result.new_requirements)

    if result.detected_conflicts:
        project.conflicts.extend(result.detected_conflicts)

    if result.next_question:
        project.questions.append(result.next_question)
    elif all(q.answered for q in project.questions):
        project.stage = 'VALIDATION'

    project.clarity_score = compute_clarity_score(project)
    project.updated_at = _now_iso()
    return save_project(db, project)


@app.post('/api/projects/{project_id}/requirements', response_model=ProjectRecord)
def api_add_requirement(
    project_id: str,
    payload: CreateRequirementRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    new_node = RequirementNode(
        id=f'req-{uuid.uuid4().hex[:8]}',
        code=payload.code or f'REQ-{len(project.requirements) + 1}',
        category=payload.category,
        statement=payload.statement.strip(),
        rationale=payload.rationale.strip(),
        status=payload.status,
        provenance='Client Stated' if payload.status == 'CONFIRMED' else 'Unresolved Gap',
        source_turn=project.turn_count,
        is_blocker=payload.is_blocker,
        approved=payload.status == 'CONFIRMED',
    )
    project.requirements.append(new_node)
    project.clarity_score = compute_clarity_score(project)
    project.updated_at = _now_iso()
    return save_project(db, project)


@app.patch('/api/projects/{project_id}/requirements/{req_id}', response_model=ProjectRecord)
def api_update_requirement(
    project_id: str,
    req_id: str,
    payload: UpdateRequirementRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    target = next((r for r in project.requirements if r.id == req_id), None)
    if not target:
        raise HTTPException(status_code=404, detail='Requirement node not found')

    if payload.statement is not None:
        target.statement = payload.statement.strip()
    if payload.category is not None:
        target.category = payload.category
    if payload.rationale is not None:
        target.rationale = payload.rationale
    if payload.status is not None:
        target.status = payload.status
    if payload.approved is not None:
        target.approved = payload.approved
        if payload.approved and target.status in ('UNVERIFIED', 'MISSING'):
            target.status = 'CONFIRMED'
            target.is_blocker = False

    project.clarity_score = compute_clarity_score(project)
    project.updated_at = _now_iso()
    return save_project(db, project)


@app.post(
    '/api/projects/{project_id}/conflicts/{conflict_id}/resolve',
    response_model=ProjectRecord,
)
def api_resolve_conflict(
    project_id: str,
    conflict_id: str,
    payload: ResolveConflictRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    conflict = next((c for c in project.conflicts if c.id == conflict_id), None)
    if not conflict:
        raise HTTPException(status_code=404, detail='Conflict not found')

    conflict.resolved = True
    conflict.resolution_choice = payload.resolution_choice

    for req in project.requirements:
        if req.id in (conflict.node_a_id, conflict.node_b_id) and req.status == 'CONFLICT':
            req.status = 'CONFIRMED'
            req.approved = True
            req.is_blocker = False
            if payload.keep_statement:
                req.statement = payload.keep_statement

    project.clarity_score = compute_clarity_score(project)
    project.updated_at = _now_iso()
    return save_project(db, project)


@app.post('/api/projects/{project_id}/compile', response_model=ProjectRecord)
def api_compile_brief(
    project_id: str,
    payload: CompileBriefRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    unresolved_conflicts = [c for c in project.conflicts if not c.resolved]
    if unresolved_conflicts:
        raise HTTPException(
            status_code=400,
            detail='Resolve all requirement conflicts before compiling the verified dev brief.',
        )

    unverified = [r for r in project.requirements if r.status == 'UNVERIFIED']
    if unverified and not payload.allow_open_gaps:
        raise HTTPException(
            status_code=400,
            detail='Approve or reject all AI assumptions in the Validation Gate first.',
        )

    project.sections = compile_12_section_brief(project)
    project.stage = 'COMPILED'
    project.clarity_score = compute_clarity_score(project)
    project.updated_at = _now_iso()
    return save_project(db, project)


@app.put('/api/projects/{project_id}/sections/{section_key}', response_model=ProjectRecord)
def api_update_section(
    project_id: str,
    section_key: str,
    payload: UpdateSectionRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    target = next((s for s in project.sections if s.key == section_key), None)
    if not target:
        raise HTTPException(status_code=404, detail='Brief section not found')

    target.content = payload.content
    project.updated_at = _now_iso()
    return save_project(db, project)


@app.get('/api/projects/{project_id}/export/markdown')
def api_export_markdown(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    if not project.sections:
        project.sections = compile_12_section_brief(project)

    md = render_brief_markdown(project)
    filename = f"{project.title.lower().replace(' ', '_')}.md"
    return PlainTextResponse(
        content=md,
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


@app.get('/api/projects/{project_id}/export/html', response_class=HTMLResponse)
def api_export_html(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    if not project.sections:
        project.sections = compile_12_section_brief(project)
    return HTMLResponse(content=render_brief_html(project))


@app.get('/api/projects/{project_id}/export/pdf')
def api_export_pdf(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    if not project.sections:
        project.sections = compile_12_section_brief(project)

    pdf_bytes = render_brief_pdf_bytes(project)
    filename = f"{project.title.lower().replace(' ', '_')}.pdf"
    return Response(
        content=pdf_bytes,
        media_type='application/pdf',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )
