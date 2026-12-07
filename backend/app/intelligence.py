"""Phase A Requirement Intelligence:
- Unicode-normalized literal evidence verification
- NetworkX dependency graph (cycles, topological order, blocker impact)
- Explainable Clarity Score engine
- Human-in-the-loop Validation Gate & audit trail
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata
import uuid
from typing import Any, Literal

import networkx as nx

from .repository import now_iso
from .schemas import ProjectRecord, RequirementNode

_PUNCT_MAP = str.maketrans({
    '\u2018': "'",
    '\u2019': "'",
    '\u201c': '"',
    '\u201d': '"',
    '\u2013': '-',
    '\u2014': '-',
    '\u00a0': ' ',
})
_WS_RE = re.compile(r'\s+')
_WORD_RE = re.compile(r'[a-z0-9]{3,}')
_STOPWORDS = {
    'the', 'and', 'for', 'with', 'that', 'this', 'from', 'have', 'will',
    'must', 'should', 'can', 'users', 'user', 'system', 'application', 'app',
}


def normalize_unicode_text(text: str) -> str:
    """NFKC + smart-punctuation + whitespace normalization for deterministic matching."""
    if not text:
        return ''
    norm = unicodedata.normalize('NFKC', text).translate(_PUNCT_MAP)
    return _WS_RE.sub(' ', norm).strip()


def _client_corpus(project: ProjectRecord) -> list[dict[str, Any]]:
    turns: list[dict[str, Any]] = [
        {
            'turn': 1,
            'source': 'original_prompt',
            'raw': project.original_prompt or '',
            'norm': normalize_unicode_text(project.original_prompt or '').lower(),
        }
    ]
    for idx, q in enumerate(project.questions, start=2):
        if q.answered and q.selected_option:
            turns.append({
                'turn': idx,
                'source': f'question:{q.id}',
                'raw': q.selected_option,
                'norm': normalize_unicode_text(q.selected_option).lower(),
            })
    return turns


def verify_requirement_evidence(
    req: RequirementNode,
    corpus: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministically verify whether a requirement is grounded in client turns."""
    stmt_norm = normalize_unicode_text(req.statement).lower()
    if not stmt_norm:
        return {'requirement_id': req.id, 'code': req.code, 'match': 'unverified', 'overlap_ratio': 0.0, 'matched_turn': None}

    # 1. Exact substring match in any normalized client turn
    for item in corpus:
        if stmt_norm in item['norm']:
            idx = item['norm'].find(stmt_norm)
            return {
                'requirement_id': req.id,
                'code': req.code,
                'match': 'exact_literal',
                'overlap_ratio': 1.0,
                'matched_turn': item['turn'],
                'matched_source': item['source'],
                'span': [idx, idx + len(stmt_norm)],
            }

    # 2. Content-token grounding across client turns
    req_tokens = {tok for tok in _WORD_RE.findall(stmt_norm) if tok not in _STOPWORDS}
    if not req_tokens:
        return {'requirement_id': req.id, 'code': req.code, 'match': 'unverified', 'overlap_ratio': 0.0, 'matched_turn': None}

    corpus_tokens: set[str] = set()
    best_turn = None
    best_turn_hits = 0
    for item in corpus:
        t_tokens = set(_WORD_RE.findall(item['norm']))
        corpus_tokens |= t_tokens
        hits = len(req_tokens & t_tokens)
        if hits > best_turn_hits:
            best_turn_hits = hits
            best_turn = item['turn']

    overlap = len(req_tokens & corpus_tokens) / len(req_tokens)
    match_type = 'token_grounded' if overlap >= 0.45 else 'unverified'
    return {
        'requirement_id': req.id,
        'code': req.code,
        'match': match_type,
        'overlap_ratio': round(overlap, 3),
        'matched_turn': best_turn if best_turn_hits > 0 else None,
        'matched_tokens': sorted(req_tokens & corpus_tokens)[:10],
    }


def build_dependency_graph(project: ProjectRecord) -> dict[str, Any]:
    """Build a NetworkX DiGraph of requirements: edge A -> B means B depends on A."""
    graph = nx.DiGraph()
    by_id = {req.id: req for req in project.requirements}

    for req in project.requirements:
        graph.add_node(req.id, code=req.code, status=req.status, is_blocker=req.is_blocker)

    edges: list[dict[str, str]] = []
    dangling: list[dict[str, str]] = []
    for req in project.requirements:
        for dep_id in req.depends_on:
            if dep_id in by_id:
                graph.add_edge(dep_id, req.id)
                edges.append({'from_id': dep_id, 'from_code': by_id[dep_id].code, 'to_id': req.id, 'to_code': req.code})
            else:
                dangling.append({'requirement_id': req.id, 'missing_dependency_id': dep_id})

    cycles_raw = list(nx.simple_cycles(graph))
    cycles = [
        [by_id[nid].code if nid in by_id else nid for nid in cycle]
        for cycle in cycles_raw
    ]

    if not cycles_raw:
        topo_ids = list(nx.topological_sort(graph))
        topo_order = [by_id[nid].code for nid in topo_ids]
    else:
        topo_order = []

    impact: list[dict[str, Any]] = []
    for req in project.requirements:
        descendants = nx.descendants(graph, req.id)
        if descendants or req.is_blocker:
            impact.append({
                'requirement_id': req.id,
                'code': req.code,
                'status': req.status,
                'is_blocker': req.is_blocker,
                'downstream_count': len(descendants),
                'downstream_codes': sorted(by_id[d].code for d in descendants),
            })
    impact.sort(key=lambda item: (-item['downstream_count'], not item['is_blocker'], item['code']))

    return {
        'node_count': graph.number_of_nodes(),
        'edge_count': graph.number_of_edges(),
        'is_dag': len(cycles_raw) == 0,
        'cycles': cycles,
        'dangling_dependencies': dangling,
        'topological_order': topo_order,
        'edges': edges,
        'impact_analysis': impact,
    }


