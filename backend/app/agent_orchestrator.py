from __future__ import annotations

from contextlib import AsyncExitStack
import asyncio
from functools import lru_cache
import os
import sys
from pathlib import Path
from typing import Any

from .database import get_db_path
from .gemini_client import AIServiceError

BACKEND_ROOT = Path(__file__).resolve().parents[1]
MAX_HISTORY_MESSAGES = 20
MAX_MESSAGE_LENGTH = 16_000
AGENT_INVOKE_TIMEOUT_SECONDS = float(os.getenv('AGENT_INVOKE_TIMEOUT_SECONDS', '300'))

_SAFE_SUBPROCESS_ENV_KEYS = (
    'PATH',
    'PATHEXT',
    'COMSPEC',
    'SYSTEMDRIVE',
    'SYSTEMROOT',
    'WINDIR',
    'TEMP',
    'TMP',
    'APPDATA',
    'LOCALAPPDATA',
    'USERPROFILE',
    'HOMEDRIVE',
    'HOMEPATH',
    'HOME',
    'PYTHONUSERBASE',
    'PYTHONPATH',
    'VIRTUAL_ENV',
)


def _get_llm_router():
    repo_root = str(BACKEND_ROOT.parent)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    try:
        from LLM import ProviderError, get_router
    except ImportError as exc:
        raise AIServiceError('The centralized LLM router is unavailable.', status_code=503) from exc
    return get_router(), ProviderError


BRIEF_COPILOT_SYSTEM_INSTRUCTION = """\
You are BriefMind Agent, an autonomous product-discovery and engineering-specification AI embedded inside BriefMind AI.

You have direct access to BriefMind Project Intelligence MCP tools to inspect and update the active project in SQLite:
- `get_project_context`: Inspect requirements, smart questions, conflicts, clarity score, and brief status.
- `get_brief_sections` / `list_brief_section_schema`: Read compiled 12-section Engineering Brief content and canonical keys.
- `search_project_knowledge`: Search requirements, conflicts, and briefs across this or other BriefMind projects.
- `add_project_requirement` / `update_project_requirement`: Add missing requirements, refine statements, or confirm/flag requirements.
- `add_clarification_question`: Add targeted SmartQuestions when a critical decision needs client input.
- `resolve_project_conflict`: Resolve conflicting requirements cleanly when instructed or confirmed.
- `update_brief_section`: Draft or refine any section of the 12-section Engineering Brief.

RULES:
1. Always call `get_project_context` first when working on a project unless you already inspected it in this turn.
2. Never claim a requirement, question, conflict, or brief section was created/updated unless an MCP tool confirmed it.
3. Ground all requirements and brief edits in real project facts; clearly label open gaps or assumptions rather than inventing client approvals.
4. Keep responses clear, concise, and structured with Markdown summarizing the exact actions taken and findings.
"""


