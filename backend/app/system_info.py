"""Live system capabilities, diagnostics, and project-state-derived suggestions.

Everything returned here is computed from the running backend: schema literals,
the brief section registry, live MCP stdio handshakes, the Gemini model catalogue
visible to the configured key, and the actual project record. Nothing is a
static presentation string for the frontend.
"""
from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
import time
from contextlib import AsyncExitStack
from datetime import datetime, timezone
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from typing import Any, get_args

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from .agent_orchestrator import (
    BACKEND_ROOT,
    briefmind_mcp_server_spec,
    build_safe_subprocess_env,
)
from .ai_interface import BRIEF_SECTIONS
from .database import get_connection
from .gemini_client import (
    AIServiceError,
    candidate_models,
    discover_available_models,
    get_ai_runtime_status,
    get_primary_model,
    probe_model_inference,
)
from .schemas import ProjectRecord, ProvenanceType, RequirementStatus, WorkflowStage

MCP_PROBE_TTL_SECONDS = 120
MCP_PROBE_TIMEOUT_SECONDS = 25

_mcp_cache: dict[str, Any] = {'checked_at': 0.0, 'servers': []}
_mcp_lock = asyncio.Lock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@lru_cache(maxsize=32)
def _module_available(name: str) -> bool:
    try:
        return find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


# --------------------------------------------------------------------------- #
# MCP server registry + live handshake
# --------------------------------------------------------------------------- #

def mcp_server_registry(workspace_root: str | None = None) -> dict[str, dict[str, Any]]:
    """Return launch specs for every stdio MCP server the backend uses."""
    workspace_env = {
        'BRIEFMIND_AGENT_PROJECT_ID': 'diagnostics-probe',
    }
    if workspace_root:
        workspace_env['BRIEFMIND_AGENT_PROJECT_ROOT'] = workspace_root
    return {
        'briefmind-intelligence': briefmind_mcp_server_spec(mode='readonly'),
        'briefmind-code-workspace': {
            'command': sys.executable,
            'args': ['-m', 'app.coding_agent_mcp_server'],
            'cwd': str(BACKEND_ROOT),
            'env': workspace_env,
        },
    }


async def _probe_one_server(name: str, spec: dict[str, Any]) -> dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    started = time.perf_counter()
    result: dict[str, Any] = {
        'name': name,
        'status': 'error',
        'server_name': None,
        'server_version': None,
        'protocol_version': None,
        'tools': [],
        'resources': [],
        'resource_templates': [],
        'latency_ms': None,
        'error': None,
    }
    params = StdioServerParameters(
        command=spec.get('command', sys.executable),
        args=spec['args'],
        cwd=spec.get('cwd'),
        env=build_safe_subprocess_env(spec.get('env')),
    )
    try:
        async with AsyncExitStack() as stack:
            read_stream, write_stream = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
            init = await session.initialize()
            tools = await session.list_tools()
            try:
                resources = await session.list_resources()
                resource_items = [str(item.uri) for item in resources.resources]
            except Exception:
                resource_items = []
            try:
                templates = await session.list_resource_templates()
                template_items = [item.uriTemplate for item in templates.resourceTemplates]
            except Exception:
                template_items = []

            server_info = getattr(init, 'serverInfo', None)
            result.update(
                status='connected',
                server_name=getattr(server_info, 'name', None),
                server_version=getattr(server_info, 'version', None),
                protocol_version=getattr(init, 'protocolVersion', None),
                tools=[
                    {
                        'name': tool.name,
                        'description': (tool.description or '').strip().splitlines()[0]
                        if tool.description
                        else '',
                        'parameters': sorted(
                            (tool.inputSchema or {}).get('properties', {}).keys()
                        ),
                    }
                    for tool in tools.tools
                ],
                resources=resource_items,
                resource_templates=template_items,
            )
    except Exception as exc:  # noqa: BLE001 - surface a sanitized reason
        message = str(exc) or exc.__class__.__name__
        result['error'] = message.splitlines()[0][:240]
    result['latency_ms'] = round((time.perf_counter() - started) * 1000, 1)
    return result


