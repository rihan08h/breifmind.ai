export const DEFAULT_12_SECTION_TEMPLATE = (project) => [
  {
    number: 1,
    key: 'overview',
    title: 'Executive & System Overview',
    content: `### System Overview\n\n**Domain:** ${project.domain}\n\n**Clarity Score:** ${project.clarity_score}%\n\n**Original Client Prompt:**\n> ${project.original_prompt}`,
  },
  {
    number: 2,
    key: 'goals',
    title: 'Business Goals & Success Metrics',
    content:
      '### Business Goals\n\n- Eliminate silent engineering assumptions prior to Sprint 1.\n- Deliver client-verified functional scope with traceable provenance.',
  },
  {
    number: 3,
    key: 'roles',
    title: 'User Roles & Personas',
    content:
      '### User Roles\n\n- **Customer / End User**: Executes primary core domain actions.\n- **Admin / Operator**: Reviews submissions, permissions, and exceptions.',
  },
  {
    number: 4,
    key: 'permissions',
    title: 'Role Permission Matrix',
    content:
      '| Role | Read | Create | Moderate |\n| :--- | :---: | :---: | :---: |\n| Customer | Yes | Yes | No |\n| Admin | Yes | Yes | Yes |',
  },
  {
    number: 5,
    key: 'functional_reqs',
    title: 'Verified Functional Requirements',
    content:
      project.requirements
        .filter((r) => r.status === 'CONFIRMED')
        .map((r) => `- **[${r.code}] (${r.provenance})**: ${r.statement}`)
        .join('\n') || '- Confirm requirements in the Validation Gate.',
  },
  {
    number: 6,
    key: 'non_functional_reqs',
    title: 'Non-Functional Requirements',
    content:
      '### Reliability & Performance\n\n- p95 API latency under 300ms.\n- Strict input validation and role authorization checks.',
  },
  {
    number: 7,
    key: 'workflows',
    title: 'Core User Workflows',
    content:
      '### Core Workflow\n\n1. Intake & auth check.\n2. Primary domain workflow.\n3. Confirmation & status notifications.',
  },
  {
    number: 8,
    key: 'data_entities',
    title: 'Core Data Entities & Schema Notes',
    content:
      '### Core Entities\n\n- `ProjectBrief` (`id`, `domain`, `clarity_score`, `stage`)\n- `RequirementNode` (`id`, `code`, `status`, `provenance`, `source_turn`)',
  },
  {
    number: 9,
    key: 'integrations',
    title: 'External Integrations & APIs',
    content:
      '### Planned Integrations\n\n- OAuth / Email auth provider\n- Payment & webhook processor\n- Notification service',
  },
  {
    number: 10,
    key: 'edge_cases',
    title: 'Edge Cases & Error Handling',
    content:
      '### Edge Cases\n\n- Idempotent form submissions.\n- Graceful network offline draft preservation.',
  },
  {
    number: 11,
    key: 'risks_gaps',
    title: 'Open Gaps, Conflicts & Risks',
    content:
      project.requirements
        .filter((r) => r.status !== 'CONFIRMED')
        .map((r) => `- **[${r.code}] (${r.status})**: ${r.statement}`)
        .join('\n') || '- Zero open gaps.',
  },
  {
    number: 12,
    key: 'acceptance_criteria',
    title: 'Engineering Acceptance Criteria',
    content:
      '### Definition of Done\n\n- All confirmed requirements verified end-to-end.\n- Zero unresolved conflicts prior to sprint kickoff.',
  },
];

