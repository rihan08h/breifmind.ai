# BriefMind performance update

This is the complete source tree from your upload with the updates integrated. No previous patches are needed. See UPDATED-FILES.txt for changes relative to the upload.

## Install

Extract into a fresh folder and compare with your working tree before copying changes. Keep your existing Git history, private environment files, databases and generated projects. These are excluded along with dependencies, local tooling caches, build outputs and the old timeout patch. If starting clean, copy backend/.env.example to backend/.env and supply your own configuration. Keep secrets out of Git.

From the project root, with your Python environment activated, run

```sh
python -m pip install -r backend/requirements.txt
cd frontend
npm ci
npm test
npm run build
```

For local development run `python -m uvicorn app.main:app --port 8000` from backend and `npm run dev` from frontend in separate terminals.

## Enable Groq

Set GROQ_API_KEY as a server secret on the Render API and any worker that runs inference. Keep your existing Gemini, NVIDIA, database, authentication, preview and E2B settings. Redeploy those services and rebuild the frontend with its existing API URL. No keys belong in the frontend.

| Optional variable | Default |
| --- | --- |
| GROQ_BASE_URL | https://api.groq.com/openai/v1 |
| GROQ_FAST_MODEL | openai/gpt-oss-20b |
| GROQ_CODE_MODEL | openai/gpt-oss-120b |

After startup check the API's /api/health response for groq_configured and groq_verified_models. The router checks the authenticated /models catalogue and caches results. Allow time for background discovery. If the list stays empty check key permissions, connectivity and model IDs. Catalogue presence alone cannot confirm inference quota. Test one clarification and one approved build and inspect which provider handled each. Configured Gemini and NVIDIA routes remain available for fallback.

## What changed

Simple greetings can stay in the browser. Reused clients, cached model discovery and pooled PostgreSQL connections reduce repeated setup. The central router uses the fast Groq candidate for short tasks and the larger candidate for coding. LangGraph, MCP, validation and preview repair remain in place. Eligible simple approved pages can use a single HTML generation call. File events let the workbench show progress during longer builds.

Local verification passed 125 backend tests, four frontend tests and a production build. Vite warned about the main bundle size. Chromium opened the workbench and handled a greeting without a POST. No live Groq, E2B or production latency benchmark was performed. Measure cold and warm runs separately, recording time to first file, completed generation and working preview. A fast acknowledgement does not measure build completion.