async def probe_mcp_servers(force: bool = False) -> dict[str, Any]:
    """Run a real initialize + list_tools handshake against every MCP server."""
    async with _mcp_lock:
        age = time.time() - _mcp_cache['checked_at']
        if not force and _mcp_cache['servers'] and age < MCP_PROBE_TTL_SECONDS:
            return {
                'checked_at': _mcp_cache['checked_iso'],
                'cached': True,
                'servers': _mcp_cache['servers'],
            }

        if not _module_available('mcp'):
            servers = [
                {'name': name, 'status': 'error', 'error': 'MCP SDK is not installed.', 'tools': []}
                for name in mcp_server_registry()
            ]
        else:
            probe_root = tempfile.mkdtemp(prefix='briefmind-mcp-probe-')
            try:
                registry = mcp_server_registry(workspace_root=probe_root)
                servers = await asyncio.gather(
                    *[
                        asyncio.wait_for(
                            _probe_one_server(name, spec),
                            timeout=MCP_PROBE_TIMEOUT_SECONDS,
                        )
                        for name, spec in registry.items()
                    ],
                    return_exceptions=True,
                )
                normalized = []
                for name, item in zip(registry.keys(), servers):
                    if isinstance(item, BaseException):
                        normalized.append(
                            {
                                'name': name,
                                'status': 'error',
                                'error': 'Handshake timed out'
                                if isinstance(item, asyncio.TimeoutError)
                                else str(item)[:240],
                                'tools': [],
                            }
                        )
                    else:
                        normalized.append(item)
                servers = normalized
            finally:
                shutil.rmtree(probe_root, ignore_errors=True)

        _mcp_cache['checked_at'] = time.time()
        _mcp_cache['checked_iso'] = _utc_now()
        _mcp_cache['servers'] = servers
        return {'checked_at': _mcp_cache['checked_iso'], 'cached': False, 'servers': servers}


# --------------------------------------------------------------------------- #
# Capabilities + diagnostics
# --------------------------------------------------------------------------- #

def _router_status() -> dict[str, Any]:
    try:
        from LLM import get_router, langsmith_status

        return {
            **get_router().status(),
            'langsmith': langsmith_status(),
        }
    except Exception as exc:  # noqa: BLE001
        return {'error': str(exc)[:200], 'providers': [], 'models': []}


def _sandbox_status() -> dict[str, Any]:
    try:
        from CodeFolder.sandbox import docker_available

        return {'docker_cli': bool(shutil.which('docker')), 'daemon_ready': docker_available()}
    except Exception:
        return {'docker_cli': bool(shutil.which('docker')), 'daemon_ready': False}


def _verified_models_list() -> list[dict[str, Any]]:
    """Return only eligible/verified models (Groq appears only after /models verification)."""
    try:
        from LLM import get_router

        router = get_router()
        eligible = router.registry.eligible_models(cached_only=True)
        providers = router.registry.providers
        return [
            {
                'id': m.id,
                'provider': m.provider,
                'provider_name': providers[m.provider].display_name if m.provider in providers else m.provider,
                'model_name': m.model_name,
                'complexity': m.complexity,
                'capabilities': list(m.capabilities),
                'supports_structured_output': m.supports_structured_output,
                'verified': True,
            }
            for m in eligible
        ]
    except Exception:
        return []


