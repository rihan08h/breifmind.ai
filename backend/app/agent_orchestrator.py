from __future__ import annotations

from contextlib import AsyncExitStack
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from .database import get_db_path
from .gemini_client import (
    AIServiceError,
    candidate_models,
    clear_failing_active_model,
    create_chat_model,
    is_model_unavailable_error,
    is_rate_limit_error,
    is_transient_unavailable_error,
    record_working_model,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
MAX_HISTORY_MESSAGES = 20
MAX_MESSAGE_LENGTH = 16_000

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
        raise AIServiceError('Gemini returned no assistant response. Please retry.', status_code=502)

    return answer, trace_order


async def _run_openai_compat_mcp_agent(
    *,
    all_tools: list[Any],
    tool_server_map: dict[str, str],
    system_instruction: str,
    formatted_history: list[tuple[str, str]],
    clean_message: str,
    temperature: float,
    max_steps: int = 20,
) -> dict[str, Any] | None:
    """Fail over MCP tool-calling agent execution to configured OpenAI-compatible providers (e.g. NVIDIA NIM)."""
    repo_root = str(BACKEND_ROOT.parent)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    try:
        from openai import AsyncOpenAI
        from LLM import get_router
    except Exception:
        return None

    router = get_router()
    ranked = [
        spec
        for spec, _score in router.rank_candidates(task='frontend', complexity='high')
        if spec.provider != 'gemini'
    ]
    if not ranked:
        return None

    tools_by_name = {t.name: t for t in all_tools}
    oai_tools = []
    for t in all_tools:
        schema = getattr(t, 'args_schema', None)
        if isinstance(schema, dict):
            params = schema
        elif hasattr(schema, 'model_json_schema'):
            params = schema.model_json_schema()
        else:
            params = {'type': 'object', 'properties': {}}
        oai_tools.append({
            'type': 'function',
            'function': {
                'name': t.name,
                'description': (getattr(t, 'description', '') or '')[:500],
                'parameters': params,
            },
        })

    for spec in ranked[:3]:
        prov = router.registry.providers.get(spec.provider)
        if not prov or not prov.configured:
            continue
        print(
            f'[BriefMind Agent] Failing over MCP agent to {spec.provider}:{spec.model_name}',
            file=sys.stderr,
        )
        client = AsyncOpenAI(
            api_key=prov.resolve_api_key(),
            base_url=prov.resolve_base_url(),
            timeout=35.0,
            max_retries=0,
        )
        msgs: list[dict[str, Any]] = [{'role': 'system', 'content': system_instruction}]
        for role, content in formatted_history:
            msgs.append({'role': role, 'content': content})
        msgs.append({'role': 'user', 'content': clean_message})
        tool_trace: list[dict[str, Any]] = []

        try:
            for _step in range(max_steps):
                resp = await client.chat.completions.create(
                    model=spec.model_name,
                    messages=msgs,
                    tools=oai_tools if oai_tools else None,
                    temperature=temperature,
                    max_tokens=4096,
                )
                choice = resp.choices[0].message
                tool_calls = getattr(choice, 'tool_calls', None) or []
                if not tool_calls:
                    answer = (choice.content or '').strip()
                    if answer:
                        return {
                            'answer': answer,
                            'tool_trace': tool_trace,
                            'model_used': f'{spec.provider}:{spec.model_name}',
                        }
                    break

                msgs.append({
                    'role': 'assistant',
                    'content': choice.content or '',
                    'tool_calls': [
                        {
                            'id': tc.id,
                            'type': 'function',
                            'function': {
                                'name': tc.function.name,
                                'arguments': tc.function.arguments or '{}',
                            },
                        }
                        for tc in tool_calls
                    ],
                })

                for tc in tool_calls:
                    t_name = tc.function.name
                    try:
                        parsed_args = json.loads(tc.function.arguments or '{}')
                    except Exception:
                        parsed_args = {}
                    tool_obj = tools_by_name.get(t_name)
                    status = 'ok'
                    if tool_obj is None:
                        out_str = json.dumps({'error': f'Unknown tool: {t_name}'})
                        status = 'error'
                    else:
                        try:
                            raw_out = await tool_obj.ainvoke(parsed_args)
                            out_str = raw_out if isinstance(raw_out, str) else json.dumps(raw_out, default=str)
                        except Exception as tool_exc:  # noqa: BLE001
                            out_str = json.dumps({'error': str(tool_exc)[:300]})
                            status = 'error'
                    tool_trace.append({
                        'tool': t_name,
                        'server': tool_server_map.get(t_name, 'mcp'),
                        'args': _summarize_args(parsed_args),
                        'result_preview': out_str[:240],
                        'status': status,
                    })
                    msgs.append({
                        'role': 'tool',
                        'tool_call_id': tc.id,
                        'content': out_str[:12000],
                    })
        except Exception as exc:  # noqa: BLE001
            print(
                f'[BriefMind Agent] OpenAI-compat fallback {spec.model_name} failed: {str(exc)[:140]}',
                file=sys.stderr,
            )
            continue
    return None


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
) -> dict[str, Any]:
    """Run a LangGraph ReAct agent directly against in-process tools (zero Windows stdio teardown crashes)
    with automatic Gemini cascade and OpenAI-compatible (NVIDIA NIM) tool-calling failover.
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

    last_error: Exception | None = None
    models = candidate_models(preferred_model, auto_discover=True)
    # Prioritize fast, non-stalling flash-lite first so interactive builds complete in seconds
    if 'gemini-3.5-flash-lite' in models:
        models = ['gemini-3.5-flash-lite'] + [m for m in models if m != 'gemini-3.5-flash-lite']
    models = models[:3]
    for model_name in models:
        print(f'[BriefMind Agent] Invoking model {model_name} with {len(all_tools)} tools', file=sys.stderr)
        try:
            llm = create_chat_model(model_name, temperature=temperature, timeout=35)
            agent = create_react_agent(llm, all_tools)
            result = await asyncio.wait_for(
                agent.ainvoke(
                    {'messages': messages},
                    config={'recursion_limit': recursion_limit},
                ),
                timeout=38.0,
            )
            answer, tool_trace = _extract_answer_and_trace(
                result.get('messages', []),
                initial_count,
                tool_server_map,
                AIMessage,
                ToolMessage,
            )
            record_working_model(model_name)
            return {
                'answer': answer,
                'tool_trace': tool_trace,
                'model_used': model_name,
            }
        except asyncio.TimeoutError as exc:
            last_error = exc
            clear_failing_active_model(model_name)
            print(
                f'[BriefMind Agent] Model {model_name} timed out after 65s, cascading to next candidate...',
                file=sys.stderr,
            )
            continue
        except AIServiceError:
            raise
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            err_str = str(exc)
            if (
                is_rate_limit_error(err_str)
                or is_transient_unavailable_error(err_str)
                or is_model_unavailable_error(err_str)
            ):
                clear_failing_active_model(model_name)
                print(
                    f'[BriefMind Agent] Model {model_name} unavailable/busy, cascading: {err_str[:120]}',
                    file=sys.stderr,
                )
                continue
            raise AIServiceError(
                f'Agentic AI request failed: {err_str[:300]}',
                status_code=502,
            ) from exc

    oai_fallback = await _run_openai_compat_mcp_agent(
        all_tools=all_tools,
        tool_server_map=tool_server_map,
        system_instruction=system_instruction,
        formatted_history=formatted_hist,
        clean_message=clean_message,
        temperature=temperature,
    )
    if oai_fallback is not None:
        return oai_fallback

    detail = str(last_error)[:300] if last_error else 'All Gemini and fallback models failed'
    status = 429 if is_rate_limit_error(detail) else 503 if is_transient_unavailable_error(detail) else 502
    raise AIServiceError(f'Agentic AI request failed: {detail}', status_code=status)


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

    captured_result: dict[str, Any] | None = None
    captured_error: AIServiceError | None = None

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

        last_error: Exception | None = None
        for model_name in candidate_models(preferred_model, auto_discover=True):
            print(f'[BriefMind Agent] Invoking model {model_name} with {len(all_tools)} tools', file=sys.stderr)
            try:
                llm = create_chat_model(model_name, temperature=temperature)
                agent = create_react_agent(llm, all_tools)
                result = await agent.ainvoke(
                    {'messages': messages},
                    config={'recursion_limit': recursion_limit},
                )
                answer, tool_trace = _extract_answer_and_trace(
                    result.get('messages', []),
                    initial_count,
                    tool_server_map,
                    AIMessage,
                    ToolMessage,
                )
                record_working_model(model_name)
                captured_result = {
                    'answer': answer,
                    'tool_trace': tool_trace,
                    'model_used': model_name,
                }
                break
            except AIServiceError as exc:
                captured_error = exc
                break
            except Exception as exc:
                last_error = exc
                err_str = str(exc)
                if (
                    is_rate_limit_error(err_str)
                    or is_transient_unavailable_error(err_str)
                    or is_model_unavailable_error(err_str)
                ):
                    clear_failing_active_model(model_name)
                    print(
                        f'[BriefMind Agent] Model {model_name} unavailable/busy, cascading: {err_str[:120]}',
                        file=sys.stderr,
                    )
                    continue
                captured_error = AIServiceError(
                    f'Agentic AI request failed: {err_str[:300]}',
                    status_code=502,
                )
                break

        if captured_result is None and captured_error is None:
            oai_fallback = await _run_openai_compat_mcp_agent(
                all_tools=all_tools,
                tool_server_map=tool_server_map,
                system_instruction=system_instruction,
                formatted_history=formatted_history,
                clean_message=clean_message,
                temperature=temperature,
            )
            if oai_fallback is not None:
                captured_result = oai_fallback
            else:
                detail = str(last_error)[:300] if last_error else 'All Gemini and fallback models failed'
                status = 429 if is_rate_limit_error(detail) else 503 if is_transient_unavailable_error(detail) else 502
                captured_error = AIServiceError(f'Agentic AI request failed: {detail}', status_code=status)

    if captured_error is not None:
        raise captured_error
    assert captured_result is not None
    return captured_result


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
        _AIMessage,
        HumanMessage,
        SystemMessage,
        _ToolMessage,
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
    spec = briefmind_mcp_server_spec(project_id=project_id, mode='readonly')
    params = StdioServerParameters(
        command=spec['command'],
        args=spec['args'],
        cwd=spec['cwd'],
        env=build_safe_subprocess_env(spec.get('env')),
    )

    captured_structured: Any = None
    captured_error: AIServiceError | None = None

    async with AsyncExitStack() as stack:
        read_stream, write_stream = await stack.enter_async_context(stdio_client(params))
        session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
        await session.initialize()
        tools = await load_mcp_tools(session)

        last_error: Exception | None = None
        for model_name in candidate_models(auto_discover=True):
            try:
                llm = create_chat_model(model_name, temperature=temperature)
                agent = create_react_agent(
                    llm,
                    tools,
                    response_format=response_model,
                )
                result = await agent.ainvoke(
                    {'messages': messages},
                    config={'recursion_limit': recursion_limit},
                )
                structured = result.get('structured_response')
                if isinstance(structured, response_model):
                    record_working_model(model_name)
                    captured_structured = structured
                    break
                if structured is not None:
                    validated = response_model.model_validate(structured)
                    record_working_model(model_name)
                    captured_structured = validated
                    break
                raise ValueError('LangGraph agent returned no structured_response.')
            except AIServiceError as exc:
                captured_error = exc
                break
            except Exception as exc:
                last_error = exc
                err_str = str(exc)
                if (
                    is_rate_limit_error(err_str)
                    or is_transient_unavailable_error(err_str)
                    or is_model_unavailable_error(err_str)
                ):
                    print(
                        f'[BriefMind Structured Agent] Model {model_name} unavailable/busy, cascading: {err_str[:120]}',
                        file=sys.stderr,
                    )
                    continue
                captured_error = AIServiceError(
                    f'Gemini Agentic AI structured request failed: {err_str[:300]}',
                    status_code=502,
                )
                break

        if captured_structured is None and captured_error is None:
            detail = str(last_error)[:300] if last_error else 'All Gemini fallback models failed'
            status = 429 if is_rate_limit_error(detail) else 503 if is_transient_unavailable_error(detail) else 502
            captured_error = AIServiceError(
                f'Gemini Agentic AI request failed across fallback models: {detail}',
                status_code=status,
            )

    if captured_error is not None:
        raise captured_error
    return captured_structured

