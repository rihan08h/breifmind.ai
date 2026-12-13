# BriefMind AI — System Architecture

## Repository Layout
```
breifmind.ai/
├── frontend/                   # Single unified React 19 + Vite + Monaco + xterm.js workbench
│   └── src/
│       ├── index.css           # Centralized dark/light Antigravity design tokens
│       ├── components/
│       │   ├── AppShell.jsx    # Persistent IDE shell (Top Bar, Activity Bar, Command Palette, Status Bar)
│       │   ├── BuildTerminal.jsx
│       │   ├── AgentToolTrace.jsx
│       │   └── workbench/ChangesPanel.jsx
│       ├── pages/
│       │   ├── AgentManagerPage.jsx   (/agents)
│       │   ├── WorkspacePage.jsx      (/)
│       │   ├── RequirementsPage.jsx   (/requirements)
│       │   ├── ProjectsPage.jsx       (/projects)
│       │   ├── CodeBuilderPage.jsx    (/build)
│       │   ├── BriefEditorPage.jsx    (/brief)
│       │   ├── EvaluationPage.jsx     (/evaluation)
│       │   └── SettingsPage.jsx       (/settings)
│       ├── services/api.js
│       ├── store/useAppStore.js
│       └── utils/
├── backend/                    # FastAPI API Gateway, Intelligence, Auth, MCP, Runtime
│   └── app/
│       ├── main.py             # REST + SSE + WebSocket endpoints
│       ├── auth_routes.py      # Register, Login, Refresh, Me (bcrypt + PyJWT + rate limit)
│       ├── security.py         # Password hashing, JWT signing, sliding-window rate limiter
│       ├── intelligence.py     # Canonical clarity, Unicode literal evidence, NetworkX DAG, readiness gate
│       ├── tasks_and_artifacts.py  # Persistent agent tasks, versioned artifacts, unified file diffs
│       ├── agent_orchestrator.py   # LangGraph ReAct + OpenAI-compatible (NVIDIA NIM) tool-calling failover
│       ├── inprocess_mcp_tools.py  # Fast in-process workspace & intelligence tools
│       ├── briefmind_mcp_server.py # Standalone FastMCP Intelligence server (stdio)
│       ├── coding_agent_mcp_server.py # Standalone FastMCP Workspace server (stdio)
│       ├── sandbox_runtime.py  # Hardened Docker terminal & preview supervisor
│       ├── pipeline_jobs.py    # Phase B/C job runner + SSE stream
│       ├── pg_store.py         # PostgreSQL + Psycopg 3 JSONB schema & SQLite migrator
│       └── celery_worker.py    # Redis-backed Celery worker
├── LLM/                        # Multi-model provider layer & intelligent router
│   ├── models.json             # Declarative registry (Gemini, NVIDIA NIM, Qwen, DeepSeek, Mistral, OpenAI)
│   ├── registry.py, router.py, health.py, observability.py
│   ├── providers/              # gemini.py, openai_compat.py
│   └── evaluation/evaluator.py # Precision / Recall / F1
├── CodeFolder/                 # Phase B/C/D Agentic Software Engineering
│   ├── agents/                 # Architect, Frontend, Backend, Database, Testing, Reviewer, Repair
│   ├── templates/              # React-Vite & FastAPI scaffolds
│   ├── workspace/              # Path-traversal & secret-file guarded workspace manager
│   ├── sandbox/docker_runner.py
│   ├── pipeline/build_loop.py
│   └── delivery/               # ZIP packager + S3-compatible ArtifactStore
├── generated_projects/         # Isolated generated project workspaces (outside backend/ watch dir)
└── _archive/                   # Archived legacy RetinaAI, Streamlit, and patch files (non-production)
```
