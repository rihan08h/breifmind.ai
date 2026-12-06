"""
==============================================================================
AI ENGINE INTERFACE (BOUNDARY FOR AI / PROMPT ARCHITECT — MEMBER 01)
==============================================================================
This file isolates all AI-related calls from the FastAPI routes, database,
validation gate, and PDF export engine.

Replace the placeholder implementations inside these 3 functions with your
LangGraph / OpenAI / Pydantic structured-output pipeline without modifying
any backend routes or frontend code.
==============================================================================
"""

from dataclasses import dataclass
from typing import List, Optional
import uuid

from .schemas import (
    BriefSection,
    ConflictItem,
    ProjectRecord,
    RequirementNode,
    SmartQuestion,
)


@dataclass
class AIExtractionResult:
    title: str
    domain: str
    requirements: List[RequirementNode]
    questions: List[SmartQuestion]


@dataclass
class AIAnswerResult:
    new_requirements: List[RequirementNode]
    resolved_req_id: Optional[str]
    resolved_statement: Optional[str]
    detected_conflicts: List[ConflictItem]
    next_question: Optional[SmartQuestion]


def _uid(prefix: str) -> str:
    return f'{prefix}-{uuid.uuid4().hex[:8]}'


def extract_initial_requirements(
    prompt: str,
    title: Optional[str] = None,
    domain_hint: Optional[str] = None,
) -> AIExtractionResult:
    """
    AI HOOK 01:
    Input: Raw natural-language client prompt.
    Output: Domain classification + Layer 1 (CONFIRMED) + Layer 2 (MISSING)
            + initial Layer 3 (SMART QUESTIONS) queue.
    """
    lower = prompt.lower()
    if domain_hint:
        domain = domain_hint
    elif any(k in lower for k in ('food', 'restaurant', 'delivery', 'menu', 'driver')):
        domain = 'Food Delivery'
    elif any(k in lower for k in ('shop', 'cart', 'ecommerce', 'e-commerce', 'seller', 'store')):
        domain = 'E-Commerce'
    else:
        domain = 'SaaS Web App'

    inferred_title = title or f'{domain} Project Brief'

    req_1 = RequirementNode(
        id=_uid('req'),
        code='CONF-1',
        category='Core Workflow',
        statement=f'Primary intake scope: "{prompt.strip()}"',
        rationale='Explicitly stated in client intake prompt.',
        status='CONFIRMED',
        provenance='Client Stated',
        source_turn=1,
        is_blocker=False,
        approved=True,
    )
    req_2 = RequirementNode(
        id=_uid('req'),
        code='GAP-1',
        category='Authentication',
        statement='User authentication & role access method not specified (Email/Password, Google OAuth, or Guest mode).',
        rationale='Domain blueprint blocker: auth model affects database schema and security rules.',
        status='MISSING',
        provenance='Unresolved Gap',
        source_turn=1,
        is_blocker=True,
        approved=False,
    )
    req_3 = RequirementNode(
        id=_uid('req'),
        code='GAP-2',
        category='Tracking & Rules',
        statement='Real-time status/notification workflow and cancellation/refund policy omitted.',
        rationale='Domain blueprint blocker: required before sprint estimation.',
        status='MISSING',
        provenance='Unresolved Gap',
        source_turn=1,
        is_blocker=True,
        approved=False,
        depends_on=[req_1.id],
    )
    req_4 = RequirementNode(
        id=_uid('req'),
        code='ASM-1',
        category='Admin Controls',
        statement='Admin management dashboard for reviewing orders, users, and disputes.',
        rationale='Proposed by AI Assumption Radar — requires explicit client confirmation.',
        status='UNVERIFIED',
        provenance='AI Assumption',
        source_turn=1,
        is_blocker=False,
        approved=False,
    )

    q_1 = SmartQuestion(
        id=_uid('q'),
        target_req_id=req_2.id,
        category='Authentication',
        prompt='How should users sign in and access the platform?',
        options=[
            'Email & Password only',
            'Google OAuth + Email/Password',
            'Public Guest Checkout + Optional Account',
            'Private Invite-Only Access',
        ],
        allow_custom=True,
    )

    return AIExtractionResult(
        title=inferred_title,
        domain=domain,
        requirements=[req_1, req_2, req_3, req_4],
        questions=[q_1],
    )


def process_interview_answer(
    project: ProjectRecord,
    question: SmartQuestion,
    answer: str,
) -> AIAnswerResult:
    """
    AI HOOK 02:
    Input: Current project state, answered SmartQuestion, and client's answer.
    Output: Updated requirement node, any detected semantic conflicts, and the
            next adaptive single-turn SmartQuestion (or None when complete).
    """
    lower_ans = answer.lower()
    new_reqs: List[RequirementNode] = []
    conflicts: List[ConflictItem] = []

    resolved_statement = f'{question.category}: {answer.strip()}'

    # Structural demo conflict check hook (AI team replaces with semantic conflict detector)
    existing_statements = ' '.join(
        r.statement.lower() for r in project.requirements if r.status == 'CONFIRMED'
    )
    if (
        ('guest' in lower_ans and 'invite-only' in existing_statements)
        or ('invite-only' in lower_ans and 'guest' in existing_statements)
    ):
        conflicting_node = next(
            (r for r in project.requirements if 'guest' in r.statement.lower() or 'invite-only' in r.statement.lower()),
            project.requirements[0],
        )
        new_node = RequirementNode(
            id=_uid('req'),
            code=f'CONF-{len(project.requirements) + 1}',
            category=question.category,
            statement=resolved_statement,
            rationale='Captured during adaptive interview (conflict detected).',
            status='CONFLICT',
            provenance='Clarified in Q&A',
            source_turn=project.turn_count + 1,
            is_blocker=True,
            approved=False,
        )
        new_reqs.append(new_node)
        conflicts.append(
            ConflictItem(
                id=_uid('conf'),
                node_a_id=conflicting_node.id,
                node_b_id=new_node.id,
                node_a_statement=conflicting_node.statement,
                node_b_statement=new_node.statement,
                description='Access policy contradiction detected between prior confirmed rule and latest reply.',
                resolution_options=[
                    f'Keep: {conflicting_node.statement}',
                    f'Switch to: {new_node.statement}',
                ],
            )
        )

    # Queue next missing blocker question if another MISSING requirement exists
    next_q: Optional[SmartQuestion] = None
    remaining_missing = [
        r
        for r in project.requirements
        if r.status == 'MISSING' and r.id != question.target_req_id
    ]
    if remaining_missing:
        target = remaining_missing[0]
        next_q = SmartQuestion(
            id=_uid('q'),
            target_req_id=target.id,
            category=target.category,
            prompt=f'How should the system handle "{target.category}"?',
            options=[
                'Live real-time tracking & automated alerts',
                'Status milestone updates + email alerts',
                'Manual admin review workflow',
                'Not decided yet',
            ],
            allow_custom=True,
        )

    return AIAnswerResult(
        new_requirements=new_reqs,
        resolved_req_id=question.target_req_id,
        resolved_statement=resolved_statement,
        detected_conflicts=conflicts,
        next_question=next_q,
    )


