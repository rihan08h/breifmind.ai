# BriefMind AI — Final Build Report

Date: 2026-12-07

## Summary of Completed Refactor
1. **Hardcoded Logic & Integrity Fixes (`HARDCODED_AUDIT.md`)**:
   - Eliminated automatic `approved=True` on requirement creation, edit, Q&A resolution, conflict resolution, and MCP tool calls.
   - Editing a requirement statement now invalidates prior human approval.
   - Unified clarity calculation into one canonical backend engine (`backend/app/intelligence.py`) with separate booleans (`discovery_complete`, `validation_complete`, `brief_compiled`, `development_ready`, `build_verified`).
   - Separated literal Unicode-normalized evidence verification (`exact_literal`, `verified=True`) from uncertified keyword overlap (`candidate_passage`, `verified=False`).
   - Enforced the development readiness gate (`409 Conflict` with explicit blockers) on `/api/projects/{id}/build` and `/api/projects/{id}/pipeline/start` unless explicit `mode="prototype"` is chosen.
2. **Terminal & Runtime Security (`backend/app/sandbox_runtime.py`)**:
   - Default runtime executes terminal commands inside hardened Docker containers (`--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--network=none`, `--memory=512m`, `--cpus=1.0`, `--pids-limit=64`).
   - When Docker is unavailable, terminal/preview execution is disabled by default with an honest blocker message unless `ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=true` is explicitly set for local dev.
   - WebSocket terminal connections validate Bearer/query JWT tokens when `AUTH_REQUIRED=true`.
3. **Antigravity-Inspired Unified IDE Workbench**:
   - Centralized dark/light CSS design tokens (`frontend/src/index.css`) with neutral charcoal surfaces (`#18191B`, `#202124`, `#1B1C1E`, `#242528`, `#35363A`).
   - Unified persistent shell (`AppShell.jsx`) with Top Toolbar, Left Activity Bar, `Ctrl+K` Command Palette, theme switcher, Auth modal, and live Status Bar.
   - Added **Agent Manager** (`/agents` — `AgentManagerPage.jsx`) backed by persistent `agent_tasks` and versioned `artifacts` tables (`tasks_and_artifacts.py`).
   - Upgraded **Engineering Workbench** (`/build` — `CodeBuilderPage.jsx`, `ChangesPanel.jsx`, `BuildTerminal.jsx`) with Explorer + real Changes/Unified Diffs + Monaco Editor + Split Live Preview + separate bottom Terminal + right Agent Co-Pilot.
   - Refactored **Project Explorer** (`ProjectsPage.jsx`) and **Requirements Register** (`RequirementsPage.jsx`) into compact, token-driven data tables with contextual evidence/review inspectors.
4. **Multi-Provider AI & Reliability**:
   - Structured `LLM/` (Gemini + NVIDIA NIM + Qwen/DeepSeek/Mistral/OpenAI adapters, rolling latency & circuit breaker, LangSmith tracing, P/R/F1 evaluator) and `CodeFolder/` (Architect/Specialist/Reviewer/Repair agents, scaffolds, Docker sandbox, delivery ZIP + S3-compatible `ArtifactStore`).
   - Replaced Windows-crash-prone stdio MCP teardown in coding/copilot loops with fast in-process tools (`inprocess_mcp_tools.py`), added `asyncio.wait_for` + failed-model cooldown + automatic NVIDIA NIM tool-calling failover, and moved `generated_projects/` outside `backend/` so `uvicorn --reload` never drops builds.

## External Infrastructure Required for Full Production Deployment
- **Docker Desktop / Linux Docker Engine** for hardened container sandboxing and `docker compose up --build` (PostgreSQL 16, Redis 7, Celery worker, WeasyPrint).
- **Provider API Keys** in `backend/.env` (`GEMINI_API_KEY`, `NVIDIA_API_KEY`, optional `DASHSCOPE_API_KEY`, `DEEPSEEK_API_KEY`, `MISTRAL_API_KEY`, `OPENAI_API_KEY`, `LANGSMITH_API_KEY`).
- **S3-Compatible Storage** (`S3_BUCKET`, `S3_ENDPOINT_URL`, AWS/R2 credentials) if deploying beyond local filesystem artifact storage.
