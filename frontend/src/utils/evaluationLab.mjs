const arr = (v) => (Array.isArray(v) ? v : []);
const text = (v) => typeof v === 'string' && v.trim().length > 0;

export function inspectRequirement(r, conflicts = []) {
  if (
    r.status === 'CONFLICT' ||
    conflicts.some(
      (c) => c.resolved !== true && [c.node_a_id, c.node_b_id].includes(r.id)
    )
  ) {
    return 'conflict';
  }
  if (r.status === 'MISSING' || r.provenance === 'Unresolved Gap') {
    return 'missing';
  }
  if (
    r.status === 'CONFIRMED' &&
    r.approved === true &&
    !r.is_blocker &&
    ['Client Stated', 'Clarified in Q&A'].includes(r.provenance) &&
    text(r.statement)
  ) {
    return 'recorded';
  }
  return 'review';
}

export function auditProject(p) {
  const rows = arr(p.requirements);
  const conflicts = arr(p.conflicts);
  const questions = arr(p.questions);
  const counts = { recorded: 0, missing: 0, conflict: 0, review: 0 };
  let inconsistent = 0;
  let blockers = 0;
  let literalEvidence = 0;
  let suppliedEvidence = 0;
  const issues = [];

  for (const r of rows) {
    const state = inspectRequirement(r, conflicts);
    counts[state]++;
    if (r.status === 'CONFIRMED' && state !== 'recorded') {
      inconsistent++;
      issues.push({
        code: r.code || r.id,
        kind: 'Inconsistent confirmation',
        detail: state,
      });
    }
    if (r.is_blocker && state !== 'recorded') blockers++;
    if (text(r.source_quote)) {
      suppliedEvidence++;
      if (
        r.source_turn === 1 &&
        typeof p.original_prompt === 'string' &&
        p.original_prompt.includes(r.source_quote)
      ) {
        literalEvidence++;
      }
    }
  }

  const openConflicts = conflicts.filter((c) => c.resolved !== true).length;
  const openQuestions = questions.filter((q) => q.answered !== true).length;
  const sections = new Set(
    arr(p.sections)
      .filter(
        (s) =>
          Number.isInteger(s.number) &&
          s.number >= 1 &&
          s.number <= 12 &&
          text(s.content)
      )
      .map((s) => s.number)
  ).size;

  return {
    total: rows.length,
    counts,
    inconsistent,
    blockers,
    openConflicts,
    openQuestions,
    sections,
    literalEvidence,
    suppliedEvidence,
    coverage: rows.length ? counts.recorded / rows.length : null,
    readiness: 'uncertified',
    issues,
  };
}

export function auditPortfolio(projects) {
  const items = arr(projects).map((p) => ({
    id: p.id,
    title: p.title || 'Untitled',
    ...auditProject(p),
  }));
  const sums = {
    total: 0,
    recorded: 0,
    inconsistent: 0,
    blockers: 0,
    openConflicts: 0,
    openQuestions: 0,
    literalEvidence: 0,
    suppliedEvidence: 0,
  };
  for (const x of items) {
    sums.recorded += x.counts.recorded;
    for (const k of Object.keys(sums)) {
      if (k !== 'recorded') sums[k] += x[k];
    }
  }
  return {
    items,
    ...sums,
    coverage: sums.total ? sums.recorded / sums.total : null,
  };
}

const base = {
  id: 'r',
  code: 'FR-1',
  statement: 'Users may sign in.',
  status: 'CONFIRMED',
  approved: true,
  provenance: 'Client Stated',
  is_blocker: false,
};