def build_safe_subprocess_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build a clean subprocess env preserving Python/Windows runtime paths without leaking API secrets."""
    env = {
        key: os.environ[key]
        for key in _SAFE_SUBPROCESS_ENV_KEYS
        if key in os.environ and os.environ[key]
    }
    env['PYTHONUTF8'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    if extra:
        env.update(extra)
    return env


def format_history(history: list[dict[str, str]] | None) -> list[tuple[str, str]]:
    items = history or []
    if len(items) > MAX_HISTORY_MESSAGES:
        items = items[-MAX_HISTORY_MESSAGES:]
    formatted: list[tuple[str, str]] = []
    for item in items:
        role = item.get('role', '')
        content = (item.get('content') or '').strip()
        if role not in ('user', 'assistant') or not content:
            continue
        formatted.append((role, content[:MAX_MESSAGE_LENGTH]))
    return formatted


@lru_cache(maxsize=1)
def _load_agent_modules():
    try:
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
        from langchain_mcp_adapters.tools import load_mcp_tools
        from langgraph.prebuilt import create_react_agent
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except ImportError as exc:
        raise AIServiceError(
            'The agent SDK is missing. Install backend requirements to enable Agentic AI.',
            status_code=503,
        ) from exc
    return (
        AIMessage,
        HumanMessage,
        SystemMessage,
        ToolMessage,
        load_mcp_tools,
        create_react_agent,
        ClientSession,
        StdioServerParameters,
        stdio_client,
    )


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return ''.join(
            item.get('text', '')
            for item in content
            if isinstance(item, dict) and isinstance(item.get('text'), str)
        ).strip()
    return ''


def _summarize_args(args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        return {}
    compact: dict[str, Any] = {}
    for key, value in args.items():
        if isinstance(value, str) and len(value) > 160:
            compact[key] = value[:160] + '...'
        else:
            compact[key] = value
    return compact


def _extract_answer_and_trace(
    messages: list[Any],
    initial_count: int,
    tool_server_map: dict[str, str],
    ai_message_cls: type,
    tool_message_cls: type,
) -> tuple[str, list[dict[str, Any]]]:
    new_messages = messages[initial_count:] if initial_count < len(messages) else messages
    trace_by_call_id: dict[str, dict[str, Any]] = {}
    trace_order: list[dict[str, Any]] = []

    for msg in new_messages:
        if isinstance(msg, ai_message_cls):
            for call in getattr(msg, 'tool_calls', None) or []:
                call_id = str(call.get('id') or len(trace_order))
                tool_name = str(call.get('name') or 'unknown_tool')
                entry = {
                    'tool': tool_name,
                    'server': tool_server_map.get(tool_name, 'mcp'),
                    'args': _summarize_args(call.get('args')),
                    'result_preview': '',
                    'status': 'ok',
                }
                trace_by_call_id[call_id] = entry
                trace_order.append(entry)
        elif isinstance(msg, tool_message_cls):
            call_id = str(getattr(msg, 'tool_call_id', '') or '')
            raw_text = _extract_text(getattr(msg, 'content', ''))
            is_err = getattr(msg, 'status', '') == 'error' or '"error"' in raw_text[:80]
            if call_id in trace_by_call_id:
                trace_by_call_id[call_id]['result_preview'] = raw_text[:240]
                if is_err:
                    trace_by_call_id[call_id]['status'] = 'error'
            else:
                tool_name = str(getattr(msg, 'name', '') or 'tool')
                trace_order.append({
                    'tool': tool_name,
                    'server': tool_server_map.get(tool_name, 'mcp'),
                    'args': {},
                    'result_preview': raw_text[:240],
                    'status': 'error' if is_err else 'ok',
                })

    answer = ''
    for msg in reversed(new_messages):
        if isinstance(msg, ai_message_cls):
            text = _extract_text(getattr(msg, 'content', None))
            if text:
                answer = text
                break

    if not answer:
        raise AIServiceError(
            'The LLM provider returned no assistant response. Please retry.',
            status_code=502,
        )

    return answer, trace_order


async def run_langgraph_direct_agent(
    *,
    all_tools: list[Any],
    tool_server_map: dict[str, str],
    system_instruction: str,
    message: str,
    history: list[dict[str, str]] | None = None,
    recursion_limit: int = 42,
    temperature: float = 0.2,
    preferred_model: str | None = None,
    task: str = 'coding',
) -> dict[str, Any]:
    """Run a LangGraph ReAct agent directly against in-process tools (zero Windows stdio teardown crashes)
    through the centralized multi-provider router.
    """
    clean_message = (message or '').strip()
    if not clean_message or len(clean_message) > MAX_MESSAGE_LENGTH:
        raise AIServiceError(
            f'Message must be between 1 and {MAX_MESSAGE_LENGTH} characters.',
            status_code=400,
        )

    (
        AIMessage,
        HumanMessage,
        SystemMessage,
        ToolMessage,
        _load_mcp_tools,
        create_react_agent,
        _ClientSession,
        _StdioServerParameters,
        _stdio_client,
    ) = _load_agent_modules()

    formatted_hist = format_history(history)
    messages: list[Any] = [SystemMessage(content=system_instruction)]
    for role, content in formatted_hist:
        messages.append(
            HumanMessage(content=content) if role == 'user' else AIMessage(content=content)
        )
    messages.append(HumanMessage(content=clean_message))
    initial_count = len(messages)
    router, provider_error = _get_llm_router()
    try:
        routed_model, model_usage = await asyncio.to_thread(
            router.build_agent_chat_model,
            tools=all_tools,
            task=task,
            complexity='high',
            temperature=temperature,
            preferred_model_id=preferred_model,
        )
        agent = await asyncio.to_thread(create_react_agent, routed_model, all_tools)
        result = await asyncio.wait_for(
            agent.ainvoke(
                {'messages': messages},
                config={'recursion_limit': recursion_limit},
            ),
            timeout=AGENT_INVOKE_TIMEOUT_SECONDS,
        )
        answer, tool_trace = _extract_answer_and_trace(
            result.get('messages', []),
            initial_count,
            tool_server_map,
            AIMessage,
            ToolMessage,
        )
        return {
            'answer': answer,
            'tool_trace': tool_trace,
            'model_used': model_usage.get('model_used', 'routed'),
            'fallback_from': model_usage.get('fallback_from', ''),
        }
    except provider_error as exc:
        raise AIServiceError(str(exc), status_code=exc.status_code) from exc
    except asyncio.TimeoutError as exc:
        raise AIServiceError('Agentic AI request exceeded its time limit.', status_code=504) from exc
    except AIServiceError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise AIServiceError(
            f'Agentic AI request failed: {str(exc)[:300]}',
            status_code=502,
        ) from exc


async def run_langgraph_mcp_agent(
    *,
    server_specs: dict[str, dict[str, Any]],
    system_instruction: str,
    message: str,
    history: list[dict[str, str]] | None = None,
    recursion_limit: int = 42,
    temperature: float = 0.2,
    preferred_model: str | None = None,
) -> dict[str, Any]:
    """Run a LangGraph ReAct agent wired to one or more stdio MCP servers with model fallback."""
    clean_message = (message or '').strip()
    if not clean_message or len(clean_message) > MAX_MESSAGE_LENGTH:
        raise AIServiceError(
            f'Message must be between 1 and {MAX_MESSAGE_LENGTH} characters.',
            status_code=400,
        )

    (
        AIMessage,
        HumanMessage,
        SystemMessage,
        ToolMessage,
        load_mcp_tools,
        create_react_agent,
        ClientSession,
        StdioServerParameters,
        stdio_client,
    ) = _load_agent_modules()

    messages: list[Any] = [SystemMessage(content=system_instruction)]
    for role, content in format_history(history):
        messages.append(
            HumanMessage(content=content) if role == 'user' else AIMessage(content=content)
        )
    messages.append(HumanMessage(content=clean_message))
    initial_count = len(messages)

    router, provider_error = _get_llm_router()
    async with AsyncExitStack() as stack:
        all_tools: list[Any] = []
        tool_server_map: dict[str, str] = {}

        for server_name, spec in server_specs.items():
            print(f'[BriefMind Agent] Connecting MCP server: {server_name}', file=sys.stderr)
            params = StdioServerParameters(
                command=spec.get('command', sys.executable),
                args=spec['args'],
                cwd=spec.get('cwd', str(BACKEND_ROOT)),
                env=build_safe_subprocess_env(spec.get('env')),
            )
            read_stream, write_stream = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
            await session.initialize()
            loaded = await load_mcp_tools(session)
            for tool in loaded:
                tool_server_map[tool.name] = server_name
            all_tools.extend(loaded)
            print(f'[BriefMind Agent] Loaded {len(loaded)} tools from {server_name}', file=sys.stderr)

        try:
            routed_model, model_usage = await asyncio.to_thread(
                router.build_agent_chat_model,
                tools=all_tools,
                task='general',
                complexity='high',
                temperature=temperature,
                preferred_model_id=preferred_model,
            )
            agent = await asyncio.to_thread(create_react_agent, routed_model, all_tools)
            result = await asyncio.wait_for(
                agent.ainvoke(
                    {'messages': messages},
                    config={'recursion_limit': recursion_limit},
                ),
                timeout=170.0,
            )
            answer, tool_trace = _extract_answer_and_trace(
                result.get('messages', []),
                initial_count,
                tool_server_map,
                AIMessage,
                ToolMessage,
            )
            return {
                'answer': answer,
                'tool_trace': tool_trace,
                'model_used': model_usage.get('model_used', 'routed'),
            }
        except provider_error as exc:
            raise AIServiceError(str(exc), status_code=exc.status_code) from exc
        except asyncio.TimeoutError as exc:
            raise AIServiceError('Agentic AI request exceeded its time limit.', status_code=504) from exc
        except AIServiceError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise AIServiceError(
                f'Agentic AI request failed: {str(exc)[:300]}',
                status_code=502,
            ) from exc


def briefmind_mcp_server_spec(
    *,
    project_id: str | None = None,
    mode: str = 'readonly',
) -> dict[str, Any]:
    env = {
        'BRIEFMIND_DB_PATH': str(get_db_path()),
        'BRIEFMIND_MCP_MODE': mode,
    }
    if project_id:
        env['BRIEFMIND_PROJECT_ID'] = project_id
    return {
        'command': sys.executable,
        'args': ['-m', 'app.briefmind_mcp_server'],
        'cwd': str(BACKEND_ROOT),
        'env': env,
    }


async def run_project_copilot_agent(
    *,
    project_id: str,
    message: str,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Run the BriefMind Intelligence Agent with read/write tool access to the active project."""
    from .inprocess_mcp_tools import build_intelligence_tools

    scoped_prompt = (
        f'{BRIEF_COPILOT_SYSTEM_INSTRUCTION}\n'
        f'Active BriefMind Project ID: "{project_id}". '
        f'Inspect it first with `get_project_context(project_id="{project_id}")`.'
    )
    tools, server_map = build_intelligence_tools(
        default_project_id=project_id,
        mode='readwrite',
    )
    return await run_langgraph_direct_agent(
        all_tools=tools,
        tool_server_map=server_map,
        system_instruction=scoped_prompt,
        message=message,
        history=history,
        recursion_limit=36,
        task='discovery',
    )


