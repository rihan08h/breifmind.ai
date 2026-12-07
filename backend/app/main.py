from io import BytesIO
import os
import sqlite3
from typing import List, Optional
import uuid

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
import httpx
from sse_starlette.sse import EventSourceResponse

from .agent_orchestrator import run_project_copilot_agent
from .auth_routes import UserProfile, get_optional_user, router as auth_router
from .intelligence import analyze_project_intelligence, record_requirement_review
from .pipeline_jobs import (
    build_job_delivery_zip,
    get_job,
    start_pipeline_job,
    stream_job_events,
)
from .sandbox_runtime import run_terminal_websocket, supervisor
from .ai_interface import (
    AIServiceError,
    BRIEF_SECTIONS,
    compile_12_section_brief,
    extract_initial_requirements,
    process_interview_answer,
)
from .coding_agent import (
    AgentWorkspace,
    CodeAgentError,
    answer_with_agent_async,
    create_project_zip,
    delete_project_workspace,
    new_project_id,
)
from .database import get_connection, init_db
from .gemini_client import get_ai_runtime_status
from .knowledge_store import search_projects_knowledge
from .system_info import (
    collect_diagnostics,
    get_capabilities,
    list_model_catalogue,
    mcp_server_registry,
    probe_mcp_servers,
    run_model_probe,
    suggest_project_actions,
)
from .pdf_exporter import (
    render_brief_html,
    render_brief_markdown,
    render_brief_pdf_bytes,
)
from .repository import (
    add_requirement_to_project,
    compute_clarity_score,
    create_brief_version,
    delete_agent_build,
    delete_project,
    get_agent_build,
    get_project,
    get_project_agent_messages,
    list_agent_builds,
    list_brief_versions,
    list_projects,
    now_iso,
    resolve_conflict_in_project,
    restore_brief_version,
    save_agent_build,
    save_project,
    save_project_agent_messages,
    update_requirement_in_project,
    update_section_in_project,
)
from .schemas import (
    AgentBuildRecord,
    AgentToolTraceItem,
    AnalyzePromptRequest,
    AnswerQuestionRequest,
    BuildFromBriefRequest,
    CodeAgentRequest,
    CompileBriefRequest,
    CreateBriefVersionRequest,
    CreateRequirementRequest,
    InitBuildWorkspaceRequest,
    ModelProbeRequest,
    ReviewRequirementRequest,
    StartPipelineRequest,
    ProjectAgentMessage,
    ProjectAgentRequest,
    ProjectAgentResponse,
    ProjectRecord,
    ProjectSummary,
    ResolveConflictRequest,
    UpdateGeneratedFileRequest,
    UpdateProjectMetaRequest,
    UpdateRequirementRequest,
    UpdateSectionRequest,
)

init_db()

