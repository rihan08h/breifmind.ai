import { useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Bot,
  CheckCircle2,
  Database,
  Download,
  FlaskConical,
  Play,
  RefreshCw,
  ShieldCheck,
  Upload,
  Workflow,
  XCircle,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { useAppStore } from '../store/useAppStore';
import {
  probeMcpServersRemote,
  probeModelInferenceRemote,
} from '../services/api';
import {
  auditPortfolio,
  evaluatePredictions,
  runGuardrailSuite,
  safeReport,
} from '../utils/evaluationLab.mjs';

const panel = 'rounded-2xl border border-[#E7EAF2] bg-white p-5';
const btn =
  'inline-flex items-center justify-center gap-2 rounded-xl border border-[#E7EAF2] bg-white px-3 py-2.5 text-sm font-medium text-[#34415A] hover:bg-[#F8F9FC] disabled:opacity-50';
const primary =
  'inline-flex items-center justify-center gap-2 rounded-xl bg-[#405CF5] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#344EDB] disabled:opacity-50';

const pct = (v) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`);

const TASK_LABELS = {
  extraction: 'Requirement extraction',
  gap_detection: 'Gap detection',
  conflict_detection: 'Conflict detection',
};

const TEMPLATE = {
  cases: [
    {
      id: 'case-1',
      task: 'extraction',
      expected: ['FR-1', 'FR-2'],
      predicted: ['FR-1', 'FR-3'],
    },
  ],
};

function download(name, data) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
  );
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Kpi({ icon: Icon, label, value, detail, tone = 'blue' }) {
  return (
    <div className={panel}>
      <Icon
        size={20}
        className={
          tone === 'amber'
            ? 'text-amber-600'
            : tone === 'green'
              ? 'text-emerald-600'
              : 'text-[#405CF5]'
        }
      />
      <p className="mt-3 text-xs text-[#647087]">{label}</p>
      <p className="mt-1 break-words text-2xl font-semibold text-[#172033]">
        {value}
      </p>
      <p className="mt-1 text-xs leading-relaxed text-[#647087]">{detail}</p>
    </div>
  );
}

export default function EvaluationPage() {
  const projects = useAppStore((s) => s.projects);
  const sync = useAppStore((s) => s.syncProjectsFromBackend);
  const setActiveProjectId = useAppStore((s) => s.setActiveProjectId);
  const loading = useAppStore((s) => s.isLoadingProjects);
  const backendStatus = useAppStore((s) => s.backendStatus);
  const backendError = useAppStore((s) => s.backendError);
  const capabilities = useAppStore((s) => s.capabilities);

  const portfolio = useMemo(() => auditPortfolio(projects), [projects]);

  const [suite, setSuite] = useState(null);
  const [imported, setImported] = useState(null);
  const [liveChecks, setLiveChecks] = useState(null);
  const [probingLive, setProbingLive] = useState(false);
  const [error, setError] = useState('');
  const [tab, setTab] = useState('audit');
  const [filter, setFilter] = useState('all');
  const [refreshing, setRefreshing] = useState(false);

  async function refresh() {
    setRefreshing(true);
    setError('');
    try {
      await sync();
    } catch {
      setError(
        'Project refresh failed. The last loaded records may be stale.'
      );
    } finally {
      setRefreshing(false);
    }
  }

  async function runLiveChecks() {
    setProbingLive(true);
    setError('');
    try {
      const [mcp, model] = await Promise.all([
        probeMcpServersRemote(true),
        probeModelInferenceRemote(capabilities?.ai?.active_model || null),
      ]);
      setLiveChecks({
        executedAt: new Date().toISOString(),
        mcp,
        model,
      });
      setTab('live');
    } catch (err) {
      setError(
        err?.response?.data?.detail ||
          err.message ||
          'Live backend probe failed.'
      );
    } finally {
      setProbingLive(false);
    }
  }

  async function loadFile(event) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    setError('');
    setImported(null);
    try {
      if (file.size > 2 * 1024 * 1024)
        throw Error('Choose a JSON file up to 2 MB.');
      setImported(evaluatePredictions(JSON.parse(await file.text())));
      setTab('metrics');
    } catch (e) {
      setError(
        e instanceof SyntaxError
          ? 'Invalid JSON. Download the example format.'
          : e.message
      );
    }
  }

  const stale =
    loading || refreshing || backendStatus !== 'online' || Boolean(backendError);

  const connectedMcp = liveChecks?.mcp?.servers
    ? liveChecks.mcp.servers.filter((s) => s.status === 'connected').length
    : 0;
  const totalMcp = liveChecks?.mcp?.servers?.length || 0;

  return (
    <main className="h-full overflow-y-auto bg-[#F5F7FB] p-4 md:p-8">
      <div className="mx-auto max-w-[1500px] space-y-5">
        <header className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <div className="rounded-xl bg-[#405CF5] p-3 text-white">
              <Activity size={23} />
            </div>
            <div>
              <p className="text-xs font-semibold tracking-wide text-[#405CF5]">
                BRIEFMIND / EVALUATION LAB
              </p>
              <h1 className="mt-1 text-2xl font-semibold text-[#172033] md:text-3xl">
                AI Performance &amp; Evaluation
              </h1>
              <p className="mt-1 text-sm text-[#647087]">
                Audit live projects, verify backend model &amp; MCP latency, and
                score labeled evaluation datasets (Precision / Recall / F1).
              </p>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <button
              className={btn}
              onClick={() =>
                download('briefmind-evaluation-report.json', {
                  ...safeReport(suite, portfolio, imported, liveChecks),
                  projectSnapshotMayBeStale: stale,
                })
              }
            >
              <Download size={16} /> Export report
            </button>
            <button
              className={btn}
              disabled={probingLive}
              onClick={runLiveChecks}
            >
              <Bot size={16} />
              {probingLive ? 'Probing backend...' : 'Run live model & MCP probe'}
            </button>
            <button
              className={primary}
              onClick={() => {
                setSuite(runGuardrailSuite());
                setTab('guardrails');
                setFilter('all');
              }}
            >
              <Play size={16} /> Run guardrail suite
            </button>
          </div>
        </header>

        {error && (
          <p role="alert" className="rounded-xl bg-rose-50 p-3 text-sm text-rose-800">
            {error}
          </p>
        )}

        <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
          <Kpi
            icon={Database}
            label="Requirements audited"
            value={portfolio.total}
            detail={`${portfolio.items.length} loaded projects${
              stale ? ' · sync pending' : ''
            }`}
          />
          <Kpi
            icon={AlertTriangle}
            label="Inconsistent confirmations"
            value={portfolio.inconsistent}
            detail="Confirmed status disagrees with strict provenance rules"
            tone={portfolio.inconsistent > 0 ? 'amber' : 'green'}
          />
          <Kpi
            icon={ShieldCheck}
            label="Guardrail checks"
            value={suite ? `${suite.passed}/${suite.total}` : 'Not run'}
            detail={
              suite
                ? `${suite.durationMs.toFixed(2)} ms classifier suite`
                : 'Click Run guardrail suite'
            }
            tone={suite && suite.passed === suite.total ? 'green' : 'blue'}
          />
          <Kpi
            icon={FlaskConical}
            label="Live inference probe"
            value={
              liveChecks?.model
                ? liveChecks.model.status === 'ok'
                  ? `${liveChecks.model.latency_ms} ms`
                  : liveChecks.model.status
                : 'Not run'
            }
            detail={
              liveChecks?.model
                ? `${liveChecks.model.model} · MCP ${connectedMcp}/${totalMcp}`
                : 'Click Run live model & MCP probe'
            }
            tone={
              liveChecks?.model?.status === 'ok'
                ? 'green'
                : liveChecks
                  ? 'amber'
                  : 'blue'
            }
          />
        </div>

        <nav aria-label="Evaluation views" className="flex flex-wrap gap-2">
          {[
            ['audit', 'Project integrity audit'],
            ['live', 'Live model & MCP probes'],
            ['metrics', 'Labeled P/R/F1 benchmark'],
            ['guardrails', 'Guardrail classifier suite'],
          ].map(([id, title]) => (
            <button
              key={id}
              onClick={() => setTab(id)}
              aria-pressed={tab === id}
              className={`rounded-xl px-4 py-2 text-sm font-medium ${
                tab === id
                  ? 'bg-[#405CF5] text-white'
                  : 'border border-[#E7EAF2] bg-white text-[#647087]'
              }`}
            >
              {title}
            </button>
          ))}
        </nav>

        {tab === 'audit' && (
          <section className={panel}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="font-semibold text-[#172033]">
                  Loaded project integrity audit
                </h2>
                <p className="mt-1 text-sm text-[#647087]">
                  Read-only inspection of live project records from the backend.
                </p>
              </div>
              <button
                className={btn}
                disabled={refreshing || loading}
                onClick={refresh}
              >
                <RefreshCw
                  size={15}
                  className={refreshing ? 'animate-spin' : ''}
                />
                Refresh projects
              </button>
            </div>
            {stale && (
              <p className="mt-3 text-xs text-amber-800">
                Records may be stale or not yet synced. Click Refresh projects.
              </p>
            )}
            <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
              {[
                ['Recorded coverage', pct(portfolio.coverage)],
                ['Flagged blockers', portfolio.blockers],
                ['Open conflicts', portfolio.openConflicts],
                ['Open questions', portfolio.openQuestions],
              ].map(([label, value]) => (
                <div key={label} className="rounded-xl bg-[#F8F9FC] p-3">
                  <p className="text-xs text-[#647087]">{label}</p>
                  <p className="mt-1 text-xl font-semibold">{value}</p>
                </div>
              ))}
            </div>
            <div className="mt-4 space-y-3">
              {portfolio.items.length === 0 && (
                <p className="py-8 text-center text-sm text-[#647087]">
                  No project records loaded yet.
                </p>
              )}
              {portfolio.items.map((p) => (
                <article
                  key={p.id}
                  className="rounded-xl border border-[#E7EAF2] p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="font-medium text-[#172033]">{p.title}</h3>
                    <Link
                      to="/requirements"
                      onClick={() => setActiveProjectId(p.id)}
                      className="inline-flex items-center gap-1 text-sm text-[#405CF5]"
                    >
                      Review requirements <ArrowRight size={14} />
                    </Link>
                  </div>
                  <p className="mt-2 text-xs text-[#647087]">
                    {p.total} requirements · {p.inconsistent} inconsistent
                    confirmations · {p.sections}/
                    {capabilities?.brief_sections?.length || 12} populated
                    sections
                  </p>
                  {p.issues.map((issue, i) => (
                    <p
                      key={i}
                      className="mt-2 rounded-lg bg-amber-50 p-2 text-xs text-amber-900"
                    >
                      {issue.code}: {issue.kind} ({issue.detail})
                    </p>
                  ))}
                </article>
              ))}
            </div>
          </section>
        )}

        {tab === 'live' && (
          <section className={panel}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="font-semibold text-[#172033]">
                  Live backend model &amp; MCP probes
                </h2>
                <p className="mt-1 text-sm text-[#647087]">
                  Executes a real minimal inference call and real stdio MCP
                  handshakes against the running backend.
                </p>
              </div>
              <button
                className={primary}
                disabled={probingLive}
                onClick={runLiveChecks}
              >
                <Play size={15} />
                {probingLive ? 'Running...' : 'Run live probe'}
              </button>
            </div>
            {!liveChecks ? (
              <p className="py-10 text-center text-sm text-[#647087]">
                Click <strong>Run live probe</strong> to measure real model
                latency, token usage, and MCP server tool handshakes.
              </p>
            ) : (
              <div className="mt-4 grid gap-4 md:grid-cols-2">
                <div className="rounded-xl border border-[#E7EAF2] p-4">
                  <div className="flex items-center gap-2 font-semibold text-[#172033]">
                    <Bot size={16} className="text-[#405CF5]" />
                    <span>Model inference probe</span>
                  </div>
                  <p className="mt-2 text-xs text-[#647087]">
                    Model: <strong className="font-mono">{liveChecks.model.model}</strong>
                  </p>
                  <p className="mt-1 text-xs text-[#647087]">
                    Status: <strong>{liveChecks.model.status}</strong> · Latency:{' '}
                    <strong>{liveChecks.model.latency_ms ?? '—'} ms</strong>
                  </p>
                  {liveChecks.model.prompt_tokens != null && (
                    <p className="mt-1 text-xs text-[#647087]">
                      Tokens: {liveChecks.model.prompt_tokens} prompt /{' '}
                      {liveChecks.model.output_tokens ?? 0} output
                    </p>
                  )}
                  {liveChecks.model.error && (
                    <p className="mt-2 text-xs text-rose-700">
                      {liveChecks.model.error}
                    </p>
                  )}
                </div>

                <div className="rounded-xl border border-[#E7EAF2] p-4">
                  <div className="flex items-center gap-2 font-semibold text-[#172033]">
                    <Workflow size={16} className="text-[#405CF5]" />
                    <span>MCP server handshakes</span>
                  </div>
                  <div className="mt-2 space-y-2">
                    {(liveChecks.mcp?.servers || []).map((s) => (
                      <div
                        key={s.name}
                        className="flex items-center justify-between rounded-lg bg-[#F8F9FC] px-3 py-2 text-xs"
                      >
                        <span className="font-mono text-[#172033]">{s.name}</span>
                        <span className="text-[#647087]">
                          {s.status} · {s.tools?.length || 0} tools ·{' '}
                          {s.latency_ms ?? '—'} ms
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </section>
        )}

        {tab === 'metrics' && (
          <section className={panel}>
            <h2 className="font-semibold text-[#172033]">
              Labeled prediction benchmark (Precision / Recall / F1)
            </h2>
            <p className="mt-2 text-sm text-[#647087]">
              Import independently labeled expected IDs and model-predicted IDs.
              Exact label matching computes micro-averaged precision, recall,
              and F1 per task.
            </p>
            <div className="mt-4 flex flex-wrap gap-2">
              <label className={`${primary} cursor-pointer`}>
                <Upload size={16} /> Import evaluation JSON
                <input
                  type="file"
                  accept=".json,application/json"
                  className="sr-only"
                  onChange={loadFile}
                />
              </label>
              <button
                className={btn}
                onClick={() => download('example-evaluation-format.json', TEMPLATE)}
              >
                <Download size={16} /> Example format
              </button>
              {imported && (
                <button className={btn} onClick={() => setImported(null)}>
                  Clear imported data
                </button>
              )}
            </div>
            {imported ? (
              <div className="mt-4 overflow-x-auto">
                <p className="mb-3 text-xs text-[#647087]">
                  {imported.cases} labeled cases evaluated at{' '}
                  {new Date(imported.evaluatedAt).toLocaleString()}
                </p>
                <table className="w-full text-left text-sm">
                  <thead className="bg-slate-50 text-xs text-[#647087]">
                    <tr>
                      {['Task', 'Cases', 'TP / FP / FN', 'Precision', 'Recall', 'F1'].map(
                        (t) => (
                          <th key={t} className="p-3">
                            {t}
                          </th>
                        )
                      )}
                    </tr>
                  </thead>
                  <tbody>
                    {imported.metrics.map((m) => (
                      <tr key={m.task} className="border-b border-[#EEF0F5]">
                        <td className="p-3">{TASK_LABELS[m.task] || m.task}</td>
                        <td className="p-3">{m.cases}</td>
                        <td className="p-3">
                          {m.tp} / {m.fp} / {m.fn}
                        </td>
                        <td className="p-3">{pct(m.precision)}</td>
                        <td className="p-3">{pct(m.recall)}</td>
                        <td className="p-3">{pct(m.f1)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="py-10 text-center text-sm text-[#647087]">
                No labeled prediction dataset imported yet.
              </p>
            )}
          </section>
        )}

        {tab === 'guardrails' && (
          <section className={panel}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="font-semibold text-[#172033]">
                  Deterministic guardrail regression suite
                </h2>
                <p className="mt-1 text-sm text-[#647087]">
                  18 deterministic fixtures verifying conservative requirement
                  status classification.
                </p>
              </div>
              {suite && (
                <select
                  aria-label="Filter results"
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                  className="rounded-lg border border-[#E7EAF2] p-2 text-sm"
                >
                  <option value="all">All cases</option>
                  <option value="pass">Passed</option>
                  <option value="fail">Failed</option>
                </select>
              )}
            </div>
            {!suite ? (
              <div className="py-12 text-center text-sm text-[#647087]">
                Click <strong>Run guardrail suite</strong> to execute all 18
                classification checks.
              </div>
            ) : (
              <>
                <div className="mt-4 flex flex-wrap items-center gap-3 text-sm">
                  <span className="font-medium text-[#172033]">
                    {suite.passed} passed · {suite.total - suite.passed} failed
                  </span>
                  <span className="text-[#647087]">
                    {suite.durationMs.toFixed(2)} ms ·{' '}
                    {new Date(suite.executedAt).toLocaleString()}
                  </span>
                </div>
                <div className="mt-3 h-2 overflow-hidden rounded-full bg-slate-100">
                  <div
                    className="h-full bg-[#405CF5]"
                    style={{ width: `${(100 * suite.passed) / suite.total}%` }}
                  />
                </div>
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="bg-slate-50 text-xs text-[#647087]">
                      <tr>
                        {['Case', 'Expected', 'Actual', 'Result'].map((t) => (
                          <th key={t} className="p-3">
                            {t}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {suite.results
                        .filter(
                          (r) =>
                            filter === 'all' ||
                            (filter === 'pass' ? r.passed : !r.passed)
                        )
                        .map((r) => (
                          <tr key={r.id} className="border-b border-[#EEF0F5]">
                            <td className="p-3">
                              <span className="mr-2 text-xs text-[#647087]">
                                {r.id}
                              </span>
                              {r.name}
                            </td>
                            <td className="p-3">{r.expected}</td>
                            <td className="p-3">{r.actual}</td>
                            <td className="p-3">
                              <span
                                className={`inline-flex items-center gap-1 ${
                                  r.passed ? 'text-emerald-700' : 'text-rose-700'
                                }`}
                              >
                                {r.passed ? (
                                  <CheckCircle2 size={15} />
                                ) : (
                                  <XCircle size={15} />
                                )}{' '}
                                {r.passed ? 'Pass' : 'Fail'}
                              </span>
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </section>
        )}
      </div>
    </main>
  );
}