def get_capabilities() -> dict[str, Any]:
    ai = get_ai_runtime_status()
    router = _router_status()
    verified_models = _verified_models_list()
    stages = list(get_args(WorkflowStage))
    cached_servers = _mcp_cache.get('servers') or []
    servers_by_name = {item.get('name'): item for item in cached_servers}
    return {
        'service': 'briefmind-backend',
        'generated_at': _utc_now(),
        'workflow_stages': [
            {'key': stage, 'order': index + 1, 'total': len(stages)}
            for index, stage in enumerate(stages)
        ],
        'requirement_statuses': list(get_args(RequirementStatus)),
        'provenance_types': list(get_args(ProvenanceType)),
        'brief_sections': [
            {'number': index, 'key': key, 'title': title}
            for index, (key, title) in enumerate(BRIEF_SECTIONS, start=1)
        ],
        'ai': {
            'provider': ', '.join(ai['configured_providers']) or 'Unconfigured',
            'configured': bool(ai['configured_providers']),
            'primary_model': ai['primary_model'],
            'active_model': router.get('active_model') or ai.get('primary_model'),
            'candidate_models': [ai['primary_model'], *ai['fallback_models']],
            'verified_models': verified_models,
            'groq_configured': ai.get('groq_configured', False),
            'groq_verified_models': ai.get('groq_verified_models', []),
            'sdk_ready': ai.get('genai_sdk_ready', False),
            'agent_sdk_ready': ai.get('agent_sdk_ready', False),
            'router': router,
        },
        'orchestration': {
            'framework': 'LangGraph' if _module_available('langgraph') else None,
            'agent_pattern': 'ReAct (langgraph.prebuilt.create_react_agent)',
            'tool_protocol': 'MCP over stdio' if _module_available('mcp') else None,
        },
        'mcp_servers': [
            {
                'name': name,
                'status': servers_by_name.get(name, {}).get('status', 'not_probed'),
                'server_name': servers_by_name.get(name, {}).get('server_name'),
                'tool_count': len(servers_by_name.get(name, {}).get('tools', [])),
            }
            for name in mcp_server_registry()
        ],
    }


def _database_check() -> dict[str, Any]:
    started = time.perf_counter()
    database = {'engine': 'SQLite', 'status': 'unavailable', 'latency_ms': None, 'tables': {}}
    conn = None
    try:
        conn = get_connection()
        conn.execute('SELECT 1').fetchone()
        for table in ('projects', 'agent_conversations', 'agent_builds'):
            count = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
            database['tables'][table] = count
        database['status'] = 'query_ok'
        database['latency_ms'] = round((time.perf_counter() - started) * 1000, 2)
    except Exception:
        pass
    finally:
        if conn is not None:
            conn.close()
    return database


def collect_diagnostics_sync() -> dict[str, Any]:
    """Fast, synchronous diagnostics snapshot using any cached MCP probe results."""
    ai = get_ai_runtime_status()
    packages = {
        label: _module_available(module)
        for label, module in {
            'LangGraph': 'langgraph',
            'MCP SDK': 'mcp',
            'LangChain MCP Adapters': 'langchain_mcp_adapters',
            'LangChain Google GenAI': 'langchain_google_genai',
            'LangChain Groq': 'langchain_groq',
            'Gemini SDK': 'google.genai',
            'Pydantic': 'pydantic',
            'NetworkX': 'networkx',
            'LangSmith': 'langsmith',
            'Psycopg 3': 'psycopg',
            'Celery': 'celery',
            'Redis client': 'redis',
            'WeasyPrint': 'weasyprint',
            'fpdf2': 'fpdf',
            'Jinja2': 'jinja2',
        }.items()
    }
    if _mcp_cache.get('servers'):
        mcp = {
            'checked_at': _mcp_cache.get('checked_iso'),
            'cached': True,
            'servers': _mcp_cache['servers'],
        }
    else:
        mcp = {
            'checked_at': None,
            'cached': False,
            'servers': [
                {'name': name, 'status': 'not_probed', 'tools': []}
                for name in mcp_server_registry()
            ],
        }
    return {
        'checked_at': _utc_now(),
        'database': _database_check(),
        'provider': {
            'name': ', '.join(ai['configured_providers']) or 'Unconfigured',
            'configured': bool(ai['configured_providers']),
            'primary_model': ai['primary_model'],
            'active_model': ai.get('primary_model'),
            'candidate_models': [ai['primary_model'], *ai['fallback_models']],
        },
        'packages': packages,
        'mcp': mcp,
        'router': _router_status(),
        'sandbox': _sandbox_status(),
        'python_version': sys.version.split()[0],
    }