export const INITIAL_PROJECTS = [
  {
    id: 'demo-food-delivery',
    title: 'Restaurant Food Ordering App',
    domain: 'Food Delivery',
    original_prompt:
      'Build a food ordering app where customers order food, pay online & track deliveries.',
    pm_owner: '@Paula',
    eng_lead: '@Edward',
    stage: 'INTERVIEW',
    clarity_score: 60,
    turn_count: 2,
    created_at: '2026-12-06',
    updated_at: '2026-12-06',
    requirements: [
      {
        id: 'req-conf-1',
        code: 'CONF-1',
        category: 'Ordering & Pay',
        statement: 'Customers can browse menus, order food, and pay online.',
        rationale: 'Explicitly stated in client intake prompt.',
        status: 'CONFIRMED',
        provenance: 'Client Stated',
        source_turn: 1,
        is_blocker: false,
        approved: true,
      },
      {
        id: 'req-conf-2',
        code: 'CONF-2',
        category: 'Authentication',
        statement: 'Customers sign in via Google OAuth or Email/Password.',
        rationale: 'Resolved during Turn 1 adaptive Q&A.',
        status: 'CONFIRMED',
        provenance: 'Clarified in Q&A',
        source_turn: 2,
        is_blocker: false,
        approved: true,
      },
      {
        id: 'req-gap-1',
        code: 'GAP-1',
        category: 'Delivery Tracking',
        statement: 'Order tracking method unspecified (Live GPS map vs. status milestones).',
        rationale: 'Critical architecture blocker affecting driver app scope.',
        status: 'MISSING',
        provenance: 'Unresolved Gap',
        source_turn: 1,
        is_blocker: true,
        approved: false,
      },
      {
        id: 'req-asm-1',
        code: 'ASM-1',
        category: 'Admin & Refunds',
        statement: 'Restaurant portal for menu updates and automated order cancellation refunds.',
        rationale: 'AI Assumption Radar — requires explicit client confirmation.',
        status: 'UNVERIFIED',
        provenance: 'AI Assumption',
        source_turn: 1,
        is_blocker: false,
        approved: false,
      },
    ],
    questions: [
      {
        id: 'q-track-1',
        target_req_id: 'req-gap-1',
        category: 'Delivery Tracking',
        prompt: 'How should customers track deliveries in real time?',
        options: [
          'Live GPS tracking',
          'Status updates only',
          'Both',
          'Not decided',
        ],
        allow_custom: true,
        answered: false,
        selected_option: null,
      },
    ],
    conflicts: [],
    sections: [],
  },
  {
    id: 'demo-ecommerce-mv',
    title: 'Multi-Vendor E-Commerce Marketplace',
    domain: 'E-Commerce',
    original_prompt:
      'Build an e-commerce website with product listings, cart, checkout, and seller payouts.',
    pm_owner: '@Maya',
    eng_lead: '@Devon',
    stage: 'COMPILED',
    clarity_score: 92,
    turn_count: 4,
    created_at: '2026-12-03',
    updated_at: '2026-12-05',
    requirements: [
      {
        id: 'ec-1',
        code: 'CONF-1',
        category: 'Catalog & Cart',
        statement: 'Shoppers can browse multi-vendor product listings and checkout online.',
        rationale: 'Client stated intake.',
        status: 'CONFIRMED',
        provenance: 'Client Stated',
        source_turn: 1,
        is_blocker: false,
        approved: true,
      },
      {
        id: 'ec-2',
        code: 'CONF-2',
        category: 'Seller Payouts',
        statement: 'Platform deducts 10% commission and schedules weekly Stripe Connect payouts.',
        rationale: 'Clarified in Turn 3 Q&A.',
        status: 'CONFIRMED',
        provenance: 'Clarified in Q&A',
        source_turn: 3,
        is_blocker: false,
        approved: true,
      },
    ],
    questions: [],
    conflicts: [],
    sections: [],
  },
];

// Pre-populate sections for compiled demo
INITIAL_PROJECTS[1].sections = DEFAULT_12_SECTION_TEMPLATE(INITIAL_PROJECTS[1]);
INITIAL_PROJECTS[0].sections = DEFAULT_12_SECTION_TEMPLATE(INITIAL_PROJECTS[0]);
