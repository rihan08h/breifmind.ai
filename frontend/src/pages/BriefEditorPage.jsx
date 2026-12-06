import { useState, useMemo, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { motion } from 'framer-motion';
import {
  FileText,
  Download,
  FileDown,
  Eye,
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
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { DEFAULT_12_SECTION_TEMPLATE } from '../data/seedData';
import { getMarkdownExportUrl, getPdfExportUrl } from '../services/api';

export default function BriefEditorPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const {
    projects,
    activeProjectId,
    setActiveProjectId,
    updateProjectMeta,
    updateSectionContent,
    compileBrief,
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
    if (!project) return [];
    if (project.sections && project.sections.length > 0) {
      return project.sections;
    }
    return DEFAULT_12_SECTION_TEMPLATE(project);
  }, [project]);

  const [selectedKey, setSelectedKey] = useState('overview');
  const [isEditing, setIsEditing] = useState(false);
  const [shareCopied, setShareCopied] = useState(false);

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

  const activeSection =
    sections.find((s) => s.key === selectedKey) || sections[0];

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

  const handleDownloadMarkdown = () => {
    if (!project.id.startsWith('local-') && !project.id.startsWith('demo-')) {
      window.open(getMarkdownExportUrl(project.id), '_blank');
      return;
    }
    const md = [
      `# ${project.title}`,
      `Domain: ${project.domain} | Clarity Score: ${project.clarity_score}%`,
      '',
      ...sections.map((s) => `## ${String(s.number).padStart(2, '0')}. ${s.title}\n\n${s.content}\n`),
    ].join('\n');
    const blob = new Blob([md], { type: 'text/markdown' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${project.title.toLowerCase().replace(/\s+/g, '_')}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleDownloadPdf = async () => {
    if (!project.id.startsWith('local-') && !project.id.startsWith('demo-')) {
      window.open(getPdfExportUrl(project.id), '_blank');
      return;
    }
    window.print();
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
            onClick={() => setIsEditing((v) => !v)}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium ${
              isEditing
                ? 'border-[#405CF5] bg-[#405CF5]/10 text-[#405CF5]'
                : 'border-[#E7EAF2] bg-white text-[#4D5871]'
            }`}
          >
            {isEditing ? <Eye className="h-3.5 w-3.5" /> : <Edit3 className="h-3.5 w-3.5" />}
            <span>{isEditing ? 'Preview' : 'Edit'}</span>
          </button>

          <button
            type="button"
            onClick={handleDownloadMarkdown}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7EAF2] bg-white px-3 py-1.5 text-xs font-medium text-[#172033] hover:bg-[#F8F9FC]"
          >
            <FileDown className="h-3.5 w-3.5 text-[#405CF5]" />
            <span className="hidden sm:inline">Markdown</span>
          </button>

          <button
            type="button"
            onClick={handleDownloadPdf}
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
                  onClick={() => compileBrief(project.id, true)}
                  className="text-[11px] font-semibold text-[#405CF5] hover:underline"
                >
                  Recompile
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
                value={project.title}
                onChange={(e) =>
                  updateProjectMeta(project.id, { title: e.target.value })
                }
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
                  value={activeSection.content}
                  onChange={(e) =>
                    updateSectionContent(
                      project.id,
                      activeSection.key,
                      e.target.value
                    )
                  }
                  className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] p-4 font-mono text-xs leading-relaxed text-[#172033] focus:border-[#405CF5] focus:bg-white focus:outline-none"
                />
              ) : (
                <div
                  onDoubleClick={() => setIsEditing(true)}
                  className="markdown-body cursor-text"
                >
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>
                    {activeSection.content}
                  </ReactMarkdown>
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