async def run_structured_mcp_agent(
    *,
    prompt: str,
    response_model: type[Any],
    system_instruction: str,
    project_id: str | None = None,
    temperature: float = 0.2,
    recursion_limit: int = 24,
) -> Any:
    """Run a LangGraph ReAct agent connected to BriefMind MCP tools and return a typed Pydantic model."""
    (
        AIMessage,
        HumanMessage,
        SystemMessage,
        ToolMessage,
        load_mcp_tools,
        create_react_agent,
        ClientSession,
        StdioServerParameters,
        stdio_client,
    ) = _load_agent_modules()

    messages = [
        SystemMessage(content=system_instruction),
        HumanMessage(content=prompt),
    ]
    initial_count = len(messages)
    spec = briefmind_mcp_server_spec(project_id=project_id, mode='readonly')
    params = StdioServerParameters(
        command=spec['command'],
        args=spec['args'],
        cwd=spec['cwd'],
        env=build_safe_subprocess_env(spec.get('env')),
    )

    router, provider_error = _get_llm_router()
    async with AsyncExitStack() as stack:
        read_stream, write_stream = await stack.enter_async_context(stdio_client(params))
        session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
        await session.initialize()
        tools = await load_mcp_tools(session)

        try:
            routed_model, model_usage = await asyncio.to_thread(
                router.build_agent_chat_model,
                tools=tools,
                task='discovery',
                complexity='medium',
                temperature=temperature,
            )
            agent = create_react_agent(routed_model, tools)
            result = await asyncio.wait_for(
                agent.ainvoke(
                    {'messages': messages},
                    config={'recursion_limit': recursion_limit},
                ),
                timeout=170.0,
            )
            answer, _tool_trace = _extract_answer_and_trace(
                result.get('messages', []),
                initial_count,
                {},
                AIMessage,
                ToolMessage,
            )
            response = await asyncio.to_thread(
                router.generate_structured,
                task='discovery',
                complexity='medium',
                prompt=f'{prompt}\n\nMCP agent findings:\n{answer}',
                response_model=response_model,
                system_instruction=system_instruction,
                temperature=temperature,
            )
            if response.parsed is None:
                raise AIServiceError('The LLM router returned no validated structured response.')
            return response.parsed
        except provider_error as exc:
            raise AIServiceError(str(exc), status_code=exc.status_code) from exc
        except asyncio.TimeoutError as exc:
            raise AIServiceError('Structured agent request exceeded its time limit.', status_code=504) from exc
        except AIServiceError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise AIServiceError(
                f'Structured agent request failed: {str(exc)[:300]}',
                status_code=502,
            ) from exc

