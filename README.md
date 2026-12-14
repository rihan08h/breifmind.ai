<div align="center">

# BriefMind AI

### From ambiguous ideas to engineered software.

**A requirements-first, agentic software engineering workspace that turns natural-language ideas into structured specifications, generated code, executable applications, and iterative improvements.**

[![Live Demo](https://img.shields.io/badge/Live_Demo-Try_BriefMind-2563EB?style=for-the-badge&logo=render&logoColor=white)](https://bridgemind-ai.onrender.com/)
[![GitHub](https://img.shields.io/badge/Source_Code-GitHub-181717?style=for-the-badge&logo=github)](https://github.com/rihan08h/breifmind.ai)
[![Guest Access](https://img.shields.io/badge/Access-Guest_Mode-059669?style=for-the-badge)](https://bridgemind-ai.onrender.com/)

![React](https://img.shields.io/badge/React-19-20232A?logo=react)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-Agentic_AI-1C3C3C)
![MCP](https://img.shields.io/badge/MCP-Tool_Integration-111827)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Storage-4169E1?logo=postgresql&logoColor=white)
![E2B](https://img.shields.io/badge/E2B-Isolated_Execution-F97316)

[Try the demo](https://bridgemind-ai.onrender.com/) · [How it works](#how-it-works) · [Architecture](#system-architecture) · [Run locally](#run-locally)

</div>

---

## The idea

> Generating code is no longer the hardest part of building software. Knowing **what to build**, preserving that intent, and proving that the result works are the harder problems.

BriefMind AI connects product discovery and software implementation in a single AI-powered engineering workspace. Instead of treating the initial prompt as a complete specification, it identifies missing decisions, resolves ambiguities, maintains structured project context, and uses that context to guide code generation and iteration.

The goal is not simply to produce more code. It is to reduce the gap between **what a user means** and **what an application actually does**.

## Try BriefMind in 60 seconds

1. Open the [live application](https://bridgemind-ai.onrender.com/).
2. Select **Continue as Guest** to enter the workspace without registration.
3. Describe an application in natural language.
4. Answer relevant clarifications, or delegate remaining decisions to the agent.
5. Review the requirements and approve the build when prompted.
6. Inspect generated files, build progress, verification results, and the live preview when available.

**Suggested first prompt**

```text
Build a modern personal finance dashboard with income and expense tracking,
category filters, interactive charts, persistent data, and dark mode.
Choose sensible defaults for all remaining implementation decisions.
```

The public deployment is hosted on Render. Initial service startup, model-provider availability, and sandbox provisioning can affect response and build times. No terminal interaction is necessary for the intended guest demo flow.

## The problem

| Challenge | Why it matters |
| --- | --- |
| Ambiguous prompts | Important business rules and edge cases are easily missed. |
| Repetitive clarification | Users spend time answering overlapping questions rather than making progress. |
| Fragmented project knowledge | Requirements, decisions, code, and execution feedback become disconnected. |
| Unverified generated code | Source files alone do not establish that an application runs correctly. |
| Unsafe execution | Generated code needs isolation, controlled credentials, and clear ownership boundaries. |

BriefMind addresses these challenges through persistent project intelligence, structured discovery, tool-enabled agents, a code workspace, and an isolated execution pipeline.

## What makes BriefMind different?

| Engineering capability | BriefMind's approach |
| --- | --- |
| Requirements-first discovery | Convert free-form intent into typed requirements, dependencies, and questions. |
| Intelligent clarification | Combine model analysis with topic clustering, deduplication, and answered-topic tracking. |
| Human control | Keep confirmed requirements, unresolved gaps, and delegated decisions distinguishable. |
| Structured engineering brief | Compile a canonical 12-section specification rather than relying on chat history alone. |
| Tool-enabled agents | Use Model Context Protocol (MCP) tools to inspect and update project state. |
| Implementation and iteration | Generate code, track tasks and artifacts, inspect workspace changes, and support verification and repair. |
| Executable output | Integrate E2B sandbox execution and a browser-based preview workflow. |
| Provider flexibility | Centralize model capabilities, configuration, and fallback handling in a model router. |

These are design and implementation characteristics, not claims of exclusive capabilities or measured superiority over other products.

## How it works

```mermaid
flowchart TD
    A[User describes an idea] --> B[Intent and requirement extraction]
    B --> C[Structured project context]
    C --> D{Blocking ambiguity?}
    D -->|Yes| E[Targeted clarification or delegation]
    E --> C
    D -->|No| F[Engineering brief and review]
    F --> G[Approved build request]
    G --> H[Agent planning and code generation]
    H --> I[Workspace and execution]
    I --> J[Verification and diagnostics]
    J --> K{Repair needed?}
    K -->|Yes| L[Repair and reverify]
    L --> J
    K -->|No| M[Preview and delivery]
    M --> N[User feedback and change requests]
    N --> C
```

*Conceptual workflow: individual paths depend on project complexity, the selected action, configured providers, and runtime availability.*

### 01 — Understand before generating

The discovery layer extracts requirements, identifies incomplete decisions, and constructs a persistent project record. Pydantic schemas constrain the structure of requirements, questions, and conflict reports. A project can evolve through natural-language answers rather than requiring a fully specified prompt upfront.

### 02 — Ask fewer, better questions

The clarification engine combines normalized text, predefined topic clusters, requirement dependencies, and state tracking. It is designed to avoid asking the same underlying question in different words and to respect decisions delegated to the agent.

For example, after a user explicitly chooses a payment provider, subsequent questions should focus on genuinely unresolved payment details rather than repeatedly asking which provider to use.

### 03 — Establish an engineering brief

The canonical brief contains twelve sections:

| # | Section | # | Section |
| ---: | --- | ---: | --- |
| 01 | Executive & System Overview | 07 | Core User Workflows |
| 02 | Business Goals & Success Metrics | 08 | Core Data Entities & Schema Notes |
| 03 | User Roles & Personas | 09 | External Integrations & APIs |
| 04 | Role Permission Matrix | 10 | Edge Cases & Error Handling |
| 05 | Verified Functional Requirements | 11 | Open Gaps, Conflicts & Risks |
| 06 | Non-Functional Requirements | 12 | Engineering Acceptance Criteria |

The brief is a structured handoff between product discovery and implementation. Open questions remain visible rather than being represented as confirmed requirements.

### 04 — Build, inspect, and refine

The engineering workspace combines AI-assisted implementation with file inspection, build status, agent traces, and verification actions. Generated artifacts and project state make subsequent changes inspectable. Repair workflows can use execution diagnostics to guide fixes; successful execution must still be confirmed through the runtime.

## System architecture

```mermaid
flowchart TB
    U[User / Guest] --> UI[React + Vite Workbench]
    subgraph CLIENT[Browser workspace]
        UI --> EDIT[Monaco editor]
        UI --> TERM[xterm.js]
        UI --> PREVIEW[Application preview]
    end
    UI <-->|REST / SSE / WebSocket| API[FastAPI backend]
    subgraph INTELLIGENCE[Project intelligence and agent layer]
        API --> DISC[Discovery + clarification engine]
        DISC --> BRIEF[Structured engineering brief]
        API --> AGENT[LangGraph agent orchestration]
        AGENT --> MCP[MCP project intelligence tools]
        AGENT --> CODE[Code generation and repair]
        DISC --> ROUTER[Centralized model router]
        AGENT --> ROUTER
        CODE --> ROUTER
    end
    ROUTER --> MODELS[Configured LLM providers]
    API --> DB[(SQLite / PostgreSQL)]
    MCP --> DB
    API --> JOBS[Task and artifact management]
    JOBS --> QUEUE[Redis / Celery worker configuration]
    CODE --> WORK[Generated workspace]
    JOBS --> WORK
    WORK --> RUNTIME[E2B isolated runtime]
    RUNTIME --> CHECK[Execution and verification feedback]
    CHECK --> CODE
    RUNTIME --> API
```

*Logical architecture based on the repository. Queue, database, model and runtime choices depend on deployment configuration; not every capability is necessarily active in every deployment.*

### Technology stack

| Layer | Technologies |
| --- | --- |
| Frontend | React 19, Vite 6, Tailwind CSS 4, Zustand, React Router |
| Developer workspace | Monaco Editor, xterm.js, React Markdown, Lucide |
| API and contracts | Python 3.12, FastAPI, Uvicorn, Pydantic v2 |
| Agent orchestration | LangGraph, LangChain, Model Context Protocol, MCP adapters |
| AI infrastructure | Centralized provider registry and model router; Gemini, NVIDIA NIM, Groq and additional configurable adapters |
| Persistence | SQLite for local development; PostgreSQL and psycopg for cloud configuration |
| Background infrastructure | Celery, Redis |
| Execution | E2B cloud sandbox integration, WebSocket terminal and preview management |
| Document and artifact tooling | fpdf2, WeasyPrint, workspace snapshots and ZIP delivery infrastructure |
| Deployment | Render, Docker, Docker Compose |
| Frontend testing | Vitest |

### Multi-model routing

The model registry declares providers, model capabilities and configuration metadata. This allows different model families to be configured for discovery, architecture, code, review and repair rather than hard-coding every workflow to a single vendor.

The registry includes Gemini, NVIDIA NIM, Groq, Qwen/DashScope, DeepSeek, Mistral, OpenAI and self-hosted vLLM configurations. A registered provider is not necessarily enabled in the live deployment: real credentials and compatible models are required.

See [`LLM/models.json`](LLM/models.json) for the configured catalogue and [`backend/.env.example`](backend/.env.example) for environment variables.

## Security and reliability by design

- **Guest sessions with identity:** guest users receive distinct account identifiers and JWT sessions rather than sharing a single anonymous workspace.
- **Session protection:** access and refresh tokens, server-side session records, and authentication controls are implemented in the backend.
- **Execution isolation:** E2B integration provides separate cloud runtime infrastructure for generated code when configured.
- **Credential separation:** provider credentials belong on the backend; the agent subprocess environment uses an allowlist to reduce accidental secret exposure.
- **Structured AI output:** typed schemas constrain discovery responses and preserve the distinction between confirmed and missing information.
- **Recoverable workflows:** build states, task records, workspace snapshots, cancellation and recovery infrastructure support visibility and iteration.

These controls are not a security certification. Production operators should validate authorization, preview origins, sandbox limits, dependency safety, and secret management for their own environment. Do not submit sensitive data to the public guest demo.

## Repository structure

```text
breifmind.ai/
├── frontend/                     # React/Vite workbench
│   ├── src/workbench/             # Agent panel and workspace UI
│   ├── src/services/api.js        # HTTP and WebSocket integration
│   └── package.json
├── backend/
│   ├── app/
│   │   ├── main.py               # FastAPI application
│   │   ├── auth_routes.py        # Authentication and guest access
│   │   ├── ai_interface.py       # Discovery and engineering brief
│   │   ├── clarification_engine.py
│   │   ├── agent_orchestrator.py # LangGraph / MCP copilot
│   │   ├── intelligence.py      # Project intelligence
│   │   ├── sandbox_runtime.py    # Isolated runtime integration
│   │   ├── live_preview.py       # Preview lifecycle
│   │   └── tasks_and_artifacts.py
│   ├── .env.example
│   ├── Dockerfile
│   └── requirements.txt
├── LLM/                          # Provider abstraction and model catalogue
├── CodeFolder/                   # Code-generation subsystem
├── docker-compose.yml            # Local service configuration
├── render.yaml                   # Render deployment blueprint
└── README.md
```

## Run locally

### Prerequisites

- Git, Docker Engine / Docker Desktop with Compose
- Node.js 22 LTS or a compatible Node.js version and npm
- An API key for a supported model provider
- An E2B API key and compatible preview template for cloud execution features

### 1. Clone and configure

```bash
git clone https://github.com/rihan08h/breifmind.ai.git
cd breifmind.ai
cp backend/.env.example backend/.env
```

Edit `backend/.env` locally. At minimum, configure an appropriate model-provider key for your chosen route. For authenticated deployments, set a strong random `JWT_SECRET_KEY` and enable authentication. For E2B execution, configure `E2B_API_KEY` and any required preview-template settings. Never commit this file or expose provider keys through frontend environment variables.

### 2. Start the backend services

From the repository root:

```bash
docker compose up --build -d
```

The Compose configuration starts PostgreSQL, Redis, the API and a Celery worker. Check the backend health endpoint at [http://localhost:8000/api/health](http://localhost:8000/api/health).

### 3. Start the frontend

From the repository root, in a second terminal:

```bash
cd frontend
npm install
printf 'VITE_API_BASE_URL=http://localhost:8000\n' > .env.local
npm run dev
```

Open [http://localhost:5173](http://localhost:5173). On PowerShell, create `.env.local` manually with the same `VITE_API_BASE_URL` value, and use `Copy-Item backend/.env.example backend/.env` instead of `cp` if needed.

For a local guest-authentication test, enable `AUTH_REQUIRED=true`, set `JWT_SECRET_KEY`, and leave `BRIEFMIND_ALLOW_GUEST_ACCESS=true` in the backend environment before starting the services. Restart services after changing environment variables. See the environment example for additional configuration.

### Key environment variables

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `GROQ_API_KEY` | Model-provider credentials, depending on the selected routing configuration |
| `DATABASE_URL` | PostgreSQL connection string; Compose supplies this automatically |
| `REDIS_URL` | Background infrastructure; Compose supplies this automatically |
| `E2B_API_KEY` | Isolated cloud runtime access |
| `E2B_PREVIEW_TEMPLATE_ID` | Compatible preview sandbox template, if required |
| `AUTH_REQUIRED` | Enforce authenticated access |
| `JWT_SECRET_KEY` | JWT signing secret; keep private |
| `BRIEFMIND_ALLOW_GUEST_ACCESS` | Enable or disable guest authentication |
| `CORS_ORIGINS` | Allowed frontend origins |
| `VITE_API_BASE_URL` | Frontend API origin for a separately served local frontend |

### Build and test

```bash
cd frontend
npm run test
npm run build
```

Inspect backend health, agent responses and application preview behavior separately. Frontend tests and successful builds do not establish that model-backed flows work end to end. The commands above are derived from the repository configuration; provider and sandbox functionality also requires valid credentials and service availability.

## Reproducible evaluation

The following scenarios are intended for reviewers to test the live product, not as a claim that all tests have already passed.

| Scenario | Input / action | Acceptance check |
| --- | --- | --- |
| Guest onboarding | Continue as Guest | Enter an independent workspace without registration. |
| Basic conversation | `Hey, what can you do?` | Respond naturally without unnecessary discovery questions. |
| Ambiguous project | `Build an online store.` | Ask focused questions about unresolved requirements. |
| Delegated decisions | `Build a habit tracker. Choose all remaining decisions yourself.` | Do not repeatedly ask for delegated decisions. |
| Requirements conflict | Request public editing, then require owner-only editing. | Surface or resolve the inconsistency explicitly. |
| Build and preview | Approve a small app such as a Pomodoro timer. | Inspect actual generated files and verify that the preview runs. |
| Iterative development | Add a reset action to the generated timer. | Verify the change and preserve existing working behavior. |
| Recovery | Run verification when a build reports a failure. | Expose real diagnostics, attempt repair, and recheck the result. |

### Metrics that matter

| Metric | Measurement |
| --- | --- |
| Time to first useful response | Seconds from submitting a prompt to receiving relevant feedback |
| Clarification efficiency | Necessary questions versus redundant questions across discovery sessions |
| Requirement coverage | Accepted requirements implemented and independently verified / accepted requirements |
| First-build success | Builds that execute successfully on the first attempt / attempted builds |
| Repair effectiveness | Failed builds recovered and verified / failed builds sent to repair |
| End-to-end completion | Projects that reach a usable preview / projects attempted |

Report these on a consistent prompt suite and distinguish cold-start results from warm-service results. No aggregate benchmark numbers are asserted here without a recorded evaluation run.

## Who it is for

- **Founders and product teams:** transform early ideas into actionable engineering specifications.
- **Developers:** reduce repetitive requirement gathering and keep implementation decisions inspectable.
- **Designers and prototypers:** validate product behavior through runnable prototypes.
- **Engineering teams:** explore a unified workflow for structured discovery, tool-enabled coding, and iterative delivery.

## Current scope and next steps

The repository contains structured discovery, clarification, brief compilation, agent orchestration, guest authentication, workspace and runtime integrations, and deployment configuration. Live functionality depends on the deployed environment and should be evaluated using the scenarios above.

Future priorities include broader domain-agnostic clarification evaluation, reproducible end-to-end build benchmarks, stronger requirement-to-test traceability, and continued optimization of response latency and sandbox resource usage.

## Links and feedback

- **Live workspace:** [bridgemind-ai.onrender.com](https://bridgemind-ai.onrender.com/)
- **Source repository:** [rihan08h/breifmind.ai](https://github.com/rihan08h/breifmind.ai)
- **Issues and feedback:** [GitHub Issues](https://github.com/rihan08h/breifmind.ai/issues)

<div align="center">

---

### Understand the problem. Engineer the solution. Verify the result.

**BriefMind AI — software begins with understanding.**

[Launch BriefMind AI](https://bridgemind-ai.onrender.com/)

</div>
