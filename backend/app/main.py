import asyncio
import base64
from pathlib import PurePosixPath
import hashlib
from html.parser import HTMLParser
from io import BytesIO
import json
import logging
import os
import re
import shlex
import sqlite3
import threading
from time import perf_counter
from collections.abc import Awaitable, Callable
from typing import Any, List, Optional
from urllib.parse import quote, unquote, urlsplit
import uuid

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    WebSocket,
)
import jwt
from pydantic import BaseModel, Field
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
import httpx
from sse_starlette.sse import EventSourceResponse

from .agent_orchestrator import run_project_copilot_agent
from .auth_routes import (
    UserProfile,
    enforce_auth_if_enabled,
    get_optional_user,
    router as auth_router,
)
from .intelligence import analyze_project_intelligence, record_requirement_review
from .pipeline_jobs import (
    build_job_delivery_zip,
    get_job,
    start_pipeline_job,
    stream_job_events,
)
from .live_preview import (
    classify_preview_error,
    handle_preview_viewer_websocket,
    inspect_build_workspace_plan,
    live_preview_manager,
    save_persisted_launch_choice,
)
from .sandbox_runtime import run_terminal_websocket, runtime_isolation_status, supervisor
from .terminal_manager import (
    TerminalQuotaExceededError,
    TerminalRuntimeUnavailableError,
    handle_terminal_websocket,
    resolve_local_owner_id,
    terminal_manager,
)
from .tasks_and_artifacts import (
    capture_workspace_snapshot,
    compute_workspace_changes,
    create_agent_task,
    get_agent_task,
    get_agent_task_by_idempotency_key,
    is_task_cancelled,
    list_active_build_tasks,
    list_agent_tasks,
    list_artifacts,
    mark_abandoned_build_tasks,
    recover_interrupted_build_tasks,
    revert_workspace_file,
    save_artifact,
    update_agent_task_status,
)
from . import starters
from .ai_interface import (
    AIServiceError,
    BRIEF_SECTIONS,
    compile_12_section_brief,
    extract_initial_requirements,
    process_interview_answer,
)
from .clarification_engine import apply_clarification_answer_resolution
from .engineering_verification import (
    analyze_change_impact,
    get_latest_verification_report,
    render_verification_report_markdown,
    run_engineering_verification,
)
from .coding_agent import (
    AgentWorkspace,
    CodeAgentError,
    answer_with_agent_async,
    create_project_zip,
    delete_project_workspace,
    new_project_id,
)
from .database import check_database_readiness, get_connection, init_db, release_read
from .file_events import subscribe
from .latency import TimingMiddleware
from .quick_page import page_request, generate_page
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
    agent_build_access_allowed,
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
    CreateAgentTaskRequest,
    CreateBriefVersionRequest,
    CreateRequirementRequest,
    InitBuildWorkspaceRequest,
    ModelProbeRequest,
    RevertWorkspaceFileRequest,
    ReviewRequirementRequest,
    StartPipelineRequest,
    ProjectAgentMessage,
    ProjectAgentRequest,
    ProjectAgentResponse,
    ProjectRecord,
    ProjectSummary,
    ResolveConflictRequest,
    SmartQuestion,
    UpdateGeneratedFileRequest,
    UpdateProjectMetaRequest,
    UpdateRequirementRequest,
    UpdateSectionRequest,
)
from .security import (
    create_preview_token,
    create_terminal_token,
    decode_preview_token,
    decode_token,
    validate_security_configuration,
)

logger = logging.getLogger(__name__)

app = FastAPI(
    title='BriefMind AI — Development Backend',
    version='0.2.0',
    description='REST API, Agentic AI Discovery & Code Builder (LangGraph + MCP), and 12-section PDF exporter.',
)

raw_origins = os.getenv(
    'CORS_ORIGINS',
    'http://localhost:5173,http://127.0.0.1:5173',
)
allow_origins = [o.strip().rstrip('/') for o in raw_origins.split(',') if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
    expose_headers=['X-BriefMind-Model', 'X-BriefMind-Fallback', 'X-Request-ID', 'Server-Timing'],
)
app.add_middleware(TimingMiddleware)
app.include_router(auth_router)


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    """Return structured JSON with CORS headers and sanitized diagnostics (never leaks secrets)."""
    req_id = getattr(request.state, 'request_id', None) or request.headers.get('x-request-id') or uuid.uuid4().hex[:10]
    exc_name = type(exc).__name__
    logger.error(
        'Unhandled application exception request_id=%s method=%s path=%s type=%s',
        req_id,
        request.method,
        request.url.path,
        exc_name,
        exc_info=True,
    )
    headers: dict[str, str] = {'X-Request-ID': str(req_id)}
    origin = request.headers.get('origin')
    if origin and (origin in allow_origins or '*' in allow_origins):
        headers['Access-Control-Allow-Origin'] = origin
        headers['Access-Control-Allow-Credentials'] = 'true'

    status_code = 500
    if any(k in exc_name for k in ('PoolTimeout', 'OperationalError', 'InterfaceError', 'DatabaseError')):
        status_code = 503
        detail = 'Database connection is temporarily busy or unavailable. Please retry in a few seconds.'
    elif 'IntegrityError' in exc_name or 'UniqueViolation' in exc_name:
        status_code = 409
        detail = 'A conflicting record already exists. Refresh and retry.'
    elif isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or 'Timeout' in exc_name:
        status_code = 504
        detail = 'The request timed out before completing. Please retry.'
    else:
        detail = f'Unexpected server error ({exc_name}, ref {req_id}). Please retry the request.'
    return JSONResponse(
        status_code=status_code,
        content={'detail': detail, 'error_type': exc_name, 'request_id': str(req_id)},
        headers=headers,
    )


def get_db():
    db = get_connection()
    try:
        yield db
    finally:
        db.close()


@app.on_event('startup')
async def warm_groq_catalogue():
    try:
        await asyncio.to_thread(terminal_manager.reconcile_and_reap)
    except Exception:
        logger.debug('Initial terminal session reconciliation skipped.', exc_info=True)
    if os.getenv('GROQ_API_KEY', '').strip():
        from LLM import get_router
        app.state.groq_warmup = asyncio.create_task(
            asyncio.to_thread(get_router().registry.eligible_models, allowed={'groq'})
        )


@app.on_event('shutdown')
async def close_shared_resources():
    from .database import close_pool
    from LLM.resources import shutdown

    warmup = getattr(app.state, 'groq_warmup', None)
    if warmup is not None:
        await asyncio.gather(warmup, return_exceptions=True)
        app.state.groq_warmup = None
    try:
        await asyncio.to_thread(terminal_manager.shutdown_all)
    except Exception:
        logger.debug('Terminal manager shutdown cleanup warning.', exc_info=True)
    close_pool()
    shutdown()


@app.on_event('startup')
def recover_interrupted_builds():
    validate_security_configuration()
    # A Render deploy briefly overlaps the old instance, which still holds pooled
    # database connections. Retry instead of exiting (status 3) on the first
    # transient pool/connection failure.
    import time as _time
    deadline = _time.monotonic() + float(os.getenv('BRIEFMIND_DB_STARTUP_WAIT', '90'))
    delay = 1.0
    while True:
        try:
            init_db()
            break
        except Exception as exc:
            if _time.monotonic() + delay > deadline:
                raise
            logger.warning('Database not ready during startup (%s); retrying in %.0fs.', type(exc).__name__, delay)
            _time.sleep(delay)
            delay = min(delay * 2, 10.0)
    db = get_connection()
    try:
        recovered = recover_interrupted_build_tasks(db)
        if recovered:
            logger.warning('Marked %s interrupted build task(s) as failed.', recovered)
    finally:
        db.close()


def _now_iso() -> str:
    return now_iso()


def _raise_ai_http_error(exc: AIServiceError):
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _set_ai_model_header(
    response: Optional[Response],
    model_used: str,
    fallback_from: str = '',
) -> None:
    if response is not None and model_used:
        response.headers['X-BriefMind-Model'] = model_used
    if response is not None and fallback_from:
        response.headers['X-BriefMind-Fallback'] = fallback_from


def _agent_inference_task(payload: CodeAgentRequest) -> str:
    if payload.task == 'debugging' or re.search(
        r'\b(debug|bug|broken|crash|exception|error|not working)\b',
        payload.message,
        flags=re.IGNORECASE,
    ):
        return 'debugging'
    return 'coding'


def _raise_code_agent_http_error(exc: CodeAgentError):
    detail = str(exc)
    if 'not configured' in detail or 'SDK is missing' in detail:
        status_code = 503
    elif 'Invalid' in detail or 'must be between' in detail or 'limited to' in detail:
        status_code = 400
    else:
        status_code = 502
    raise HTTPException(status_code=status_code, detail=detail) from exc


def _authorize_agent_build_access(
    build_id: str,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
    db: sqlite3.Connection = Depends(get_db),
) -> None:
    if user is None:
        return
    try:
        record = get_agent_build(db, build_id)
        if not record:
            raise HTTPException(status_code=404, detail='Code builder session not found')
        if user.role != 'admin' and not agent_build_access_allowed(db, record, user.id):
            raise HTTPException(status_code=403, detail='You do not have access to this build.')
    finally:
        release_read(db)


def _normalize_user(user: Any) -> Optional[UserProfile]:
    return user if isinstance(user, UserProfile) else None


def _preview_cookie_name(build_id: str) -> str:
    digest = hashlib.sha256(build_id.encode('utf-8')).hexdigest()[:16]
    return f'briefmind_preview_{digest}'


def _authorize_preview_access(
    build_id: str,
    request: Request,
    user: Optional[UserProfile] = Depends(get_optional_user),
    db: sqlite3.Connection = Depends(get_db),
) -> None:
    user = _normalize_user(user)
    try:
        if user:
            record = get_agent_build(db, build_id)
            if not record:
                raise HTTPException(status_code=404, detail='Code builder session not found')
            if user.role != 'admin' and not agent_build_access_allowed(db, record, user.id):
                raise HTTPException(status_code=403, detail='You do not have access to this build.')
            return
        if os.getenv('AUTH_REQUIRED', 'false').strip().lower() not in ('1', 'true', 'yes'):
            return

        token = request.cookies.get(_preview_cookie_name(build_id))
        if not token:
            raise HTTPException(status_code=401, detail='Preview access is required.')
        try:
            payload = decode_preview_token(token, build_id)
        except jwt.PyJWTError as exc:
            raise HTTPException(status_code=401, detail='Preview access has expired or is invalid.') from exc

        user_id = payload.get('sub')
        if not isinstance(user_id, str):
            raise HTTPException(status_code=401, detail='Preview access is invalid.')
        active_user = db.execute('SELECT id FROM users WHERE id = ?', (user_id,)).fetchone()
        record = get_agent_build(db, build_id)
        if not active_user or not record:
            raise HTTPException(status_code=401, detail='Preview access is invalid.')
        if not agent_build_access_allowed(db, record, user_id):
            raise HTTPException(status_code=403, detail='You do not have access to this build.')
    finally:
        release_read(db)


def _authorize_linked_project_access(
    db: sqlite3.Connection,
    project_id: str,
    user: Optional[UserProfile],
) -> None:
    if user is None or user.role == 'admin':
        return
    membership = db.execute(
        'SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?',
        (project_id, user.id),
    ).fetchone()
    if membership is None:
        raise HTTPException(status_code=403, detail='You do not have access to this project.')


def _authorize_project_access(
    project_id: str,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
    db: sqlite3.Connection = Depends(get_db),
) -> None:
    user = _normalize_user(user)
    if user is not None:
        try:
            _authorize_linked_project_access(db, project_id, user)
        finally:
            release_read(db)


def _authorize_task_access(
    task: dict[str, Any],
    user: Optional[UserProfile],
    db: sqlite3.Connection,
) -> None:
    if user is None or user.role == 'admin':
        return
    if task.get('created_by') == user.email:
        return
    project_id = task.get('project_id')
    if project_id:
        membership = db.execute(
            'SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?',
            (project_id, user.id),
        ).fetchone()
        if membership:
            return
    build_id = task.get('build_id')
    build = get_agent_build(db, build_id) if build_id else None
    if build and agent_build_access_allowed(db, build, user.id):
        return
    raise HTTPException(status_code=404, detail='Agent task not found')


def _authorize_pipeline_job_access(
    job_id: str,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
    db: sqlite3.Connection = Depends(get_db),
) -> None:
    user = _normalize_user(user)
    if user is None:
        return
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail='Pipeline job not found')
    try:
        _authorize_linked_project_access(db, job.project_id, user)
    finally:
        release_read(db)


