import { useEffect, useState, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Check,
  AlertTriangle,
  Plus,
  Search,
  X,
  FileCheck2,
  Edit3,
  Loader2,
  Bot,
  Code2,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import AgentToolTrace from '../components/AgentToolTrace';

const STATUS_STYLES = {
  CONFIRMED: 'bg-emerald-600 text-white',
  MISSING: 'bg-amber-500 text-white',
  CONFLICT: 'bg-rose-600 text-white',
  UNVERIFIED: 'bg-[#8B7CF6] text-white',
};

export default function RequirementsPage() {
  const navigate = useNavigate();
  const {
    projects,
    activeProjectId,
    capabilities,
    intelligenceByProject,
    loadProjectIntelligence,
    reviewRequirement,
    setActiveProjectId,
    updateRequirement,
    addRequirement,
    compileBrief,
    runProjectAgent,
  } = useAppStore();

  const project = useMemo(
    () => projects.find((p) => p.id === activeProjectId) || projects[0] || null,
    [projects, activeProjectId]
  );

  const intelligence = project ? intelligenceByProject[project.id] || null : null;

  const evidenceByReqId = useMemo(() => {
    const map = {};
    (intelligence?.evidence || []).forEach((item) => {
      map[item.requirement_id] = item;
    });
    return map;
  }, [intelligence]);

  useEffect(() => {
    if (project?.id) {
      loadProjectIntelligence(project.id);
    }
  }, [project?.id, project?.updated_at, loadProjectIntelligence]);

  const statusOptions = useMemo(() => {
    const fromApi = capabilities?.requirement_statuses || [];
    const dynamic =
      fromApi.length > 0
        ? fromApi
        : Array.from(
            new Set((project?.requirements || []).map((r) => r.status).filter(Boolean))
          );
    return ['ALL', ...dynamic];
  }, [capabilities, project]);

  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [editingReqId, setEditingReqId] = useState(null);
  const [editStatement, setEditStatement] = useState('');
  const [compileError, setCompileError] = useState('');
  const [requestError, setRequestError] = useState('');
  const [compiling, setCompiling] = useState(false);
  const [auditing, setAuditing] = useState(false);
  const [auditReport, setAuditReport] = useState(null);

  const [addOpen, setAddOpen] = useState(false);
  const [newCategory, setNewCategory] = useState('Functional');
  const [newStatement, setNewStatement] = useState('');
  const [newStatus, setNewStatus] = useState('CONFIRMED');

  const filteredReqs = useMemo(() => {
    if (!project) return [];
    return project.requirements.filter((r) => {
      const matchStatus = statusFilter === 'ALL' || r.status === statusFilter;
      const q = query.trim().toLowerCase();
      const matchQuery =
        !q ||
        r.code.toLowerCase().includes(q) ||
        r.category.toLowerCase().includes(q) ||
        r.statement.toLowerCase().includes(q);
      return matchStatus && matchQuery;
    });
  }, [project, query, statusFilter]);

  if (!project) {
    return (
      <div className="flex h-full items-center justify-center bg-[#F8F9FC]">
        <button
          type="button"
          onClick={() => navigate('/')}
          className="rounded-xl bg-[#405CF5] px-4 py-2 text-xs font-semibold text-white"
        >
          Start a Project Intake
        </button>
      </div>
    );
  }

  const handleSaveEdit = async (reqId) => {
    if (!editStatement.trim()) return;
    setRequestError('');
    try {
      await updateRequirement(project.id, reqId, {
        statement: editStatement.trim(),
        status: 'CONFIRMED',
        approved: true,
      });
      setEditingReqId(null);
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    }
  };

  const handleAddReq = async (e) => {
    e.preventDefault();
    if (!newStatement.trim()) return;
    setRequestError('');
    try {
      await addRequirement(project.id, {
        category: newCategory,
        statement: newStatement.trim(),
        status: newStatus,
      });
      setNewStatement('');
      setAddOpen(false);
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    }
  };

  const handleAgentAudit = async () => {
    if (auditing) return;
    setAuditing(true);
    setRequestError('');
    setAuditReport(null);
    try {
      const result = await runProjectAgent(
        project.id,
        'Audit all existing requirements in this project. Add up to 3 high-value missing functional, security, or edge-case requirements (status UNVERIFIED or MISSING) and add clarification questions for critical blockers if needed. Summarize the audit concisely.'
      );
      setAuditReport({
        answer: result.answer,
        toolTrace: result.tool_trace || [],
        modelUsed: result.model_used || '',
      });
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    } finally {
      setAuditing(false);
    }
  };

  const handleCompile = async () => {
    setCompileError('');
    setRequestError('');
    setCompiling(true);
    try {
      await compileBrief(project.id, true);
      navigate(`/brief/${project.id}`);
    } catch (err) {
      setCompileError(err?.response?.data?.detail || err.message);
    } finally {
      setCompiling(false);
    }
  };

  const unresolvedConflicts = project.conflicts.filter((c) => !c.resolved).length;

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-[#F8F9FC] px-6 py-6 sm:px-10">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[#E7EAF2] pb-5">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl font-semibold tracking-tight text-[#172033]">
              Requirements
            </h1>
          </div>
          <p className="mt-1 text-xs text-[#647087]">
            Review, audit with Agentic AI, edit, and approve requirements before compiling or building.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <select
            value={project.id}
            onChange={(e) => {
              setActiveProjectId(e.target.value);
              setAuditReport(null);
            }}
            className="rounded-xl border border-[#E7EAF2] bg-white px-3 py-2 text-xs font-semibold text-[#172033] focus:outline-none"
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => setAddOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7EAF2] bg-white px-3.5 py-2 text-xs font-semibold text-[#172033] hover:bg-[#F8F9FC]"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Add Node</span>
          </button>

          <button
            type="button"
            disabled={auditing}
            onClick={handleAgentAudit}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#405CF5]/30 bg-[#405CF5]/8 px-3.5 py-2 text-xs font-semibold text-[#405CF5] hover:bg-[#405CF5]/15 disabled:opacity-50"
          >
            {auditing ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Bot className="h-3.5 w-3.5" />
            )}
            <span>{auditing ? 'Auditing...' : 'Agent Audit'}</span>
          </button>

          <button
            type="button"
            onClick={() => navigate(`/build?fromProject=${project.id}`)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7EAF2] bg-white px-3.5 py-2 text-xs font-semibold text-[#172033] hover:border-[#405CF5] hover:text-[#405CF5]"
          >
            <Code2 className="h-3.5 w-3.5 text-[#8B7CF6]" />
            <span>Build App</span>
          </button>

          <button
            type="button"
            disabled={compiling}
            onClick={handleCompile}
            className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-[#405CF5] to-[#8B7CF6] px-4 py-2 text-xs font-semibold text-white shadow-xs hover:opacity-95 disabled:opacity-50"
          >
            {compiling ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <FileCheck2 className="h-3.5 w-3.5" />
            )}
            <span>Compile 12-Section Brief</span>
          </button>
        </div>
      </div>

      {compileError && (
        <div className="mt-4 flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-700">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{compileError}</span>
        </div>
      )}
      {requestError && (
        <div role="alert" className="mt-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-700">
          {requestError}
        </div>
      )}

      {intelligence && (
        <div className="mt-4 grid grid-cols-1 gap-3 lg:grid-cols-3">
          <div className="rounded-2xl border border-[#E7EAF2] bg-white p-4">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wide text-[#647087]">
                Human Validation Gate
              </span>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                  intelligence.validation_gate?.status === 'approved'
                    ? 'bg-emerald-50 text-emerald-700'
                    : 'bg-amber-50 text-amber-800'
                }`}
              >
                {intelligence.validation_gate?.status === 'approved' ? 'APPROVED' : 'BLOCKED'}
              </span>
            </div>
            {intelligence.validation_gate?.blocking_reasons?.length > 0 ? (
              <ul className="mt-2 space-y-1 text-xs text-amber-900">
                {intelligence.validation_gate.blocking_reasons.map((reason, idx) => (
                  <li key={idx}>• {reason}</li>
                ))}
              </ul>
            ) : (
              <p className="mt-2 text-xs text-emerald-700">
                All readiness checks passed. Ready for certified brief &amp; build.
              </p>
            )}
          </div>

          <div className="rounded-2xl border border-[#E7EAF2] bg-white p-4">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wide text-[#647087]">
                Clarity Intelligence Score
              </span>
              <span className="text-sm font-bold text-[#405CF5]">
                {intelligence.clarity?.score ?? project.clarity_score}%
              </span>
            </div>
            <div className="mt-2 space-y-1">
              {(intelligence.clarity?.components || []).map((c) => (
                <div key={c.name} className="flex items-center justify-between text-[11px] text-[#4D5871]">
                  <span title={c.detail} className="truncate pr-2">{c.name}</span>
                  <span className="font-semibold text-[#172033]">
                    {c.points}/{c.max_points}
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-2xl border border-[#E7EAF2] bg-white p-4">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wide text-[#647087]">
                NetworkX Dependency Graph
              </span>
              <span
                className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                  intelligence.dependency_graph?.is_dag
                    ? 'bg-emerald-50 text-emerald-700'
                    : 'bg-rose-50 text-rose-700'
                }`}
              >
                {intelligence.dependency_graph?.is_dag ? 'Valid DAG' : 'Cycle Detected'}
              </span>
            </div>
            <p className="mt-2 text-xs text-[#4D5871]">
              {intelligence.dependency_graph?.node_count || 0} nodes ·{' '}
              {intelligence.dependency_graph?.edge_count || 0} edges
              {intelligence.dependency_graph?.cycles?.length > 0
                ? ` · ${intelligence.dependency_graph.cycles.length} cycle(s)`
                : ''}
            </p>
            {intelligence.dependency_graph?.topological_order?.length > 0 && (
              <p className="mt-1 truncate text-[11px] text-[#8C96AA]">
                Order: {intelligence.dependency_graph.topological_order.slice(0, 6).join(' → ')}
              </p>
            )}
          </div>
        </div>
      )}

      {auditReport && (
        <div className="mt-4 rounded-2xl border border-[#405CF5]/25 bg-white p-4 shadow-2xs">
          <div className="mb-2 flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#405CF5]">
              <Bot className="h-4 w-4" />
              Agentic Requirement Audit
            </span>
            <button
              type="button"
              onClick={() => setAuditReport(null)}
              className="rounded-md p-1 text-[#8C96AA] hover:bg-[#F3F5FA]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          <AgentToolTrace
            toolTrace={auditReport.toolTrace}
            modelUsed={auditReport.modelUsed}
          />
          <div className="markdown-body text-xs">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {auditReport.answer}
            </ReactMarkdown>
          </div>
        </div>
      )}

      {unresolvedConflicts > 0 && (
        <div className="mt-4 flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
          <span>
            <strong>{unresolvedConflicts} unresolved conflict(s)</strong> must be
            resolved in the Discovery Interview before compiling.
          </span>
          <button
            type="button"
            onClick={() => navigate('/')}
            className="font-semibold text-rose-700 underline"
          >
            Resolve Now
          </button>
        </div>
      )}

      {/* Filter & Search Bar */}
      <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          {statusOptions.map((st) => (
            <button
              key={st}
              type="button"
              onClick={() => setStatusFilter(st)}
              className={`rounded-full px-3.5 py-1 text-[11px] font-semibold transition-colors ${
                statusFilter === st
                  ? 'bg-[#405CF5] text-white'
                  : 'border border-[#E7EAF2] bg-white text-[#647087] hover:text-[#172033]'
              }`}
            >
              {st}
            </button>
          ))}
        </div>

        <div className="relative w-60">
          <Search className="pointer-events-none absolute top-1/2 left-3 h-3.5 w-3.5 -translate-y-1/2 text-[#8C96AA]" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter requirements..."
            className="w-full rounded-full border border-[#E7EAF2] bg-white py-1.5 pr-3 pl-8 text-xs text-[#172033] focus:border-[#405CF5] focus:outline-none"
          />
        </div>
      </div>

      {/* Requirement Cards Grid */}
      <div className="mt-6 grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3 pb-10">
        {filteredReqs.map((req) => {
          const isEditing = editingReqId === req.id;
          return (
            <motion.div
              key={req.id}
              layout
              className={`flex flex-col justify-between rounded-2xl border bg-white p-5 shadow-[0_2px_10px_rgba(23,32,51,0.03)] ${
                req.status === 'CONFLICT'
                  ? 'border-rose-300'
                  : req.status === 'MISSING'
                  ? 'border-amber-300/80'
                  : 'border-[#E7EAF2]'
              }`}
            >
              <div>
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-semibold text-[#4D5871]">
                    {req.code} · {req.category}
                  </span>
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-[10px] font-semibold tracking-wide ${
                      STATUS_STYLES[req.status] || STATUS_STYLES.UNVERIFIED
                    }`}
                  >
                    {req.status}
                  </span>
                </div>

                {isEditing ? (
                  <div className="mt-3 space-y-2">
                    <textarea
                      rows={3}
                      value={editStatement}
                      onChange={(e) => setEditStatement(e.target.value)}
                      className="w-full rounded-xl border border-[#405CF5] bg-[#F8F9FC] p-2.5 text-xs text-[#172033] focus:outline-none"
                    />
                    <div className="flex justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => setEditingReqId(null)}
                        className="rounded-lg border border-[#E7EAF2] px-2.5 py-1 text-[11px]"
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        onClick={() => handleSaveEdit(req.id)}
                        className="rounded-lg bg-[#405CF5] px-2.5 py-1 text-[11px] font-semibold text-white"
                      >
                        Save &amp; Confirm
                      </button>
                    </div>
                  </div>
                ) : (
                  <>
                    <p className="mt-2.5 text-sm font-medium leading-snug text-[#172033]">
                      {req.statement}
                    </p>
                    {req.rationale && (
                      <p className="mt-1.5 text-xs leading-relaxed text-[#647087]">
                        {req.rationale}
                      </p>
                    )}
                  </>
                )}
              </div>

              <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-[#F1F4FA] pt-3">
                <div className="flex flex-wrap items-center gap-2 text-[11px] text-[#8C96AA]">
                  <span>
                    {req.provenance} · Turn {req.source_turn}
                  </span>
                  {evidenceByReqId[req.id] && (
                    <span
                      className={`rounded-md px-1.5 py-0.5 text-[10px] font-semibold ${
                        evidenceByReqId[req.id].match === 'exact_literal'
                          ? 'bg-emerald-50 text-emerald-700'
                          : evidenceByReqId[req.id].match === 'token_grounded'
                            ? 'bg-[#EEF2FF] text-[#405CF5]'
                            : 'bg-slate-100 text-slate-600'
                      }`}
                    >
                      {evidenceByReqId[req.id].match.replace('_', ' ')} (
                      {Math.round((evidenceByReqId[req.id].overlap_ratio || 0) * 100)}%)
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    title="Edit statement"
                    onClick={() => {
                      setEditingReqId(req.id);
                      setEditStatement(req.statement);
                    }}
                    className="rounded-lg p-1.5 text-[#647087] hover:bg-[#F3F5FA] hover:text-[#172033]"
                  >
                    <Edit3 className="h-3.5 w-3.5" />
                  </button>

                  {req.status !== 'CONFIRMED' && (
                    <button
                      type="button"
                      onClick={() =>
                        reviewRequirement(project.id, req.id, 'approve').catch(
                          (error) =>
                            setRequestError(
                              error?.response?.data?.detail || error.message
                            )
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-lg bg-emerald-50 px-2.5 py-1 text-[11px] font-semibold text-emerald-700 hover:bg-emerald-100"
                    >
                      <Check className="h-3 w-3" />
                      <span>Approve</span>
                    </button>
                  )}

                  {req.status !== 'MISSING' && (
                    <button
                      type="button"
                      onClick={() =>
                        reviewRequirement(project.id, req.id, 'defer').catch(
                          (error) =>
                            setRequestError(
                              error?.response?.data?.detail || error.message
                            )
                        )
                      }
                      className="rounded-lg bg-amber-50 px-2 py-1 text-[11px] font-medium text-amber-800 hover:bg-amber-100"
                    >
                      Defer
                    </button>
                  )}

                  {req.status === 'CONFIRMED' && (
                    <button
                      type="button"
                      onClick={() =>
                        updateRequirement(project.id, req.id, {
                          status: 'MISSING',
                          approved: false,
                        }).catch((error) =>
                          setRequestError(error?.response?.data?.detail || error.message)
                        )
                      }
                      className="rounded-lg bg-[#F8F9FC] px-2.5 py-1 text-[11px] font-medium text-[#647087] hover:bg-amber-50 hover:text-amber-700"
                    >
                      Flag Gap
                    </button>
                  )}
                </div>
              </div>
            </motion.div>
          );
        })}
      </div>

      {/* Add Requirement Modal */}
      <AnimatePresence>
        {addOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => setAddOpen(false)}
            className="fixed inset-0 z-50 flex items-center justify-center bg-[#172033]/35 p-4 backdrop-blur-[2px]"
          >
            <motion.form
              initial={{ opacity: 0, scale: 0.96 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.96 }}
              onClick={(e) => e.stopPropagation()}
              onSubmit={handleAddReq}
              className="w-full max-w-md rounded-2xl border border-[#E7EAF2] bg-white p-6 shadow-xl"
            >
              <div className="mb-4 flex items-center justify-between">
                <h3 className="text-base font-semibold text-[#172033]">
                  Add Requirement Node
                </h3>
                <button
                  type="button"
                  onClick={() => setAddOpen(false)}
                  className="rounded-lg p-1 text-[#647087] hover:bg-[#F3F5FA]"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <div className="space-y-3">
                <div>
                  <label className="mb-1 block text-xs font-medium text-[#4D5871]">
                    Category
                  </label>
                  <input
                    type="text"
                    value={newCategory}
                    onChange={(e) => setNewCategory(e.target.value)}
                    className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-[#4D5871]">
                    Initial Status
                  </label>
                  <select
                    value={newStatus}
                    onChange={(e) => setNewStatus(e.target.value)}
                    className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                  >
                    <option value="CONFIRMED">CONFIRMED</option>
                    <option value="MISSING">MISSING</option>
                    <option value="UNVERIFIED">UNVERIFIED</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-[#4D5871]">
                    Requirement Statement
                  </label>
                  <textarea
                    required
                    rows={3}
                    value={newStatement}
                    onChange={(e) => setNewStatement(e.target.value)}
                    placeholder="System shall..."
                    className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                  />
                </div>
              </div>
              <div className="mt-5 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setAddOpen(false)}
                  className="rounded-xl border border-[#E7EAF2] px-4 py-2 text-xs font-medium text-[#4D5871]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="rounded-xl bg-[#405CF5] px-4 py-2 text-xs font-semibold text-white"
                >
                  Add Node
                </button>
              </div>
            </motion.form>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