def compile_12_section_brief(project: ProjectRecord) -> List[BriefSection]:
    """
    AI HOOK 03:
    Input: Validated ProjectRecord after Human-in-the-Loop Validation Gate.
    Output: Standardized 12-Section Verified Engineering Brief.
    """
    confirmed = [r for r in project.requirements if r.status == 'CONFIRMED']
    open_gaps = [r for r in project.requirements if r.status in ('MISSING', 'UNVERIFIED')]
    unresolved_conflicts = [c for c in project.conflicts if not c.resolved]

    confirmed_lines = (
        '\n'.join(f'- **[{r.code}] ({r.provenance})**: {r.statement}' for r in confirmed)
        or '- No confirmed requirements recorded yet.'
    )
    gap_lines = (
        '\n'.join(f'- **[{r.code}] ({r.status})**: {r.statement}' for r in open_gaps)
        or '- No open gaps remaining.'
    )
    conflict_lines = (
        '\n'.join(f'- **Conflict**: {c.description}' for c in unresolved_conflicts)
        or '- All requirement conflicts resolved.'
    )

    sections_spec = [
        (
            1,
            'overview',
            'Executive & System Overview',
            f'### System Overview\n\n**Domain:** {project.domain}\n\n**Clarity Score:** {project.clarity_score}%\n\n**Original Client Request:**\n> {project.original_prompt}',
        ),
        (
            2,
            'goals',
            'Business Goals & Success Metrics',
            '### Business Goals\n\n- Eliminate silent engineering assumptions prior to Sprint 1.\n- Deliver client-verified functional scope with traceable provenance.\n- Target 100% requirement clarity sign-off before architecture freeze.',
        ),
        (
            3,
            'roles',
            'User Roles & Personas',
            '### User Roles\n\n- **End User / Customer**: Core primary workflow actor.\n- **Operator / Admin**: Manages catalog, approvals, and edge-case overrides.',
        ),
        (
            4,
            'permissions',
            'Role Permission Matrix',
            '| Role | View Public Data | Create/Submit | Admin Moderation |\n| :--- | :---: | :---: | :---: |\n| Customer | Yes | Yes | No |\n| Admin | Yes | Yes | Yes |',
        ),
        (
            5,
            'functional_reqs',
            'Verified Functional Requirements',
            f'### Confirmed Functional Specifications\n\n{confirmed_lines}',
        ),
        (
            6,
            'non_functional_reqs',
            'Non-Functional Requirements',
            '### Non-Functional & Reliability Constraints\n\n- API response p95 latency under 300ms.\n- Strict server-side input validation and audit logging.\n- Responsive desktop & mobile web compatibility.',
        ),
        (
            7,
            'workflows',
            'Core User Workflows',
            '### Primary End-to-End Flow\n\n1. User enters authenticated session.\n2. Executes primary domain action.\n3. System persists state and triggers status notification.',
        ),
        (
            8,
            'data_entities',
            'Core Data Entities & Schema Notes',
            '### Core Entities\n\n- `User` (id, email, role, created_at)\n- `ProjectBrief` (id, domain, clarity_score, stage)\n- `RequirementNode` (id, code, status, provenance, source_turn)',
        ),
        (
            9,
            'integrations',
            'External Integrations & APIs',
            '### Planned Integrations\n\n- Authentication provider (per confirmed auth rule)\n- Notification/Email service\n- Payment / Webhook gateway (if applicable)',
        ),
        (
            10,
            'edge_cases',
            'Edge Cases & Error Handling',
            '### Edge Cases\n\n- Duplicate submission idempotency.\n- Network disconnect draft recovery.\n- Clear error banners for unauthorized or conflicting actions.',
        ),
        (
            11,
            'risks_gaps',
            'Open Gaps, Conflicts & Risks',
            f'### Unresolved Gaps & Assumptions\n\n{gap_lines}\n\n### Conflict Status\n\n{conflict_lines}',
        ),
        (
            12,
            'acceptance_criteria',
            'Engineering Acceptance Criteria',
            '### Definition of Done\n\n- All confirmed requirements covered by automated API & UI checks.\n- Zero unresolved `CONFLICT` nodes prior to release.\n- Stakeholder sign-off archived with exported brief PDF.',
        ),
    ]

    return [
        BriefSection(number=num, key=key, title=title, content=content)
        for num, key, title, content in sections_spec
    ]
