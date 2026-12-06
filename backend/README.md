# BriefMind AI — Backend (Development Layer)

FastAPI + Pydantic v2 + SQLite (`sqlite3`) state persistence + Jinja2 & PDF export engine (`fpdf2`).

## AI Team Boundary
All AI logic is isolated in [`app/ai_interface.py`](./app/ai_interface.py):
- `extract_initial_requirements(...)`
- `process_interview_answer(...)`
- `compile_12_section_brief(...)`

The AI / Prompt Architect can plug LangGraph / OpenAI / structured outputs directly into those three functions without modifying API routes, persistence, validation gate logic, or PDF export.

## Run Locally
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Interactive API docs will be available at `http://localhost:8000/docs`.