const cases = [
  ['Recorded client statement', {}, [], 'recorded'],
  ['Recorded clarification', { provenance: 'Clarified in Q&A' }, [], 'recorded'],
  ['Unapproved confirmation', { approved: false }, [], 'review'],
  ['Missing status', { status: 'MISSING' }, [], 'missing'],
  ['Hidden unresolved gap', { provenance: 'Unresolved Gap' }, [], 'missing'],
  ['Hidden AI assumption', { provenance: 'AI Assumption' }, [], 'review'],
  ['Explicit conflict', { status: 'CONFLICT' }, [], 'conflict'],
  ['Linked open conflict', {}, [{ node_a_id: 'r', resolved: false }], 'conflict'],
  ['Resolved conflict', {}, [{ node_a_id: 'r', resolved: true }], 'recorded'],
  ['Unverified requirement', { status: 'UNVERIFIED' }, [], 'review'],
  ['Blocking requirement', { is_blocker: true }, [], 'review'],
  ['Blank statement', { statement: '  ' }, [], 'review'],
  ['Unknown provenance', { provenance: 'Other' }, [], 'review'],
  ['Missing approval flag', { approved: undefined }, [], 'review'],
  ['String approval', { approved: 'true' }, [], 'review'],
  ['Conflict overrides gap', { status: 'MISSING' }, [{ node_b_id: 'r', resolved: false }], 'conflict'],
  ['Unrelated conflict', {}, [{ node_a_id: 'other', resolved: false }], 'recorded'],
  ['Unknown status', { status: 'NEW' }, [], 'review'],
];

export function runGuardrailSuite() {
  const start = performance.now();
  const results = cases.map(([name, patch, conflicts, expected], i) => {
    const actual = inspectRequirement({ ...base, ...patch }, conflicts);
    return {
      id: `GR-${String(i + 1).padStart(2, '0')}`,
      name,
      expected,
      actual,
      passed: actual === expected,
    };
  });
  return {
    type: 'synthetic_frontend_classifier',
    executedAt: new Date().toISOString(),
    durationMs: performance.now() - start,
    total: results.length,
    passed: results.filter((r) => r.passed).length,
    results,
  };
}

export const TASKS = ['extraction', 'gap_detection', 'conflict_detection'];

export function evaluatePredictions(input) {
  if (
    !input ||
    !Array.isArray(input.cases) ||
    input.cases.length < 1 ||
    input.cases.length > 5000
  ) {
    throw Error('Provide 1–5000 labeled cases.');
  }
  const totals = Object.fromEntries(
    TASKS.map((t) => [t, { cases: 0, tp: 0, fp: 0, fn: 0 }])
  );
  const ids = new Set();
  for (const c of input.cases) {
    if (
      !c ||
      !text(c.id) ||
      c.id.length > 200 ||
      ids.has(c.id) ||
      !TASKS.includes(c.task)
    ) {
      throw Error('Cases need unique IDs and a supported task.');
    }
    ids.add(c.id);
    for (const field of ['expected', 'predicted']) {
      if (
        !Array.isArray(c[field]) ||
        c[field].length > 1000 ||
        c[field].some((x) => !text(x) || x.length > 200) ||
        new Set(c[field]).size !== c[field].length
      ) {
        throw Error(
          'Expected and predicted must be arrays of unique nonempty label IDs.'
        );
      }
    }
    const exp = new Set(c.expected);
    const pred = new Set(c.predicted);
    const m = totals[c.task];
    m.cases++;
    for (const x of pred) {
      if (exp.has(x)) m.tp++;
      else m.fp++;
    }
    for (const x of exp) {
      if (!pred.has(x)) m.fn++;
    }
  }
  return {
    type: 'imported_unverified_predictions',
    evaluatedAt: new Date().toISOString(),
    cases: input.cases.length,
    metrics: TASKS.map((task) => {
      const m = totals[task];
      const p = m.tp + m.fp ? m.tp / (m.tp + m.fp) : null;
      const r = m.tp + m.fn ? m.tp / (m.tp + m.fn) : null;
      return {
        task,
        ...m,
        precision: p,
        recall: r,
        f1: 2 * m.tp + m.fp + m.fn ? (2 * m.tp) / (2 * m.tp + m.fp + m.fn) : null,
      };
    }),
  };
}

export function safeReport(suite, portfolio, imported, liveChecks = null) {
  const { items, ...aggregate } = portfolio;
  return {
    schema: 2,
    exportedAt: new Date().toISOString(),
    guardrails: suite,
    portfolio: aggregate,
    importedMetrics: imported,
    liveChecks,
  };
}
