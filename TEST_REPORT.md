# BriefMind AI — Test Report

Executed: 2026-12-07

## Automated Backend Unit Tests (All Passed)

| Suite | Tests | Result | Coverage |
|---|---:|---|---|
| `backend/tests/test_security_and_tasks.py` | 4 | **PASS** | Approval bypass prevention, edit invalidation of human approval, literal vs candidate evidence verification, runtime isolation refusal without Docker/opt-in, persistent Agent Tasks, versioned Artifacts, real unified file diffs & revert |
| `backend/tests/test_intelligence_and_auth.py` | 3 | **PASS** | Unicode normalization, NetworkX DAG + cycle detection + downstream impact, human validation gate + review audit trail |
| `backend/tests/test_versions_and_pipeline.py` | 2 | **PASS** | Immutable brief version snapshot & restore, pipeline job event stream |
| `backend/tests/test_ai_interface.py` | 3 | **PASS** | Model-generated 12-section brief validation, initial analysis mapping, interview response preservation |
| `backend/tests/test_llm_and_codefolder.py` | 5 | **PASS** | Multi-model registry/router/circuit-breaker, Precision/Recall/F1, workspace path/secret isolation, scaffolds, delivery ZIP, JWT/bcrypt/rate-limiter |
| `backend/tests/test_system_info.py` | 3 | **PASS** | Schema-derived capabilities, non-blocking diagnostics, project-state-derived suggested actions |

## Frontend Utility Tests
- `frontend/src/utils/evaluationLab.mjs`: **18/18** deterministic guardrail checks + micro-averaged Precision/Recall/F1 calculation passed.
- `frontend/src/utils/integrationHealth.mjs`: URL normalization, health parsing, and sanitized diagnostic report generation passed.

## Live Provider Probes Executed
- `gemini-3.5-flash-lite`: **OK** (850.7 ms / 1341.6 ms; tool-calling `ainvoke` verified in 3.44 s).
- `nvidia/nemotron-3.5-lightning-30b-a3b` (NVIDIA NIM): **OK** (466.2 ms).
- `mistralai/mistral-large-4-1t-a52b` (NVIDIA NIM): **OK** (37,850 ms).

## Not Executed in This Environment
- Live PostgreSQL + Redis + Celery integration tests (requires running `docker compose up`).
- Playwright end-to-end browser acceptance tests (requires installing Playwright browsers in a container/host with Playwright).
