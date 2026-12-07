# BriefMind AI — Backend (Development Layer)

FastAPI + Pydantic v2 + SQLite (`sqlite3`) state persistence + LangGraph & MCP Agentic AI + Jinja2 & PDF export engine (`fpdf2`).

## Gemini Discovery Workflow & Fallback Client
Structured discovery and brief-generation calls live in [`app/ai_interface.py`](./app/ai_interface.py) and use [`app/gemini_client.py`](./app/gemini_client.py) for resilient automatic model fallback and rate-limit retries:
- `extract_initial_requirements(...)`
- `process_interview_answer(...)`
- `compile_12_section_brief(...)`

## Agentic AI Architecture (LangGraph + Multi-Server MCP)
BriefMind integrates LangGraph ReAct agents ([`app/agent_orchestrator.py`](./app/agent_orchestrator.py)) connected over stdio to two FastMCP servers:
1. **BriefMind Intelligence MCP Server** ([`app/briefmind_mcp_server.py`](./app/briefmind_mcp_server.py)) — reads and searches projects, requirements, questions, conflicts, and 12-section briefs via [`app/knowledge_store.py`](./app/knowledge_store.py), and mutates specs/briefs in `readwrite` Co-Pilot mode (`POST /api/projects/{project_id}/agent`).
2. **Code Workspace MCP Server** ([`app/coding_agent_mcp_server.py`](./app/coding_agent_mcp_server.py)) — safely inspects, creates, updates, searches, and deletes files inside `backend/generated_projects/<build_id>/` (`POST /api/agent/chat`, `POST /api/projects/{project_id}/build`).

Generated builds, conversations, and MCP tool traces are persisted in SQLite (`briefmind.db`) alongside projects and can be previewed, edited, or downloaded as ZIP archives.

Set `GEMINI_API_KEY` in `backend/.env` (see [`.env.example`](./.env.example)).
The key is only used by the backend and is never passed into MCP child subprocesses or frontend settings.

## Run Locally
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Interactive API docs will be available at `http://localhost:8000/docs`.
