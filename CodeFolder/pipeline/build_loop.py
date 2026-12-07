"""Phase B -> Phase C Build, Test, and Self-Healing Repair Pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ..agents import ArchitecturePlan, EngineeringAgents
from ..sandbox import SandboxResult, docker_available, run_in_sandbox
from ..templates import init_fastapi_scaffold, init_react_vite_scaffold
from ..workspace import IsolatedWorkspace

ProgressCallback = Callable[[str, dict[str, Any]], None]


@dataclass
class PipelineReport:
    build_id: str
    status: str  # 'verified' | 'partial' | 'failed'
    plan: Optional[ArchitecturePlan] = None
    files: list[str] = field(default_factory=list)
    traceability: dict[str, list[str]] = field(default_factory=dict)
    attempts: int = 0
    logs: list[dict[str, Any]] = field(default_factory=list)
    error: Optional[str] = None


def run_engineering_pipeline(
    *,
    workspace: IsolatedWorkspace,
    brief: dict[str, Any],
    agents: Optional[EngineeringAgents] = None,
    max_repair_attempts: int = 2,
    execute_in_sandbox: bool = True,
    on_progress: Optional[ProgressCallback] = None,
) -> PipelineReport:
    """Execute Architect -> Scaffolds -> Specialists -> Reviewer -> Sandbox Build/Test -> Repair loop."""
    eng = agents or EngineeringAgents()
    emit = on_progress or (lambda _stage, _data: None)
    report = PipelineReport(build_id=workspace.build_id, status='failed')

    # 1. Architect Agent
    emit('architect', {'message': 'Designing system architecture and file manifest'})
    plan = eng.run_architect(brief)
    report.plan = plan

    # 2. Prevalidated Scaffolds
    emit('scaffold', {'stack': plan.stack})
    if plan.stack in ('react-vite', 'fullstack'):
        init_react_vite_scaffold(workspace, title=plan.project_name)
    if plan.stack in ('fastapi', 'fullstack'):
        init_fastapi_scaffold(workspace, title=plan.project_name)

    # 3. Specialist Agents (Database -> Backend -> Frontend -> Testing)
    traceability: dict[str, list[str]] = {}
    for role in ('database', 'backend', 'frontend', 'testing'):
        emit('agent', {'role': role})
        existing = {p: workspace.read_file(p) for p in workspace.list_files()}
        generated = eng.run_specialist(
            role=role,
            plan=plan,
            brief=brief,
            existing_files=existing,
        )
        for item in generated.files:
            workspace.write_file(item.path, item.content)
            for code in item.requirement_codes:
                traceability.setdefault(code, [])
                if item.path not in traceability[code]:
                    traceability[code].append(item.path)

    # 4. Integration & Reviewer Agent
    emit('review', {'message': 'Running cross-file consistency and security review'})
    all_files = {p: workspace.read_file(p) for p in workspace.list_files()}
    review = eng.run_integration_reviewer(plan=plan, files=all_files)
    for patch in review.patched_files:
        workspace.write_file(patch.path, patch.content)
    report.logs.append({'stage': 'review', 'approved': review.approved, 'summary': review.summary})

    report.files = workspace.list_files()
    report.traceability = traceability

    # 5. Phase C — Hardened Sandbox Execution & Repair Loop
    if not execute_in_sandbox or not docker_available():
        report.status = 'partial'
        report.logs.append({
            'stage': 'sandbox',
            'skipped': True,
            'reason': 'Docker daemon unavailable or sandbox execution disabled.',
        })
        return report

    def _run_checks() -> SandboxResult:
        if plan.stack in ('react-vite', 'fullstack'):
            install = run_in_sandbox(
                workspace_dir=workspace.root,
                image='node:22-alpine',
                command='npm install --no-audit --no-fund',
                allow_network=True,
                timeout_seconds=180,
            )
            if not install.ok:
                return install
            return run_in_sandbox(
                workspace_dir=workspace.root,
                image='node:22-alpine',
                command='npm run build',
                allow_network=False,
                timeout_seconds=120,
            )
        return run_in_sandbox(
            workspace_dir=workspace.root,
            image='python:3.12-slim',
            command='pip install -q -r backend/requirements.txt && pytest -q',
            allow_network=True,
            timeout_seconds=180,
        )

    for attempt in range(1, max_repair_attempts + 2):
        report.attempts = attempt
        emit('sandbox', {'attempt': attempt})
        res = _run_checks()
        report.logs.append({
            'stage': 'sandbox',
            'attempt': attempt,
            'command': res.command,
            'exit_code': res.exit_code,
            'duration_ms': res.duration_ms,
            'ok': res.ok,
            'stderr_preview': res.stderr[-600:],
        })
        if res.ok:
            report.status = 'verified'
            report.files = workspace.list_files()
            return report

        if attempt > max_repair_attempts:
            break

        emit('repair', {'attempt': attempt})
        current_files = {p: workspace.read_file(p) for p in workspace.list_files()}
        patch = eng.run_repair(
            command=res.command,
            stdout=res.stdout,
            stderr=res.stderr,
            files=current_files,
        )
        for item in patch.files:
            workspace.write_file(item.path, item.content)
        report.logs.append({
            'stage': 'repair',
            'attempt': attempt,
            'diagnosis': patch.diagnosis,
            'patched_files': [f.path for f in patch.files],
        })

    report.files = workspace.list_files()
    report.status = 'failed'
    report.error = 'Retry budget exhausted; see build logs for details.'
    return report
