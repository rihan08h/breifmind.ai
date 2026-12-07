import { useState, useMemo, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { motion } from 'framer-motion';
import {
  FileText,
  Download,
  FileDown,
  Edit3,
  Check,
  Sliders,
  Image as ImageIcon,
  Smile,
  Type,
  User,
  Users,
  Calendar,
  ListTree,
  Share2,
  Loader2,
  Bot,
  Code2,
  Sparkles,
  History,
  RotateCcw,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import {
  createBriefVersionRemote,
  fetchBriefVersionsRemote,
  getMarkdownExportUrl,
  getPdfExportUrl,
  restoreBriefVersionRemote,
} from '../services/api';
import AgentToolTrace from '../components/AgentToolTrace';

export default function BriefEditorPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const {
    projects,
    activeProjectId,
    setActiveProjectId,
    upsertProject,
    updateProjectMeta,
    updateSectionContent,
    compileBrief,
    runProjectAgent,
    pagePrefs,
    updatePagePrefs,
  } = useAppStore();

  const project = useMemo(
    () =>
      projects.find((p) => p.id === (id || activeProjectId)) ||
      projects[0] ||
      null,
    [projects, id, activeProjectId]
  );

  useEffect(() => {
    if (project && project.id !== activeProjectId) {
      setActiveProjectId(project.id);
    }
  }, [project, activeProjectId, setActiveProjectId]);

  const sections = useMemo(() => {
    return project?.sections || [];
  }, [project]);

  const [selectedKey, setSelectedKey] = useState('overview');
  const [isEditing, setIsEditing] = useState(false);
  const [shareCopied, setShareCopied] = useState(false);
  const [titleDraft, setTitleDraft] = useState('');
  const [sectionDraft, setSectionDraft] = useState('');
  const [requestError, setRequestError] = useState('');
  const [saving, setSaving] = useState(false);
  const [agentOpen, setAgentOpen] = useState(false);
  const [agentPrompt, setAgentPrompt] = useState('');
  const [agentBusy, setAgentBusy] = useState(false);
  const [agentOutcome, setAgentOutcome] = useState(null);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [versions, setVersions] = useState([]);
  const [versionBusy, setVersionBusy] = useState(false);

  useEffect(() => {
    setTitleDraft(project?.title || '');
    setAgentOutcome(null);
    if (project?.id) {
      fetchBriefVersionsRemote(project.id)
        .then((res) => setVersions(res.versions || []))
        .catch(() => setVersions([]));
    }
  }, [project?.id, project?.title, project?.updated_at]);

  const handleSaveSnapshot = async () => {
    if (!project || versionBusy) return;
    setVersionBusy(true);
    setRequestError('');
    try {
      const res = await createBriefVersionRemote(
        project.id,
        `Manual snapshot (${sections.length} sections)`
      );
      setVersions(res.versions || []);
    } catch (err) {
      setRequestError(err?.response?.data?.detail || err.message);
    } finally {
      setVersionBusy(false);
    }
  };

  const handleRestoreVersion = async (versionId) => {
    if (!project || versionBusy) return;
    setVersionBusy(true);
    setRequestError('');
    try {
      const restored = await restoreBriefVersionRemote(project.id, versionId);
      upsertProject(restored);
      setIsEditing(false);
    } catch (err) {
      setRequestError(err?.response?.data?.detail || err.message);
    } finally {
      setVersionBusy(false);
    }
  };

  const activeSection =
    sections.find((s) => s.key === selectedKey) || sections[0] || null;

  useEffect(() => {
    setSectionDraft(activeSection?.content || '');
  }, [activeSection?.key, activeSection?.content]);

  if (!project) {
    return (
      <div className="flex h-full items-center justify-center bg-[#F8F9FC]">
        <button
          type="button"
          onClick={() => navigate('/')}
          className="rounded-xl bg-[#405CF5] px-4 py-2 text-xs font-semibold text-white"
        >
          Create First Brief
        </button>
      </div>
    );
  }

  const fontClass =
    pagePrefs.fontFamily === 'serif'
      ? 'font-serif'
      : pagePrefs.fontFamily === 'mono'
      ? 'font-mono'
      : 'font-sans';

  const sizeClass =
    pagePrefs.fontSize === 'small'
      ? 'text-[13px]'
      : pagePrefs.fontSize === 'large'
      ? 'text-[16px]'
      : 'text-[14.5px]';

  const widthClass =
    pagePrefs.pageWidth === 'large' ? 'max-w-[920px]' : 'max-w-[680px]';

  const handleSaveTitle = async () => {
    if (!project || !titleDraft.trim() || titleDraft === project.title) return;
    setRequestError('');
    try {
      await updateProjectMeta(project.id, { title: titleDraft.trim() });
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    }
  };

  const handleSaveSection = async () => {
    if (!project || !activeSection || saving) return;
    setSaving(true);
    setRequestError('');
    try {
      await updateSectionContent(project.id, activeSection.key, sectionDraft);
      setIsEditing(false);
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    } finally {
      setSaving(false);
    }
  };

  const handleCompile = async () => {
    if (!project || saving) return;
    setSaving(true);
    setRequestError('');
    try {
      await compileBrief(project.id, true);
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    } finally {
      setSaving(false);
    }
  };

  const handleRefineWithAgent = async (e) => {
    e.preventDefault();
    const text = agentPrompt.trim();
    if (!text || agentBusy) return;
    setAgentBusy(true);
    setRequestError('');
    try {
      const targetContext = activeSection
        ? `Focus on section "${activeSection.key}" ("${activeSection.title}") unless broader updates are requested. `
        : '';
      const result = await runProjectAgent(project.id, `${targetContext}${text}`);
      setAgentOutcome({
        answer: result.answer,
        toolTrace: result.tool_trace || [],
        modelUsed: result.model_used || '',
      });
      setAgentPrompt('');
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    } finally {
      setAgentBusy(false);
    }
  };

  return (
    <div className="flex h-full w-full flex-col overflow-hidden bg-[#F8F9FC]">
      {/* Top Toolbar */}
      <header className="flex h-13 shrink-0 items-center justify-between border-b border-[#E7EAF2] bg-white px-4">
        <div className="flex items-center gap-3">
          <select
            value={project.id}
            onChange={(e) => {
              setActiveProjectId(e.target.value);
              navigate(`/brief/${e.target.value}`);
            }}
            className="max-w-[220px] truncate rounded-lg border border-[#E7EAF2] bg-[#F8F9FC] px-2.5 py-1.5 text-xs font-semibold text-[#172033] focus:outline-none"
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>

          <span className="hidden rounded-full bg-[#405CF5]/10 px-2.5 py-0.5 text-[11px] font-semibold text-[#405CF5] sm:inline-block">
            Clarity {project.clarity_score}% · 12-Section Brief
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setAgentOpen((v) => !v)}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium ${
              agentOpen
                ? 'border-[#405CF5] bg-[#405CF5]/10 text-[#405CF5]'
                : 'border-[#E7EAF2] bg-white text-[#4D5871] hover:border-[#405CF5]/40'
            }`}
          >
            <Bot className="h-3.5 w-3.5 text-[#405CF5]" />
            <span>Refine with Agent</span>
          </button>

          <button
            type="button"
            onClick={() => navigate(`/build?fromProject=${project.id}`)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#405CF5]/10 px-3 py-1.5 text-xs font-semibold text-[#405CF5] hover:bg-[#405CF5]/15"
          >
            <Code2 className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Build App</span>
          </button>

          <button
            type="button"
            disabled={!activeSection || saving}
            onClick={() => {
              if (isEditing) {
                handleSaveSection();
              } else {
                setSectionDraft(activeSection?.content || '');
                setIsEditing(true);
              }
            }}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium ${
              isEditing
                ? 'border-[#405CF5] bg-[#405CF5]/10 text-[#405CF5]'
                : 'border-[#E7EAF2] bg-white text-[#4D5871]'
            }`}
          >
            {saving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : isEditing ? (
              <Check className="h-3.5 w-3.5" />
            ) : (
              <Edit3 className="h-3.5 w-3.5" />
            )}
            <span>{saving ? 'Saving' : isEditing ? 'Save section' : 'Edit'}</span>
          </button>

          <button
            type="button"
            onClick={() => setVersionsOpen((v) => !v)}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium ${
              versionsOpen
                ? 'border-[#405CF5] bg-[#EEF2FF] text-[#405CF5]'
                : 'border-[#E7EAF2] bg-white text-[#172033] hover:bg-[#F8F9FC]'
            }`}
          >
            <History className="h-3.5 w-3.5 text-[#405CF5]" />
            <span className="hidden sm:inline">Versions ({versions.length})</span>
          </button>

          <button
            type="button"
            onClick={() => window.open(getMarkdownExportUrl(project.id), '_blank')}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7EAF2] bg-white px-3 py-1.5 text-xs font-medium text-[#172033] hover:bg-[#F8F9FC]"
          >
            <FileDown className="h-3.5 w-3.5 text-[#405CF5]" />
            <span className="hidden sm:inline">Markdown</span>
          </button>

          <button
            type="button"
            onClick={() => window.open(getPdfExportUrl(project.id), '_blank')}
            className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-[#405CF5] to-[#8B7CF6] px-3.5 py-1.5 text-xs font-semibold text-white shadow-xs hover:opacity-95"
          >
            <Download className="h-3.5 w-3.5" />
            <span>Export PDF</span>
          </button>

          <button
            type="button"
            onClick={() => {
              navigator.clipboard.writeText(window.location.href);
              setShareCopied(true);
              setTimeout(() => setShareCopied(false), 1800);
            }}
            className="hidden items-center gap-1 rounded-xl border border-[#E7EAF2] bg-white px-2.5 py-1.5 text-xs font-medium text-[#4D5871] md:inline-flex"
          >
            {shareCopied ? (
              <Check className="h-3.5 w-3.5 text-emerald-600" />
            ) : (
              <Share2 className="h-3.5 w-3.5" />
            )}
          </button>
        </div>
      </header>

      {/* 3-Pane Body */}
      {versionsOpen && (
        <div className="border-b border-[#E7EAF2] bg-white px-6 py-3">
          <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-semibold text-[#172033]">
              <History className="h-4 w-4 text-[#405CF5]" />
              <span>Immutable Brief Version History ({versions.length})</span>
            </div>
            <button
              type="button"
              disabled={versionBusy || sections.length === 0}
              onClick={handleSaveSnapshot}
              className="rounded-lg bg-[#405CF5] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#344EDB] disabled:opacity-50"
            >
              {versionBusy ? 'Saving...' : 'Save Version Snapshot'}
            </button>
          </div>
          {versions.length === 0 ? (
            <p className="mx-auto mt-2 max-w-5xl text-xs text-[#8C96AA]">
              No snapshots yet. Compile the brief or click Save Version Snapshot.
            </p>
          ) : (
            <div className="mx-auto mt-2.5 flex max-w-5xl flex-wrap gap-2">
              {versions.map((v) => (
                <div
                  key={v.id}
                  className="flex items-center gap-2.5 rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs"
                >
                  <div>
                    <span className="font-semibold text-[#172033]">
                      v{v.version_number}
                    </span>
                    <span className="ml-2 text-[#647087]">
                      {v.section_count} sections · {v.clarity_score}% clarity
                    </span>
                    <div className="text-[10px] text-[#8C96AA]">
                      {new Date(v.created_at).toLocaleString()} · {v.note || v.created_by}
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={versionBusy}
                    onClick={() => handleRestoreVersion(v.id)}
                    className="inline-flex items-center gap-1 rounded-lg border border-[#E7EAF2] bg-white px-2 py-1 text-[11px] font-medium text-[#405CF5] hover:border-[#405CF5]"
                  >
                    <RotateCcw className="h-3 w-3" />
                    Restore
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="flex flex-1 overflow-hidden">
        {/* Left 12-Section Outline */}
        {pagePrefs.showPageOutline && (
          <aside className="hidden w-64 shrink-0 flex-col border-r border-[#E7EAF2] bg-white p-4 lg:flex overflow-y-auto">
            <div className="mb-3 flex items-center justify-between">
              <span className="text-xs font-semibold text-[#172033]">
                12-Point Engineering Brief
              </span>
              {project.stage !== 'COMPILED' && (
                <button
                  type="button"
                  onClick={handleCompile}
                  className="text-[11px] font-semibold text-[#405CF5] hover:underline"
                >
                  Compile
                </button>
              )}
            </div>

            <div className="space-y-0.5">
              {sections.map((sec) => {
                const active = sec.key === activeSection?.key;
                return (
                  <button
                    key={sec.key}
                    type="button"
                    onClick={() => setSelectedKey(sec.key)}
                    className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs transition-colors ${
                      active
                        ? 'bg-[#405CF5]/10 font-semibold text-[#405CF5]'
                        : 'text-[#4D5871] hover:bg-[#F8F9FC] hover:text-[#172033]'
                    }`}
                  >
                    <span className="w-5 shrink-0 font-mono text-[10px] text-[#8C96AA]">
                      {String(sec.number).padStart(2, '0')}
                    </span>
                    <span className="truncate">{sec.title}</span>
                  </button>
                );
              })}
            </div>
          </aside>
        )}

        {/* Center Brief Sheet */}
        <div className="flex-1 overflow-y-auto bg-white px-6 py-8 sm:px-12">
          <motion.div
            layout
            className={`mx-auto ${widthClass} ${fontClass} ${sizeClass}`}
          >
            {agentOpen && (
              <form
                onSubmit={handleRefineWithAgent}
                className="mb-6 rounded-2xl border border-[#405CF5]/25 bg-[#F8F9FC] p-4"
              >
                <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-[#405CF5]">
                  <Sparkles className="h-3.5 w-3.5" />
                  <span>
                    BriefMind Agent — Refine{' '}
                    {activeSection ? `"${activeSection.title}"` : 'this brief'} via MCP
                  </span>
                </div>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={agentPrompt}
                    onChange={(e) => setAgentPrompt(e.target.value)}
                    placeholder="e.g., Add concrete REST API schema notes and acceptance criteria..."
                    className="flex-1 rounded-xl border border-[#E7EAF2] bg-white px-3 py-2 text-xs text-[#172033] focus:border-[#405CF5] focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={!agentPrompt.trim() || agentBusy}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-[#405CF5] px-4 py-2 text-xs font-semibold text-white hover:bg-[#344EDB] disabled:opacity-50"
                  >
                    {agentBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                    <span>{agentBusy ? 'Running...' : 'Run Agent'}</span>
                  </button>
                </div>
                {agentOutcome && (
                  <div className="mt-3 rounded-xl border border-[#E7EAF2] bg-white p-3">
                    <AgentToolTrace
                      toolTrace={agentOutcome.toolTrace}
                      modelUsed={agentOutcome.modelUsed}
                    />
                    <div className="markdown-body text-xs">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>
                        {agentOutcome.answer}
                      </ReactMarkdown>
                    </div>
                  </div>
                )}
              </form>
            )}

            {pagePrefs.showCoverImage && (
              <div className="mb-6 flex h-24 w-full items-end rounded-2xl bg-gradient-to-r from-[#405CF5] to-[#8B7CF6] p-4">
                <span className="rounded-lg bg-white/20 px-2.5 py-1 text-xs font-medium text-white">
                  {project.domain} · Verified Dev Brief
                </span>
              </div>
            )}

            {(pagePrefs.showAuthor || pagePrefs.showDate || pagePrefs.showContributors) && (
              <div className="mb-2 flex flex-wrap gap-3 text-xs text-[#8C96AA]">
                {pagePrefs.showAuthor && <span>PM: {project.pm_owner}</span>}
                {pagePrefs.showContributors && <span>Eng: {project.eng_lead}</span>}
                {pagePrefs.showDate && (
                  <span>Updated {project.updated_at.slice(0, 10)}</span>
                )}
              </div>
            )}

            <div className="flex items-center gap-3">
              {pagePrefs.showPageTitleIcon && (
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#405CF5]/10 text-[#405CF5]">
                  <FileText className="h-5 w-5" />
                </div>
              )}
              <input
                type="text"
                value={titleDraft}
                onChange={(e) => setTitleDraft(e.target.value)}
                onBlur={handleSaveTitle}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') e.currentTarget.blur();
                }}
                className="w-full bg-transparent text-3xl font-bold tracking-tight text-[#172033] focus:outline-none"
              />
            </div>

            {pagePrefs.showSubtitle && (
              <p className="mt-2 text-sm text-[#647087]">
                {project.original_prompt}
              </p>
            )}

            {/* Metadata Property Table */}
            <div className="mt-6 overflow-hidden rounded-xl border border-[#E7EAF2]">
              <table className="w-full text-left text-xs">
                <tbody className="divide-y divide-[#E7EAF2]">
                  <tr>
                    <td className="w-40 bg-[#F8F9FC] px-4 py-2.5 font-medium text-[#647087]">
                      PM Owner
                    </td>
                    <td className="px-4 py-2.5 font-medium text-[#405CF5]">
                      {project.pm_owner}
                    </td>
                  </tr>
                  <tr>
                    <td className="bg-[#F8F9FC] px-4 py-2.5 font-medium text-[#647087]">
                      Engineering Lead
                    </td>
                    <td className="px-4 py-2.5 font-medium text-[#405CF5]">
                      {project.eng_lead}
                    </td>
                  </tr>
                  <tr>
                    <td className="bg-[#F8F9FC] px-4 py-2.5 font-medium text-[#647087]">
                      Domain &amp; Clarity
                    </td>
                    <td className="px-4 py-2.5 text-[#172033]">
                      {project.domain} · {project.clarity_score}% Clarity Score
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            {/* Active Section Content */}
            <div className="mt-8">
              {requestError && (
                <p role="alert" className="mb-4 rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  {requestError}
                </p>
              )}
              {activeSection ? (
                <>
                  <div className="mb-3 flex items-center justify-between border-b border-[#E7EAF2] pb-2">
                    <span className="text-xs font-semibold tracking-wider text-[#405CF5] uppercase">
                      Section {String(activeSection.number).padStart(2, '0')} of 12
                    </span>
                    <span className="text-xs font-medium text-[#8C96AA]">
                      {activeSection.title}
                    </span>
                  </div>
                  {isEditing ? (
                    <textarea
                      rows={14}
                      value={sectionDraft}
                      onChange={(e) => setSectionDraft(e.target.value)}
                      className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] p-4 font-mono text-xs leading-relaxed text-[#172033] focus:border-[#405CF5] focus:bg-white focus:outline-none"
                    />
                  ) : (
                    <div className="markdown-body">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>
                        {activeSection.content}
                      </ReactMarkdown>
                    </div>
                  )}
                </>
              ) : (
                <div className="rounded-xl border border-dashed border-[#DDE2EE] p-6 text-center">
                  <p className="text-sm font-medium text-[#172033]">
                    This brief has not been generated yet.
                  </p>
                  <p className="mt-1 text-xs text-[#647087]">
                    The AI agent will create its contents from this project&apos;s actual requirements.
                  </p>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={handleCompile}
                    className="mt-4 rounded-xl bg-[#405CF5] px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
                  >
                    {saving ? 'Generating...' : 'Generate with AI'}
                  </button>
                </div>
              )}
            </div>
          </motion.div>
        </div>

        {/* Right Page Details Inspector */}
        <aside className="hidden w-72 shrink-0 flex-col border-l border-[#E7EAF2] bg-white p-5 xl:flex overflow-y-auto">
          <div className="flex items-center gap-2 text-[#405CF5]">
            <Sliders className="h-4 w-4" />
            <h2 className="text-sm font-semibold text-[#172033]">
              Page Details
            </h2>
          </div>

          <div className="mt-5 space-y-6">
            <div>
              <div className="mb-2 text-xs font-semibold text-[#172033]">
                Font
              </div>
              <div className="grid grid-cols-3 gap-2">
                {[
                  { id: 'sans', label: 'Sans', cls: 'font-sans' },
                  { id: 'serif', label: 'Serif', cls: 'font-serif' },
                  { id: 'mono', label: 'Mono', cls: 'font-mono' },
                ].map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    onClick={() => updatePagePrefs({ fontFamily: f.id })}
                    className={`flex flex-col items-center rounded-xl py-2.5 text-xs ${
                      pagePrefs.fontFamily === f.id
                        ? 'bg-[#405CF5]/10 font-semibold text-[#405CF5]'
                        : 'bg-[#F8F9FC] text-[#4D5871]'
                    }`}
                  >
                    <span className={`text-base ${f.cls}`}>Aa</span>
                    <span className="mt-0.5 text-[11px]">{f.label}</span>
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="mb-2 text-xs font-semibold text-[#172033]">
                Font Size
              </div>
              <div className="grid grid-cols-3 gap-1.5 rounded-xl bg-[#F8F9FC] p-1">
                {['small', 'normal', 'large'].map((sz) => (
                  <button
                    key={sz}
                    type="button"
                    onClick={() => updatePagePrefs({ fontSize: sz })}
                    className={`rounded-lg py-1.5 text-xs capitalize ${
                      pagePrefs.fontSize === sz
                        ? 'bg-[#405CF5]/12 font-semibold text-[#405CF5]'
                        : 'text-[#647087]'
                    }`}
                  >
                    {sz}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="mb-2 text-xs font-semibold text-[#172033]">
                Page Width
              </div>
              <div className="grid grid-cols-2 gap-1.5 rounded-xl bg-[#F8F9FC] p-1">
                {['normal', 'large'].map((w) => (
                  <button
                    key={w}
                    type="button"
                    onClick={() => updatePagePrefs({ pageWidth: w })}
                    className={`rounded-lg py-1.5 text-xs capitalize ${
                      pagePrefs.pageWidth === w
                        ? 'bg-[#405CF5]/12 font-semibold text-[#405CF5]'
                        : 'text-[#647087]'
                    }`}
                  >
                    {w}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="mb-3 text-[11px] font-semibold tracking-wider text-[#8C96AA] uppercase">
                Header
              </div>
              <div className="space-y-3">
                {[
                  { key: 'showCoverImage', label: 'Cover image', icon: ImageIcon },
                  { key: 'showPageTitleIcon', label: 'Page title & Icon', icon: Smile },
                  { key: 'showSubtitle', label: 'Subtitle', icon: Type },
                  { key: 'showAuthor', label: 'Author', icon: User },
                  { key: 'showContributors', label: 'Contributors', icon: Users },
                  { key: 'showDate', label: 'Date', icon: Calendar },
                  { key: 'showPageOutline', label: 'Page outline', icon: ListTree },
                ].map(({ key, label, icon: Icon }) => {
                  const checked = Boolean(pagePrefs[key]);
                  return (
                    <label
                      key={key}
                      className="flex cursor-pointer items-center justify-between text-xs text-[#4D5871]"
                    >
                      <span className="flex items-center gap-2">
                        <Icon className="h-3.5 w-3.5 text-[#8C96AA]" />
                        <span>{label}</span>
                      </span>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={checked}
                        onClick={() => updatePagePrefs({ [key]: !checked })}
                        className={`relative h-5 w-9 rounded-full transition-colors ${
                          checked ? 'bg-[#405CF5]' : 'bg-[#DCE2EE]'
                        }`}
                      >
                        <span
                          className={`absolute top-0.5 left-0.5 h-4 w-4 rounded-full bg-white shadow-xs transition-transform ${
                            checked ? 'translate-x-4' : 'translate-x-0'
                          }`}
                        />
                      </button>
                    </label>
                  );
                })}
              </div>
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}
