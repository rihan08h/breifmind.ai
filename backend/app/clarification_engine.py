"""Semantic requirement deduplication, topic clustering, and non-repetitive clarification engine.

Prevents overlapping clarification loops (e.g. repeated payment gateway / payment processor /
credit card / shopping cart questions), tracks answered topics and delegated decisions,
orders unresolved questions by dependency graph topology, and keeps requirement/question IDs stable.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any, Optional

from .schemas import ConflictItem, ProjectRecord, RequirementNode, SmartQuestion

_TOKEN_RE = re.compile(r'[a-z0-9]+')

_STOPWORDS = frozenset({
    'a', 'an', 'and', 'are', 'as', 'at', 'be', 'been', 'being', 'by', 'can', 'choose',
    'clarify', 'could', 'decide', 'decision', 'details', 'do', 'does', 'for', 'from',
    'handle', 'handling', 'has', 'have', 'how', 'if', 'implement', 'implementation',
    'in', 'include', 'including', 'into', 'is', 'it', 'its', 'like', 'make', 'may',
    'method', 'methods', 'must', 'need', 'needed', 'needs', 'of', 'on', 'one', 'option',
    'options', 'or', 'our', 'please', 'prefer', 'preferred', 'process', 'processing',
    'project', 'provide', 'require', 'required', 'requirement', 'requirements', 'select',
    'selection', 'should', 'specify', 'specific', 'support', 'supported', 'system',
    'that', 'the', 'their', 'there', 'these', 'this', 'to', 'type', 'types', 'use',
    'used', 'user', 'users', 'using', 'want', 'what', 'when', 'where', 'which', 'who',
    'will', 'with', 'would', 'you', 'your', 'app', 'application', 'platform', 'site',
    'website', 'store', 'storefront', 'additional', 'move', 'forward', 'confirm',
})

# Canonical topic clusters that commonly generate overlapping LLM questions.
TOPIC_RULES: list[tuple[str, tuple[str, ...]]] = [
    (
        'payment_integration',
        (
            'payment', 'payments', 'gateway', 'gateways', 'processor', 'processors',
            'stripe', 'paypal', 'braintree', 'razorpay', 'square', 'adyen',
            'credit card', 'debit card', 'card processing', 'card payment',
            'apple pay', 'google pay', 'checkout payment', 'billing provider',
            'payment method', 'payment provider', 'transaction processing',
            'mock checkout', 'demo checkout', 'real payments',
        ),
    ),
    (
        'shopping_cart',
        (
            'shopping cart', 'cart', 'basket', 'shopping bag', 'add to cart',
            'cart item', 'cart persistence', 'guest cart', 'checkout flow',
            'cart management', 'cart functionality',
        ),
    ),
    (
        'authentication',
        (
            'authentication', 'auth', 'login', 'log in', 'sign in', 'signup',
            'sign up', 'register', 'registration', 'oauth', 'sso', 'password',
            'user account', 'user accounts', 'guest checkout', 'role based',
            'rbac', 'permissions', 'jwt', 'session management',
        ),
    ),
    (
        'shipping_fulfillment',
        (
            'shipping', 'delivery', 'fulfillment', 'carrier', 'tracking number',
            'shipping address', 'shipping rate', 'freight', 'pickup', 'order tracking',
        ),
    ),
    (
        'product_catalog',
        (
            'product catalog', 'catalogue', 'catalog', 'product listing',
            'category filter', 'product search', 'sku', 'inventory', 'stock',
            'product variant', 'variants', 'pricing tier', 'wishlist',
        ),
    ),
    (
        'data_persistence',
        (
            'database', 'persistence', 'postgresql', 'postgres', 'sqlite',
            'mongodb', 'mysql', 'supabase', 'firebase', 'localstorage',
            'in-memory', 'data storage', 'schema',
        ),
    ),
    (
        'notifications_email',
        (
            'email', 'gmail', 'imap', 'smtp', 'notification', 'notifications',
            'sms', 'push notification', 'webhook', 'alert', 'sendgrid', 'mailgun',
        ),
    ),
    (
        'analytics_reporting',
        (
            'analytics', 'telemetry', 'metrics', 'reporting', 'dashboard chart',
            'export csv', 'kpi', 'revenue chart',
        ),
    ),
    (
        'ui_design_theme',
        (
            'dark mode', 'light mode', 'theme', 'branding', 'color scheme',
            'responsive design', 'mobile layout', 'styling', 'accessibility',
        ),
    ),
    (
        'deployment_hosting',
        (
            'deployment', 'hosting', 'docker', 'kubernetes', 'render', 'vercel',
            'aws', 'azure', 'ci/cd', 'production domain',
        ),
    ),
]

_SYNONYM_MAP: dict[str, str] = {
    'gateways': 'payment',
    'gateway': 'payment',
    'processors': 'payment',
    'processor': 'payment',
    'payments': 'payment',
    'stripe': 'payment',
    'paypal': 'payment',
    'razorpay': 'payment',
    'braintree': 'payment',
    'card': 'payment',
    'cards': 'payment',
    'credit': 'payment',
    'debit': 'payment',
    'billing': 'payment',
    'carts': 'cart',
    'basket': 'cart',
    'bag': 'cart',
    'checkout': 'checkout',
    'login': 'auth',
    'signin': 'auth',
    'signup': 'auth',
    'register': 'auth',
    'registration': 'auth',
    'authentication': 'auth',
    'oauth': 'auth',
    'accounts': 'auth',
    'account': 'auth',
    'catalog': 'catalog',
    'catalogue': 'catalog',
    'products': 'product',
    'items': 'product',
    'postgres': 'database',
    'postgresql': 'database',
    'sqlite': 'database',
    'mongodb': 'database',
    'mysql': 'database',
    'storage': 'database',
    'persistence': 'database',
    'emails': 'email',
    'messages': 'email',
    'notifications': 'notification',
    'alerts': 'notification',
    'shipping': 'shipping',
    'delivery': 'shipping',
    'fulfillment': 'shipping',
}

_DELEGATION_RE = re.compile(
    r'\b('
    r'let\s+(briefmind|the\s+agent|ai)\s+(decide|choose|pick)'
    r'|you\s+(decide|choose|pick)'
    r'|decide\s+for\s+me'
    r'|choose\s+for\s+me'
    r'|use\s+(recommended\s+)?defaults?'
    r'|recommended\s+default'
    r'|up\s+to\s+you'
    r'|whatever\s+(works|is\s+best)'
    r'|auto[- ]?select'
    r')\b',
    re.IGNORECASE,
)

_DEFER_RE = re.compile(
    r'\b('
    r'defer|deferred|skip\s+for\s+now|skip\s+this|not\s+needed\s+(yet|now)'
    r'|phase\s*2|later|postpone|out\s+of\s+scope|no\s+need'
    r')\b',
    re.IGNORECASE,
)

_MOCK_DEMO_RE = re.compile(
    r'\b('
    r'mock|demo|demonstration|simulated|simulation|fake|stub|sandbox\s+only'
    r'|no\s+real\s+payments?|without\s+real\s+payments?|test\s+mode\s+only'
    r')\b',
    re.IGNORECASE,
)

DELEGATE_OPTION_LABEL = 'Let BriefMind choose recommended default'
PAYMENT_CONSOLIDATED_PROMPT = (
    'What payment & checkout strategy should this application use?'
)
PAYMENT_CONSOLIDATED_OPTIONS = [
    'Demo / mock checkout (no real payments)',
    'Stripe (credit/debit cards & digital wallets)',
    'PayPal / multi-gateway checkout',
    DELEGATE_OPTION_LABEL,
]


def _normalize_text(text: str) -> str:
    norm = unicodedata.normalize('NFKC', text or '').lower()
    return re.sub(r'\s+', ' ', norm).strip()


def content_tokens(text: str) -> set[str]:
    """Return synonym-normalized content tokens for semantic comparison."""
    norm = _normalize_text(text)
    raw_tokens = _TOKEN_RE.findall(norm)
    out: set[str] = set()
    for tok in raw_tokens:
        if len(tok) < 2 or tok in _STOPWORDS:
            continue
        mapped = _SYNONYM_MAP.get(tok, tok)
        if mapped.endswith('s') and len(mapped) > 4 and mapped not in ('status', 'express', 'address', 'access'):
            mapped = mapped[:-1]
        out.add(mapped)
    return out


def infer_topic_key(text: str, category: str = '') -> str:
    """Assign a stable canonical topic key to a requirement or clarification question."""
    combined = f'{_normalize_text(category)} {_normalize_text(text)}'.strip()
    if not combined:
        return 'general'

    best_topic = ''
    best_hits = 0
    for topic, phrases in TOPIC_RULES:
        hits = 0
        for phrase in phrases:
            if ' ' in phrase:
                if phrase in combined:
                    hits += 2
            else:
                if re.search(rf'\b{re.escape(phrase)}\b', combined):
                    hits += 1
        if hits > best_hits:
            best_hits = hits
            best_topic = topic

    if best_topic:
        return best_topic

    tokens = sorted(content_tokens(text))[:4]
    if tokens:
        return 'topic_' + '_'.join(tokens)
    cat_toks = sorted(content_tokens(category))[:3]
    return 'topic_' + ('_'.join(cat_toks) if cat_toks else 'general')


def stable_semantic_id(prefix: str, topic_key: str, text: str) -> str:
    """Create a deterministic short identifier scoped to topic + normalized tokens."""
    basis = f'{topic_key}|{" ".join(sorted(content_tokens(text))[:8])}'
    digest = hashlib.sha1(basis.encode('utf-8')).hexdigest()[:8]
    return f'{prefix}-{digest}'


def semantic_similarity(text_a: str, text_b: str) -> float:
    """Compute bounded [0..1] semantic token + bigram overlap between two short texts."""
    tok_a = content_tokens(text_a)
    tok_b = content_tokens(text_b)
    if not tok_a or not tok_b:
        return 0.0
    inter = len(tok_a & tok_b)
    union = len(tok_a | tok_b)
    jaccard = inter / union if union else 0.0
    # Containment boost when one statement is a concise subset of the other
    smaller = min(len(tok_a), len(tok_b))
    containment = (inter / smaller) if smaller >= 2 else 0.0
    return round(max(jaccard, 0.72 * containment), 4)


def detect_answer_intent(answer: str) -> dict[str, Any]:
    """Classify whether an answer delegates, defers, requests demo/mock, or confirms directly."""
    clean = (answer or '').strip()
    delegated = bool(_DELEGATION_RE.search(clean))
    deferred = bool(_DEFER_RE.search(clean))
    mock_demo = bool(_MOCK_DEMO_RE.search(clean))
    return {
        'delegated': delegated,
        'deferred': deferred and not mock_demo,
        'mock_demo': mock_demo,
        'clean_answer': clean,
    }


def _recommended_default_for_topic(topic_key: str, statement: str) -> str:
    defaults = {
        'payment_integration': 'Use a simulated demo/mock checkout flow (no real payment processing or card charging required).',
        'shopping_cart': 'Support persistent client-side shopping cart with add, remove, quantity adjustment, and subtotal calculation.',
        'authentication': 'Provide optional guest usage alongside email/password JWT authentication where accounts are needed.',
        'shipping_fulfillment': 'Collect standard shipping address fields with simulated shipping rate tiers and order status tracking.',
        'product_catalog': 'Provide a searchable, category-filterable product catalog with rich synthetic sample items.',
        'data_persistence': 'Use lightweight local/API-backed persistence with realistic seeded sample data.',
        'notifications_email': 'Use synthetic local/in-app notifications and mock email transport without real third-party credentials.',
        'analytics_reporting': 'Include an interactive summary dashboard with key metrics computed from live application state.',
        'ui_design_theme': 'Use a clean responsive modern interface supporting desktop, tablet, and mobile viewports.',
    }
    if topic_key in defaults:
        return defaults[topic_key]
    base = statement.rstrip('.?').strip()
    return f'Agent-selected sensible default for: {base}.'


def generate_acceptance_criteria(req: RequirementNode) -> list[str]:
    """Generate concrete, measurable acceptance criteria when not already present."""
    if req.acceptance_criteria:
        return list(req.acceptance_criteria)
    topic = req.topic_key or infer_topic_key(req.statement, req.category)
    stmt = req.statement.strip().rstrip('.')
    criteria = [f'Application implements and exposes behavior satisfying: {stmt}.']
    if topic == 'payment_integration':
        criteria.append('Checkout completes cleanly using configured mock/test flow without unhandled errors or external credential leaks.')
    elif topic == 'shopping_cart':
        criteria.append('Users can add items, modify quantities, remove items, and see accurate totals reflected immediately in the UI.')
    elif topic == 'product_catalog':
        criteria.append('Catalog renders products cleanly with working search/filter controls and zero missing assets.')
    elif topic == 'authentication':
        criteria.append('Authentication routes validate input, enforce session/access rules, and reject unauthorized requests cleanly.')
    elif topic == 'notifications_email':
        criteria.append('Email/notification actions update state via verified backend/local endpoints using synthetic test data.')
    else:
        criteria.append('Verified live runtime serves valid HTML/JS and passes functional check without runtime exceptions.')
    return criteria


def _status_rank(status: str) -> int:
    return {
        'CONFLICT': 5,
        'CONFIRMED': 4,
        'DEFERRED': 3,
        'MISSING': 2,
        'UNVERIFIED': 1,
    }.get(status, 0)


def deduplicate_requirements(
    requirements: list[RequirementNode],
    *,
    existing: Optional[list[RequirementNode]] = None,
) -> tuple[list[RequirementNode], dict[str, str]]:
    """Deduplicate semantically overlapping requirements while preserving stable IDs.

    Returns (deduplicated_requirements, id_remap) where id_remap maps dropped IDs -> kept IDs.
    """
    id_remap: dict[str, str] = {}
    kept: list[RequirementNode] = []
    existing_list = list(existing or [])

    for req in requirements:
        req.topic_key = req.topic_key or infer_topic_key(req.statement, req.category)
        if not req.priority:
            if req.status == 'DEFERRED':
                req.priority = 'deferred'
            elif req.status == 'MISSING' or req.is_blocker:
                req.priority = 'critical'
            elif req.status == 'UNVERIFIED':
                req.priority = 'optional'
            else:
                req.priority = 'critical'
        if not req.acceptance_criteria:
            req.acceptance_criteria = generate_acceptance_criteria(req)

        # Check if this requirement duplicates an existing project requirement first
        matched_existing: Optional[RequirementNode] = None
        for ex in existing_list:
            ex_topic = ex.topic_key or infer_topic_key(ex.statement, ex.category)
            sim = semantic_similarity(req.statement, ex.statement)
            same_named_topic = (
                req.topic_key == ex_topic
                and not req.topic_key.startswith('topic_')
                and req.topic_key != 'general'
            )
            if sim >= 0.58 or (same_named_topic and req.status in ('MISSING', 'UNVERIFIED')):
                matched_existing = ex
                break

        if matched_existing is not None:
            id_remap[req.id] = matched_existing.id
            continue

        # Check against already-kept new requirements
        matched_kept: Optional[RequirementNode] = None
        for item in kept:
            sim = semantic_similarity(req.statement, item.statement)
            same_named_topic = (
                req.topic_key == item.topic_key
                and not req.topic_key.startswith('topic_')
                and req.topic_key != 'general'
            )
            # Consolidate multiple unresolved questions/gaps in the same named topic (e.g. payment_integration)
            if (same_named_topic and req.status in ('MISSING', 'UNVERIFIED') and item.status in ('MISSING', 'UNVERIFIED')) or sim >= 0.56:
                matched_kept = item
                break

        if matched_kept is not None:
            id_remap[req.id] = matched_kept.id
            # Merge metadata cleanly without losing blockers or confirmed statements
            if _status_rank(req.status) > _status_rank(matched_kept.status):
                matched_kept.status = req.status
                matched_kept.statement = req.statement
                matched_kept.provenance = req.provenance
            elif len(req.statement) > len(matched_kept.statement) and req.status == matched_kept.status:
                matched_kept.statement = req.statement
            matched_kept.is_blocker = matched_kept.is_blocker or req.is_blocker
            if req.rationale and req.rationale not in (matched_kept.rationale or ''):
                matched_kept.rationale = (
                    f'{matched_kept.rationale} {req.rationale}'.strip()
                    if matched_kept.rationale
                    else req.rationale
                )
            for dep in req.depends_on:
                mapped_dep = id_remap.get(dep, dep)
                if mapped_dep != matched_kept.id and mapped_dep not in matched_kept.depends_on:
                    matched_kept.depends_on.append(mapped_dep)
            continue

        kept.append(req)

    # Rewrite any depends_on references using id_remap
    valid_ids = {r.id for r in existing_list} | {r.id for r in kept}
    for req in kept:
        cleaned_deps: list[str] = []
        for dep in req.depends_on:
            mapped = id_remap.get(dep, dep)
            if mapped in valid_ids and mapped != req.id and mapped not in cleaned_deps:
                cleaned_deps.append(mapped)
        req.depends_on = cleaned_deps

    return kept, id_remap


def _enrich_question_options(question: SmartQuestion, topic_key: str) -> SmartQuestion:
    """Consolidate payment questions cleanly and add optional agent delegation choice."""
    question.topic_key = topic_key
    options = [opt.strip() for opt in (question.options or []) if opt and opt.strip()]

    if topic_key == 'payment_integration':
        # Ensure coherent combined payment options including demo/mock checkout
        if not any(_MOCK_DEMO_RE.search(opt) for opt in options):
            options.insert(0, 'Demo / mock checkout (no real payments)')
        if len(options) < 3:
            for fallback_opt in PAYMENT_CONSOLIDATED_OPTIONS:
                if fallback_opt not in options and not any(
                    semantic_similarity(fallback_opt, existing) >= 0.75 for existing in options
                ):
                    options.append(fallback_opt)

    if question.delegation_allowed and not any(_DELEGATION_RE.search(opt) for opt in options):
        options.append(DELEGATE_OPTION_LABEL)

    # Deduplicate options preserving order
    dedup_opts: list[str] = []
    seen_low: set[str] = set()
    for opt in options:
        low = opt.lower()
        if low not in seen_low:
            seen_low.add(low)
            dedup_opts.append(opt)
    question.options = dedup_opts[:6]
    return question


def order_questions_by_dependency(
    questions: list[SmartQuestion],
    requirements: list[RequirementNode],
) -> list[SmartQuestion]:
    """Order clarification questions so dependency roots & blockers are asked first."""
    req_by_id = {r.id: r for r in requirements}
    # Count how many downstream requirements depend on each requirement
    downstream_counts: dict[str, int] = {r.id: 0 for r in requirements}
    for r in requirements:
        for dep in r.depends_on:
            if dep in downstream_counts:
                downstream_counts[dep] += 1

    def _sort_key(item: tuple[int, SmartQuestion]) -> tuple[int, int, int, int]:
        idx, q = item
        req = req_by_id.get(q.target_req_id or '')
        is_blocker = 0 if (req and req.is_blocker) else 1
        has_unmet_dep = 1 if (
            req and any(
                req_by_id.get(d) and req_by_id[d].status == 'MISSING'
                for d in req.depends_on
            )
        ) else 0
        downstream = -(downstream_counts.get(req.id, 0) if req else 0)
        return (has_unmet_dep, is_blocker, downstream, idx)

    return [q for _, q in sorted(enumerate(questions), key=_sort_key)]


def normalize_initial_discovery(
    requirements: list[RequirementNode],
    questions: list[SmartQuestion],
    *,
    max_initial_questions: int = 4,
) -> tuple[list[RequirementNode], list[SmartQuestion]]:
    """Deduplicate initial requirements and collapse overlapping clarification questions."""
    dedup_reqs, id_remap = deduplicate_requirements(requirements)
    req_by_id = {r.id: r for r in dedup_reqs}

    # Re-number codes cleanly (REQ-1..REQ-N)
    for idx, req in enumerate(dedup_reqs, start=1):
        req.code = f'REQ-{idx}'

    # Build a single coherent question per unresolved topic
    cleaned_questions: list[SmartQuestion] = []
    seen_topics: set[str] = set()
    seen_prompts: list[str] = []

    for q in questions:
        mapped_target = id_remap.get(q.target_req_id, q.target_req_id) if q.target_req_id else None
        if mapped_target and mapped_target not in req_by_id:
            mapped_target = None
        target_req = req_by_id.get(mapped_target) if mapped_target else None
        if target_req and target_req.status in ('CONFIRMED', 'DEFERRED'):
            continue

        topic = (
            target_req.topic_key
            if (target_req and target_req.topic_key)
            else infer_topic_key(q.prompt, q.category)
        )

        # Collapse duplicate topics (especially payment_integration / shopping_cart)
        if topic in seen_topics:
            continue
        if any(semantic_similarity(q.prompt, prev) >= 0.50 for prev in seen_prompts):
            continue

        q.target_req_id = mapped_target
        if topic == 'payment_integration' and not q.options:
            q.prompt = PAYMENT_CONSOLIDATED_PROMPT
            q.options = list(PAYMENT_CONSOLIDATED_OPTIONS)
        _enrich_question_options(q, topic)
        cleaned_questions.append(q)
        seen_topics.add(topic)
        seen_prompts.append(q.prompt)

    # Ensure every remaining critical MISSING requirement has a question (without creating duplicates)
    covered_req_ids = {q.target_req_id for q in cleaned_questions if q.target_req_id}
    for req in dedup_reqs:
        if req.status != 'MISSING':
            continue
        topic = req.topic_key or infer_topic_key(req.statement, req.category)
        if req.id in covered_req_ids or topic in seen_topics:
            continue
        if topic == 'payment_integration':
            prompt = PAYMENT_CONSOLIDATED_PROMPT
            opts = list(PAYMENT_CONSOLIDATED_OPTIONS)
        else:
            prompt = f'How would you like to handle {req.statement.rstrip(".?")}?'
            opts = [DELEGATE_OPTION_LABEL]
        new_q = SmartQuestion(
            id=stable_semantic_id('q', topic, prompt),
            target_req_id=req.id,
            category=req.category or 'Clarification',
            prompt=prompt,
            options=opts,
            allow_custom=True,
            topic_key=topic,
            delegation_allowed=True,
        )
        _enrich_question_options(new_q, topic)
        cleaned_questions.append(new_q)
        covered_req_ids.add(req.id)
        seen_topics.add(topic)

    ordered = order_questions_by_dependency(cleaned_questions, dedup_reqs)
    return dedup_reqs, ordered[:max_initial_questions]


def is_redundant_question(
    candidate: SmartQuestion,
    project: ProjectRecord,
    *,
    resolved_topics: set[str],
    conflicted_req_ids: set[str],
) -> bool:
    """Return True if candidate question duplicates an answered/open question or resolved topic."""
    cand_topic = candidate.topic_key or infer_topic_key(candidate.prompt, candidate.category)
    target_req = next((r for r in project.requirements if r.id == candidate.target_req_id), None)
    if target_req is not None:
        if target_req.id in conflicted_req_ids:
            return False
        if target_req.status in ('CONFIRMED', 'DEFERRED'):
            return True
        if target_req.topic_key:
            cand_topic = target_req.topic_key

    # Never re-ask a topic that was already answered unless there is an open conflict on it
    has_conflict_on_topic = any(
        (not c.resolved) and any(
            (r.id in (c.node_a_id, c.node_b_id))
            and ((r.topic_key or infer_topic_key(r.statement, r.category)) == cand_topic)
            for r in project.requirements
        )
        for c in project.conflicts
    )
    if cand_topic in resolved_topics and not has_conflict_on_topic:
        return True

    norm_cand = _normalize_text(candidate.prompt)
    for existing_q in project.questions:
        if _normalize_text(existing_q.prompt) == norm_cand:
            return True
        ex_topic = existing_q.topic_key or infer_topic_key(existing_q.prompt, existing_q.category)
        sim = semantic_similarity(candidate.prompt, existing_q.prompt)
        if sim >= 0.48:
            return True
        if ex_topic == cand_topic and not cand_topic.startswith('topic_') and not has_conflict_on_topic:
            return True
    return False


def apply_clarification_answer_resolution(
    project: ProjectRecord,
    target_q: SmartQuestion,
    answer: str,
    *,
    resolved_req_id: Optional[str],
    resolved_statement: Optional[str],
    new_requirements: list[RequirementNode],
    detected_conflicts: list[ConflictItem],
    proposed_next_question: Optional[SmartQuestion],
) -> ProjectRecord:
    """Apply answer deterministically, resolve sibling topic gaps, and prevent duplicate follow-ups."""
    clean_answer = answer.strip()
    intent = detect_answer_intent(clean_answer)

    target_req = next((r for r in project.requirements if r.id == target_q.target_req_id), None)
    q_topic = (
        target_q.topic_key
        or (target_req.topic_key if target_req else None)
        or infer_topic_key(target_q.prompt, target_q.category)
    )
    target_q.topic_key = q_topic
    target_q.answered = True
    target_q.selected_option = clean_answer
    project.turn_count += 1

    # 1. Resolve target requirement (and semantically equivalent sibling MISSING requirements in the same topic!)
    conflicted_ids = {
        node_id
        for conflict in detected_conflicts
        for node_id in (conflict.node_a_id, conflict.node_b_id)
    }

    answer_resolved_target = bool(
        not detected_conflicts
        and (resolved_req_id or intent['delegated'] or intent['deferred'] or intent['mock_demo'])
    )

    if answer_resolved_target:
        # Determine which requirements this clear/delegated/deferred answer resolves
        primary_id = resolved_req_id or target_q.target_req_id
        for req in project.requirements:
            req_topic = req.topic_key or infer_topic_key(req.statement, req.category)
            req.topic_key = req_topic
            is_primary = bool(primary_id and req.id == primary_id)
            is_sibling_topic = (
                req.status == 'MISSING'
                and req_topic == q_topic
                and not q_topic.startswith('topic_')
                and q_topic != 'general'
            )
            is_high_overlap = (
                req.status == 'MISSING'
                and semantic_similarity(req.statement, target_q.prompt) >= 0.50
            )
            if not (is_primary or is_sibling_topic or is_high_overlap):
                continue

            if intent['deferred']:
                req.status = 'DEFERRED'
                req.priority = 'deferred'
                req.provenance = 'Clarified in Q&A'
                req.is_blocker = False
                req.source_quote = clean_answer
                req.source_turn = project.turn_count
                req.rationale = f'Deferred by user: {clean_answer}'
                req.approved = False
            elif intent['delegated']:
                default_stmt = (
                    resolved_statement
                    if (is_primary and resolved_statement and not _DELEGATION_RE.search(resolved_statement))
                    else _recommended_default_for_topic(req_topic, req.statement)
                )
                req.statement = default_stmt
                req.status = 'CONFIRMED'
                req.provenance = 'Delegated to Agent'
                req.delegated = True
                req.delegation_note = f'User delegated decision: "{clean_answer}"'
                req.source_quote = clean_answer
                req.source_turn = project.turn_count
                req.is_blocker = False
                req.approved = False
            else:
                if is_primary:
                    req.statement = resolved_statement or clean_answer
                else:
                    # Sibling requirement in same topic resolved coherently by the unified choice
                    req.statement = (
                        resolved_statement
                        if resolved_statement
                        else f'{req.category}: {clean_answer}'
                    )
                req.status = 'CONFIRMED'
                req.provenance = 'Clarified in Q&A'
                req.source_quote = clean_answer
                req.source_turn = project.turn_count
                req.is_blocker = False
                req.approved = False
            req.acceptance_criteria = generate_acceptance_criteria(req)

        # Auto-close any open redundant sibling questions on the exact same resolved topic!
        if not q_topic.startswith('topic_') and q_topic != 'general':
            for q in project.questions:
                if q.answered or q.id == target_q.id:
                    continue
                other_topic = q.topic_key or infer_topic_key(q.prompt, q.category)
                if other_topic == q_topic or semantic_similarity(q.prompt, target_q.prompt) >= 0.52:
                    q.answered = True
                    q.selected_option = f'{clean_answer} (resolved via {target_q.category})'

    # 2. Deduplicate and merge any genuinely new requirements (never duplicating existing/answered topics)
    if new_requirements:
        dedup_new, _ = deduplicate_requirements(new_requirements, existing=project.requirements)
        next_num = len(project.requirements) + 1
        for req in dedup_new:
            req.code = f'REQ-{next_num}'
            next_num += 1
            project.requirements.append(req)

    # 3. Record any genuine conflicts
    if detected_conflicts:
        project.conflicts.extend(detected_conflicts)
        for req in project.requirements:
            if req.id in conflicted_ids:
                req.status = 'CONFLICT'
                req.approved = False
                req.is_blocker = True

    # 4. Collect all genuinely resolved topics (skip topics whose target requirement is STILL MISSING)
    unresolved_missing_topics = {
        (r.topic_key or infer_topic_key(r.statement, r.category))
        for r in project.requirements
        if r.status == 'MISSING'
    }
    resolved_topics: set[str] = set()
    for q in project.questions:
        if q.answered:
            # Only treat an answered question's topic as resolved if its target requirement is not still MISSING
            t_req = next((r for r in project.requirements if r.id == q.target_req_id), None)
            if t_req is not None and t_req.status == 'MISSING':
                continue
            t = q.topic_key or infer_topic_key(q.prompt, q.category)
            if t and t != 'general' and t not in unresolved_missing_topics:
                resolved_topics.add(t)
    for req in project.requirements:
        if req.status in ('CONFIRMED', 'DEFERRED'):
            t = req.topic_key or infer_topic_key(req.statement, req.category)
            if t and not t.startswith('topic_') and t != 'general':
                resolved_topics.add(t)

    # 5. Only append a follow-up question if critical MISSING gaps remain AND it is genuinely non-redundant
    missing_reqs = [r for r in project.requirements if r.status == 'MISSING']
    open_questions = [q for q in project.questions if not q.answered]

    if proposed_next_question is not None and missing_reqs and not open_questions:
        prop_topic = proposed_next_question.topic_key or infer_topic_key(
            proposed_next_question.prompt, proposed_next_question.category
        )
        proposed_next_question.topic_key = prop_topic
        if not is_redundant_question(
            proposed_next_question,
            project,
            resolved_topics=resolved_topics,
            conflicted_req_ids=conflicted_ids,
        ):
            _enrich_question_options(proposed_next_question, prop_topic)
            project.questions.append(proposed_next_question)
            open_questions.append(proposed_next_question)

    # 6. If no open questions remain, synthesize at most ONE question for the highest-priority remaining MISSING req
    if not open_questions:
        ordered_missing = [
            r for r in project.requirements
            if r.status == 'MISSING'
            and (r.topic_key or infer_topic_key(r.statement, r.category)) not in resolved_topics
        ]
        # Prefer blockers and dependency roots first
        ordered_missing.sort(key=lambda r: (0 if r.is_blocker else 1, len(r.depends_on)))
        if ordered_missing:
            unresolved = ordered_missing[0]
            u_topic = unresolved.topic_key or infer_topic_key(unresolved.statement, unresolved.category)
            prompt = (
                PAYMENT_CONSOLIDATED_PROMPT
                if u_topic == 'payment_integration'
                else (
                    'To move forward, please make or confirm a specific choice for this '
                    f'unresolved requirement: {unresolved.statement.rstrip(".?")}?'
                )
            )
            fallback_q = SmartQuestion(
                id=stable_semantic_id('q', u_topic, f'{prompt}-{project.turn_count}'),
                target_req_id=unresolved.id,
                category=unresolved.category or 'Clarification',
                prompt=prompt,
                options=(
                    list(PAYMENT_CONSOLIDATED_OPTIONS)
                    if u_topic == 'payment_integration'
                    else [DELEGATE_OPTION_LABEL]
                ),
                allow_custom=True,
                topic_key=u_topic,
                delegation_allowed=True,
            )
            _enrich_question_options(fallback_q, u_topic)
            project.questions.append(fallback_q)
            project.stage = 'INTERVIEW'
        else:
            # Resolve any lingering MISSING item whose topic was already answered cleanly
            for req in project.requirements:
                if req.status == 'MISSING':
                    req.status = 'CONFIRMED'
                    req.provenance = 'Clarified in Q&A'
                    req.is_blocker = False
            project.stage = 'VALIDATION'
    else:
        project.stage = 'INTERVIEW'

    return project
