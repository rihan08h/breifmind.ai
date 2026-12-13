# BriefMind · Fast mode

Based on breifmind.ai (7).zip. This release includes the earlier performance work. Do not apply any earlier latency or timeout patch.

## Run

Keep your original Git history, local environment, database and generated projects. The full archive contains source, tests and a sanitized backend/.env.example. It excludes personal runtime data, dependencies, old patches and build outputs. Install backend/requirements.txt in a virtual environment, then run `python -m uvicorn app.main:app --port 8000` from backend. From frontend run `npm ci` followed by `npm run dev`. Existing installations require no new dependencies.

If using the selective patch instead, run these commands from the original repository in PowerShell. Only apply once. The check leaves files untouched if the base has changed.

```powershell
$patch = "$HOME\Downloads\BriefMind-v7-Fast.patch"
git apply --check $patch
if ($LASTEXITCODE -eq 0) { git apply $patch }
git status --short
```

Restart the backend and frontend. Keep your existing sandbox configuration. Hosted preview access remains subject to the original isolation and production restrictions.

## Try a build

Open an empty project, switch Planning to Fast and select Auto. Enter one of the prompts below. Review the proposed defaults and click Proceed & Build. The result shows local:starter- followed by the route. The two documentation files remain available alongside the source.

| Prompt | Starter | Approval prompt | Approval click to visible preview |
| --- | --- | ---: | ---: |
| build a basic todo app | Browser persistence and CRUD | 114 ms | 1,064 ms |
| build a basic calculator | Decimal arithmetic | 165 ms | 1,090 ms |
| build a basic portfolio | Sample designer profile | 244 ms | 1,253 ms |
| build a basic landing page | Fictional product, FAQ and email | 81 ms | 1,073 ms |
| build a basic dashboard | Sample sales metrics and period selector | 130 ms | 666 ms |

These are individual observations on a local Chromium workbench, using FastAPI, a temporary SQLite database, a fresh project per request and a local HTTP preview of the packaged starters. Measured from Enter to approval control, then from automated approval click to a visible element in the preview frame. Human review time is excluded. They do not predict hosted performance. The list, calculator, navigation, FAQ and chart interactions were also tested at 360px width.

## Routing and controls

Only short, recognized, unqualified requests use cached starter files. Storage is scoped per project. The dashboard writes index.html and metrics.js separately. Editing the proposed requirements, specifying a model or choosing Planning keeps the normal generation paths. Use custom prompts for actual client data, business rules, payments and authentication. E-commerce and full-stack SaaS continue through the coding agent.

Fast mode can run the brief request concurrently with new agent generation. This may increase peak provider load and the brief can consume quota even if the build fails. Set BRIEFMIND_PARALLEL_BRIEF=0 on the backend to serialize those calls. BRIEFMIND_QUICK_PAGE=0 disables both starters and the older single-page optimization. Existing timeout, fallback, approval, validation and preview health checks still apply.

The workbench reports worker timings including generation and validation, remaining brief wait, and preview startup with any repair. These exclude browser rendering and the time before worker dispatch. For hosted testing, measure the entire interaction with the deployment's real provider keys and E2B. No hosted calls were benchmarked here.

## Verification

136 backend tests passed, including Fast routing and concurrent brief coverage. The retry test now checks the existing immediate failover on a 429. Four frontend tests passed and the production build completed with a bundle size warning. Historical project reports and UPDATE.md describe earlier versions.
