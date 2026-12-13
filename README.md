# BriefMind AI

Start with [Fast mode setup and measurements](FAST-MODE.md).

See the [performance update and setup guide](UPDATE.md) for Groq configuration and verification.

**From ambiguous product ideas to validated engineering requirements and executable software workspaces.**

[Live Application](https://bridgemind-ai.onrender.com/) · [Source Code](https://github.com/rihan08h/breifmind.ai) · [Backend Health](https://breifmind-ai.onrender.com/api/health)

**Team 7mod3 | Hackathon Round 2 — Product Implementation**

## Overview

BriefMind AI is an agentic product engineering platform that helps teams turn incomplete client briefs into structured, actionable software specifications. Instead of immediately generating code from a vague prompt, it identifies missing decisions, asks contextual questions and converts the resulting requirements into an engineering brief.

The platform extends this discovery workflow into an integrated development workspace with AI orchestration, source-file management and isolated cloud execution. Its central principle is **clarify before building, validate before declaring success**.

## The Problem

Software projects often begin with incomplete requirements. Important constraints are missed, assumptions become accidental specifications, and developers spend time rebuilding features that do not match client expectations. Single-model AI tools can also fail when a provider is overloaded or returns invalid structured data.

BriefMind addresses these problems by combining adaptive requirement discovery, explicit requirement status, provider-aware AI routing and a cloud development environment in one product.

## Quick Start

1. Open the [live application](https://bridgemind-ai.onrender.com/) in a private browser window. Register or sign in if prompted.
2. Create a new project named `Chocolate Store`.
3. Enter the following sample request:

   > Build a responsive chocolate e-commerce storefront with a product catalog, category filters, a shopping cart and a mock checkout. No real payments are required.

4. Inspect the generated discovery summary and answer the contextual clarification questions.
5. Continue through the requirement review and engineering workflow as available. Inspect generated files in the Explorer if a build succeeds.
6. Open the cloud terminal when the workspace is initialized. Run `pwd` and `ls -la` to verify remote workspace execution.

## Product Capabilities

| Capability | Implementation / evidence |
| --- | --- |
| Adaptive requirement discovery | Initial prompt analysis and contextual clarification questions demonstrated in the deployed interface. |
| Requirement intelligence | Structured requirements, provenance, unresolved decisions and conflict-handling code are implemented. |
| Engineering briefs | A 12-section structured brief generation workflow is implemented; live completion depends on valid inference. |
| Development workbench | Project explorer, editor, AI conversation panel and terminal interface. |
| Multi-provider inference | Gemini and NVIDIA NIM adapters, model registry, task-aware routing and fallback implementation. Consistent live reliability is not yet established. |
| Structured AI validation | Pydantic validation, safe normalization, bounded repair and failure handling in the latest development revision. |
| Cloud execution | E2B sandbox creation, workspace upload and interactive remote terminal execution demonstrated. |
| Authentication | Registration, login, JWT access/refresh sessions, logout and resource ownership code; full production session flows still require verification. |
| Project persistence | PostgreSQL-backed repository and project records; durable restoration of all generated files across restarts requires verification. |
| Application previews | E2B HTTP smoke testing reported successful; secure browser preview routing remains a deployment limitation. |

## System Architecture

```mermaid
flowchart TD
    U[User] --> UI[React Development Workbench]
    UI --> API[FastAPI API and Authorization]
    API --> DB[(PostgreSQL)]
    API --> D[Requirement Discovery and Brief Engine]
    D --> R[Central Model Router]
    API --> A[LangGraph Agent Orchestration]
    A --> R
    R --> G[Google Gemini]
    R --> N[NVIDIA NIM]
    A --> M[MCP Tool Servers]
    M --> C[CodeFolder Workspace and Build Pipeline]
    C --> E[E2B Isolated Sandbox]
    E --> T[Remote Terminal]
    E --> V[Application Startup and Preview Validation]
    T --> UI
    V -. Secure preview routing required .-> UI
```

The architecture separates user-facing state, inference, project persistence, tool execution and untrusted generated applications. Model-provider errors are handled at the inference layer rather than being treated as successful builds.

## Technical Stack

| Layer | Technology |
| --- | --- |
| Frontend | React 19, Vite, JavaScript, Tailwind CSS 4, Zustand |
| Editor and terminal | Monaco Editor, xterm.js, Axios, WebSockets |
| Backend | Python 3.12 (Docker), FastAPI, Uvicorn, Pydantic |
| AI | Google Gen AI SDK, OpenAI-compatible NVIDIA NIM API |
| Orchestration | LangGraph, LangChain, MCP |
| Persistence | PostgreSQL (Supabase in the deployed setup), psycopg, SQLite for local testing |
| Authentication | JWT (HS256), bcrypt, access/refresh sessions |
| Execution | E2B, Docker-based backend packaging |
| Documents | Jinja2, fpdf2, WeasyPrint |
| Deployment | Render Web Service, Render Static Site, GitHub |

## Engineering Highlights

### 1. Evidence-aware requirements

Requirements are represented as typed records rather than free-form chat alone. The workflow distinguishes confirmed client statements from missing decisions and unverified assumptions. Clarification answers update project context, and the engineering brief organizes the resulting specification into 12 sections.

### 2. Resilient AI inference

The `LLM/` layer contains provider adapters, a model registry, health tracking and a centralized router. The latest development changes introduce task-specific inference budgets, structured-output normalization and bounded repair. A failed model response must not be accepted as a valid requirement record. Available models depend on configured credentials and provider capabilities; a model listed in the registry is not automatically a verified inference endpoint.

### 3. Real isolated execution

The `CodeFolder/` pipeline and backend runtime connect development workspaces to E2B rather than requiring an unrestricted host shell. The isolated terminal uses `/home/user/workspace`. Generated applications are untrusted; private browser previews require an appropriately isolated origin and authorization, not exposure through the platform's authenticated origin.

## Repository Guide

```text
breifmind.ai/
├── LLM/                         # Model registry, routing, provider adapters
│   ├── models.json              # Model capability configuration
│   ├── router.py                # Candidate selection and fallback
│   └── providers/               # Gemini and OpenAI-compatible adapters
├── CodeFolder/                  # Engineering agents, build pipeline, workspace
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI application and endpoints
│   │   ├── ai_interface.py      # Discovery, clarification and brief generation
│   │   ├── agent_orchestrator.py
│   │   ├── coding_agent.py
│   │   ├── auth_routes.py
│   │   ├── security.py
│   │   ├── database.py
│   │   ├── repository.py
│   │   └── sandbox_runtime.py   # Isolated cloud runtime
│   ├── tests/                   # Backend regression tests
│   ├── .env.example
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── src/                     # Workbench, API services, state and UI
│   └── package.json
└── render.yaml                  # Optional infrastructure blueprint
```

## Run Locally

Prerequisites: Git, Python 3.12, a Node.js version supported by Vite 6 (Node.js 22 LTS recommended), npm, and authorized AI provider credentials. E2B credentials are required for the cloud sandbox path. Native PDF libraries may be required for local WeasyPrint use; the backend Dockerfile includes its Linux dependencies.

```bash
git clone https://github.com/rihan08h/breifmind.ai.git
cd breifmind.ai
python -m venv .venv
```

Activate the virtual environment: `source .venv/bin/activate` (Linux/macOS) or `source .venv/Scripts/activate` (Windows Git Bash).

**Terminal 1 — Backend**

```bash
cd backend
python -m pip install -r requirements.txt
cp .env.example .env
# Edit .env privately before starting the backend.
python -m uvicorn app.main:app --reload --port 8000
```

API documentation: [http://localhost:8000/docs](http://localhost:8000/docs).

**Terminal 2 — Frontend** (from repository root)

```bash
cd frontend
npm ci
npm run dev
```

Open [http://localhost:5173](http://localhost:5173). The default backend URL is `http://localhost:8000`; override with `VITE_API_BASE_URL` when needed.

### Configuration

Set server-side values in `backend/.env` for local development or the Render backend environment for deployment. Do not commit secrets.

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY` | Gemini access |
| `GEMINI_MODEL` | Optional preferred Gemini model; must be accessible |
| `NVIDIA_API_KEY` | NVIDIA NIM access |
| `E2B_API_KEY` | Isolated cloud execution |
| `DATABASE_URL` | PostgreSQL connection for production |
| `JWT_SECRET_KEY` | Private signing secret for authentication |
| `AUTH_REQUIRED` | Set `true` for authenticated production |
| `CORS_ORIGINS` | Exact permitted frontend origin(s) |
| `PREVIEW_BASE_DOMAIN` | Isolated preview domain, only with valid routing and TLS |
| `ALLOW_UNSAFE_LOCAL_DEV_RUNTIME` | Keep `false` in production |
| `VITE_API_BASE_URL` | Frontend-only public backend URL |

Use `backend/.env.example` as the configuration reference. Generate a private JWT secret with `python -c "import secrets; print(secrets.token_hex(64))"`. Never expose provider keys or JWT signing secrets in browser configuration, source control or screenshots.

## Testing and Verification

From the repository root (use an isolated local test database, never production PostgreSQL):

```bash
cd backend
python -m unittest discover -s tests -v
```

From the repository root in a separate terminal:

```bash
cd frontend
npm ci
npm run build
```

| Check | Latest reported result |
| --- | --- |
| Backend regression suite | 81 tests passed in the latest development verification |
| Frontend production build | Passed; existing large-chunk warning |
| Real E2B smoke test | Sandbox creation, upload, terminal command, HTTP health and cleanup passed in an earlier verification |
| Live AI workflows | Intermittent: a four-category workflow succeeded, but subsequent discovery attempts timed out |
| Full production end-to-end flow | Not yet consistently verified |

These results reflect team development-tool reports, not independent certification. Test counts and runtime behavior should be reproduced against the revision being evaluated.

## Known Limitations

- External AI availability and response latency vary; fallback cannot guarantee successful inference during widespread outages.
- The full requirement-to-running-application workflow is not yet consistently verified across project types.
- Secure public-facing previews require isolated browser origin routing and TLS configuration; a sandbox HTTP health check alone does not verify this feature.
- Production authentication, session restoration and durable generated-file recovery still require complete end-to-end verification.

## Round 3 Roadmap

1. **Reliable multi-model orchestration:** measure and improve inference latency, fallback recovery and schema-validation success across representative product requests.
2. **Traceable engineering specifications:** complete the approval gate, conflict resolution, requirement dependencies and evidence-linked 12-section brief export.
3. **Validated application delivery:** connect approved requirements to code generation, automated startup checks, controlled build repair and secure E2B browser previews.

## Team 7mod3

| Member | Role |
| --- | --- |
| Rihan Hundekar | Team Lead |
| Manish Medar | Team Member |
| Pattan Abrar Malik | Team Member |

---

**BriefMind AI — clarify the intent, validate the specification, build with confidence.**
