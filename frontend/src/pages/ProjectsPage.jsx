import { useState, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Search,
  Plus,
  X,
  ArrowUpRight,
  Trash2,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';

export default function ProjectsPage() {
  const navigate = useNavigate();
  const {
    projects,
    capabilities,
    analyzePrompt,
    setActiveProjectId,
    deleteProject,
    backendError,
    isLoadingProjects,
  } = useAppStore();

  const stages = useMemo(() => {
    const fromApi = (capabilities?.workflow_stages || []).map((s) => s.key);
    const dynamic =
      fromApi.length > 0
        ? fromApi
        : Array.from(new Set(projects.map((p) => p.stage).filter(Boolean)));
    return ['ALL', ...dynamic];
  }, [capabilities, projects]);

  const stageStepMap = useMemo(() => {
    const map = {};
    (capabilities?.workflow_stages || []).forEach((s) => {
      map[s.key] = { order: s.order, total: s.total };
    });
    return map;
  }, [capabilities]);

  const [query, setQuery] = useState('');
  const [stageFilter, setStageFilter] = useState('ALL');
  const [modalOpen, setModalOpen] = useState(false);

  const [title, setTitle] = useState('');
  const [prompt, setPrompt] = useState('');
  const [domainHint, setDomainHint] = useState('');
  const [pmOwner, setPmOwner] = useState('');
  const [engLead, setEngLead] = useState('');
  const [creating, setCreating] = useState(false);
  const [requestError, setRequestError] = useState('');

  const filteredProjects = useMemo(() => {
    return projects.filter((p) => {
      const matchesStage = stageFilter === 'ALL' || p.stage === stageFilter;
      const q = query.trim().toLowerCase();
      const matchesQuery =
        !q ||
        p.title.toLowerCase().includes(q) ||
        p.domain.toLowerCase().includes(q) ||
        p.original_prompt.toLowerCase().includes(q);
      return matchesStage && matchesQuery;
    });
  }, [projects, query, stageFilter]);

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!prompt.trim() || creating) return;
    setCreating(true);
    setRequestError('');
    try {
      await analyzePrompt({
        prompt: prompt.trim(),
        title: title.trim() || undefined,
        domainHint: domainHint.trim() || undefined,
        pmOwner,
        engLead,
      });
      setTitle('');
      setPrompt('');
      setDomainHint('');
      setModalOpen(false);
      navigate('/');
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-[#F8F9FC] px-6 py-6 sm:px-10">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[#E7EAF2] pb-5">
        <div className="flex items-center gap-4">
          <h1 className="text-xl font-semibold tracking-tight text-[#172033]">
            Projects &amp; Briefs
          </h1>
          <button
            type="button"
            onClick={() => setModalOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#405CF5] px-3.5 py-2 text-xs font-semibold text-white shadow-[0_4px_12px_rgba(64,92,245,0.22)] hover:bg-[#344EDB]"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Create Project</span>
          </button>
        </div>

        {backendError && (
          <p role="alert" className="mt-4 rounded-xl bg-rose-50 px-4 py-3 text-xs text-rose-700">
            Backend error: {backendError}
          </p>
        )}
        {requestError && (
          <p role="alert" className="mt-4 rounded-xl bg-rose-50 px-4 py-3 text-xs text-rose-700">
            {requestError}
          </p>
        )}

        <div className="flex items-center gap-3">
          <div className="relative w-64">
            <Search className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-[#8C96AA]" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search projects..."
              className="w-full rounded-full border border-[#E7EAF2] bg-white py-2 pr-4 pl-9 text-xs text-[#172033] placeholder-[#8C96AA] focus:border-[#405CF5] focus:outline-none"
            />
          </div>
        </div>
      </div>

      {/* Stage Filters */}
      <div className="mt-5 flex flex-wrap gap-2">
        {stages.map((st) => (
          <button
            key={st}
            type="button"
            onClick={() => setStageFilter(st)}
            className={`rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors ${
              stageFilter === st
                ? 'bg-[#405CF5] text-white'
                : 'border border-[#E7EAF2] bg-white text-[#647087] hover:text-[#172033]'
            }`}
          >
            {st}
          </button>
        ))}
      </div>

      {/* 4-Column Project Grid */}
      {isLoadingProjects && projects.length === 0 ? (
        <p className="mt-8 text-sm text-[#647087]">Loading projects from the backend...</p>
      ) : filteredProjects.length === 0 ? (
        <p className="mt-8 rounded-xl border border-dashed border-[#DDE2EE] bg-white p-8 text-center text-sm text-[#647087]">
          {projects.length === 0
            ? 'No projects yet. Create a brief to start a real AI discovery session.'
            : 'No projects match these filters.'}
        </p>
      ) : (
      <div className="mt-6 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {filteredProjects.map((project, index) => {
          const confirmed = project.requirements.filter(
            (r) => r.status === 'CONFIRMED'
          ).length;
          const missing = project.requirements.filter(
            (r) => r.status === 'MISSING'
          ).length;
          const stageMeta = stageStepMap[project.stage] || { order: 1, total: 4 };
          const stepNum = stageMeta.order;
          const totalSteps = stageMeta.total;

          return (
            <motion.div
              key={project.id}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: index * 0.03 }}
              whileHover={{ y: -3 }}
              onClick={() => {
                setActiveProjectId(project.id);
                if (project.stage === 'COMPILED') {
                  navigate(`/brief/${project.id}`);
                } else {
                  navigate('/');
                }
              }}
              className="group flex cursor-pointer flex-col justify-between rounded-2xl border border-[#E7EAF2] bg-white p-5 shadow-[0_2px_10px_rgba(23,32,51,0.03)] transition-all hover:border-[#405CF5]/40 hover:shadow-[0_10px_24px_rgba(64,92,245,0.08)]"
            >
              <div>
                <div className="flex items-start justify-between gap-2">
                  <h2 className="line-clamp-1 text-[15px] font-semibold text-[#172033] group-hover:text-[#405CF5]">
                    {project.title}
                  </h2>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      title="Delete project"
                      onClick={(e) => {
                        e.stopPropagation();
                        deleteProject(project.id).catch((error) =>
                          setRequestError(error?.response?.data?.detail || error.message)
                        );
                      }}
                      className="rounded-lg p-1 text-[#8C96AA] opacity-0 transition-opacity group-hover:opacity-100 hover:bg-rose-50 hover:text-rose-600"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                    <ArrowUpRight className="h-4 w-4 text-[#8C96AA] group-hover:text-[#405CF5]" />
                  </div>
                </div>

                <div className="mt-1.5 flex items-center gap-2 text-[11px]">
                  <span className="rounded-md bg-[#F3F5FA] px-2 py-0.5 font-medium text-[#4D5871]">
                    {project.domain}
                  </span>
                  <span className="font-semibold text-[#405CF5]">
                    {project.clarity_score}% clarity
                  </span>
                </div>

                <p className="mt-2.5 line-clamp-2 text-xs leading-relaxed text-[#647087]">
                  {project.original_prompt}
                </p>
              </div>

              <div className="mt-5 pt-2">
                <div className="flex items-center justify-between text-[11px] text-[#8C96AA]">
                  <span>{confirmed} Confirmed · {missing} Gaps</span>
                  <span>{project.created_at.slice(0, 10)}</span>
                </div>

                <div className="mt-2.5 flex items-center gap-2.5">
                  <span className="text-[11px] font-medium text-[#647087]">
                    Stage
                  </span>
                  <div
                    className="grid flex-1 gap-1"
                    style={{
                      gridTemplateColumns: `repeat(${totalSteps}, minmax(0, 1fr))`,
                    }}
                  >
                    {Array.from({ length: totalSteps }, (_, idx) => idx + 1).map(
                      (step) => (
                        <span
                          key={step}
                          className={`h-1.5 rounded-full ${
                            step <= stepNum
                              ? step < totalSteps
                                ? 'bg-[#405CF5]'
                                : 'bg-[#8B7CF6]'
                              : 'bg-[#E7EAF2]'
                          }`}
                        />
                      )
                    )}
                  </div>
                </div>
              </div>
            </motion.div>
          );
        })}
      </div>
      )}

      {/* Create Project Modal */}
      <AnimatePresence>
        {modalOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => setModalOpen(false)}
            className="fixed inset-0 z-50 flex items-center justify-center bg-[#172033]/35 p-4 backdrop-blur-[2px]"
          >
            <motion.form
              initial={{ opacity: 0, scale: 0.96 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.96 }}
              onClick={(e) => e.stopPropagation()}
              onSubmit={handleCreate}
              className="w-full max-w-md rounded-2xl border border-[#E7EAF2] bg-white p-6 shadow-xl"
            >
              <div className="mb-4 flex items-center justify-between">
                <h3 className="text-base font-semibold text-[#172033]">
                  New Project Intake
                </h3>
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="rounded-lg p-1 text-[#647087] hover:bg-[#F3F5FA]"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <div className="space-y-3.5">
                <div>
                  <label className="mb-1 block text-xs font-medium text-[#4D5871]">
                    Project Title (optional)
                  </label>
                  <input
                    type="text"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="e.g., Restaurant Ordering MVP"
                    className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-[#4D5871]">
                    Plain-English Client Idea *
                  </label>
                  <textarea
                    required
                    rows={3}
                    value={prompt}
                    onChange={(e) => setPrompt(e.target.value)}
                    placeholder="Describe what the client wants to build..."
                    className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-[#4D5871]">
                    Domain Hint
                  </label>
                  <input
                    type="text"
                    value={domainHint}
                    onChange={(e) => setDomainHint(e.target.value)}
                    placeholder="Optional; let the agent infer it"
                    className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                  />
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[#4D5871]">
                      PM Owner
                    </label>
                    <input
                      type="text"
                      value={pmOwner}
                      onChange={(e) => setPmOwner(e.target.value)}
                      placeholder="Optional"
                      className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[#4D5871]">
                      Eng Lead
                    </label>
                    <input
                      type="text"
                      value={engLead}
                      onChange={(e) => setEngLead(e.target.value)}
                      placeholder="Optional"
                      className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                    />
                  </div>
                </div>
              </div>

              <div className="mt-5 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="rounded-xl border border-[#E7EAF2] px-4 py-2 text-xs font-medium text-[#4D5871]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creating}
                  className="rounded-xl bg-[#405CF5] px-4 py-2 text-xs font-semibold text-white"
                >
                  {creating ? 'Analyzing...' : 'Start Discovery'}
                </button>
              </div>
            </motion.form>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
