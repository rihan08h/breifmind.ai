import { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Cpu,
  Download,
  FileCode2,
  FileText,
  Globe,
  Loader2,
  Play,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from 'lucide-react';
import {
  fetchVerificationReportRemote,
  getMarkdownExportUrl,
  getPdfExportUrl,
  getVerificationReportExportUrl,
  runProjectVerificationRemote,
} from '../services/api';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

const STATUS_BADGE = {
  passed: 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300',
  implemented: 'border-sky-500/35 bg-sky-500/15 text-sky-300',
  confirmed: 'border-indigo-500/35 bg-indigo-500/15 text-indigo-300',
  pending: 'border-amber-500/35 bg-amber-500/15 text-amber-300',
  deferred: 'border-[var(--bm-border-strong)] bg-[var(--bm-hover)] text-[var(--bm-text-muted)]',
  failed: 'border-rose-500/35 bg-rose-500/15 text-rose-300',
  partial: 'border-amber-500/35 bg-amber-500/15 text-amber-300',
};

export default function VerificationReportView({ projectId = null }) {
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const projects = useAppStore((s) => s.projects);
  const wb = useWorkbenchStore();

  const resolvedProjectId = projectId || activeProjectId;
  const project = projects.find((p) => p.id === resolvedProjectId) || null;

  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [error, setError] = useState('');

  const loadReport = useCallback(async () => {
    if (!resolvedProjectId) return;
    setLoading(true);
    setError('');
    try {
      const data = await fetchVerificationReportRemote(
        resolvedProjectId,
        wb.activeBuildId || null
      );
      setReport(data);
    } catch (err) {
      setError(err?.response?.data?.detail || err.message || 'Unable to load verification report.');
    } finally {
      setLoading(false);
    }
  }, [resolvedProjectId, wb.activeBuildId]);

  useEffect(() => {
    void loadReport();
  }, [loadReport]);

  const handleRunVerification = async (ensureRunning = false) => {
    if (!resolvedProjectId || verifying) return;
    setVerifying(true);
    setError('');
    try {
      const data = await runProjectVerificationRemote(resolvedProjectId, {
        buildId: wb.activeBuildId || null,
        ensureRunning,
      });
      setReport(data);
    } catch (err) {
      setError(err?.response?.data?.detail || err.message || 'Verification failed.');
    } finally {
      setVerifying(false);
    }
  };

  if (!resolvedProjectId) {
    return (
      <div className="flex h-full items-center justify-center bg-[var(--bm-editor)] p-8 text-[14px] text-[var(--bm-text-muted)]">
        Select or create a project to inspect its Engineering Verification Report.
      </div>
    );
  }

  const summary = report?.summary || {};
  const rt = report?.runtime_verification || {};
  const browser = report?.browser_evidence || {};
  const statusCls = STATUS_BADGE[report?.status] || STATUS_BADGE.pending;

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[var(--bm-editor)] text-[13.5px] text-[var(--bm-text)]">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-4 py-2.5">
        <div className="flex items-center gap-2.5">
          <ShieldCheck className="h-4 w-4 text-[var(--bm-accent)]" />
          <span className="text-[14.5px] font-semibold text-[var(--bm-text-bright)]">
            Engineering Verification Report
          </span>
          {project && (
            <span className="text-[13px] text-[var(--bm-text-secondary)]">
              · {project.title}
            </span>
          )}
          {report?.status && (
            <span className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold uppercase ${statusCls}`}>
              {report.status}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={verifying}
            onClick={() => handleRunVerification(false)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--bm-text-bright)] hover:bg-[var(--bm-hover)] disabled:opacity-40"
          >
            {verifying ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
            Re-Verify
          </button>
          <button
            type="button"
            disabled={verifying}
            onClick={() => handleRunVerification(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--bm-accent)] px-3 py-1.5 text-[12.5px] font-semibold text-white hover:bg-[var(--bm-accent-hover)] disabled:opacity-40"
          >
            {verifying ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            Start Runtime &amp; Verify
          </button>
          <a
            href={getVerificationReportExportUrl(resolvedProjectId, 'markdown', report?.build_id)}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <Download className="h-3.5 w-3.5" />
            Report (.md)
          </a>
          <a
            href={getVerificationReportExportUrl(resolvedProjectId, 'json', report?.build_id)}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            JSON
          </a>
          <a
            href={getPdfExportUrl(resolvedProjectId)}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <FileText className="h-3.5 w-3.5" />
            12-Section Brief (PDF)
          </a>
          <a
            href={getMarkdownExportUrl(resolvedProjectId)}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            Brief (.md)
          </a>
        </div>
      </div>

      {/* Body */}
      <div className="min-h-0 flex-1 overflow-y-auto p-5 space-y-5">
        {error && (
          <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-[13px] text-rose-300">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {loading && !report ? (
          <div className="flex items-center justify-center py-16 text-[var(--bm-text-muted)]">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            Loading persisted verification evidence...
          </div>
        ) : report ? (
          <>
            {/* Metric Cards */}
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-3.5">
                <div className="text-[11.5px] font-semibold uppercase tracking-wide text-[var(--bm-text-muted)]">
                  Verified Coverage
                </div>
                <div className="mt-1 text-[24px] font-bold text-[var(--bm-text-bright)]">
                  {summary.requirement_coverage_pct ?? 0}%
                </div>
                <div className="text-[12px] text-[var(--bm-text-secondary)]">
                  {summary.passed_count || 0}/{summary.active_requirements || 0} active reqs passed
                </div>
              </div>

              <div className="rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-3.5">
                <div className="text-[11.5px] font-semibold uppercase tracking-wide text-[var(--bm-text-muted)]">
                  Requirements
                </div>
                <div className="mt-1 text-[24px] font-bold text-[var(--bm-text-bright)]">
                  {summary.total_requirements || 0}
                </div>
                <div className="text-[12px] text-[var(--bm-text-secondary)]">
                  {summary.approved_count || 0} approved · {summary.deferred_count || 0} deferred
                </div>
              </div>

              <div className="rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-3.5">
                <div className="text-[11.5px] font-semibold uppercase tracking-wide text-[var(--bm-text-muted)]">
                  Workspace Files
                </div>
                <div className="mt-1 text-[24px] font-bold text-[var(--bm-text-bright)]">
                  {summary.workspace_file_count || 0}
                </div>
                <div className="truncate font-mono text-[11.5px] text-[var(--bm-text-secondary)]">
                  rev {report.revision_hash || 'n/a'}
                </div>
              </div>

              <div className="rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-3.5">
                <div className="text-[11.5px] font-semibold uppercase tracking-wide text-[var(--bm-text-muted)]">
                  Runtime Status
                </div>
                <div className="mt-1 flex items-center gap-2 text-[16px] font-semibold text-[var(--bm-text-bright)]">
                  <Globe className={`h-4 w-4 ${rt.running ? 'text-emerald-400' : 'text-[var(--bm-text-muted)]'}`} />
                  <span>{rt.runtime_label || 'Not initialized'}</span>
                </div>
                <div className="font-mono text-[11.5px] text-[var(--bm-text-secondary)]">
                  {rt.running
                    ? `${rt.frontend_port ? `FE :${rt.frontend_port}` : ''}${rt.frontend_port && rt.backend_port ? ' · ' : ''}${rt.backend_port ? `BE :${rt.backend_port}` : ''}`
                    : rt.stage || 'awaiting_execution'}
                </div>
              </div>
            </div>

            {/* Requirement-to-Code-to-Test Traceability Matrix */}
            <section className="rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] overflow-hidden">
              <div className="border-b border-[var(--bm-border)] px-4 py-3 font-semibold text-[var(--bm-text-bright)]">
                Requirement-to-Code-to-Test Traceability Matrix
              </div>
              <div className="divide-y divide-[var(--bm-border)]">
                {(report.traceability || []).length === 0 ? (
                  <div className="p-4 text-[var(--bm-text-muted)]">
                    No requirements recorded for this project yet.
                  </div>
                ) : (
                  (report.traceability || []).map((row) => {
                    const vCls = STATUS_BADGE[row.verification_status] || STATUS_BADGE.pending;
                    return (
                      <div key={row.requirement_id} className="p-4 space-y-2">
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-[12px] font-semibold text-[var(--bm-accent)]">
                                {row.code}
                              </span>
                              <span className="rounded bg-[var(--bm-editor)] px-2 py-0.5 text-[11.5px] text-[var(--bm-text-secondary)]">
                                {row.category}
                              </span>
                              <span className="text-[11.5px] text-[var(--bm-text-muted)]">
                                {row.provenance}
                              </span>
                              {row.delegated && (
                                <span className="rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-300">
                                  Delegated default
                                </span>
                              )}
                            </div>
                            <p className="text-[13.5px] font-medium text-[var(--bm-text-bright)]">
                              {row.statement}
                            </p>
                          </div>
                          <span className={`shrink-0 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold uppercase ${vCls}`}>
                            {row.verification_status}
                          </span>
                        </div>

                        {/* Acceptance Criteria */}
                        {row.acceptance_criteria?.length > 0 && (
                          <div className="text-[12px] text-[var(--bm-text-secondary)]">
                            <span className="font-semibold text-[var(--bm-text-muted)]">Acceptance: </span>
                            {row.acceptance_criteria[0]}
                          </div>
                        )}

                        {/* Linked Source Files */}
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-[12px] text-[var(--bm-text-muted)]">Files:</span>
                          {(row.linked_files || []).length === 0 ? (
                            <span className="text-[12px] text-[var(--bm-text-muted)]">None linked yet</span>
                          ) : (
                            row.linked_files.map((lf) => (
                              <button
                                key={lf.path}
                                type="button"
                                onClick={() => report.build_id && wb.openFile(report.build_id, lf.path)}
                                className="inline-flex items-center gap-1 rounded-md border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-2 py-0.5 font-mono text-[11.5px] text-[var(--bm-text-bright)] hover:border-[var(--bm-accent)] hover:text-[var(--bm-accent)]"
                                title={(lf.reasons || []).join(' · ')}
                              >
                                <FileCode2 className="h-3 w-3 text-[var(--bm-accent)]" />
                                {lf.path}
                              </button>
                            ))
                          )}
                        </div>

                        {/* Test Evidence */}
                        {(row.test_cases || []).map((tc) => (
                          <div key={tc.id} className="rounded-lg bg-[var(--bm-editor)] px-3 py-1.5 text-[12px] text-[var(--bm-text-secondary)]">
                            <span className="font-mono font-semibold text-[var(--bm-text-bright)]">{tc.id}</span>
                            {' — '}
                            {tc.detail}
                          </div>
                        ))}
                      </div>
                    );
                  })
                )}
              </div>
            </section>

            {/* Functional Tests & Runtime Readiness */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <section className="rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-4 space-y-2.5">
                <div className="font-semibold text-[var(--bm-text-bright)]">
                  Executable Functional Acceptance Tests
                </div>
                {(report.functional_tests || []).length === 0 ? (
                  <div className="text-[12.5px] text-[var(--bm-text-muted)]">
                    No live acceptance tests have been executed yet. Click &ldquo;Start Runtime &amp; Verify&rdquo; above.
                  </div>
                ) : (
                  <div className="space-y-2">
                    {report.functional_tests.map((tc) => (
                      <div
                        key={tc.id}
                        className="flex items-start gap-2 rounded-lg border border-[var(--bm-border)] bg-[var(--bm-editor)] px-3 py-2 text-[12.5px]"
                      >
                        {tc.status === 'passed' ? (
                          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                        ) : tc.status === 'failed' ? (
                          <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                        ) : (
                          <Clock className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                        )}
                        <div className="min-w-0">
                          <div className="font-medium text-[var(--bm-text-bright)]">{tc.name}</div>
                          <div className="text-[12px] text-[var(--bm-text-secondary)]">{tc.detail}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              <section className="rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-4 space-y-2.5">
                <div className="font-semibold text-[var(--bm-text-bright)]">
                  Runtime, Browser &amp; Asset Evidence
                </div>
                <div className="grid grid-cols-2 gap-2 text-[12px]">
                  <div className="rounded-lg bg-[var(--bm-editor)] px-3 py-2">
                    <span className="text-[var(--bm-text-muted)]">Viewport Meta: </span>
                    <strong className="text-[var(--bm-text-bright)]">
                      {browser.responsive_meta ? 'Present' : 'Not detected'}
                    </strong>
                  </div>
                  <div className="rounded-lg bg-[var(--bm-editor)] px-3 py-2">
                    <span className="text-[var(--bm-text-muted)]">Missing Assets: </span>
                    <strong className={browser.missing_assets?.length ? 'text-rose-400' : 'text-emerald-400'}>
                      {browser.missing_assets?.length || 0}
                    </strong>
                  </div>
                  <div className="rounded-lg bg-[var(--bm-editor)] px-3 py-2">
                    <span className="text-[var(--bm-text-muted)]">JS Errors: </span>
                    <strong className={browser.js_errors?.length ? 'text-rose-400' : 'text-emerald-400'}>
                      {browser.js_errors?.length || 0}
                    </strong>
                  </div>
                  <div className="rounded-lg bg-[var(--bm-editor)] px-3 py-2">
                    <span className="text-[var(--bm-text-muted)]">Browser Probe: </span>
                    <strong className="text-[var(--bm-text-bright)]">
                      {browser.browser_automation?.status || 'not_run'}
                    </strong>
                  </div>
                </div>
                <div className="space-y-1.5 pt-1">
                  {Object.entries(rt.checks || {}).map(([name, chk]) => (
                    <div key={name} className="flex items-center justify-between gap-2 text-[12px]">
                      <span className="font-mono text-[var(--bm-text-secondary)]">{name}</span>
                      <span
                        className={
                          chk.status === 'passed'
                            ? 'text-emerald-400'
                            : chk.status === 'failed'
                              ? 'text-rose-400'
                              : 'text-[var(--bm-text-muted)]'
                        }
                      >
                        {chk.status}
                        {chk.duration_ms != null ? ` (${chk.duration_ms} ms)` : ''}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            </div>

            {/* Model Execution Metrics, Fallbacks, Repairs & Known Limitations */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <section className="rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-4 space-y-2">
                <div className="flex items-center gap-2 font-semibold text-[var(--bm-text-bright)]">
                  <Cpu className="h-4 w-4 text-[var(--bm-accent)]" />
                  <span>Model Execution, Fallbacks &amp; Repairs</span>
                </div>
                {(report.model_metrics?.executions || []).length === 0 ? (
                  <div className="text-[12.5px] text-[var(--bm-text-muted)]">
                    No model build executions recorded for this project yet.
                  </div>
                ) : (
                  <div className="space-y-1.5 text-[12px]">
                    {report.model_metrics.executions.slice(0, 6).map((ex) => (
                      <div key={ex.task_id} className="rounded-lg bg-[var(--bm-editor)] px-3 py-2 font-mono">
                        <div className="text-[var(--bm-text-bright)]">{ex.model} ({ex.status})</div>
                        <div className="text-[var(--bm-text-muted)]">
                          worker: {ex.worker_total_ms ?? '—'} ms · 1st file: {ex.time_to_first_file_ms ?? '—'} ms
                        </div>
                      </div>
                    ))}
                  </div>
                )}
                {(report.provider_fallbacks || []).length > 0 && (
                  <div className="pt-1 text-[12px] text-amber-300">
                    Fallbacks: {report.provider_fallbacks.map((f) => `${f.from_model} → ${f.to_model}`).join(', ')}
                  </div>
                )}
                {(report.repair_history || []).length > 0 && (
                  <div className="pt-1 space-y-1 text-[12px]">
                    <div className="font-medium text-[var(--bm-text-bright)]">Automated Repairs:</div>
                    {report.repair_history.map((rp, i) => (
                      <div key={i} className="text-[var(--bm-text-secondary)]">
                        • [{rp.source}] {rp.detail}
                      </div>
                    ))}
                  </div>
                )}
              </section>

              <section className="rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-4 space-y-2">
                <div className="font-semibold text-[var(--bm-text-bright)]">
                  Known Limitations &amp; Provenance Notes
                </div>
                <ul className="space-y-1.5 text-[12.5px] text-[var(--bm-text-secondary)]">
                  {(report.known_limitations || []).length === 0 ? (
                    <li>No limitations recorded for the latest run.</li>
                  ) : (
                    report.known_limitations.map((lim, i) => (
                      <li key={i} className="flex items-start gap-2">
                        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                        <span>{lim}</span>
                      </li>
                    ))
                  )}
                </ul>
              </section>
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}
