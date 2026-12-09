# BriefMind AI — Backend (Development Layer)

FastAPI + Pydantic v2 + SQLite (`sqlite3`) state persistence + LangGraph & MCP Agentic AI + Jinja2 & PDF export engine (`fpdf2`).

## Centralized AI Routing
Structured discovery, brief-generation, MCP-agent, and code-generation calls use the shared [`LLM/router.py`](../LLM/router.py) route. Configured Gemini and NVIDIA NIM models are checked against each provider's live model catalogue; transient provider errors and timeouts receive bounded retries before failover:
- `extract_initial_requirements(...)`
- `process_interview_answer(...)`
- `compile_12_section_brief(...)`

## Agentic AI Architecture (LangGraph + Multi-Server MCP)
BriefMind integrates LangGraph ReAct agents ([`app/agent_orchestrator.py`](./app/agent_orchestrator.py)) connected over stdio to two FastMCP servers:
1. **BriefMind Intelligence MCP Server** ([`app/briefmind_mcp_server.py`](./app/briefmind_mcp_server.py)) — reads and searches projects, requirements, questions, conflicts, and 12-section briefs via [`app/knowledge_store.py`](./app/knowledge_store.py), and mutates specs/briefs in `readwrite` Co-Pilot mode (`POST /api/projects/{project_id}/agent`).
2. **Code Workspace MCP Server** ([`app/coding_agent_mcp_server.py`](./app/coding_agent_mcp_server.py)) — safely inspects, creates, updates, searches, and deletes files inside `backend/generated_projects/<build_id>/` (`POST /api/agent/chat`, `POST /api/projects/{project_id}/build`).

Generated builds, conversations, and MCP tool traces are persisted in SQLite (`briefmind.db`) alongside projects and can be previewed, edited, or downloaded as ZIP archives.

Set `GEMINI_API_KEY` and/or `NVIDIA_API_KEY` in `backend/.env` (see [`.env.example`](./.env.example)).
Provider credentials are only used by the backend and are never passed into MCP child subprocesses or frontend settings. A build is marked ready only after its generated files are synchronized, its preview starts, and the preview returns a successful HTTP health response.

Production previews are deliberately disabled until a dedicated `PREVIEW_BASE_DOMAIN` is routed to the service with valid TLS and cross-origin preview routing is implemented and verified. Setting the domain value alone does not enable public previews. Isolated E2B terminals remain available independently.

## Run Locally
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Interactive API docs will be available at `http://localhost:8000/docs`.