async def collect_diagnostics(force_mcp: bool = False) -> dict[str, Any]:
    if force_mcp:
        await probe_mcp_servers(force=True)
    return collect_diagnostics_sync()


async def run_model_probe(model: str | None = None) -> dict[str, Any]:
    """Execute a real, minimal inference call on Gemini or any configured router model (e.g. NVIDIA NIM)."""
    target = (model or '').strip()
    if not target:
        from LLM import get_router
        candidates = await asyncio.to_thread(get_router().rank_candidates, task='discovery', require_structured=True)
        if candidates:
            target = candidates[0][0].model_name
    if target:
        try:
            from LLM import get_router

            router = get_router()
            matched = next(
                (
                    m
                    for m in await asyncio.to_thread(router.registry.eligible_models)
                    if m.id == target or m.model_name == target
                ),
                None,
            )
            if not matched and any(m.provider == 'groq' and target in (m.id, m.model_name)
                                   for m in router.registry.models):
                return {'model': target, 'status': 'error', 'latency_ms': None,
                        'error': 'This Groq model is unavailable to the configured account.'}
            if matched and matched.provider != 'gemini':
                provider = router.registry.build_provider(matched.provider)
                return await asyncio.to_thread(provider.probe, matched.model_name)
        except Exception as exc:  # noqa: BLE001
            return {'model': target, 'status': 'error', 'latency_ms': None, 'error': str(exc)[:300]}

    resolved = target or candidate_models()[0]
    try:
        return await asyncio.to_thread(probe_model_inference, resolved)
    except AIServiceError as exc:
        return {'model': resolved, 'status': 'error', 'latency_ms': None, 'error': str(exc)[:300]}


async def list_model_catalogue() -> dict[str, Any]:
    try:
        from LLM import get_router
        registry = get_router().registry
        verified = await asyncio.to_thread(registry.verified_configured_models)
        models = [{'name': item.model_name, 'display_name': item.model_name,
                   'provider': item.provider, 'input_token_limit': item.context_window,
                   'output_token_limit': None} for item in verified]
        return {'status': 'ok', 'models': models, 'error': None}
    except Exception:
        return {'status': 'error', 'models': [], 'error': 'Unable to verify configured model catalogues.'}


# --------------------------------------------------------------------------- #
# Project-state-derived agent actions
# --------------------------------------------------------------------------- #

_NFR_KEYWORDS = (
    'security', 'auth', 'performance', 'scalab', 'availability', 'reliab',
    'privacy', 'compliance', 'accessib', 'non-functional', 'nfr', 'latency',
)
THIN_SECTION_CHARS = 160


def _codes(items, limit: int = 6) -> str:
    codes = [item.code for item in items[:limit]]
    extra = len(items) - limit
    return ', '.join(codes) + (f' (+{extra} more)' if extra > 0 else '')