app = FastAPI(
    title='BriefMind AI — Development Backend',
    version='0.2.0',
    description='REST API, Agentic AI Discovery & Code Builder (LangGraph + MCP), and 12-section PDF exporter.',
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
app.include_router(auth_router)


@app.exception_handler(Exception)
async def _unhandled_exception_handler(_request: Request, exc: Exception):
    """Return structured JSON inside CORSMiddleware so browsers never mask 500s as Network Error."""
    return JSONResponse(
        status_code=500,
        content={'detail': f'Internal server error: {str(exc)[:300]}'},
    )


def get_db():
    db = get_connection()
    try:
        yield db
    finally:
        db.close()


def _now_iso() -> str:
    return now_iso()


def _raise_ai_http_error(exc: AIServiceError):
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _raise_code_agent_http_error(exc: CodeAgentError):
    detail = str(exc)
    if 'not configured' in detail or 'SDK is missing' in detail:
        status_code = 503
    elif 'Invalid' in detail or 'must be between' in detail or 'limited to' in detail:
        status_code = 400
    else:
        status_code = 502
    raise HTTPException(status_code=status_code, detail=detail) from exc


def _persist_agent_build(
    db: sqlite3.Connection,
    *,
    build_id: str,
    linked_project_id: Optional[str],
    user_message: str,
    result: dict,
    fallback_title: Optional[str] = None,
) -> AgentBuildRecord:
    timestamp = _now_iso()
    existing = get_agent_build(db, build_id)
    trace_items = [
        AgentToolTraceItem.model_validate(item)
        for item in result.get('tool_trace', [])
    ]
    user_entry = ProjectAgentMessage(
        role='user',
        content=user_message,
        created_at=timestamp,
    )
    assistant_entry = ProjectAgentMessage(
        role='assistant',
        content=result['answer'],
        tool_trace=trace_items,
        model_used=result.get('model_used'),
        created_at=timestamp,
    )
    if existing:
        existing.linked_project_id = linked_project_id or existing.linked_project_id
        existing.files = result.get('files', [])
        existing.messages = [*existing.messages, user_entry, assistant_entry][-40:]
        existing.tool_trace = trace_items
        existing.model_used = result.get('model_used', existing.model_used)
        existing.updated_at = timestamp
        return save_agent_build(db, existing)

    derived_title = (fallback_title or user_message.strip().splitlines()[0])[:80]
    record = AgentBuildRecord(
        id=build_id,
        linked_project_id=linked_project_id,
        title=derived_title or build_id,
        files=result.get('files', []),
        messages=[user_entry, assistant_entry],
        tool_trace=trace_items,
        model_used=result.get('model_used', ''),
        created_at=timestamp,
        updated_at=timestamp,
    )
    return save_agent_build(db, record)


@app.get('/api/health')
def health_check():
    return {
        'status': 'ok',
        'service': 'briefmind-backend',
        'ai': get_ai_runtime_status(),
        'mcp_servers': list(mcp_server_registry().keys()),
    }


@app.get('/api/system/capabilities')
def api_system_capabilities():
    return get_capabilities()


@app.get('/api/system/diagnostics')
async def api_system_diagnostics(refresh: bool = False):
    return await collect_diagnostics(force_mcp=refresh)


@app.get('/api/system/mcp')
async def api_system_mcp(refresh: bool = False):
    return await probe_mcp_servers(force=refresh)


@app.get('/api/system/models')
async def api_system_models():
    return await list_model_catalogue()


@app.post('/api/system/models/probe')
async def api_system_model_probe(payload: ModelProbeRequest):
    return await run_model_probe(payload.model)


@app.get('/api/projects/{project_id}/suggested-actions')
def api_project_suggested_actions(
    project_id: str,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project not found')
    return {'project_id': project_id, 'actions': suggest_project_actions(project)}


@app.get('/api/projects/{project_id}/intelligence')
def api_project_intelligence(
    project_id: str,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project not found')
    return analyze_project_intelligence(project, db=db)


@app.post('/api/projects/{project_id}/requirements/{req_id}/review')
def api_review_requirement(
    project_id: str,
    req_id: str,
    payload: ReviewRequirementRequest,
    user: Optional[UserProfile] = Depends(get_optional_user),
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project not found')

    status_map = {
        'approve': ('CONFIRMED', True),
        'reject': ('UNVERIFIED', False),
        'defer': ('MISSING', False),
    }
    next_status, next_approved = status_map[payload.decision]
    updated = update_requirement_in_project(
        db,
        project_id,
        req_id,
        status=next_status,
        approved=next_approved,
    )
    if not updated:
        raise HTTPException(status_code=404, detail='Requirement not found')

    reviewer_label = user.email if user else 'workspace-reviewer'
    review = record_requirement_review(
        db,
        project_id=project_id,
        requirement_id=req_id,
        decision=payload.decision,
        reviewer=reviewer_label,
        note=payload.note,
    )
    return {
        'project': updated,
        'review': review,
        'intelligence': analyze_project_intelligence(updated, db=db),
    }


@app.get('/api/agent/status')
def api_agent_status():
    return get_ai_runtime_status()


@app.get('/api/agent/search')
def api_agent_search(
    q: str = Query(..., min_length=1),
    project_id: Optional[str] = None,
    db: sqlite3.Connection = Depends(get_db),
):
    return {
        'query': q,
        'project_id': project_id,
        'results': search_projects_knowledge(db, q, project_id=project_id, top_k=10),
    }


@app.get('/api/agent/builds', response_model=List[AgentBuildRecord])
def api_list_agent_builds(
    linked_project_id: Optional[str] = None,
    db: sqlite3.Connection = Depends(get_db),
):
    return list_agent_builds(db, linked_project_id=linked_project_id)


@app.post('/api/agent/builds/init', response_model=AgentBuildRecord)
def api_init_agent_build(
    payload: InitBuildWorkspaceRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    linked_id = (payload.linked_project_id or '').strip() or None
    if linked_id:
        existing = list_agent_builds(db, linked_project_id=linked_id)
        if existing:
            rec = existing[0]
            rec.files = AgentWorkspace(rec.id).list_files()
            return rec
    build_id = new_project_id()
    ws = AgentWorkspace(build_id, linked_project_id=linked_id)
    linked_proj = get_project(db, linked_id) if linked_id else None
    title = (payload.title or '').strip() or (
        f'{linked_proj.title} — Workspace' if linked_proj else f'Workspace {build_id[-6:]}'
    )
    ts = _now_iso()
    record = AgentBuildRecord(
        id=build_id,
        linked_project_id=linked_id,
        title=title,
        files=ws.list_files(),
        messages=[],
        tool_trace=[],
        model_used='',
        created_at=ts,
        updated_at=ts,
    )
    return save_agent_build(db, record)


@app.get('/api/agent/builds/{build_id}', response_model=AgentBuildRecord)
def api_get_agent_build(build_id: str, db: sqlite3.Connection = Depends(get_db)):
    record = get_agent_build(db, build_id)
    if not record:
        raise HTTPException(status_code=404, detail='Code builder session not found')
    try:
        record.files = AgentWorkspace(build_id).list_files()
    except CodeAgentError:
        pass
    return record


@app.delete('/api/agent/builds/{build_id}')
def api_delete_agent_build(build_id: str, db: sqlite3.Connection = Depends(get_db)):
    deleted_record = delete_agent_build(db, build_id)
    try:
        deleted_files = delete_project_workspace(build_id)
    except CodeAgentError as exc:
        _raise_code_agent_http_error(exc)
    if not deleted_record and not deleted_files:
        raise HTTPException(status_code=404, detail='Code builder session not found')
    return {'deleted': True, 'id': build_id}


@app.get('/api/agent/builds/{build_id}/files/{file_path:path}')
def api_read_generated_file(build_id: str, file_path: str):
    try:
        result = AgentWorkspace(build_id).read_file(file_path)
    except CodeAgentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if 'error' in result:
        raise HTTPException(status_code=404, detail=result['error'])
    return result


@app.put('/api/agent/builds/{build_id}/files/{file_path:path}')
def api_write_generated_file(
    build_id: str,
    file_path: str,
    payload: UpdateGeneratedFileRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        workspace = AgentWorkspace(build_id)
        result = workspace.write_file(file_path, payload.content)
    except CodeAgentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if 'error' in result:
        raise HTTPException(status_code=400, detail=result['error'])

    files = workspace.list_files()
    record = get_agent_build(db, build_id)
    if record:
        record.files = files
        record.updated_at = _now_iso()
        save_agent_build(db, record)
    return {**result, 'files': files}


@app.post('/api/agent/chat')
async def api_agent_chat(
    payload: CodeAgentRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    linked_project = None
    existing_build = get_agent_build(db, payload.project_id) if payload.project_id else None
    effective_linked_id = payload.linked_project_id or (
        existing_build.linked_project_id if existing_build else None
    )
    if effective_linked_id:
        linked_project = get_project(db, effective_linked_id)
        if not linked_project:
            raise HTTPException(status_code=404, detail='Linked BriefMind project not found')

    try:
        result = await answer_with_agent_async(
            message=payload.message,
            project_id=payload.project_id,
            history=[message.model_dump() for message in payload.history],
            linked_project_id=effective_linked_id,
        )
    except CodeAgentError as exc:
        _raise_code_agent_http_error(exc)

    fallback_title = (
        f'{linked_project.title} — Code Build'
        if linked_project
        else None
    )
    build_record = _persist_agent_build(
        db,
        build_id=result['build_id'],
        linked_project_id=effective_linked_id,
        user_message=payload.message,
        result=result,
        fallback_title=fallback_title,
    )
    return {
        **result,
        'build': build_record.model_dump(),
    }


@app.get('/api/agent/projects/{project_id}/download')
def api_download_agent_project(project_id: str):
    try:
        archive, filename = create_project_zip(project_id)
    except CodeAgentError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return StreamingResponse(
        BytesIO(archive),
        media_type='application/zip',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


@app.get('/api/agent/builds/{build_id}/process')
def api_build_process_status(build_id: str):
    return supervisor.status(build_id)


@app.post('/api/agent/builds/{build_id}/process/start')
def api_build_process_start(build_id: str):
    try:
        return supervisor.start(build_id)
    except CodeAgentError as exc:
        _raise_code_agent_http_error(exc)


@app.post('/api/agent/builds/{build_id}/process/stop')
def api_build_process_stop(build_id: str):
    return supervisor.stop(build_id)


@app.post('/api/agent/builds/{build_id}/process/restart')
def api_build_process_restart(build_id: str):
    try:
        return supervisor.restart(build_id)
    except CodeAgentError as exc:
        _raise_code_agent_http_error(exc)


@app.api_route('/api/agent/builds/{build_id}/preview', methods=['GET', 'HEAD'])
@app.api_route('/api/agent/builds/{build_id}/preview/{subpath:path}', methods=['GET', 'HEAD'])
async def api_build_preview_proxy(build_id: str, request: Request, subpath: str = ''):
    port = supervisor.get_port(build_id)
    if port is None:
        raise HTTPException(
            status_code=503,
            detail='Preview server is not running for this build. Start it first.',
        )
    query = f'?{request.url.query}' if request.url.query else ''
    target_url = f'http://127.0.0.1:{port}/{subpath}{query}'
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
            upstream = await client.request(request.method, target_url)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f'Preview proxy error: {exc}') from exc

    excluded = {'content-encoding', 'transfer-encoding', 'connection', 'x-frame-options'}
    headers = {
        k: v for k, v in upstream.headers.items() if k.lower() not in excluded
    }
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=headers,
        media_type=upstream.headers.get('content-type'),
    )


@app.websocket('/api/agent/builds/{build_id}/terminal')
async def api_build_terminal_ws(websocket: WebSocket, build_id: str):
    await run_terminal_websocket(websocket, build_id)


@app.get('/api/projects', response_model=List[ProjectSummary])
def api_list_projects(db: sqlite3.Connection = Depends(get_db)):
    return list_projects(db)


@app.post('/api/projects/analyze', response_model=ProjectRecord)
def api_analyze_prompt(payload: AnalyzePromptRequest, db: sqlite3.Connection = Depends(get_db)):
    try:
        extracted = extract_initial_requirements(
            prompt=payload.prompt,
            title=payload.title,
            domain_hint=payload.domain_hint,
        )
    except AIServiceError as exc:
        _raise_ai_http_error(exc)
    now = _now_iso()
    project = ProjectRecord(
        id=f'proj-{uuid.uuid4().hex[:8]}',
        title=extracted.title,
        domain=extracted.domain,
        original_prompt=payload.prompt.strip(),
        discovery_summary=extracted.summary,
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


@app.get('/api/projects/{project_id}/agent/messages', response_model=List[ProjectAgentMessage])
def api_get_project_agent_messages(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    return get_project_agent_messages(db, project_id)


@app.post('/api/projects/{project_id}/agent', response_model=ProjectAgentResponse)
async def api_run_project_agent(
    project_id: str,
    payload: ProjectAgentRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    stored_messages = get_project_agent_messages(db, project_id)
    history = (
        [{'role': m.role, 'content': m.content} for m in payload.history]
        if payload.history
        else [{'role': m.role, 'content': m.content} for m in stored_messages[-16:]]
    )

    try:
        agent_result = await run_project_copilot_agent(
            project_id=project_id,
            message=payload.message,
            history=history,
        )
    except AIServiceError as exc:
        _raise_ai_http_error(exc)

    timestamp = _now_iso()
    trace_items = [
        AgentToolTraceItem.model_validate(item)
        for item in agent_result.get('tool_trace', [])
    ]
    updated_messages = save_project_agent_messages(
        db,
        project_id,
        [
            *stored_messages,
            ProjectAgentMessage(
                role='user',
                content=payload.message.strip(),
                created_at=timestamp,
            ),
            ProjectAgentMessage(
                role='assistant',
                content=agent_result['answer'],
                tool_trace=trace_items,
                model_used=agent_result['model_used'],
                created_at=timestamp,
            ),
        ],
    )
    refreshed_project = get_project(db, project_id) or project
    return ProjectAgentResponse(
        project_id=project_id,
        answer=agent_result['answer'],
        tool_trace=trace_items,
        model_used=agent_result['model_used'],
        project=refreshed_project,
        messages=updated_messages,
    )


@app.post('/api/projects/{project_id}/build')
async def api_build_from_brief(
    project_id: str,
    payload: BuildFromBriefRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    custom_prompt = (payload.message or '').strip()
    prompt = custom_prompt or (
        f'Build a complete, runnable web application for the BriefMind project "{project.title}" '
        f'(project_id="{project.id}", domain="{project.domain}"). '
        'First call `get_project_context` and `get_brief_sections` to inspect all verified requirements, '
        'roles, workflows, data entities, and acceptance criteria, then implement the application files '
        'including a clear README.md with setup instructions.'
    )

    try:
        result = await answer_with_agent_async(
            message=prompt,
            project_id=payload.build_id,
            history=[],
            linked_project_id=project_id,
        )
    except CodeAgentError as exc:
        _raise_code_agent_http_error(exc)

    build_record = _persist_agent_build(
        db,
        build_id=result['build_id'],
        linked_project_id=project_id,
        user_message=prompt,
        result=result,
        fallback_title=f'{project.title} — Code Build',
    )
    return {
        **result,
        'build': build_record.model_dump(),
    }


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

    try:
        result = process_interview_answer(project, target_q, payload.answer)
    except AIServiceError as exc:
        _raise_ai_http_error(exc)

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
        conflicted_ids = {
            node_id
            for conflict in result.detected_conflicts
            for node_id in (conflict.node_a_id, conflict.node_b_id)
        }
        for requirement in project.requirements + result.new_requirements:
            if requirement.id in conflicted_ids:
                requirement.status = 'CONFLICT'
                requirement.approved = False
                requirement.is_blocker = True

    has_unresolved_reqs = any(
        req.status in ('MISSING', 'UNVERIFIED') for req in project.requirements
    )
    existing_prompts = {
        ' '.join(q.prompt.lower().split()) for q in project.questions
    }
    confirmed_ids = {
        req.id for req in project.requirements if req.status == 'CONFIRMED'
    }

    should_append_next = False
    if result.next_question and has_unresolved_reqs:
        norm_prompt = ' '.join(result.next_question.prompt.lower().split())
        target_id = result.next_question.target_req_id
        is_duplicate_prompt = norm_prompt in existing_prompts
        targets_confirmed = bool(target_id and target_id in confirmed_ids)
        if not is_duplicate_prompt and not targets_confirmed:
            should_append_next = True

    if should_append_next and result.next_question:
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

    updated, _ = add_requirement_to_project(
        db,
        project,
        code=payload.code,
        category=payload.category,
        statement=payload.statement,
        rationale=payload.rationale,
        status=payload.status,
        is_blocker=payload.is_blocker,
    )
    return updated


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

    updated = update_requirement_in_project(
        db,
        project,
        req_id,
        statement=payload.statement,
        category=payload.category,
        rationale=payload.rationale,
        status=payload.status,
        approved=payload.approved,
    )
    if not updated:
        raise HTTPException(status_code=404, detail='Requirement node not found')
    return updated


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

    updated = resolve_conflict_in_project(
        db,
        project,
        conflict_id,
        resolution_choice=payload.resolution_choice,
        keep_statement=payload.keep_statement,
    )
    if not updated:
        raise HTTPException(status_code=404, detail='Conflict not found')
    return updated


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

    try:
        project.sections = compile_12_section_brief(project)
    except AIServiceError as exc:
        _raise_ai_http_error(exc)
    project.stage = 'COMPILED'
    project.clarity_score = compute_clarity_score(project)
    project.updated_at = _now_iso()
    saved = save_project(db, project)
    create_brief_version(db, saved, created_by='compile', note='Compiled 12-section brief')
    return saved


@app.get('/api/projects/{project_id}/brief/versions')
def api_list_brief_versions(
    project_id: str,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    return {'project_id': project_id, 'versions': list_brief_versions(db, project_id)}


@app.post('/api/projects/{project_id}/brief/versions')
def api_create_brief_version(
    project_id: str,
    payload: CreateBriefVersionRequest,
    user: Optional[UserProfile] = Depends(get_optional_user),
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    version = create_brief_version(
        db,
        project,
        created_by=user.email if user else 'workspace-user',
        note=payload.note,
    )
    return {'version': version, 'versions': list_brief_versions(db, project_id)}


@app.post('/api/projects/{project_id}/brief/versions/{version_id}/restore', response_model=ProjectRecord)
def api_restore_brief_version(
    project_id: str,
    version_id: str,
    db: sqlite3.Connection = Depends(get_db),
):
    restored = restore_brief_version(db, project_id, version_id)
    if not restored:
        raise HTTPException(status_code=404, detail='Brief version not found')
    return restored


@app.post('/api/projects/{project_id}/pipeline/start')
def api_start_pipeline(
    project_id: str,
    payload: StartPipelineRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    job = start_pipeline_job(
        project,
        execute_in_sandbox=payload.execute_in_sandbox,
        max_repair_attempts=payload.max_repair_attempts,
    )
    return {'job_id': job.job_id, 'build_id': job.build_id, 'status': job.status}


@app.get('/api/jobs/{job_id}')
def api_get_job(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail='Pipeline job not found')
    return job.to_dict()


@app.get('/api/jobs/{job_id}/stream')
async def api_stream_job(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail='Pipeline job not found')
    return EventSourceResponse(stream_job_events(job))


@app.get('/api/jobs/{job_id}/delivery.zip')
def api_download_job_delivery(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail='Pipeline job not found')
    zip_bytes, filename = build_job_delivery_zip(job)
    return StreamingResponse(
        BytesIO(zip_bytes),
        media_type='application/zip',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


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

    updated = update_section_in_project(
        db,
        project,
        section_key,
        payload.content,
        section_definitions=BRIEF_SECTIONS,
    )
    if not updated:
        raise HTTPException(status_code=404, detail='Brief section not found')
    return updated


@app.patch('/api/projects/{project_id}', response_model=ProjectRecord)
def api_update_project_meta(
    project_id: str,
    payload: UpdateProjectMetaRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    if payload.title is not None:
        project.title = payload.title.strip()
    if payload.pm_owner is not None:
        project.pm_owner = payload.pm_owner.strip()
    if payload.eng_lead is not None:
        project.eng_lead = payload.eng_lead.strip()
    project.updated_at = _now_iso()
    return save_project(db, project)


@app.get('/api/projects/{project_id}/export/markdown')
def api_export_markdown(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    if not project.sections:
        try:
            project.sections = compile_12_section_brief(project)
        except AIServiceError as exc:
            _raise_ai_http_error(exc)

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
        try:
            project.sections = compile_12_section_brief(project)
        except AIServiceError as exc:
            _raise_ai_http_error(exc)
    return HTMLResponse(content=render_brief_html(project))


@app.get('/api/projects/{project_id}/export/pdf')
def api_export_pdf(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    if not project.sections:
        try:
            project.sections = compile_12_section_brief(project)
        except AIServiceError as exc:
            _raise_ai_http_error(exc)

    pdf_bytes = render_brief_pdf_bytes(project)
    filename = f"{project.title.lower().replace(' ', '_')}.pdf"
    return Response(
        content=pdf_bytes,
        media_type='application/pdf',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )
