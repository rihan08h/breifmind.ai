"""Phase B & C Agentic Software Engineering roles powered by LLM.router.ModelRouter."""
from __future__ import annotations

import json
from typing import Any

from LLM.router import ModelRouter, get_router

from .schemas import ArchitecturePlan, GeneratedFileSet, RepairPatch, ReviewReport


def _brief_json(brief: dict[str, Any]) -> str:
    return json.dumps(brief, ensure_ascii=False)


class EngineeringAgents:
    """Specialized agents: Architect, Frontend, Backend, Database, Testing, Reviewer, Repair."""

    def __init__(self, router: ModelRouter | None = None):
        self.router = router or get_router()

    def run_architect(self, brief: dict[str, Any]) -> ArchitecturePlan:
        res = self.router.generate_structured(
            task='architecture',
            complexity='high',
            response_model=ArchitecturePlan,
            system_instruction=(
                'You are the BriefMind Architect Agent. Produce a clean, minimal, '
                'consistent file manifest and API contract strictly grounded in the '
                'verified engineering brief. Map each file to requirement codes.'
            ),
            prompt=f'Design the architecture for this verified brief:\n{_brief_json(brief)}',
        )
        return res.parsed

    def run_specialist(
        self,
        *,
        role: str,
        plan: ArchitecturePlan,
        brief: dict[str, Any],
        existing_files: dict[str, str],
    ) -> GeneratedFileSet:
        target_files = [f for f in plan.file_manifest if f.role == role]
        if not target_files:
            return GeneratedFileSet(files=[], notes=f'No {role} files in manifest.')

        res = self.router.generate_structured(
            task=role,
            complexity='high',
            response_model=GeneratedFileSet,
            system_instruction=(
                f'You are the BriefMind {role.title()} Engineering Agent. Generate complete, '
                'runnable, production-clean code for the assigned manifest files only. '
                'Never embed secrets, API keys, or .env files.'
            ),
            prompt=(
                f'Architecture plan:\n{plan.model_dump_json()}\n\n'
                f'Assigned {role} files:\n{json.dumps([f.model_dump() for f in target_files])}\n\n'
                f'Existing workspace file paths:\n{json.dumps(sorted(existing_files.keys()))}\n\n'
                f'Verified brief:\n{_brief_json(brief)}'
            ),
        )
        return res.parsed

    def run_integration_reviewer(
        self,
        *,
        plan: ArchitecturePlan,
        files: dict[str, str],
    ) -> ReviewReport:
        res = self.router.generate_structured(
            task='review',
            complexity='high',
            response_model=ReviewReport,
            system_instruction=(
                'You are the BriefMind Integration & Security Reviewer Agent. Check cross-file '
                'imports, API route/client alignment, missing dependencies, and security hygiene. '
                'Provide minimal patched_files for any blocking errors.'
            ),
            prompt=(
                f'Architecture plan:\n{plan.model_dump_json()}\n\n'
                f'Workspace files:\n{json.dumps(files, ensure_ascii=False)}'
            ),
        )
        return res.parsed

    def run_repair(
        self,
        *,
        command: str,
        stdout: str,
        stderr: str,
        files: dict[str, str],
    ) -> RepairPatch:
        res = self.router.generate_structured(
            task='repair',
            complexity='high',
            response_model=RepairPatch,
            system_instruction=(
                'You are the BriefMind Repair Agent. Inspect the real build/test failure logs, '
                'diagnose the root cause, and return minimal corrected file contents.'
            ),
            prompt=(
                f'Failed command: {command}\n\n'
                f'STDOUT:\n{stdout[-4000:]}\n\n'
                f'STDERR:\n{stderr[-4000:]}\n\n'
                f'Workspace files:\n{json.dumps(files, ensure_ascii=False)}'
            ),
        )
        return res.parsed
