# BriefMind AI — Security Posture & Controls

## Enforced Controls
1. **Human-in-the-Loop Approval Separation**:
   - Creating, editing, or AI-resolving a requirement always leaves `approved=False`.
   - Editing requirement wording automatically invalidates prior human approval.
   - MCP tools (`briefmind_mcp_server.py`, `inprocess_mcp_tools.py`) cannot grant `approved=True`.
   - Only `POST /api/projects/{id}/requirements/{req_id}/review` grants human approval and records an immutable row in `requirement_reviews`.
2. **Development Readiness Gate**:
   - `POST /api/projects/{id}/build` and `POST /api/projects/{id}/pipeline/start` reject unapproved/conflicting projects with `409 Conflict` unless the caller explicitly chooses `mode="prototype"`.
3. **Runtime & Terminal Isolation (`backend/app/sandbox_runtime.py`)**:
   - When Docker is ready, terminal commands execute inside hardened ephemeral containers (`--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--network=none`, `--memory=512m`, `--cpus=1.0`, `--pids-limit=64`).
   - When Docker is unavailable, BriefMind **disables terminal and preview execution by default** rather than silently opening an unrestricted host shell. Local developers must explicitly set `ALLOW_UNSAFE_LOCAL_DEV_RUNTIME=true` in `backend/.env` if opting into local dev execution.
   - Generated workspaces block path traversal (`..`, symlinks/escapes, Windows reserved names) and `.env` / secret writes.
   - Subprocess environments strip `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `OPENAI_API_KEY`, and other secrets via `build_safe_subprocess_env()`.
4. **Authentication & Rate Limiting**:
   - `bcrypt` (12 rounds) password hashing, HS256 `PyJWT` access/refresh tokens, RBAC roles (`admin`, `pm`, `engineer`, `client`), and sliding-window rate limiting on `/api/auth/*`.
   - Set `AUTH_REQUIRED=true` and a strong `JWT_SECRET_KEY` in production to enforce authentication on all endpoints including WebSocket terminals.
5. **Credential Hygiene**:
   - API keys remain strictly on the backend and are never exposed by `/api/health`, `/api/system/diagnostics`, or diagnostic exports.