def suggest_project_actions(project: ProjectRecord) -> list[dict[str, Any]]:
    """Derive the most useful next agent instructions from the live project record."""
    actions: list[dict[str, Any]] = []
    reqs = project.requirements
    req_by_id = {item.id: item for item in reqs}

    open_conflicts = [item for item in project.conflicts if not item.resolved]
    if open_conflicts:
        pairs = '; '.join(
            f'{req_by_id[c.node_a_id].code if c.node_a_id in req_by_id else c.node_a_id} vs '
            f'{req_by_id[c.node_b_id].code if c.node_b_id in req_by_id else c.node_b_id}'
            for c in open_conflicts[:4]
        )
        actions.append({
            'id': 'conflicts',
            'priority': 1,
            'label': f'Analyze {len(open_conflicts)} open conflict' + ('s' if len(open_conflicts) > 1 else ''),
            'reason': f'Unresolved contradictions block compilation ({pairs}).',
            'prompt': (
                f'Analyze the unresolved conflicts ({pairs}). For each, explain the trade-off and add a '
                'clarification question for the client. Do not resolve them on the client\'s behalf.'
            ),
        })

    missing = [item for item in reqs if item.status == 'MISSING']
    if missing:
        actions.append({
            'id': 'gaps',
            'priority': 2,
            'label': f'Clarify {len(missing)} open gap' + ('s' if len(missing) > 1 else ''),
            'reason': f'Missing decisions: {_codes(missing)}.',
            'prompt': (
                f'Review the MISSING requirements {_codes(missing, 12)} and add one focused clarification '
                'question with concrete answer options for each critical decision that has no open question yet.'
            ),
        })

    unverified = [item for item in reqs if item.status == 'UNVERIFIED']
    if unverified:
        actions.append({
            'id': 'assumptions',
            'priority': 3,
            'label': f'Review {len(unverified)} AI assumption' + ('s' if len(unverified) > 1 else ''),
            'reason': f'Unverified items: {_codes(unverified)}.',
            'prompt': (
                f'Audit the UNVERIFIED requirements {_codes(unverified, 12)}. Flag any that contradict client '
                'statements and add clarification questions where client confirmation is required.'
            ),
        })

    categories = ' '.join(f'{item.category} {item.statement}'.lower() for item in reqs)
    if reqs and not any(keyword in categories for keyword in _NFR_KEYWORDS):
        actions.append({
            'id': 'nfr',
            'priority': 4,
            'label': 'Audit non-functional coverage',
            'reason': 'No security, performance, privacy or reliability requirements were found.',
            'prompt': (
                'The project has no non-functional requirements. Propose security, authentication, performance, '
                'privacy and error-handling requirements as UNVERIFIED items with rationale.'
            ),
        })

    blockers_without_deps = [
        item for item in reqs if item.is_blocker and item.status != 'CONFIRMED'
    ]
    if blockers_without_deps:
        actions.append({
            'id': 'blockers',
            'priority': 5,
            'label': f'Unblock {len(blockers_without_deps)} blocker' + ('s' if len(blockers_without_deps) > 1 else ''),
            'reason': f'Blocking requirements not yet confirmed: {_codes(blockers_without_deps)}.',
            'prompt': (
                f'Explain what is needed to confirm the blocking requirements {_codes(blockers_without_deps, 12)} '
                'and which downstream requirements depend on them.'
            ),
        })

    if not project.sections:
        actions.append({
            'id': 'draft_brief',
            'priority': 6,
            'label': 'Draft the 12-section brief',
            'reason': 'No brief sections have been written yet.',
            'prompt': (
                'Draft every section of the 12-section engineering brief from the current requirements, '
                'clearly labelling open gaps and assumptions.'
            ),
        })
    else:
        thin = [
            section for section in project.sections
            if len((section.content or '').strip()) < THIN_SECTION_CHARS
        ]
        if thin:
            names = ', '.join(f'§{s.number} {s.title}' for s in thin[:5])
            actions.append({
                'id': 'thin_sections',
                'priority': 6,
                'label': f'Strengthen {len(thin)} thin section' + ('s' if len(thin) > 1 else ''),
                'reason': f'Sections under {THIN_SECTION_CHARS} characters: {names}.',
                'prompt': (
                    f'Strengthen these thin brief sections using only grounded project facts: {names}.'
                ),
            })

    if not actions:
        actions.append({
            'id': 'handoff',
            'priority': 9,
            'label': 'Prepare build hand-off',
            'reason': 'No open gaps, conflicts or thin sections were detected.',
            'prompt': (
                'Review the project for build readiness and summarize the acceptance criteria and data '
                'entities an engineering team needs to start implementation.'
            ),
        })

    return sorted(actions, key=lambda item: item['priority'])
