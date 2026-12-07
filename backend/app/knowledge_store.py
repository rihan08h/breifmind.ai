from __future__ import annotations

import re
import sqlite3
from typing import Any

from .repository import get_project, list_projects
from .schemas import ProjectRecord

_TOKEN_RE = re.compile(r'[a-z0-9]+')


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or '').lower())


def _bigrams(tokens: list[str]) -> set[str]:
    if len(tokens) < 2:
        return set()
    return {f'{tokens[idx]}_{tokens[idx + 1]}' for idx in range(len(tokens) - 1)}


def _score_text(query_tokens: list[str], query_bigrams: set[str], raw_query: str, text: str) -> float:
    if not text or not query_tokens:
        return 0.0
    lower_text = text.lower()
    doc_tokens = _tokenize(lower_text)
    if not doc_tokens:
        return 0.0

    doc_token_set = set(doc_tokens)
    query_token_set = set(query_tokens)
    overlap = len(query_token_set & doc_token_set)
    if overlap == 0 and raw_query.lower() not in lower_text:
        return 0.0

    token_recall = overlap / max(1, len(query_token_set))
    doc_bigrams = _bigrams(doc_tokens)
    bigram_bonus = (
        0.2 * (len(query_bigrams & doc_bigrams) / max(1, len(query_bigrams)))
        if query_bigrams
        else 0.0
    )
    phrase_bonus = 0.25 if len(raw_query.strip()) >= 4 and raw_query.strip().lower() in lower_text else 0.0
    return round(min(1.0, token_recall * 0.65 + bigram_bonus + phrase_bonus), 4)


def _index_project_chunks(project: ProjectRecord) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = [
        {
            'project_id': project.id,
            'project_title': project.title,
            'kind': 'overview',
            'ref_id': project.id,
            'title': f'{project.title} ({project.domain})',
            'text': f'{project.title}\n{project.domain}\n{project.original_prompt}\n{project.discovery_summary}',
        }
    ]

    for req in project.requirements:
        chunks.append({
            'project_id': project.id,
            'project_title': project.title,
            'kind': 'requirement',
            'ref_id': req.id,
            'code': req.code,
            'status': req.status,
            'category': req.category,
            'title': f'{req.code} [{req.status}] {req.category}',
            'text': f'{req.code} {req.category} {req.status} {req.statement} {req.rationale}',
        })

    for q in project.questions:
        chunks.append({
            'project_id': project.id,
            'project_title': project.title,
            'kind': 'question',
            'ref_id': q.id,
            'answered': q.answered,
            'title': f'Question ({q.category})',
            'text': f'{q.category} {q.prompt} {q.selected_option or ""} {" ".join(q.options)}',
        })

    for conflict in project.conflicts:
        chunks.append({
            'project_id': project.id,
            'project_title': project.title,
            'kind': 'conflict',
            'ref_id': conflict.id,
            'resolved': conflict.resolved,
            'title': 'Requirement Conflict',
            'text': (
                f'{conflict.description} {conflict.node_a_statement} '
                f'{conflict.node_b_statement} {conflict.resolution_choice or ""}'
            ),
        })

    for section in project.sections:
        chunks.append({
            'project_id': project.id,
            'project_title': project.title,
            'kind': 'brief_section',
            'ref_id': section.key,
            'section_number': section.number,
            'title': f'{section.number:02d}. {section.title}',
            'text': f'{section.title}\n{section.content}',
        })

    return chunks


def search_projects_knowledge(
    db: sqlite3.Connection,
    query: str,
    *,
    project_id: str | None = None,
    top_k: int = 8,
) -> list[dict[str, Any]]:
    """Search across one or all BriefMind projects for matching specs, gaps, and brief sections."""
    clean_query = (query or '').strip()
    if not clean_query:
        return []

    records: list[ProjectRecord] = []
    if project_id:
        record = get_project(db, project_id)
        if record:
            records.append(record)
    else:
        for summary in list_projects(db):
            record = get_project(db, summary.id)
            if record:
                records.append(record)

    query_tokens = _tokenize(clean_query)
    query_bigrams = _bigrams(query_tokens)

    scored: list[dict[str, Any]] = []
    for project in records:
        for chunk in _index_project_chunks(project):
            score = _score_text(query_tokens, query_bigrams, clean_query, chunk['text'])
            if score > 0.08:
                scored.append({
                    'score': score,
                    'project_id': chunk['project_id'],
                    'project_title': chunk['project_title'],
                    'kind': chunk['kind'],
                    'ref_id': chunk['ref_id'],
                    'title': chunk['title'],
                    'snippet': chunk['text'][:450],
                })

    scored.sort(key=lambda item: item['score'], reverse=True)
    return scored[:max(1, min(top_k, 25))]