def _persist_agent_build(
    db: sqlite3.Connection,
    *,
    build_id: str,
    linked_project_id: Optional[str],
    user_message: str,
    result: dict,
    fallback_title: Optional[str] = None,
    created_by: Optional[str] = None,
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
        existing.created_by = existing.created_by or created_by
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
        created_by=created_by,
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
    # Fast process liveness probe: never opens a DB connection.
    # The router reads cached catalogue data only. Keep the health snapshot
    # current after warmup, credential rotation or an inference rejection.
    try:
        cached_ai = get_ai_runtime_status()
    except Exception:
        cached_ai = {'status': 'initializing'}
    return {
        'status': 'ok',
        'check': 'liveness',
        'service': 'briefmind-backend',
        'ai': cached_ai,
        'mcp_servers': list(mcp_server_registry().keys()),
    }


@app.get('/api/health/live')
def health_liveness():
    """Dedicated process liveness endpoint — never waits on external databases or providers."""
    return {
        'status': 'ok',
        'check': 'liveness',
        'service': 'briefmind-backend',
    }


@app.get('/api/health/ready')
def health_readiness():
    """Dedicated database & runtime readiness endpoint — verifies live DB connectivity via SELECT 1."""
    try:
        db_status = check_database_readiness()
    except Exception as exc:
        logger.warning('Readiness check failed: %s', type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={
                'status': 'not_ready',
                'check': 'readiness',
                'service': 'briefmind-backend',
                'database': {
                    'status': 'error',
                    'error_type': type(exc).__name__,
                    'detail': str(exc) if isinstance(exc, RuntimeError) else 'Database connectivity check failed.',
                },
            },
        )
    return {
        'status': 'ready',
        'check': 'readiness',
        'service': 'briefmind-backend',
        'database': db_status,
    }


@app.get('/api/system/capabilities')
def api_system_capabilities():
    cap = get_capabilities()
    cap['runtime_isolation'] = runtime_isolation_status()
    return cap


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


@app.get('/api/projects/{project_id}/suggested-actions', dependencies=[Depends(_authorize_project_access)])
def api_project_suggested_actions(
    project_id: str,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project not found')
    return {'project_id': project_id, 'actions': suggest_project_actions(project)}


@app.get('/api/projects/{project_id}/intelligence', dependencies=[Depends(_authorize_project_access)])
def api_project_intelligence(
    project_id: str,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project not found')
    return analyze_project_intelligence(project, db=db)


@app.post(
    '/api/projects/{project_id}/requirements/{req_id}/review',
    dependencies=[Depends(_authorize_project_access)],
)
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
        allow_human_approval=True,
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
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    if project_id:
        _authorize_linked_project_access(db, project_id, _normalize_user(user))
    return {
        'query': q,
        'project_id': project_id,
        'results': search_projects_knowledge(db, q, project_id=project_id, top_k=10),
    }


@app.get('/api/agent/builds', response_model=List[AgentBuildRecord])
def api_list_agent_builds(
    linked_project_id: Optional[str] = None,
    db: sqlite3.Connection = Depends(get_db),
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    user = _normalize_user(user)
    builds = list_agent_builds(db, linked_project_id=linked_project_id)
    if user is None:
        return builds
    if user.role == 'admin':
        return builds
    return [
        build for build in builds
        if agent_build_access_allowed(db, build, user.id)
    ]


@app.post('/api/agent/builds/init', response_model=AgentBuildRecord)
def api_init_agent_build(
    payload: InitBuildWorkspaceRequest,
    db: sqlite3.Connection = Depends(get_db),
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    user = _normalize_user(user)
    linked_id = (payload.linked_project_id or '').strip() or None
    if linked_id:
        _authorize_linked_project_access(db, linked_id, user)
        existing = [
            record
            for record in list_agent_builds(db, linked_project_id=linked_id)
            if user is None or user.role == 'admin' or agent_build_access_allowed(db, record, user.id)
        ]
        if existing:
            rec = existing[0]
            rec.files = AgentWorkspace(rec.id, persist=True).list_files()
            return rec
    build_id = new_project_id()
    ws = AgentWorkspace(build_id, linked_project_id=linked_id, persist=True)
    linked_proj = get_project(db, linked_id) if linked_id else None
    title = (payload.title or '').strip() or (
        f'{linked_proj.title} — Workspace' if linked_proj else f'Workspace {build_id[-6:]}'
    )
    ts = _now_iso()
    record = AgentBuildRecord(
        id=build_id,
        linked_project_id=linked_id,
        created_by=user.id if user else None,
        title=title,
        files=ws.list_files(),
        messages=[],
        tool_trace=[],
        model_used='',
        created_at=ts,
        updated_at=ts,
    )
    return save_agent_build(db, record)


@app.get(
    '/api/agent/builds/{build_id}',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_get_agent_build(build_id: str, db: sqlite3.Connection = Depends(get_db)):
    record = get_agent_build(db, build_id)
    if not record:
        raise HTTPException(status_code=404, detail='Code builder session not found')
    folders: list[str] = []
    try:
        ws = AgentWorkspace(build_id, persist=True)
        record.files = ws.list_files()
        folders = ws.list_folders()
    except CodeAgentError:
        pass
    data = record.model_dump()
    data['folders'] = folders
    return data


@app.delete(
    '/api/agent/builds/{build_id}',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_delete_agent_build(build_id: str, db: sqlite3.Connection = Depends(get_db)):
    live_preview_manager.stop(build_id)
    supervisor.stop(build_id)
    try:
        deleted_files = delete_project_workspace(build_id)
    except CodeAgentError as exc:
        _raise_code_agent_http_error(exc)
    deleted_record = delete_agent_build(db, build_id)
    if not deleted_record and not deleted_files:
        raise HTTPException(status_code=404, detail='Code builder session not found')
    return {'deleted': True, 'id': build_id}


@app.get(
    '/api/agent/builds/{build_id}/files/{file_path:path}',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_read_generated_file(build_id: str, file_path: str):
    try:
        result = AgentWorkspace(build_id, persist=True).read_file(file_path)
    except CodeAgentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if 'error' in result:
        raise HTTPException(status_code=404, detail=result['error'])
    return result


@app.put(
    '/api/agent/builds/{build_id}/files/{file_path:path}',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_write_generated_file(
    build_id: str,
    file_path: str,
    payload: UpdateGeneratedFileRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        workspace = AgentWorkspace(build_id, persist=True)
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


class CreateFolderRequest(BaseModel):
    path: str


class RenamePathRequest(BaseModel):
    old_path: str
    new_path: str


@app.post(
    '/api/agent/builds/{build_id}/folders',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_create_generated_folder(
    build_id: str,
    payload: CreateFolderRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        workspace = AgentWorkspace(build_id, persist=True)
        result = workspace.create_folder(payload.path)
    except CodeAgentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if 'error' in result:
        raise HTTPException(status_code=400, detail=result['error'])
    return {**result, 'files': workspace.list_files(), 'folders': workspace.list_folders()}


@app.post(
    '/api/agent/builds/{build_id}/rename',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_rename_generated_path(
    build_id: str,
    payload: RenamePathRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        workspace = AgentWorkspace(build_id, persist=True)
        result = workspace.rename_path(payload.old_path, payload.new_path)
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


@app.delete(
    '/api/agent/builds/{build_id}/files/{file_path:path}',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_delete_generated_file(
    build_id: str,
    file_path: str,
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        workspace = AgentWorkspace(build_id, persist=True)
        result = workspace.delete_file(file_path)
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
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    user = _normalize_user(user)
    linked_project = None
    existing_build = get_agent_build(db, payload.project_id) if payload.project_id else None
    if (
        existing_build
        and user
        and user.role != 'admin'
        and not agent_build_access_allowed(db, existing_build, user.id)
    ):
        raise HTTPException(status_code=403, detail='You do not have access to this build.')
    effective_linked_id = payload.linked_project_id or (
        existing_build.linked_project_id if existing_build else None
    )
    if effective_linked_id:
        _authorize_linked_project_access(db, effective_linked_id, user)
        linked_project = get_project(db, effective_linked_id)
        if not linked_project:
            raise HTTPException(status_code=404, detail='Linked BriefMind project not found')

    release_read(db)
    try:
        agent_kwargs: dict[str, Any] = {
            'message': payload.message,
            'project_id': payload.project_id,
            'history': [message.model_dump() for message in payload.history],
            'linked_project_id': effective_linked_id,
            'task': _agent_inference_task(payload),
        }
        if payload.preferred_model and payload.preferred_model.strip().lower() != 'auto':
            agent_kwargs['preferred_model'] = payload.preferred_model.strip()
        result = await answer_with_agent_async(**agent_kwargs)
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
        created_by=user.id if user else None,
    )
    return {
        **result,
        'build': build_record.model_dump(),
    }


@app.get('/api/agent/projects/{project_id}/download')
def api_download_agent_project(
    project_id: str,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
    db: sqlite3.Connection = Depends(get_db),
):
    user = _normalize_user(user)
    if user:
        record = get_agent_build(db, project_id)
        if not record:
            raise HTTPException(status_code=404, detail='Code builder session not found')
        if user.role != 'admin' and not agent_build_access_allowed(db, record, user.id):
            raise HTTPException(status_code=403, detail='You do not have access to this build.')
    release_read(db)
    try:
        archive, filename = create_project_zip(project_id)
    except CodeAgentError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return StreamingResponse(
        BytesIO(archive),
        media_type='application/zip',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


class SelectWorkspaceLaunchPlanRequest(BaseModel):
    candidate_id: str
    revision_hash: Optional[str] = None


class CreateTerminalSessionRequest(BaseModel):
    session_id: Optional[str] = None
    cols: int = 120
    rows: int = 28
    force_new: bool = False


class CleanupTerminalSessionsRequest(BaseModel):
    close_detached: bool = False


def _resolve_terminal_owner(user: Optional[UserProfile], request: Optional[Request] = None) -> str:
    norm = _normalize_user(user)
    if norm is not None:
        return norm.id
    client_id = request.headers.get('x-briefmind-client-id') if request is not None else None
    return resolve_local_owner_id(None, client_id)


class LivePreviewStartRequest(BaseModel):
    candidate_id: Optional[str] = None
    prefer_private_browser: Optional[bool] = None
    force_restart: bool = False
    auto_repair: bool = True


@app.get(
    '/api/agent/builds/{build_id}/workspace/plan',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_get_workspace_launch_plan(build_id: str):
    return inspect_build_workspace_plan(build_id).to_dict()


@app.post(
    '/api/agent/builds/{build_id}/workspace/plan',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_select_workspace_launch_plan(
    build_id: str,
    payload: SelectWorkspaceLaunchPlanRequest,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    plan = inspect_build_workspace_plan(build_id)
    if payload.revision_hash and payload.revision_hash != plan.revision_hash:
        raise HTTPException(
            status_code=409,
            detail='Workspace files changed since the launch plan was loaded. Refresh and select again.',
        )
    match = next((c for c in plan.candidates if c.id == payload.candidate_id), None)
    if match is None:
        raise HTTPException(status_code=400, detail=f'Unknown launch candidate "{payload.candidate_id}".')
    actor = _normalize_user(user).id if _normalize_user(user) else 'local-dev'
    save_persisted_launch_choice(
        build_id,
        candidate_id=match.id,
        revision_hash=plan.revision_hash,
        updated_by=actor,
    )
    return inspect_build_workspace_plan(build_id).to_dict()


@app.get(
    '/api/agent/builds/{build_id}/process',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_build_process_status(build_id: str):
    live_sess = live_preview_manager.get(build_id)
    if live_sess is not None:
        live_st = live_sess.to_status_dict()
        return {
            **supervisor.status(build_id),
            **live_st,
            'port': live_st.get('frontend_port') or live_st.get('backend_port'),
        }
    return {
        **supervisor.status(build_id),
        'stage': 'awaiting_execution',
        'stage_label': 'Awaiting execution',
        'ready': False,
        'runtime_provider': None,
        'runtime_label': 'Not initialized',
        'port': None,
    }


def _preview_start_failure(build_id: str, exc: Exception) -> HTTPException:
    """Turn unexpected sandbox/SDK/database errors into an actionable 503 instead of a bare 500."""
    logger.warning('Preview start failed for %s: %s', build_id, type(exc).__name__, exc_info=True)
    name = type(exc).__name__
    if 'PoolTimeout' in name or 'OperationalError' in name:
        detail = 'Database is temporarily busy. Please retry the preview in a few seconds.'
    elif 'Timeout' in name:
        detail = 'The isolated sandbox did not respond in time. Please retry the preview.'
    elif 'Auth' in name or 'Unauthorized' in name:
        detail = 'Sandbox provider rejected the credentials. Check E2B_API_KEY on the server.'
    else:
        detail = f'Preview could not start ({name}). Workspace files are preserved; please retry.'
    return HTTPException(status_code=503, detail=detail)


@app.post(
    '/api/agent/builds/{build_id}/process/start',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_build_process_start(
    build_id: str,
    request: Request,
    payload: Optional[LivePreviewStartRequest] = None,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    owner = _resolve_terminal_owner(user, request)
    try:
        return live_preview_manager.start(
            build_id,
            owner_id=owner,
            candidate_id=payload.candidate_id if payload else None,
            prefer_private_browser=payload.prefer_private_browser if payload else None,
            force_restart=bool(payload.force_restart) if payload else False,
            auto_repair=bool(payload.auto_repair) if payload else True,
        )
    except CodeAgentError as exc:
        _raise_code_agent_http_error(exc)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise _preview_start_failure(build_id, exc) from exc


@app.post(
    '/api/agent/builds/{build_id}/process/stop',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_build_process_stop(build_id: str):
    live_st = live_preview_manager.stop(build_id)
    sup_st = supervisor.stop(build_id)
    return {**sup_st, **live_st}


@app.post(
    '/api/agent/builds/{build_id}/process/restart',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_build_process_restart(
    build_id: str,
    request: Request,
    payload: Optional[LivePreviewStartRequest] = None,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    owner = _resolve_terminal_owner(user, request)
    try:
        return live_preview_manager.start(
            build_id,
            owner_id=owner,
            candidate_id=payload.candidate_id if payload else None,
            prefer_private_browser=payload.prefer_private_browser if payload else None,
            force_restart=True,
            auto_repair=bool(payload.auto_repair) if payload else True,
        )
    except CodeAgentError as exc:
        _raise_code_agent_http_error(exc)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise _preview_start_failure(build_id, exc) from exc


@app.get(
    '/api/agent/builds/{build_id}/preview/live/status',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_live_preview_status(build_id: str):
    return {
        **live_preview_manager.status(build_id),
        'plan': inspect_build_workspace_plan(build_id).to_dict(),
    }


@app.post(
    '/api/agent/builds/{build_id}/preview/live/start',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_live_preview_start(
    build_id: str,
    request: Request,
    payload: Optional[LivePreviewStartRequest] = None,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    owner = _resolve_terminal_owner(user, request)
    try:
        return live_preview_manager.start(
            build_id,
            owner_id=owner,
            candidate_id=payload.candidate_id if payload else None,
            prefer_private_browser=payload.prefer_private_browser if payload else None,
            force_restart=bool(payload.force_restart) if payload else False,
            auto_repair=bool(payload.auto_repair) if payload else True,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise _preview_start_failure(build_id, exc) from exc


@app.post(
    '/api/agent/builds/{build_id}/preview/live/stop',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_live_preview_stop(build_id: str):
    return live_preview_manager.stop(build_id)


@app.websocket('/api/agent/builds/{build_id}/preview/viewer')
async def api_build_preview_viewer_ws(websocket: WebSocket, build_id: str):
    await handle_preview_viewer_websocket(websocket, build_id)


@app.post('/api/agent/builds/{build_id}/preview/access')
def api_issue_build_preview_access(
    build_id: str,
    response: Response,
    db: sqlite3.Connection = Depends(get_db),
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    if starters.browser_enabled() and _normalize_user(user):
        _authorize_agent_build_access(build_id, user, db)
        record = get_agent_build(db, build_id)
        if record and record.linked_project_id and record.model_used.startswith('local:starter-'):
            project = get_project(db, record.linked_project_id)
            if project:
                doc = starters.browser_document(
                    project, record.model_used, AgentWorkspace(build_id, persist=True))
                if doc:
                    response.headers['Cache-Control'] = 'private, no-store'
                    return {'browser_document': doc}
                raise HTTPException(409, 'Starter changed. A separate runtime is needed for custom code.')
    preview_status = runtime_isolation_status()
    if not preview_status['preview_available']:
        raise HTTPException(
            status_code=503,
            detail=preview_status.get('preview_public_block_reason')
            or 'Preview runtime is unavailable.',
        )
    user = _normalize_user(user)
    if user is None:
        return {'expires_in': 0}
    record = get_agent_build(db, build_id)
    if not record:
        raise HTTPException(status_code=404, detail='Code builder session not found')
    if not agent_build_access_allowed(db, record, user.id):
        raise HTTPException(status_code=403, detail='You do not have access to this build.')

    ttl_seconds = 300
    response.set_cookie(
        key=_preview_cookie_name(build_id),
        value=create_preview_token(user_id=user.id, build_id=build_id, ttl_seconds=ttl_seconds),
        max_age=ttl_seconds,
        httponly=True,
        secure=os.getenv('AUTH_REQUIRED', 'false').strip().lower() in ('1', 'true', 'yes'),
        samesite='none' if os.getenv('AUTH_REQUIRED', 'false').strip().lower() in ('1', 'true', 'yes') else 'lax',
        path=f'/api/agent/builds/{quote(build_id, safe="")}/',
    )
    return {'expires_in': ttl_seconds}


@app.api_route(
    '/api/agent/builds/{build_id}/preview-port/{port}',
    methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'],
    dependencies=[Depends(_authorize_preview_access)],
)
@app.api_route(
    '/api/agent/builds/{build_id}/preview-port/{port}/{subpath:path}',
    methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'],
    dependencies=[Depends(_authorize_preview_access)],
)
async def api_build_preview_port_proxy(
    build_id: str,
    port: int,
    request: Request,
    subpath: str = '',
    user: Optional[UserProfile] = Depends(get_optional_user),
):
    """Authenticated proxy to a specific port inside this build's isolated runtime (supports multi-preview & pasted localhost:<port> URLs)."""
    preview_status = runtime_isolation_status()
    if not preview_status['preview_available']:
        raise HTTPException(
            status_code=503,
            detail=preview_status.get('preview_public_block_reason')
            or 'Preview runtime is unavailable.',
        )
    if port < 1024 or port > 65535:
        raise HTTPException(status_code=400, detail='Preview port must be between 1024 and 65535.')

    norm_user = _normalize_user(user)
    owner_id = norm_user.id if norm_user else 'local-dev'
    target_base: Optional[str] = None
    proxy_headers: dict[str, str] = {}

    rt = terminal_manager.get_shared_runtime(build_id, owner_id)
    if rt is None and owner_id == 'local-dev':
        any_rts = terminal_manager.get_any_runtime_for_build(build_id)
        rt = any_rts[0] if any_rts else None

    if rt is not None and rt.runtime_kind == 'e2b' and rt.sandbox is not None:
        remote_host = rt.sandbox.get_host(port)
        target_base = f'https://{remote_host}'
        token = getattr(rt.sandbox, 'traffic_access_token', None)
        if token:
            proxy_headers['e2b-traffic-access-token'] = token
    else:
        sess = live_preview_manager.get(build_id)
        if sess is not None and sess.running and sess.mode in ('local_fullstack', 'local_single'):
            allowed_ports = {p for p in (sess.frontend_port, sess.backend_port) if p}
            if port in allowed_ports:
                target_base = f'http://127.0.0.1:{port}'

    if target_base is None:
        raise HTTPException(
            status_code=503,
            detail=f'No active isolated runtime found for port {port}. Start Preview or run your server in the terminal first.',
        )

    query = f'?{request.url.query}' if request.url.query else ''
    target_url = f'{target_base}/{subpath}{query}'
    for safe_hdr in ('accept', 'content-type'):
        hdr_val = request.headers.get(safe_hdr)
        if hdr_val:
            proxy_headers[safe_hdr] = hdr_val
    body_bytes = await request.body() if request.method not in ('GET', 'HEAD', 'OPTIONS') else None
    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=20.0) as client:
            upstream = await client.request(
                request.method,
                target_url,
                headers=proxy_headers,
                content=body_bytes if body_bytes else None,
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f'Preview port {port} proxy error: {exc}') from exc

    excluded = {'content-encoding', 'content-length', 'transfer-encoding', 'connection', 'x-frame-options'}
    headers = {k: v for k, v in upstream.headers.items() if k.lower() not in excluded}
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=headers,
        media_type=upstream.headers.get('content-type'),
    )


@app.api_route(
    '/api/agent/builds/{build_id}/preview',
    methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'],
    dependencies=[Depends(_authorize_preview_access)],
)
@app.api_route(
    '/api/agent/builds/{build_id}/preview/{subpath:path}',
    methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'],
    dependencies=[Depends(_authorize_preview_access)],
)
async def api_build_preview_proxy(build_id: str, request: Request, subpath: str = ''):
    preview_status = runtime_isolation_status()
    if not preview_status['preview_available']:
        raise HTTPException(
            status_code=503,
            detail=preview_status.get('preview_public_block_reason')
            or 'Preview runtime is unavailable.',
        )
    target, live_headers = live_preview_manager.get_proxy_target_and_headers(build_id)
    if target is not None:
        proxy_headers = dict(live_headers)
    else:
        target = supervisor.get_preview_target(build_id)
        proxy_headers = dict(supervisor.get_preview_headers(build_id))
    if target is None:
        raise HTTPException(
            status_code=503,
            detail='Preview server is not running for this build. Start it first.',
        )
    query = f'?{request.url.query}' if request.url.query else ''
    target_url = f'{target}/{subpath}{query}'
    # Forward ONLY safe content negotiation headers; NEVER forward BriefMind cookies or Authorization!
    for safe_hdr in ('accept', 'content-type'):
        hdr_val = request.headers.get(safe_hdr)
        if hdr_val:
            proxy_headers[safe_hdr] = hdr_val
    body_bytes = await request.body() if request.method not in ('GET', 'HEAD', 'OPTIONS') else None
    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=20.0) as client:
            upstream = await client.request(
                request.method,
                target_url,
                headers=proxy_headers,
                content=body_bytes if body_bytes else None,
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f'Preview proxy error: {exc}') from exc

    excluded = {'content-encoding', 'content-length', 'transfer-encoding', 'connection', 'x-frame-options'}
    headers = {
        k: v for k, v in upstream.headers.items() if k.lower() not in excluded
    }
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=headers,
        media_type=upstream.headers.get('content-type'),
    )


@app.post(
    '/api/agent/builds/{build_id}/terminal/access',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_issue_terminal_access(
    build_id: str,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
    authorization: Optional[str] = Header(default=None),
    db: sqlite3.Connection = Depends(get_db),
):
    user = _normalize_user(user)
    if user is None:
        return {'ticket': None, 'expires_in': 0}
    if not authorization or not authorization.lower().startswith('bearer '):
        raise HTTPException(status_code=401, detail='Authentication required.')
    try:
        access_payload = decode_token(
            authorization.split(' ', 1)[1].strip(),
            expected_type='access',
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail='Invalid or expired access token.') from exc
    session_id = access_payload.get('sid')
    if not isinstance(session_id, str):
        raise HTTPException(status_code=401, detail='Invalid or expired access token.')

    ticket_id = uuid.uuid4().hex
    ticket, expires_at = create_terminal_token(
        user_id=user.id,
        build_id=build_id,
        session_id=session_id,
        ticket_id=ticket_id,
    )
    created_at = _now_iso()
    db.execute(
        """
        INSERT INTO terminal_tickets
            (id, user_id, build_id, session_id, expires_at, used_at, created_at)
        VALUES (?, ?, ?, ?, ?, NULL, ?)
        """,
        (ticket_id, user.id, build_id, session_id, expires_at, created_at),
    )
    db.commit()
    return {'ticket': ticket, 'expires_in': 45}


@app.get('/api/terminal/sessions')
def api_list_all_user_terminal_sessions(
    request: Request,
    build_id: Optional[str] = None,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    owner = _resolve_terminal_owner(user, request)
    return terminal_manager.list_owner_sessions(owner, build_id=build_id)


@app.post('/api/terminal/sessions/cleanup')
def api_cleanup_user_terminal_sessions(
    request: Request,
    payload: Optional[CleanupTerminalSessionsRequest] = None,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    owner = _resolve_terminal_owner(user, request)
    reaped = terminal_manager.reconcile_and_reap(
        owner_id=owner,
        close_detached=bool(payload.close_detached) if payload else False,
        check_e2b=True,
    )
    summary = terminal_manager.list_owner_sessions(owner)
    summary['cleanup'] = reaped
    return summary


@app.delete('/api/terminal/sessions/{session_id}')
def api_kill_user_terminal_session(
    session_id: str,
    request: Request,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    owner = _resolve_terminal_owner(user, request)
    killed = terminal_manager.kill_session_by_owner(session_id, owner)
    if not killed:
        raise HTTPException(status_code=404, detail='Terminal session not found.')
    summary = terminal_manager.list_owner_sessions(owner)
    return {'deleted': True, 'session_id': session_id, **summary}


@app.get(
    '/api/agent/builds/{build_id}/terminal/sessions',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_list_terminal_sessions(
    build_id: str,
    request: Request,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    owner = _resolve_terminal_owner(user, request)
    return terminal_manager.list_owner_sessions(owner, build_id=build_id)


@app.post(
    '/api/agent/builds/{build_id}/terminal/sessions',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_create_terminal_session(
    build_id: str,
    request: Request,
    payload: Optional[CreateTerminalSessionRequest] = None,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    owner = _resolve_terminal_owner(user, request)
    ws = AgentWorkspace(build_id, persist=True)
    try:
        session, reattached, expired_notice = terminal_manager.create_or_reattach(
            build_id=build_id,
            owner_id=owner,
            workspace=ws,
            requested_session_id=payload.session_id if payload else None,
            cols=payload.cols if payload else 120,
            rows=payload.rows if payload else 28,
            force_new=bool(payload.force_new) if payload else False,
        )
    except TerminalRuntimeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except TerminalQuotaExceededError as exc:
        detail: Any = {'message': str(exc), **(exc.meta or {})} if exc.meta else str(exc)
        raise HTTPException(status_code=429, detail=detail) from exc
    return {
        'session': session.to_dict(),
        'reattached': reattached,
        'expired_notice': expired_notice,
    }


@app.post(
    '/api/agent/builds/{build_id}/terminal/sync',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_sync_terminal_workspace(
    build_id: str,
    request: Request,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    owner = _resolve_terminal_owner(user, request)
    return terminal_manager.sync_build_workspace(build_id, owner, direction='both')


@app.delete(
    '/api/agent/builds/{build_id}/terminal/sessions/{session_id}',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_kill_terminal_session(
    build_id: str,
    session_id: str,
    request: Request,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    owner = _resolve_terminal_owner(user, request)
    killed = terminal_manager.kill_session(session_id, build_id, owner)
    if not killed:
        raise HTTPException(status_code=404, detail='Terminal session not found.')
    return {'deleted': True, 'session_id': session_id}


@app.websocket('/api/agent/builds/{build_id}/terminal')
async def api_build_terminal_ws(websocket: WebSocket, build_id: str):
    protocol = (websocket.query_params.get('protocol') or '').strip().lower()
    session_id = (websocket.query_params.get('session_id') or '').strip()
    if os.getenv('ENVIRONMENT', '').strip().lower() == 'production' or protocol in ('v2', '2', 'json') or session_id:
        await handle_terminal_websocket(websocket, build_id)
        return
    await run_terminal_websocket(websocket, build_id)


@app.get(
    '/api/agent/builds/{build_id}/changes',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_build_changes(build_id: str, db: sqlite3.Connection = Depends(get_db)):
    try:
        return compute_workspace_changes(db, build_id)
    except CodeAgentError as exc:
        _raise_code_agent_http_error(exc)


@app.post(
    '/api/agent/builds/{build_id}/snapshot',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_build_snapshot(
    build_id: str,
    label: str = 'checkpoint',
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        return capture_workspace_snapshot(db, build_id, label=label)
    except CodeAgentError as exc:
        _raise_code_agent_http_error(exc)


@app.post(
    '/api/agent/builds/{build_id}/revert',
    dependencies=[Depends(_authorize_agent_build_access)],
)
def api_build_revert(
    build_id: str,
    payload: RevertWorkspaceFileRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        return revert_workspace_file(db, build_id, payload.path)
    except (CodeAgentError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _file_updates(build_id, known):
    db = get_connection()
    try:
        rows = db.execute(
            'SELECT file_path, updated_at FROM workspace_files WHERE build_id = ? ORDER BY updated_at, file_path',
            (build_id,),
        ).fetchall()
        versions = {}
        updates = []
        for row in rows:
            path = row['file_path']
            if AgentWorkspace.visible_file(PurePosixPath(path)):
                versions[path] = row['updated_at']
        changed = [path for path, stamp in versions.items() if known.get(path) != stamp]
        contents = {}
        for start in range(0, len(changed), 200):
            paths = changed[start:start + 200]
            placeholders = ','.join('?' for _ in paths)
            records = db.execute(
                'SELECT file_path, content_base64, updated_at FROM workspace_files '
                f'WHERE build_id = ? AND file_path IN ({placeholders})',
                (build_id, *paths),
            ).fetchall()
            contents.update((record['file_path'], record) for record in records)
        for path in changed:
            stored = contents.get(path)
            if stored is None:
                del versions[path]
                continue
            versions[path] = stored['updated_at']
            try:
                content = base64.b64decode(stored['content_base64']).decode('utf-8')
            except UnicodeDecodeError:
                content = None
            updates.append({'path': path, 'content': content})
        return versions, updates
    finally:
        db.close()


@app.get('/api/agent/builds/{build_id}/file-updates', dependencies=[Depends(_authorize_agent_build_access)])
async def api_file_updates(build_id: str, request: Request):
    async def events():
        known = {}
        first = True
        ticks = 0
        with subscribe(build_id) as changed:
            while not await request.is_disconnected():
                changed.clear()
                versions, updates = await asyncio.to_thread(_file_updates, build_id, known)
                if first or versions != known:
                    yield json.dumps({'files': list(versions), 'updates': updates}) + '\n'
                elif ticks % 15 == 0:
                    yield '\n'
                known = versions
                first = False
                ticks += 1
                try:
                    await asyncio.wait_for(changed.wait(), timeout=1.0)
                except TimeoutError:
                    pass

    return StreamingResponse(events(), media_type='application/x-ndjson',
                             headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})


@app.get('/api/tasks')
def api_list_tasks(
    project_id: Optional[str] = None,
    db: sqlite3.Connection = Depends(get_db),
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    user = _normalize_user(user)
    tasks = list_agent_tasks(db, project_id=project_id)
    if user and user.role != 'admin':
        visible = []
        for task in tasks:
            try:
                _authorize_task_access(task, user, db)
            except HTTPException:
                continue
            visible.append(task)
        tasks = visible
    return {'tasks': tasks}


@app.post('/api/tasks')
def api_create_task(
    payload: CreateAgentTaskRequest,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
    db: sqlite3.Connection = Depends(get_db),
):
    user = _normalize_user(user)
    if payload.project_id:
        _authorize_linked_project_access(db, payload.project_id, user)
    if payload.build_id:
        build = get_agent_build(db, payload.build_id)
        if not build:
            raise HTTPException(status_code=404, detail='Code builder session not found')
        if user and not agent_build_access_allowed(db, build, user.id):
            raise HTTPException(status_code=404, detail='Code builder session not found')
    task = create_agent_task(
        db,
        project_id=payload.project_id,
        build_id=payload.build_id,
        title=payload.title,
        mode=payload.mode,
        model_preference=payload.model_preference,
        prompt=payload.prompt,
        created_by=user.email if user else 'workspace-user',
    )
    if payload.mode == 'planning' and payload.project_id:
        project = get_project(db, payload.project_id)
        if project:
            intel = analyze_project_intelligence(project, db=db)
            plan_content = {
                'objective': payload.prompt or project.original_prompt,
                'project_title': project.title,
                'domain': project.domain,
                'approved_requirements': [
                    {'code': r.code, 'category': r.category, 'statement': r.statement}
                    for r in project.requirements
                    if r.approved is True
                ],
                'pending_requirements': [
                    {'code': r.code, 'status': r.status, 'statement': r.statement}
                    for r in project.requirements
                    if r.approved is not True
                ],
                'readiness_gate': intel['validation_gate'],
                'dependency_order': intel['dependency_graph'].get('topological_order', []),
                'cycles': intel['dependency_graph'].get('cycles', []),
                'verification_plan': [
                    'Verify all human-approved requirements have mapped source files',
                    'Run frontend build and backend unit/API tests inside isolated sandbox',
                    'Verify runtime startup and browser acceptance checks',
                ],
            }
            art = save_artifact(
                db,
                project_id=project.id,
                task_id=task['id'],
                kind='implementation_plan',
                title=f'Implementation Plan — {project.title}',
                content=plan_content,
                created_by=user.email if user else 'workspace-user',
            )
            task = update_agent_task_status(
                db,
                task['id'],
                status='AWAITING_REVIEW',
                message='Implementation plan generated; awaiting human review before execution.',
                plan_artifact_id=art['id'],
            )
    return task


@app.get('/api/tasks/{task_id}')
def api_get_task(
    task_id: str,
    db: sqlite3.Connection = Depends(get_db),
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    task = get_agent_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Agent task not found')
    _authorize_task_access(task, _normalize_user(user), db)
    return task


@app.post('/api/tasks/{task_id}/approve')
def api_approve_task(
    task_id: str,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
    db: sqlite3.Connection = Depends(get_db),
):
    task = get_agent_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Agent task not found')
    user = _normalize_user(user)
    _authorize_task_access(task, user, db)
    reviewer = user.email if user else 'workspace-reviewer'
    return update_agent_task_status(
        db,
        task_id,
        status='QUEUED',
        message=f'Plan approved by {reviewer}; queued for execution.',
    )


@app.post('/api/tasks/{task_id}/cancel')
def api_cancel_task(
    task_id: str,
    db: sqlite3.Connection = Depends(get_db),
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    task = get_agent_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Agent task not found')
    _authorize_task_access(task, _normalize_user(user), db)
    updated = update_agent_task_status(
        db,
        task_id,
        status='CANCELLED',
        message='Task cancelled by user.',
    )
    if not updated:
        raise HTTPException(status_code=404, detail='Agent task not found')
    return updated


@app.get(
    '/api/projects/{project_id}/artifacts',
    dependencies=[Depends(_authorize_project_access)],
)
def api_list_project_artifacts(
    project_id: str,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project not found')
    return {'project_id': project_id, 'artifacts': list_artifacts(db, project_id)}


@app.get('/api/projects', response_model=List[ProjectSummary])
def api_list_projects(
    db: sqlite3.Connection = Depends(get_db),
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    user = _normalize_user(user)
    return list_projects(db, user_id=user.id if user and user.role != 'admin' else None)


class CreateEmptyProjectRequest(BaseModel):
    name: str


class DiscoverInProjectRequest(BaseModel):
    prompt: str
    preferred_model: Optional[str] = None
    agent_mode: Optional[str] = None


@app.post('/api/projects/empty', response_model=ProjectRecord)
def api_create_empty_project(
    payload: CreateEmptyProjectRequest,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    user = _normalize_user(user)
    name = (payload.name or '').strip()
    if not name:
        raise HTTPException(status_code=400, detail='Project name is required.')
    ts = _now_iso()
    idem_key = (request.headers.get('idempotency-key') or '').strip()[:120]
    if idem_key:
        owner_scope = user.id if user else 'anon'
        seed = hashlib.sha256(f'{owner_scope}:{idem_key}'.encode('utf-8')).hexdigest()
        project_id = f'proj-{seed[:8]}'
        build_id = f'build-{seed[8:20]}'
        existing = get_project(db, project_id)
        if existing is not None:
            return existing
    else:
        project_id = f'proj-{uuid.uuid4().hex[:8]}'
        build_id = f'build-{uuid.uuid4().hex[:12]}'

    record = ProjectRecord(
        id=project_id,
        title=name,
        domain='Workspace',
        stage='INTAKE',
        clarity_score=0,
        original_prompt='',
        pm_owner=user.email if user else '',
        discovery_summary='',
        requirements=[],
        questions=[],
        conflicts=[],
        sections=[],
        created_at=ts,
        updated_at=ts,
    )
    build_record = AgentBuildRecord(
        id=build_id,
        title=name,
        linked_project_id=project_id,
        created_by=user.id if user else None,
        files=[],
        messages=[],
        tool_trace=[],
        model_used='',
        created_at=ts,
        updated_at=ts,
    )
    # Single atomic transaction for project + membership + empty build (eliminates 2 extra DB
    # round-trips and prevents partial/duplicate writes when clients retry cold-start requests).
    db.execute(
        """
        INSERT INTO projects (id, title, domain, stage, payload_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO NOTHING
        """,
        (
            record.id,
            record.title,
            record.domain,
            record.stage,
            record.model_dump_json(),
            record.created_at,
            record.updated_at,
        ),
    )
    if user:
        db.execute(
            """
            INSERT INTO project_members (project_id, user_id, role, added_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(project_id, user_id) DO NOTHING
            """,
            (project_id, user.id, 'owner', ts),
        )
    build_payload = build_record.model_dump(mode='json')
    build_payload['created_by'] = build_record.created_by
    db.execute(
        """
        INSERT INTO agent_builds (id, linked_project_id, title, payload_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO NOTHING
        """,
        (
            build_record.id,
            build_record.linked_project_id,
            build_record.title,
            json.dumps(build_payload),
            build_record.created_at,
            build_record.updated_at,
        ),
    )
    db.commit()
    release_read(db)
    AgentWorkspace(build_id, linked_project_id=project_id, persist=False)
    return record


@app.post(
    '/api/projects/{project_id}/discover',
    response_model=ProjectRecord,
    dependencies=[Depends(_authorize_project_access)],
)
def api_discover_in_project(
    project_id: str,
    payload: DiscoverInProjectRequest,
    response: Response = None,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project not found')
    prompt = (payload.prompt or '').strip()
    if not prompt:
        raise HTTPException(status_code=400, detail='Prompt is required.')
    release_read(db)
    try:
        extract_kwargs: dict[str, Any] = {'prompt': prompt, 'title': project.title}
        if payload.preferred_model:
            extract_kwargs['preferred_model'] = payload.preferred_model
        if payload.agent_mode:
            extract_kwargs['agent_mode'] = payload.agent_mode
        extracted = extract_initial_requirements(**extract_kwargs)
    except AIServiceError as exc:
        _raise_ai_http_error(exc)
    _set_ai_model_header(response, extracted.model_used, getattr(extracted, 'fallback_from', ''))

    # Preserve the user's exact project name!
    project.original_prompt = prompt
    project.domain = extracted.domain or project.domain
    project.discovery_summary = extracted.summary
    project.requirements = extracted.requirements
    project.questions = extracted.questions
    project.conflicts = []
    project.turn_count = 1
    project.stage = 'INTERVIEW' if any(not q.answered for q in project.questions) else 'VALIDATION'
    project.clarity_score = compute_clarity_score(project)
    project.updated_at = _now_iso()
    return save_project(db, project)


@app.post('/api/projects/analyze', response_model=ProjectRecord)
def api_analyze_prompt(
    payload: AnalyzePromptRequest,
    db: sqlite3.Connection = Depends(get_db),
    response: Response = None,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
):
    user = _normalize_user(user)
    release_read(db)
    try:
        extract_kwargs: dict[str, Any] = {
            'prompt': payload.prompt,
            'title': payload.title,
            'domain_hint': payload.domain_hint,
        }
        if payload.preferred_model:
            extract_kwargs['preferred_model'] = payload.preferred_model
        if payload.agent_mode:
            extract_kwargs['agent_mode'] = payload.agent_mode
        extracted = extract_initial_requirements(**extract_kwargs)
    except AIServiceError as exc:
        _raise_ai_http_error(exc)
    _set_ai_model_header(response, extracted.model_used, getattr(extracted, 'fallback_from', ''))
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
    saved = save_project(db, project)
    if user:
        db.execute(
            """
            INSERT INTO project_members (project_id, user_id, role, added_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(project_id, user_id) DO NOTHING
            """,
            (project.id, user.id, 'owner', now),
        )
        db.commit()
    return saved


@app.get(
    '/api/projects/{project_id}',
    response_model=ProjectRecord,
    dependencies=[Depends(_authorize_project_access)],
)
def api_get_project(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    return project


@app.delete('/api/projects/{project_id}', dependencies=[Depends(_authorize_project_access)])
def api_delete_project(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    builds = list_agent_builds(db, linked_project_id=project_id)
    for build in builds:
        live_preview_manager.stop(build.id)
        supervisor.stop(build.id)
        delete_project_workspace(build.id)
    deleted = delete_project(db, project_id)
    if not deleted:
        raise HTTPException(status_code=404, detail='Project brief not found')
    return {'deleted': True, 'id': project_id}


@app.get(
    '/api/projects/{project_id}/agent/messages',
    response_model=List[ProjectAgentMessage],
    dependencies=[Depends(_authorize_project_access)],
)
def api_get_project_agent_messages(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    return get_project_agent_messages(db, project_id)


@app.post(
    '/api/projects/{project_id}/agent',
    response_model=ProjectAgentResponse,
    dependencies=[Depends(_authorize_project_access)],
)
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


@app.post('/api/projects/{project_id}/build', dependencies=[Depends(_authorize_project_access)])
async def api_build_from_brief(
    project_id: str,
    payload: BuildFromBriefRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    intel = analyze_project_intelligence(project, db=db)
    if payload.mode == 'verified' and not intel['validation_gate']['ready_for_build']:
        raise HTTPException(
            status_code=409,
            detail={
                'message': 'Development readiness gate blocked build. Approve all requirements and resolve blockers, or explicitly select prototype mode.',
                'blocking_reasons': intel['validation_gate']['blocking_reasons'],
            },
        )

    custom_prompt = (payload.message or '').strip()
    prompt = (
        f'Build a complete, runnable web application for the BriefMind project "{project.title}" '
        f'(project_id="{project.id}", domain="{project.domain}"). '
        'First call `get_project_context` and `get_brief_sections` to inspect all verified requirements, '
        'roles, workflows, data entities, and acceptance criteria, then implement the application files '
        'including a clear README.md with setup instructions.'
    )

    release_read(db)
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


class ApproveSummaryRequest(BaseModel):
    confirmed_by_user: bool = False
    note: str = ''


class AutonomousBuildRequest(BaseModel):
    build_id: Optional[str] = None
    message: Optional[str] = None
    start_preview: bool = True
    idempotency_key: Optional[str] = None
    preferred_model: Optional[str] = None
    agent_mode: Optional[str] = None


def _is_recursive_npm_install(script: Any) -> bool:
    if not isinstance(script, str):
        return False
    normalized = ' '.join(script.strip().lower().split())
    return bool(re.search(r'\bnpm\s+(?:i|install|ci)\b', normalized))


def _ensure_runnable_package_json(build_id: str) -> None:
    """Sanitize recursive npm install hooks and ensure static HTML apps have a runnable dev script."""
    ws = AgentWorkspace(build_id, persist=True)
    pkg_path = ws.root / 'package.json'
    if not pkg_path.is_file():
        return
    pkg = json.loads(pkg_path.read_text(encoding='utf-8'))
    if not isinstance(pkg, dict):
        raise RuntimeError('Generated package.json must contain a JSON object.')
    scripts = pkg.setdefault('scripts', {})
    if not isinstance(scripts, dict):
        raise RuntimeError('Generated package.json scripts must contain a JSON object.')
    changed = False
    for hook in ('install', 'preinstall', 'postinstall'):
        if hook in scripts and _is_recursive_npm_install(scripts.get(hook)):
            del scripts[hook]
            changed = True
    if (
        'dev' not in scripts
        and 'start' not in scripts
        and (ws.root / 'index.html').is_file()
    ):
        scripts['dev'] = (
            "node -e \"const http=require('http'),fs=require('fs'),path=require('path');"
            "const m={'.html':'text/html','.js':'application/javascript','.css':'text/css','.json':'application/json'};"
            "http.createServer((q,s)=>{const f=path.join('.',q.url==='/'?'index.html':q.url.split('?')[0]);"
            "fs.readFile(f,(e,d)=>{if(e){s.writeHead(404);return s.end('Not found');}"
            "s.writeHead(200,{'Content-Type':m[path.extname(f)]||'text/plain'});s.end(d);});})"
            ".listen(process.env.PORT||3000,()=>console.log('App running on http://localhost:'+(process.env.PORT||3000)));\""
        )
        changed = True
    if changed:
        pkg['scripts'] = scripts
        ws.write_file('package.json', json.dumps(pkg, indent=2))


def _validate_generated_workspace(workspace: AgentWorkspace) -> list[str]:
    files = set(workspace.list_files())
    errors: list[str] = []
    if not files:
        return ['No source files were generated.']

    entry_names = {
        'index.html',
        'index.js',
        'index.jsx',
        'index.ts',
        'index.tsx',
        'main.js',
        'main.jsx',
        'main.ts',
        'main.tsx',
        'server.js',
        'server.ts',
        'page.jsx',
        'page.tsx',
        'main.py',
        'manage.py',
    }
    if not any(PurePosixPath(path).name.lower() in entry_names for path in files):
        errors.append('No recognizable application entry point was generated.')

    for html_path in sorted(path for path in files if path.lower().endswith(('.html', '.htm'))):
        source = workspace.root.joinpath(*PurePosixPath(html_path).parts)
        parser = _HTMLLocalAssetParser()
        try:
            parser.feed(source.read_text(encoding='utf-8'))
        except (OSError, UnicodeDecodeError):
            errors.append(f'HTML entry point {html_path} is not readable text.')
            continue
        for reference in parser.references:
            parsed = urlsplit(reference.strip())
            if parsed.scheme or parsed.netloc:
                continue
            asset = unquote(parsed.path)
            asset_path = PurePosixPath(asset)
            if not asset or not asset_path.suffix:
                continue
            parts = [] if asset_path.is_absolute() else list(PurePosixPath(html_path).parent.parts)
            escaped = False
            for part in asset_path.parts:
                if part in ('', '.', '/'):
                    continue
                if part == '..':
                    if not parts:
                        escaped = True
                        break
                    parts.pop()
                else:
                    parts.append(part)
            candidate = '/'.join(parts)
            if escaped or candidate not in files:
                errors.append(
                    f'{html_path} references missing local asset {reference}.'
                )

    from .source_integrity import module_errors
    errors.extend(module_errors(workspace.root, files))

    package_path = workspace.root / 'package.json'
    if not package_path.is_file():
        return errors
    try:
        package = json.loads(package_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return [*errors, 'package.json is not valid readable JSON.']
    if not isinstance(package, dict):
        return [*errors, 'package.json must contain a JSON object.']

    for field in ('main', 'module'):
        entry = package.get(field)
        if not isinstance(entry, str) or not entry.strip():
            continue
        entry_path = PurePosixPath(entry.strip())
        if entry_path.is_absolute() or '..' in entry_path.parts:
            errors.append(f'package.json {field} points outside the workspace.')
        elif '/'.join(entry_path.parts) not in files:
            errors.append(f'package.json {field} references missing file {entry}.')

    scripts = package.get('scripts')
    if isinstance(scripts, dict):
        for hook in ('install', 'preinstall', 'postinstall'):
            if hook in scripts and _is_recursive_npm_install(scripts.get(hook)):
                errors.append(
                    f'package.json {hook} script recursively runs npm install.'
                )
        for script_name in ('start', 'dev'):
            script = scripts.get(script_name)
            if not isinstance(script, str):
                continue
            try:
                tokens = shlex.split(script)
            except ValueError:
                errors.append(f'package.json {script_name} script has invalid quoting.')
                continue
            for index, token in enumerate(tokens[:-1]):
                if PurePosixPath(token).name.lower() not in ('node', 'node.exe'):
                    continue
                entry = next(
                    (
                        candidate.removeprefix('./')
                        for candidate in tokens[index + 1:]
                        if candidate.lower().endswith(('.js', '.cjs', '.mjs', '.ts'))
                    ),
                    None,
                )
                if entry and entry not in files:
                    errors.append(
                        f'package.json {script_name} script references missing file {entry}.'
                    )
                break

    # Validate Node/Express server files for fatal syntax/runtime issues (e.g. require('./db.sql') or missing views)
    for js_path in sorted(path for path in files if path.lower().endswith(('.js', '.cjs', '.mjs'))):
        source = workspace.root.joinpath(*PurePosixPath(js_path).parts)
        try:
            code = source.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        for sql_match in re.finditer(r"""require\(\s*['"]([^'"]+\.sql)['"]\s*\)""", code):
            errors.append(
                f'{js_path} calls require("{sql_match.group(1)}"), which crashes Node.js; use fs.readFileSync instead.'
            )
        engine_match = re.search(
            r"""app\.set\(\s*['"]view engine['"]\s*,\s*['"]([a-zA-Z0-9_-]+)['"]\s*\)""",
            code,
        )
        if engine_match:
            ext = engine_match.group(1).lower()
            seen_views: set[str] = set()
            for render_match in re.finditer(r"""res\.render\(\s*['"]([^'"]+)['"]""", code):
                view_name = render_match.group(1).strip().lstrip('/')
                if not view_name or view_name in seen_views:
                    continue
                seen_views.add(view_name)
                expected = view_name if view_name.endswith(f'.{ext}') else f'{view_name}.{ext}'
                candidates = {f'views/{expected}', expected}
                if not any(c in files for c in candidates):
                    errors.append(
                        f'{js_path} renders missing {ext} view "views/{expected}".'
                    )

    return errors


def _autonomous_build_prompt(project: ProjectRecord, user_message: Optional[str]) -> str:
    requirements = '\n'.join(
        f'- {item.category}: {item.statement}' for item in project.requirements
    )
    clarifications = [
        {
            'category': question.category,
            'question': question.prompt,
            'answer': question.selected_option,
        }
        for question in project.questions
        if question.answered and question.selected_option
    ]
    return (
        f'Build a complete, polished, runnable web application for "{project.title}" '
        f'(domain: {project.domain}).\n'
        f'User request: {project.original_prompt}\n'
        f'Approved requirements:\n{requirements}\n\n'
        f'Client clarification answers:\n'
        f'{json.dumps(clarifications, ensure_ascii=False)}\n\n'
        f'Additional build instructions: {(user_message or "").strip()}\n'
        'ARCHITECTURE, CODE QUALITY & LIVE PREVIEW REQUIREMENTS:\n'
        '- Build production-grade, clean, modular, visually polished, responsive UI and complete working state/logic — NEVER output stubbed buttons, placeholder alerts, or skeletal pages.\n'
        '- Prefer a clean, fast-booting stack that starts in seconds inside an isolated Linux preview sandbox '
        '(e.g., modern HTML5/CSS/JS with clean modular JS files + localStorage & rich seed data, Vite + React/JS, or lightweight pure-JS Express with JSON/in-memory storage + frontend UI).\n'
        '- NEVER use native C++ npm packages such as `sqlite3`, `better-sqlite3`, or `bcrypt` (they fail or time out during sandbox npm install); '
        'use localStorage, in-memory/JSON file storage, and Node built-in `crypto` or `bcryptjs` if hashing is needed.\n'
        '- NEVER put `"install": "npm install"` in `package.json`, NEVER call `require()` on `.sql` files, and ALWAYS create every HTML asset or view template referenced by your code.\n'
        '- If using a Node/Express server, ALWAYS bind to `process.env.PORT || 3000` on host `0.0.0.0` and ensure `GET /` returns HTTP 200 (or redirects to a working page).\n'
        '- Keep the codebase well-organized and cohesive (typically 4-8 clean, complete files separating styles, data/state, and UI logic) implementing every approved end-to-end workflow and screen.\n'
        '- You already have all approved requirements above — do NOT call `get_project_context` or `get_brief_sections`.\n'
        '- Publish each complete source file individually with `write_project_file` as it is ready so the user sees live progress in the Explorer.\n'
        '- Confirm that the application entry point and all referenced assets/views exist before finishing.'
    )


async def _generate_with_timeout_recovery(
    *,
    prompt: str,
    build_id: str,
    project_id: str,
    on_resume: Callable[[str, list[str]], Awaitable[dict[str, Any]]],
    preferred_model: Optional[str] = None,
) -> tuple[dict[str, Any], bool]:
    try:
        call_kwargs: dict[str, Any] = {
            'message': prompt,
            'approved_context_supplied': True,
            'project_id': build_id,
            'history': [],
            'linked_project_id': project_id,
        }
        if preferred_model and preferred_model.strip().lower() != 'auto':
            call_kwargs['preferred_model'] = preferred_model.strip()
        result = await answer_with_agent_async(**call_kwargs)
        return result, False
    except CodeAgentError as exc:
        workspace = AgentWorkspace(build_id, linked_project_id=project_id, persist=True)
        existing_files = workspace.list_files()
        if exc.status_code != 504 or not existing_files:
            raise
        return await on_resume('the model request timed out', existing_files), True


@app.post(
    '/api/projects/{project_id}/approve-summary',
    dependencies=[Depends(_authorize_project_access)],
)
def api_approve_requirement_summary(
    project_id: str,
    payload: ApproveSummaryRequest,
    user: Optional[UserProfile] = Depends(get_optional_user),
    db: sqlite3.Connection = Depends(get_db),
):
    if not payload.confirmed_by_user:
        raise HTTPException(
            status_code=400,
            detail='Explicit user confirmation (confirmed_by_user=true) is required to approve requirements.',
        )
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    open_conflicts = [c for c in project.conflicts if not c.resolved]
    if open_conflicts:
        raise HTTPException(
            status_code=409,
            detail=f'Resolve {len(open_conflicts)} open requirement conflict(s) before approving.',
        )
    open_questions = [question for question in project.questions if not question.answered]
    if open_questions:
        raise HTTPException(
            status_code=409,
            detail=f'Answer {len(open_questions)} open clarification question(s) before approving.',
        )
    missing_reqs = [r for r in project.requirements if r.status == 'MISSING']
    if missing_reqs:
        raise HTTPException(
            status_code=409,
            detail=f'{len(missing_reqs)} missing requirement gap(s) must be clarified before approving.',
        )

    reviewer = user.email if user else 'workspace-user'
    ts = _now_iso()
    for req in project.requirements:
        if not req.approved:
            req.approved = True
            if req.status == 'UNVERIFIED':
                req.status = 'CONFIRMED'
            req.is_blocker = False
            db.execute(
                """
                INSERT INTO requirement_reviews (id, project_id, requirement_id, decision, reviewer, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f'rev-{uuid.uuid4().hex[:10]}',
                    project_id,
                    req.id,
                    'approve',
                    reviewer,
                    payload.note or 'Approved requirement summary in conversation',
                    ts,
                ),
            )

    project.clarity_score = compute_clarity_score(project)
    project.updated_at = ts
    saved = save_project(db, project)
    intel = analyze_project_intelligence(saved, db=db)
    return {'project': saved.model_dump(), 'intelligence': intel}


AUTONOMOUS_BUILD_TIMEOUT_SECONDS = int(os.getenv('AUTONOMOUS_BUILD_TIMEOUT_SECONDS', '600'))


class _HTMLLocalAssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.references: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        values = dict(attrs)
        if tag in {'script', 'img', 'source', 'video', 'audio', 'iframe'}:
            reference = values.get('src') or values.get('poster')
            if reference:
                self.references.append(reference)
        elif tag == 'link' and values.get('rel', '').lower() in {
            'stylesheet',
            'icon',
            'preload',
        }:
            reference = values.get('href')
            if reference:
                self.references.append(reference)


def _spawn_autonomous_build_worker(
    project_id: str,
    task_id: str,
    target_build_id: Optional[str],
    user_message: Optional[str],
    start_preview: bool,
    artifact: dict[str, Any],
    plan_md: str,
    preferred_model: Optional[str] = None,
    agent_mode: Optional[str] = None,
    preview_owner: str = 'local-dev',
) -> None:
    """Run autonomous build in a dedicated worker thread so sync DB/sandbox I/O never blocks HTTP polling."""
    def _runner() -> None:
        try:
            asyncio.run(
                asyncio.wait_for(
                    _run_autonomous_build_task(
                        project_id,
                        task_id,
                        target_build_id,
                        user_message,
                        start_preview,
                        artifact,
                        plan_md,
                        preview_owner=preview_owner,
                        agent_mode=agent_mode,
                        preferred_model=preferred_model,
                    ),
                    timeout=AUTONOMOUS_BUILD_TIMEOUT_SECONDS,
                )
            )
        except asyncio.TimeoutError:
            db = get_connection()
            try:
                if not is_task_cancelled(db, task_id):
                    update_agent_task_status(
                        db,
                        task_id,
                        status='FAILED',
                        stage_code='timeout',
                        stage_label='Build timed out',
                        message=f'Build exceeded execution deadline ({AUTONOMOUS_BUILD_TIMEOUT_SECONDS}s).',
                        error=f'Build exceeded execution deadline ({AUTONOMOUS_BUILD_TIMEOUT_SECONDS}s). You can safely retry.',
                    )
            finally:
                db.close()
        except Exception as exc:
            logger.exception('Autonomous build worker thread crashed for task %s', task_id)
            db = get_connection()
            try:
                if not is_task_cancelled(db, task_id):
                    update_agent_task_status(
                        db,
                        task_id,
                        status='FAILED',
                        stage_code='failed',
                        stage_label='Build failed',
                        message='Autonomous build encountered an unexpected error.',
                        error=str(exc)[:500],
                    )
            finally:
                db.close()

    thread = threading.Thread(target=_runner, name=f'bm-build-{task_id}', daemon=False)
    thread.start()


async def _write_starter(spec, project, workspace, db, task_id):
    sources = starters.files(spec, project.id)
    if workspace.list_files():
        raise RuntimeError('Workspace changed during starter preparation.')
    for name, content in sources.items():
        if is_task_cancelled(db, task_id):
            return None
        wrote = await asyncio.to_thread(workspace.write_file, name, content)
        if 'error' in wrote:
            raise RuntimeError(wrote['error'])
    return {
        'build_id': workspace.project_id, 'project_id': workspace.project_id,
        'linked_project_id': project.id, 'files': list(sources),
        'answer': 'Created ' + spec[1] + ' from the approved starter.',
        'model_used': 'local:starter-' + spec[0], 'tool_trace': [],
    }


async def _quick_page_result(project, instruction, workspace, db, task_id, preferred_model=None):
    text = page_request(project, instruction)
    if not text or os.getenv('BRIEFMIND_QUICK_PAGE', '1') == '0':
        return None
    from LLM import ProviderError
    try:
        response = await asyncio.to_thread(generate_page, text, preferred_model)
        html = response.parsed.html
        parser = _HTMLLocalAssetParser()
        parser.feed(html)
        parser.close()
        if any(not ref.startswith('data:') for ref in parser.references):
            return None
        if re.search(r'calculator|stopwatch|timer', text, re.I) and '<script' not in html.lower():
            return None
    except (ProviderError, ValueError, AssertionError):
        logger.info('Single-page generation unavailable. Continuing with coding tools.')
        return None
    if is_task_cancelled(db, task_id) or workspace.list_files():
        return None
    wrote = await asyncio.to_thread(workspace.write_file, 'index.html', html)
    if 'error' in wrote:
        raise RuntimeError(wrote['error'])
    return {
        'build_id': workspace.project_id, 'project_id': workspace.project_id,
        'linked_project_id': project.id, 'files': ['index.html'],
        'answer': 'Generated index.html.', 'tool_trace': [],
        'model_used': f'{response.provider}:{response.model}',
        'fallback_from': (getattr(response, 'raw_meta', None) or {}).get('fallback_from', ''),
    }


def _model_provider(model):
    if ':' in model:
        return model.split(':', 1)[0]
    return 'nvidia' if '/' in model else ('gemini' if 'gemini' in model else '')


async def _run_autonomous_build_task(
    project_id: str,
    task_id: str,
    target_build_id: Optional[str],
    user_message: Optional[str],
    start_preview: bool,
    artifact: dict[str, Any],
    plan_md: str,
    preferred_model: Optional[str] = None,
    agent_mode: Optional[str] = None,
    preview_owner: str = 'local-dev',
) -> None:
    worker_started = perf_counter()
    brief_job = first_file_watcher = None
    spec = None
    db = get_connection()
    try:
        if is_task_cancelled(db, task_id):
            return
        project = get_project(db, project_id)
        if not project:
            raise RuntimeError('Project was deleted before its build started.')
        if not target_build_id:
            target_build_id = new_project_id()
            AgentWorkspace(
                target_build_id,
                linked_project_id=project_id,
                persist=True,
            )

        steps: list[dict[str, Any]] = []
        prompt = _autonomous_build_prompt(project, user_message)

        update_agent_task_status(
            db,
            task_id,
            status='BUILDING',
            stage_code='generating_code',
            stage_label='Generating source code',
            message='Generating application source files...',
            plan_artifact_id=artifact['id'],
            build_id=target_build_id,
        )
        generation_resumed = False

        async def resume_generation(reason: str, existing_files: list[str]) -> dict[str, Any]:
            update_agent_task_status(
                db,
                task_id,
                status='REPAIRING',
                stage_code='resuming_generation',
                stage_label='Resuming incomplete generation',
                message=(
                    f'Resuming generation with {len(existing_files)} preserved file(s); '
                    'existing source files will be retained.'
                ),
                file_count=len(existing_files),
                build_id=target_build_id,
            )
            continuation = (
                f'{prompt}\n\nContinue the incomplete generation in the existing workspace. '
                f'Preserve and inspect these already-persisted files: {json.dumps(existing_files)}. '
                f'Completion check reported: {reason}. Do not restart from scratch or delete '
                'valid files. Add or correct only what is needed, then verify the runnable '
                'entry point and finish.'
            )
            resume_kwargs: dict[str, Any] = {
                'message': continuation,
                'project_id': target_build_id,
                'history': [],  # continuation already contains the full approved prompt
                'approved_context_supplied': True,
                'linked_project_id': project.id,
            }
            if preferred_model and preferred_model.strip().lower() != 'auto':
                resume_kwargs['preferred_model'] = preferred_model.strip()
            release_read(db)
            return await answer_with_agent_async(**resume_kwargs)

        release_read(db)
        generation_started = perf_counter()
        first_file_at: Optional[float] = None

        async def _watch_first_file(bid: str) -> None:
            nonlocal first_file_at
            from . import file_events
            with file_events.subscribe(bid) as event:
                await event.wait()
                if first_file_at is None:
                    first_file_at = perf_counter()

        first_file_watcher = asyncio.create_task(_watch_first_file(target_build_id))
        pre_workspace = AgentWorkspace(
            target_build_id,
            persist=True,
        )
        from .source_integrity import restore_storefront
        restored = restore_storefront(pre_workspace) if not (user_message or '').strip() else []
        existing_pre_files = pre_workspace.list_files()
        pre_validation_errors = (
            _validate_generated_workspace(pre_workspace) if existing_pre_files else ['empty']
        )

        # Check if the previous execution task for this project failed during preview startup;
        # if so, never blindly reuse the broken workspace without repairing it first.
        prior_preview_error: Optional[str] = None
        if not restored and existing_pre_files and not pre_validation_errors and not (user_message or '').strip():
            for prior in list_agent_tasks(db, project_id=project_id):
                if prior.get('id') == task_id or prior.get('mode') != 'execution':
                    continue
                if prior.get('status') == 'FAILED' and 'preview' in (prior.get('error') or '').lower():
                    prior_preview_error = prior.get('error')
                break
            release_read(db)

        # Safe continuation: if the workspace already contains a complete, valid generated app
        # (e.g., recovered after a non-preview error) and no new edit prompt was supplied,
        # preserve all existing files and proceed directly to workspace sync, E2B startup & health verification.
        if (
            existing_pre_files
            and not pre_validation_errors
            and not prior_preview_error
            and not (user_message or '').strip()
        ):
            update_agent_task_status(
                db,
                task_id,
                status='BUILDING',
                stage_code='validating_files',
                stage_label='Continuing from preserved workspace',
                message=f'Preserved {len(existing_pre_files)} existing file(s); validating and syncing workspace...',
                plan_artifact_id=artifact['id'],
                file_count=len(existing_pre_files),
                build_id=target_build_id,
            )
            result = {
                'build_id': target_build_id,
                'project_id': target_build_id,
                'linked_project_id': project.id,
                'answer': (
                    'Repaired the storefront modules and cart. This preview uses sample products and a demo checkout.'
                    if restored else f'Continued from {len(existing_pre_files)} preserved workspace files.'
                ),
                'files': existing_pre_files,
                'tool_trace': [],
                'model_used': 'preserved-workspace',
            }
            generation_resumed = True
        elif existing_pre_files and not (user_message or '').strip():
            repair_reason = prior_preview_error or '; '.join(pre_validation_errors)
            result = await resume_generation(
                repair_reason,
                existing_pre_files,
            )
            generation_resumed = True
        else:
            quick = None
            if not existing_pre_files:
                spec = starters.eligible(project, user_message, agent_mode, preferred_model)
            if spec:
                quick = await _write_starter(spec, project, pre_workspace, db, task_id)
            elif not existing_pre_files:
                quick = await _quick_page_result(
                    project,
                    user_message,
                    pre_workspace,
                    db,
                    task_id,
                    preferred_model=preferred_model,
                )
            if is_task_cancelled(db, task_id):
                return
            if quick is not None:
                result, generation_resumed = quick, False
            else:
                # The brief consumes only approved facts. Never share the worker DB connection.
                if (agent_mode == 'fast' and len(project.sections) < 12
                        and os.getenv('BRIEFMIND_PARALLEL_BRIEF', '1') != '0'):
                    brief_input = project.model_dump()
                    brief_job = asyncio.create_task(asyncio.to_thread(
                        compile_12_section_brief, project.model_copy(deep=True)))
                release_read(db)
                result, generation_resumed = await _generate_with_timeout_recovery(
                    prompt=prompt,
                    build_id=target_build_id,
                    project_id=project.id,
                    on_resume=resume_generation,
                    preferred_model=preferred_model,
                )
        if first_file_watcher is not None and not first_file_watcher.done():
            first_file_watcher.cancel()
        if is_task_cancelled(db, task_id):
            return

        resolved_build_id = result['build_id']
        model_used = result.get('model_used') or ''
        fallback_from = result.get('fallback_from') or ''
        provider_used = _model_provider(model_used)
        generated_files = result.get('files') or []
        if not generated_files:
            raise RuntimeError('Code generation completed without producing workspace files.')

        workspace = AgentWorkspace(resolved_build_id, persist=True)
        completeness_errors = _validate_generated_workspace(workspace)
        if completeness_errors and not generation_resumed:
            result = await resume_generation(
                '; '.join(completeness_errors),
                workspace.list_files(),
            )
            generation_resumed = True
            resolved_build_id = result['build_id']
            model_used = result.get('model_used') or model_used
            provider_used = _model_provider(model_used)
            generated_files = result.get('files') or []
            workspace = AgentWorkspace(resolved_build_id, persist=True)
            completeness_errors = _validate_generated_workspace(workspace)
        if completeness_errors:
            raise RuntimeError(
                'Generated application is incomplete: ' + '; '.join(completeness_errors[:4])
            )

        validated_at = perf_counter()
        update_agent_task_status(
            db,
            task_id,
            status='BUILDING',
            stage_code='validating_files',
            stage_label='Validating generated files',
            message=f'Validating {len(generated_files)} generated file(s)...',
            model_used=model_used,
            provider=provider_used,
            file_count=len(generated_files),
            build_id=resolved_build_id,
        )
        update_agent_task_status(
            db,
            task_id,
            status='BUILDING',
            stage_code='syncing_workspace',
            stage_label='Synchronizing workspace',
            message=f'Synchronizing {len(generated_files)} file(s) to durable workspace...',
            model_used=model_used,
            provider=provider_used,
            file_count=len(generated_files),
            build_id=resolved_build_id,
        )
        workspace.sync_to_database(replace=True)
        workspace_files = set(workspace.list_files())
        missing_files = [path for path in generated_files if path not in workspace_files]
        if missing_files:
            raise RuntimeError(
                f'Workspace synchronization failed for generated file(s): {", ".join(missing_files[:5])}'
            )
        if is_task_cancelled(db, task_id):
            return
        project = get_project(db, project_id)
        if project is None:
            raise RuntimeError('Project was deleted during generation.')
        brief_started = perf_counter()
        if len(project.sections) < 12:
            update_agent_task_status(
                db,
                task_id,
                status='BUILDING',
                stage_code='compiling_brief',
                stage_label='Compiling engineering brief',
                message='Compiling 12-section engineering brief...',
                model_used=model_used,
                provider=provider_used,
                file_count=len(generated_files),
                build_id=resolved_build_id,
            )
            release_read(db)
            try:
                if spec and starters.eligible(project, user_message, agent_mode, preferred_model) == spec:
                    project.sections = starters.brief(spec, BRIEF_SECTIONS)
                elif brief_job is not None and brief_input == project.model_dump():
                    project.sections = await brief_job
                else:
                    project.sections = await asyncio.to_thread(compile_12_section_brief, project)
                project.stage = 'COMPILED'
                project.clarity_score = compute_clarity_score(project)
                project.updated_at = _now_iso()
                project = save_project(db, project)
                create_brief_version(
                    db,
                    project,
                    created_by='autonomous-builder',
                    note='Auto-compiled 12-section Engineering Brief',
                )
                steps.append({
                    'stage': 'brief',
                    'status': 'done',
                    'detail': 'Compiled 12-section engineering brief.',
                })
            except AIServiceError as exc:
                steps.append({
                    'stage': 'brief',
                    'status': 'warning',
                    'detail': f'Brief compilation skipped ({exc}); proceeding directly from approved requirements.',
                })
        else:
            steps.append({
                'stage': 'brief',
                'status': 'done',
                'detail': 'Using existing 12-section engineering brief.',
            })

        brief_finished = perf_counter()
        _ensure_runnable_package_json(resolved_build_id)
        try:
            ws = AgentWorkspace(resolved_build_id, persist=True)
            from .workspace_detector import repair_workspace_deterministic

            det_repair = repair_workspace_deterministic(ws)
            if det_repair.repaired:
                ws.sync_to_database(replace=True)
                steps.append({
                    'stage': 'validate_repair',
                    'status': 'done',
                    'detail': '; '.join(det_repair.actions),
                })
            ws.write_file('docs/ENGINEERING_BRIEF.md', render_brief_markdown(project))
            ws.write_file('docs/IMPLEMENTATION_PLAN.md', plan_md)
            from .sandbox_runtime import sync_workspace_to_active_e2b_terminals

            sync_workspace_to_active_e2b_terminals(resolved_build_id, ws.root)
        except Exception:
            logger.exception('Could not write build documentation for task %s', task_id)
        build_record = _persist_agent_build(
            db,
            build_id=resolved_build_id,
            linked_project_id=project.id,
            user_message=(user_message or project.original_prompt or project.title),
            result=result,
            fallback_title=f'{project.title} — Workspace',
        )
        try:
            capture_workspace_snapshot(db, resolved_build_id, label='autonomous-build')
        except Exception:
            logger.exception('Could not capture workspace snapshot for task %s', task_id)
        steps.append({
            'stage': 'code',
            'status': 'done',
            'detail': f'Generated {len(build_record.files)} workspace file(s).',
        })
        if is_task_cancelled(db, task_id):
            return

        runtime_status: Optional[dict[str, Any]] = None
        preview_started = perf_counter()
        browser_preview = bool(start_preview and spec and starters.browser_enabled()
                               and starters.browser_document(project, model_used, pre_workspace))
        if browser_preview:
            steps.append({'stage': 'preview', 'status': 'done',
                          'detail': 'Starter files verified for an isolated browser preview.'})
        elif start_preview:
            for preview_attempt in range(2):
                update_agent_task_status(
                    db,
                    task_id,
                    status='TESTING',
                    stage_code='starting_app',
                    stage_label='Starting isolated runtime',
                    message=(
                        'Installing dependencies & starting live preview server...'
                        if preview_attempt == 0
                        else 'Re-starting isolated preview server after automatic repair...'
                    ),
                    model_used=model_used,
                    provider=provider_used,
                    file_count=len(build_record.files),
                    build_id=resolved_build_id,
                )
                release_read(db)
                try:
                    runtime_status = await asyncio.to_thread(
                        live_preview_manager.start, resolved_build_id,
                        owner_id=preview_owner, force_restart=preview_attempt > 0,
                    )
                    update_agent_task_status(
                        db,
                        task_id,
                        status='TESTING',
                        stage_code='verifying_preview',
                        stage_label='Verifying preview health',
                        message='Verifying HTTP preview health...',
                        model_used=model_used,
                        provider=provider_used,
                        file_count=len(build_record.files),
                        build_id=resolved_build_id,
                    )
                    if not (
                        runtime_status.get('running')
                        and runtime_status.get('ready')
                        and runtime_status.get('verified')
                        and runtime_status.get('stage') == 'preview_ready'
                        and (runtime_status.get('mode') != 'e2b_private_browser' or runtime_status.get('viewer_available'))
                        and runtime_status.get('workspace_synced')
                        and runtime_status.get('preview_healthy')
                        and 200 <= (runtime_status.get('preview_health_status') or 0) < 400
                    ):
                        raise RuntimeError('The preview did not pass HTTP health verification.')
                    steps.append({
                        'stage': 'preview',
                        'status': 'done',
                        'detail': f"Live preview returned HTTP {runtime_status['preview_health_status']}.",
                    })
                    break
                except Exception as exc:
                    if (
                        preview_attempt == 0
                        and not is_task_cancelled(db, task_id)
                        and classify_preview_error(str(exc)) != 'infrastructure'
                    ):
                        repair_ws = AgentWorkspace(resolved_build_id, persist=True)
                        repair_files = repair_ws.list_files()
                        update_agent_task_status(
                            db,
                            task_id,
                            status='REPAIRING',
                            stage_code='repairing_preview',
                            stage_label='Repairing preview startup issue',
                            message=f'Preview check failed ({str(exc)[:180]}); asking agent to fix startup issue...',
                            model_used=model_used,
                            provider=provider_used,
                            file_count=len(repair_files),
                            build_id=resolved_build_id,
                        )
                        try:
                            repaired = await resume_generation(
                                f'Live preview startup failed: {exc}. Fix the application entry point, '
                                'dependencies (avoid native C++ packages like sqlite3/bcrypt), port binding '
                                '(listen on process.env.PORT || 3000 on 0.0.0.0), or missing views/assets so the app serves HTTP 200 on "/".',
                                repair_files,
                            )
                        except Exception:
                            raise RuntimeError(f'Application preview verification failed: {exc}') from exc
                        if is_task_cancelled(db, task_id):
                            return
                        resolved_build_id = repaired['build_id']
                        model_used = repaired.get('model_used') or model_used
                        provider_used = _model_provider(model_used)
                        generated_files = repaired.get('files') or generated_files
                        _ensure_runnable_package_json(resolved_build_id)
                        repaired_ws = AgentWorkspace(resolved_build_id, persist=True)
                        repaired_ws.sync_to_database(replace=True)
                        build_record = _persist_agent_build(
                            db,
                            build_id=resolved_build_id,
                            linked_project_id=project.id,
                            user_message=(user_message or project.original_prompt or project.title),
                            result=repaired,
                            fallback_title=f'{project.title} — Workspace',
                        )
                        steps.append({
                            'stage': 'repair',
                            'status': 'done',
                            'detail': 'Automatically repaired preview startup issue and re-synced workspace.',
                        })
                        continue
                    raise RuntimeError(f'Application preview verification failed: {exc}') from exc

        if is_task_cancelled(db, task_id):
            return

        preview_finished = perf_counter()
        if runtime_status:
            update_agent_task_status(
                db, task_id, status='TESTING', stage_code='preview_ready',
                stage_label='Preview ready', message='Live preview ready. Checking requirements…',
                build_id=resolved_build_id, file_count=len(build_record.files),
            )
        verification_report: Optional[dict[str, Any]] = None
        release_read(db)
        try:
            verification_report = await asyncio.to_thread(
                run_engineering_verification,
                db,
                project,
                build_id=resolved_build_id,
                owner_id=preview_owner,
                ensure_running=False,
            )
            ws_ver = AgentWorkspace(resolved_build_id, persist=True)
            ws_ver.write_file(
                'docs/VERIFICATION_REPORT.md',
                render_verification_report_markdown(verification_report),
            )
            summary = verification_report.get('summary') or {}
            steps.append({
                'stage': 'verification',
                'status': 'done' if verification_report.get('status') in ('passed', 'partial') else 'warning',
                'detail': (
                    f"Requirement traceability & functional verification: "
                    f"{summary.get('passed_count', 0)}/{summary.get('active_requirements', 0)} passed "
                    f"({summary.get('requirement_coverage_pct', 0)}% verified coverage)."
                ),
            })
        except Exception:
            logger.exception('Could not persist verification report for task %s', task_id)

        finished_at = perf_counter()
        timings_ms: dict[str, Any] = {
            'brief_wait': round((brief_finished - brief_started) * 1000),
            'preview_and_repair': round((preview_finished - preview_started) * 1000) if start_preview else 0,
            'verification_ms': round((finished_at - preview_finished) * 1000),
            'worker_to_preview_ms': round((preview_finished - worker_started) * 1000) if runtime_status else None,
            'worker_total': round((finished_at - worker_started) * 1000),
            'generation_and_validation': round((validated_at - generation_started) * 1000),
            'sync_and_preview': round((finished_at - validated_at) * 1000),
        }
        if first_file_at is not None:
            timings_ms['time_to_first_file'] = max(0, round((first_file_at - generation_started) * 1000))
        task_result = {
            'timings_ms': timings_ms,
            'project': project.model_dump(),
            'build': {'id': build_record.id, 'files': build_record.files, 'model_used': model_used},
            'model_used': model_used,
            'fallback_from': fallback_from,
            'provider': provider_used,
            'workspace_sync': {
                'complete': True,
                'file_count': len(generated_files),
            },
            'browser_preview': browser_preview,
            'runtime': runtime_status,
            'verification_report': verification_report,
            'application_ready': bool(
                runtime_status
                and runtime_status.get('running')
                and runtime_status.get('workspace_synced')
                and runtime_status.get('preview_healthy')
            ),
            'artifact': artifact,
            'steps': steps,
        }
        update_agent_task_status(
            db,
            task_id,
            status='COMPLETED',
            stage_code='completed',
            stage_label='Browser preview prepared' if browser_preview else 'Application ready',
            model_used=model_used,
            provider=provider_used,
            file_count=len(build_record.files),
            plan_artifact_id=artifact['id'],
            build_id=resolved_build_id,
            message='Autonomous build completed',
            result=task_result,
        )
    except Exception as exc:
        logger.exception('Autonomous build task %s failed', task_id)
        if not is_task_cancelled(db, task_id):
            preserved_files = []
            if target_build_id:
                try:
                    preserved_files = AgentWorkspace(target_build_id, persist=True).list_files()
                except Exception:
                    logger.exception('Could not inspect preserved files for task %s', task_id)
            update_agent_task_status(
                db,
                task_id,
                status='FAILED',
                stage_code='failed',
                stage_label='Build failed; workspace preserved',
                file_count=len(preserved_files),
                build_id=target_build_id,
                error=str(exc)[:500],
                message=(
                    'Autonomous build failed. '
                    f'{len(preserved_files)} workspace file(s) were preserved for recovery.'
                ),
            )
    finally:
        for pending in (brief_job, first_file_watcher):
            if pending is not None:
                if not pending.done():
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        db.close()


@app.post(
    '/api/projects/{project_id}/autonomous-build',
    status_code=202,
    dependencies=[Depends(_authorize_project_access)],
)
async def api_autonomous_build(
    project_id: str,
    payload: AutonomousBuildRequest,
    request: Request,
    user: Optional[UserProfile] = Depends(get_optional_user),
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    # Server-side idempotency: return existing task when same logical request is retried
    raw_idem = (payload.idempotency_key or request.headers.get('idempotency-key') or '').strip()
    scoped_idem = f'{project.id}:{raw_idem}' if raw_idem else None
    if scoped_idem:
        existing_idem = get_agent_task_by_idempotency_key(db, scoped_idem)
        if existing_idem and existing_idem.get('project_id') == project.id:
            return {
                'task_id': existing_idem['id'],
                'project_id': project.id,
                'build_id': existing_idem['build_id'],
                'status': existing_idem['status'],
                'idempotency_key': raw_idem,
                'reused': True,
            }

    intel = analyze_project_intelligence(project, db=db)
    if not intel['validation_gate']['development_ready']:
        raise HTTPException(
            status_code=409,
            detail={
                'message': 'Requirements are not yet verified and approved for autonomous build.',
                'blocking_reasons': intel['validation_gate']['blocking_reasons'],
            },
        )

    target_build_id = payload.build_id
    if target_build_id:
        existing_b = get_agent_build(db, target_build_id)
        if existing_b and existing_b.linked_project_id and existing_b.linked_project_id != project.id:
            target_build_id = None
    if not target_build_id:
        linked_builds = list_agent_builds(db, linked_project_id=project.id)
        if linked_builds:
            target_build_id = linked_builds[0].id

    active_builds = list_active_build_tasks(db)
    active_build = next((task for task in active_builds if task['project_id'] == project.id), None)
    if active_build:
        return {
            'task_id': active_build['id'],
            'project_id': project.id,
            'build_id': active_build['build_id'],
            'status': active_build['status'],
            'reused': True,
        }
    if active_builds:
        active_build = active_builds[0]
        running_project = get_project(db, active_build['project_id'])
        running_project_title = (
            running_project.title if running_project else active_build['title'][6:]
        )
        raise HTTPException(
            status_code=409,
            detail={
                'message': (
                    f'Another project build is already running for "{running_project_title}". '
                    'Wait for it to finish before starting a new project build.'
                ),
                'active_project_id': active_build['project_id'],
                'active_task_id': active_build['id'],
                'active_status': active_build['status'],
            },
        )

    plan_md = '\n'.join([
        f'# Implementation Plan — {project.title}',
        '',
        f'**Domain:** {project.domain} · **Clarity:** {project.clarity_score}%',
        '',
        '## Approved Requirements',
        *[f'- **{r.code}** ({r.category}): {r.statement}' for r in project.requirements],
        '',
        '## Execution Plan',
        '1. Generate modular application source code grounded in the approved requirements.',
        '2. Ensure runnable workspace scripts and baseline snapshot.',
        '3. Start isolated live preview server and verify reachability.',
    ])
    task = create_agent_task(
        db,
        project_id=project.id,
        build_id=target_build_id,
        title=f'Build {project.title}',
        mode='execution',
        prompt=payload.message or f'Implement verified specification for {project.title}',
        created_by=user.email if user else 'workspace-user',
        idempotency_key=scoped_idem,
    )
    if scoped_idem and task.get('status') != 'QUEUED':
        return {
            'task_id': task['id'],
            'status': task['status'],
            'project_id': project.id,
            'build_id': task['build_id'],
            'idempotency_key': raw_idem,
            'reused': True,
        }
    artifact = save_artifact(
        db,
        project_id=project.id,
        task_id=task['id'],
        kind='implementation_plan',
        title=f'Implementation Plan — {project.title}',
        content={'markdown': plan_md},
        created_by=user.email if user else 'workspace-user',
    )
    task = update_agent_task_status(
        db,
        task['id'],
        status='PLANNING',
        stage_code='planning',
        stage_label='Preparing implementation plan',
        message='Build accepted; requirements validated and plan prepared.',
        plan_artifact_id=artifact['id'],
        build_id=target_build_id,
    )

    _spawn_autonomous_build_worker(
        project.id,
        task['id'],
        target_build_id,
        payload.message,
        payload.start_preview,
        artifact,
        plan_md,
        preview_owner=_resolve_terminal_owner(user, request),
        agent_mode=payload.agent_mode,
        preferred_model=payload.preferred_model,
    )
    return {
        'task_id': task['id'],
        'status': task['status'],
        'project_id': project.id,
        'build_id': target_build_id,
        'idempotency_key': raw_idem or None,
        'reused': False,
    }


def _save_answer_revision(db, project):
    previous = project.updated_at
    project.updated_at = _now_iso()
    cursor = db.execute(
        'UPDATE projects SET payload_json = ?, stage = ?, updated_at = ? WHERE id = ? AND updated_at = ?',
        (project.model_dump_json(), project.stage, project.updated_at, project.id, previous),
    )
    db.commit()
    if cursor.rowcount != 1:
        raise HTTPException(status_code=409, detail='Project changed. Refresh before retrying this answer.')


@app.post(
    '/api/projects/{project_id}/answer',
    response_model=ProjectRecord,
    dependencies=[Depends(_authorize_project_access)],
)
def api_answer_question(
    project_id: str,
    payload: AnswerQuestionRequest,
    response: Response = None,
    save_only: bool = False,
    save_first: bool = False,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')

    target_q = next((q for q in project.questions if q.id == payload.question_id), None)
    if not target_q:
        raise HTTPException(status_code=404, detail='Question not found')

    answer = payload.answer.strip()
    if not answer:
        raise HTTPException(status_code=422, detail='Enter an answer.')
    if target_q.answered:
        if target_q.selected_option == answer:
            return project
        raise HTTPException(status_code=409, detail='This question already has a different answer.')
    if save_only:
        if target_q.selected_option != answer:
            target_q.selected_option = answer
            _save_answer_revision(db, project)
        return project
    if target_q.selected_option and target_q.selected_option != answer:
        raise HTTPException(status_code=409, detail='The saved answer changed. Refresh and retry.')

    if save_first and not target_q.selected_option:
        target_q.selected_option = answer
        _save_answer_revision(db, project)
    release_read(db)
    try:
        answer_kwargs: dict[str, Any] = {}
        if getattr(payload, 'preferred_model', None):
            answer_kwargs['preferred_model'] = payload.preferred_model
        if getattr(payload, 'agent_mode', None):
            answer_kwargs['agent_mode'] = payload.agent_mode
        result = process_interview_answer(project, target_q, payload.answer, **answer_kwargs)
    except AIServiceError as exc:
        _raise_ai_http_error(exc)
    _set_ai_model_header(response, result.model_used, getattr(result, 'fallback_from', ''))

    apply_clarification_answer_resolution(
        project,
        target_q,
        payload.answer,
        resolved_req_id=result.resolved_req_id,
        resolved_statement=result.resolved_statement,
        new_requirements=list(result.new_requirements or []),
        detected_conflicts=list(result.detected_conflicts or []),
        proposed_next_question=result.next_question,
    )

    project.clarity_score = compute_clarity_score(project)
    _save_answer_revision(db, project)
    return project


@app.post(
    '/api/projects/{project_id}/requirements',
    response_model=ProjectRecord,
    dependencies=[Depends(_authorize_project_access)],
)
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


@app.patch(
    '/api/projects/{project_id}/requirements/{req_id}',
    response_model=ProjectRecord,
    dependencies=[Depends(_authorize_project_access)],
)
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
    dependencies=[Depends(_authorize_project_access)],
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


@app.post(
    '/api/projects/{project_id}/compile',
    response_model=ProjectRecord,
    dependencies=[Depends(_authorize_project_access)],
)
def api_compile_brief(
    project_id: str,
    payload: CompileBriefRequest,
    response: Response = None,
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

    release_read(db)
    try:
        model_usage: list[str] = []
        project.sections = compile_12_section_brief(project, model_usage=model_usage)
    except AIServiceError as exc:
        _raise_ai_http_error(exc)
    _set_ai_model_header(response, model_usage[-1] if model_usage else '')
    project.stage = 'COMPILED'
    project.clarity_score = compute_clarity_score(project)
    project.updated_at = _now_iso()
    saved = save_project(db, project)
    create_brief_version(db, saved, created_by='compile', note='Compiled 12-section brief')
    return saved


@app.get(
    '/api/projects/{project_id}/brief/versions',
    dependencies=[Depends(_authorize_project_access)],
)
def api_list_brief_versions(
    project_id: str,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    return {'project_id': project_id, 'versions': list_brief_versions(db, project_id)}


@app.post(
    '/api/projects/{project_id}/brief/versions',
    dependencies=[Depends(_authorize_project_access)],
)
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


@app.post(
    '/api/projects/{project_id}/brief/versions/{version_id}/restore',
    response_model=ProjectRecord,
    dependencies=[Depends(_authorize_project_access)],
)
def api_restore_brief_version(
    project_id: str,
    version_id: str,
    db: sqlite3.Connection = Depends(get_db),
):
    restored = restore_brief_version(db, project_id, version_id)
    if not restored:
        raise HTTPException(status_code=404, detail='Brief version not found')
    return restored


@app.post(
    '/api/projects/{project_id}/pipeline/start',
    dependencies=[Depends(_authorize_project_access)],
)
def api_start_pipeline(
    project_id: str,
    payload: StartPipelineRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    intel = analyze_project_intelligence(project, db=db)
    if payload.mode == 'verified' and not intel['validation_gate']['ready_for_build']:
        raise HTTPException(
            status_code=409,
            detail={
                'message': 'Development readiness gate blocked pipeline start. Resolve blockers or explicitly choose mode="prototype".',
                'blocking_reasons': intel['validation_gate']['blocking_reasons'],
            },
        )
    job = start_pipeline_job(
        project,
        execute_in_sandbox=payload.execute_in_sandbox,
        max_repair_attempts=payload.max_repair_attempts,
    )
    return {'job_id': job.job_id, 'build_id': job.build_id, 'status': job.status}


@app.get(
    '/api/jobs/{job_id}',
    dependencies=[Depends(_authorize_pipeline_job_access)],
)
def api_get_job(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail='Pipeline job not found')
    return job.to_dict()


@app.get(
    '/api/jobs/{job_id}/stream',
    dependencies=[Depends(_authorize_pipeline_job_access)],
)
async def api_stream_job(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail='Pipeline job not found')
    return EventSourceResponse(stream_job_events(job))


@app.get(
    '/api/jobs/{job_id}/delivery.zip',
    dependencies=[Depends(_authorize_pipeline_job_access)],
)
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


@app.put(
    '/api/projects/{project_id}/sections/{section_key}',
    response_model=ProjectRecord,
    dependencies=[Depends(_authorize_project_access)],
)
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


@app.patch(
    '/api/projects/{project_id}',
    response_model=ProjectRecord,
    dependencies=[Depends(_authorize_project_access)],
)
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


@app.get(
    '/api/projects/{project_id}/export/markdown',
    dependencies=[Depends(_authorize_project_access)],
)
def api_export_markdown(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    release_read(db)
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


@app.get(
    '/api/projects/{project_id}/export/html',
    response_class=HTMLResponse,
    dependencies=[Depends(_authorize_project_access)],
)
def api_export_html(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    release_read(db)
    if not project.sections:
        try:
            project.sections = compile_12_section_brief(project)
        except AIServiceError as exc:
            _raise_ai_http_error(exc)
    return HTMLResponse(content=render_brief_html(project))


@app.get(
    '/api/projects/{project_id}/export/pdf',
    dependencies=[Depends(_authorize_project_access)],
)
def api_export_pdf(project_id: str, db: sqlite3.Connection = Depends(get_db)):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    release_read(db)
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


class RunVerificationRequest(BaseModel):
    build_id: Optional[str] = None
    ensure_running: bool = False


class ChangeImpactRequest(BaseModel):
    change_request: str = Field(..., min_length=3, max_length=8000)
    build_id: Optional[str] = None


@app.get(
    '/api/projects/{project_id}/verification-report',
    dependencies=[Depends(_authorize_project_access)],
)
def api_get_verification_report(
    project_id: str,
    build_id: Optional[str] = None,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    return get_latest_verification_report(db, project, build_id=build_id)


@app.post(
    '/api/projects/{project_id}/verify',
    dependencies=[Depends(_authorize_project_access)],
)
def api_run_project_verification(
    project_id: str,
    request: Request,
    payload: Optional[RunVerificationRequest] = None,
    user: Optional[UserProfile] = Depends(enforce_auth_if_enabled),
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    owner = _resolve_terminal_owner(user, request)
    release_read(db)
    report = run_engineering_verification(
        db,
        project,
        build_id=payload.build_id if payload else None,
        owner_id=owner,
        ensure_running=bool(payload.ensure_running) if payload else False,
    )
    resolved_bid = report.get('build_id')
    if resolved_bid:
        try:
            ws = AgentWorkspace(resolved_bid, persist=True)
            ws.write_file('docs/VERIFICATION_REPORT.md', render_verification_report_markdown(report))
        except Exception:
            pass
    return report


@app.get(
    '/api/projects/{project_id}/verification-report/export',
    dependencies=[Depends(_authorize_project_access)],
)
def api_export_verification_report(
    project_id: str,
    format: str = 'markdown',
    build_id: Optional[str] = None,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    report = get_latest_verification_report(db, project, build_id=build_id)
    safe_name = re.sub(r'[^a-z0-9_-]+', '_', project.title.lower()).strip('_') or 'project'
    if format.strip().lower() == 'json':
        return Response(
            content=json.dumps(report, indent=2),
            media_type='application/json',
            headers={'Content-Disposition': f'attachment; filename="{safe_name}_verification_report.json"'},
        )
    md = render_verification_report_markdown(report)
    return PlainTextResponse(
        content=md,
        headers={'Content-Disposition': f'attachment; filename="{safe_name}_verification_report.md"'},
    )


@app.post(
    '/api/projects/{project_id}/impact-analysis',
    dependencies=[Depends(_authorize_project_access)],
)
def api_project_impact_analysis(
    project_id: str,
    payload: ChangeImpactRequest,
    db: sqlite3.Connection = Depends(get_db),
):
    project = get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail='Project brief not found')
    return analyze_change_impact(
        db,
        project,
        payload.change_request,
        build_id=payload.build_id,
    )
