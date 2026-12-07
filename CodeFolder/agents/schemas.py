"""Structured Pydantic contracts exchanged between Phase B/C engineering agents."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class PlannedFile(BaseModel):
    path: str
    role: Literal['frontend', 'backend', 'database', 'testing', 'config', 'docs']
    purpose: str
    requirement_codes: list[str] = Field(default_factory=list)


class APIContract(BaseModel):
    method: Literal['GET', 'POST', 'PUT', 'PATCH', 'DELETE']
    path: str
    summary: str
    request_fields: list[str] = Field(default_factory=list)
    response_fields: list[str] = Field(default_factory=list)


class ArchitecturePlan(BaseModel):
    project_name: str
    stack: Literal['react-vite', 'fastapi', 'fullstack']
    summary: str
    api_contracts: list[APIContract] = Field(default_factory=list)
    file_manifest: list[PlannedFile] = Field(default_factory=list)


class GeneratedFile(BaseModel):
    path: str
    content: str
    requirement_codes: list[str] = Field(default_factory=list)


class GeneratedFileSet(BaseModel):
    files: list[GeneratedFile] = Field(default_factory=list)
    notes: str = ''


class ReviewIssue(BaseModel):
    severity: Literal['error', 'warning']
    file_path: str
    description: str


class ReviewReport(BaseModel):
    approved: bool
    summary: str
    issues: list[ReviewIssue] = Field(default_factory=list)
    patched_files: list[GeneratedFile] = Field(default_factory=list)


class RepairPatch(BaseModel):
    diagnosis: str
    files: list[GeneratedFile] = Field(default_factory=list)