def compute_clarity_breakdown(
    project: ProjectRecord,
    evidence_results: list[dict[str, Any]],
    dep_graph: dict[str, Any],
) -> dict[str, Any]:
    """Explainable weighted clarity score (0..100)."""
    reqs = project.requirements
    if not reqs:
        return {'score': 0, 'components': [], 'summary': 'No requirements extracted yet.'}

    total = len(reqs)
    confirmed = sum(1 for r in reqs if r.status == 'CONFIRMED' and r.approved)
    grounded = sum(1 for e in evidence_results if e['match'] != 'unverified')
    open_conflicts = sum(1 for c in project.conflicts if not c.resolved)
    open_blockers = sum(1 for r in reqs if r.is_blocker and not (r.status == 'CONFIRMED' and r.approved))
    open_questions = sum(1 for q in project.questions if not q.answered)
    cycles = len(dep_graph.get('cycles', []))

    confirmation_pts = round(55.0 * (confirmed / total), 1)
    evidence_pts = round(25.0 * (grounded / total), 1)
    hygiene_pts = 20.0
    penalties = (open_conflicts * 15.0) + (open_blockers * 8.0) + (open_questions * 3.0) + (cycles * 10.0)
    hygiene_net = round(max(0.0, hygiene_pts - penalties), 1)

    total_score = int(max(0, min(100, round(confirmation_pts + evidence_pts + hygiene_net))))
    return {
        'score': total_score,
        'components': [
            {
                'name': 'Confirmed & approved coverage',
                'points': confirmation_pts,
                'max_points': 55,
                'detail': f'{confirmed}/{total} requirements confirmed and approved',
            },
            {
                'name': 'Unicode evidence grounding',
                'points': evidence_pts,
                'max_points': 25,
                'detail': f'{grounded}/{total} requirements grounded in client turns',
            },
            {
                'name': 'Risk & conflict hygiene',
                'points': hygiene_net,
                'max_points': 20,
                'detail': (
                    f'{open_conflicts} open conflicts, {open_blockers} unresolved blockers, '
                    f'{open_questions} open questions, {cycles} dependency cycles'
                ),
            },
        ],
    }


def evaluate_readiness_gate(
    project: ProjectRecord,
    dep_graph: dict[str, Any],
) -> dict[str, Any]:
    """Server-enforced Human-in-the-Loop Validation Gate."""
    blockers: list[str] = []
    if not project.requirements:
        blockers.append('No requirements have been extracted.')
    open_conflicts = [c for c in project.conflicts if not c.resolved]
    if open_conflicts:
        blockers.append(f'{len(open_conflicts)} unresolved conflict(s) must be resolved.')
    unresolved_blockers = [
        r for r in project.requirements if r.is_blocker and not (r.status == 'CONFIRMED' and r.approved)
    ]
    if unresolved_blockers:
        codes = ', '.join(r.code for r in unresolved_blockers[:5])
        blockers.append(f'{len(unresolved_blockers)} blocking requirement(s) not yet approved ({codes}).')
    if not dep_graph.get('is_dag', True):
        blockers.append(f"{len(dep_graph['cycles'])} circular dependency cycle(s) detected.")

    return {
        'status': 'approved' if not blockers else 'blocked',
        'ready_for_build': len(blockers) == 0,
        'blocking_reasons': blockers,
    }


def analyze_project_intelligence(
    project: ProjectRecord,
    db: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    corpus = _client_corpus(project)
    evidence = [verify_requirement_evidence(req, corpus) for req in project.requirements]
    dep_graph = build_dependency_graph(project)
    clarity = compute_clarity_breakdown(project, evidence, dep_graph)
    gate = evaluate_readiness_gate(project, dep_graph)
    reviews: list[dict[str, Any]] = []
    if db is not None:
        rows = db.execute(
            """
            SELECT id, requirement_id, decision, reviewer, note, created_at
            FROM requirement_reviews
            WHERE project_id = ?
            ORDER BY created_at DESC
            LIMIT 50
            """,
            (project.id,),
        ).fetchall()
        reviews = [dict(r) for r in rows]

    return {
        'project_id': project.id,
        'evidence': evidence,
        'dependency_graph': dep_graph,
        'clarity': clarity,
        'validation_gate': gate,
        'recent_reviews': reviews,
    }


def record_requirement_review(
    db: sqlite3.Connection,
    *,
    project_id: str,
    requirement_id: str,
    decision: Literal['approve', 'reject', 'defer'],
    reviewer: str,
    note: str = '',
) -> dict[str, Any]:
    entry = {
        'id': f'rev-{uuid.uuid4().hex[:10]}',
        'project_id': project_id,
        'requirement_id': requirement_id,
        'decision': decision,
        'reviewer': reviewer or 'anonymous',
        'note': note.strip(),
        'created_at': now_iso(),
    }
    db.execute(
        """
        INSERT INTO requirement_reviews (id, project_id, requirement_id, decision, reviewer, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            entry['id'],
            entry['project_id'],
            entry['requirement_id'],
            entry['decision'],
            entry['reviewer'],
            entry['note'],
            entry['created_at'],
        ),
    )
    db.commit()
    return entry
