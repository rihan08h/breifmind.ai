import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  ArrowUp,
  Check,
  Code2,
  Copy,
  Download,
  Eye,
  FileCode2,
  FolderGit2,
  Link2,
  Loader2,
  Plus,
  Save,
  Sparkles,
  Trash2,
  Wand2,
  Play,
  Radio,
} from 'lucide-react';
import {
  buildFromBriefRemote,
  chatWithCodeAgentRemote,
  deleteAgentBuildRemote,
  fetchAgentBuildById,
  fetchAgentBuilds,
  fetchPipelineJobRemote,
  getAgentProjectZipUrl,
  getPipelineDeliveryZipUrl,
  getPipelineStreamUrl,
  readGeneratedFileRemote,
  startEngineeringPipelineRemote,
  writeGeneratedFileRemote,
} from '../services/api';
import { useAppStore } from '../store/useAppStore';
import AgentToolTrace from '../components/AgentToolTrace';

export default function CodeBuilderPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const fromProjectParam = searchParams.get('fromProject');

  const { projects, activeProjectId, capabilities } = useAppStore();

  const [builds, setBuilds] = useState([]);
  const [loadingBuilds, setLoadingBuilds] = useState(true);

  const [buildId, setBuildId] = useState(null);
  const [linkedProjectId, setLinkedProjectId] = useState(
    fromProjectParam || activeProjectId || ''
  );
  const [messages, setMessages] = useState([]);
  const [files, setFiles] = useState([]);

  const [selectedFile, setSelectedFile] = useState(null);
  const [fileContent, setFileContent] = useState('');
  const [fileDraft, setFileDraft] = useState('');
  const [editingFile, setEditingFile] = useState(false);
  const [previewHtml, setPreviewHtml] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);
  const [savingFile, setSavingFile] = useState(false);
  const [copiedFile, setCopiedFile] = useState(false);

  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [pipelineJob, setPipelineJob] = useState(null);
  const [pipelineEvents, setPipelineEvents] = useState([]);
  const [pipelineRunning, setPipelineRunning] = useState(false);
  const eventSourceRef = useRef(null);
  const bottomRef = useRef(null);

  useEffect(() => {
    return () => {
      eventSourceRef.current?.close();
    };
  }, []);

  const linkedProject = useMemo(
    () => projects.find((p) => p.id === linkedProjectId) || null,
    [projects, linkedProjectId]
  );

  const refreshBuilds = useCallback(async () => {
    setLoadingBuilds(true);
    try {
      const list = await fetchAgentBuilds();
      setBuilds(list);
      return list;
    } catch {
      return [];
    } finally {
      setLoadingBuilds(false);
    }
  }, []);

  const openBuild = useCallback(async (targetBuildId) => {
    setError('');
    setSelectedFile(null);
    setFileContent('');
    setEditingFile(false);
    setPreviewHtml(false);
    try {
      const record = await fetchAgentBuildById(targetBuildId);
      setBuildId(record.id);
      setLinkedProjectId(record.linked_project_id || '');
      setMessages(record.messages || []);
      setFiles(record.files || []);
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    }
  }, []);

  useEffect(() => {
    refreshBuilds().then((list) => {
      if (fromProjectParam) {
        setLinkedProjectId(fromProjectParam);
        const matching = list.find((b) => b.linked_project_id === fromProjectParam);
        if (matching) {
          openBuild(matching.id);
        }
      } else if (list.length > 0 && !buildId) {
        openBuild(list[0].id);
      }
    });
    // Only initialize on mount or explicit fromProject change
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromProjectParam]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length, busy]);

  const handleSelectFile = async (filePath) => {
    if (!buildId) return;
    setSelectedFile(filePath);
    setEditingFile(false);
    setPreviewHtml(false);
    setLoadingFile(true);
    setError('');
    try {
      const res = await readGeneratedFileRemote(buildId, filePath);
      const text = res.content || '';
      setFileContent(text);
      setFileDraft(text);
    } catch (err) {
      setError(err?.response?.data?.detail || 'Could not load generated file.');
    } finally {
      setLoadingFile(false);
    }
  };

  const handleSaveFile = async () => {
    if (!buildId || !selectedFile || savingFile) return;
    setSavingFile(true);
    setError('');
    try {
      const res = await writeGeneratedFileRemote(buildId, selectedFile, fileDraft);
      setFileContent(fileDraft);
      setEditingFile(false);
      if (Array.isArray(res.files)) {
        setFiles(res.files);
      }
    } catch (err) {
      setError(err?.response?.data?.detail || 'Could not save file changes.');
    } finally {
      setSavingFile(false);
    }
  };

  const resetProject = () => {
    setBuildId(null);
    setMessages([]);
    setFiles([]);
    setSelectedFile(null);
    setFileContent('');
    setEditingFile(false);
    setPreviewHtml(false);
    setError('');
    setInput('');
    if (fromProjectParam) {
      setSearchParams({});
    }
  };

  const applyAgentResult = async (result, fallbackUserMsg) => {
    const resolvedBuildId = result.build_id || result.project_id;
    setBuildId(resolvedBuildId);
    if (result.linked_project_id) {
      setLinkedProjectId(result.linked_project_id);
    }
    const buildRecord = result.build;
    if (buildRecord?.messages) {
      setMessages(buildRecord.messages);
    } else {
      setMessages((current) => [
        ...current,
        {
          role: 'assistant',
          content: result.answer,
          tool_trace: result.tool_trace || [],
          model_used: result.model_used || '',
        },
      ]);
    }
    const nextFiles = result.files || [];
    setFiles(nextFiles);
    if (nextFiles.length > 0 && (!selectedFile || !nextFiles.includes(selectedFile))) {
      const preferred =
        nextFiles.find((f) => f === 'index.html') ||
        nextFiles.find((f) => f === 'README.md') ||
        nextFiles[0];
      if (preferred) {
        try {
          const loaded = await readGeneratedFileRemote(resolvedBuildId, preferred);
          setSelectedFile(preferred);
          setFileContent(loaded.content || '');
          setFileDraft(loaded.content || '');
        } catch {
          // Ignore file preview fetch error during chat turn
        }
      }
    }
    await refreshBuilds();
    if (!buildRecord && fallbackUserMsg) {
      // Fallback handled above
    }
  };

  const sendMessage = async (value = input) => {
    const message = value.trim();
    if (!message || busy) return;

    const history = messages.slice(-20).map((m) => ({
      role: m.role,
      content: m.content,
    }));
    setMessages((current) => [...current, { role: 'user', content: message }]);
    setInput('');
    setError('');
    setBusy(true);

    try {
      const result = await chatWithCodeAgentRemote({
        message,
        projectId: buildId,
        linkedProjectId: linkedProjectId || null,
        history,
      });
      await applyAgentResult(result, message);
    } catch (requestError) {
      setError(
        requestError.response?.data?.detail ||
          requestError.message ||
          'The code agent could not complete this request.'
      );
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateFromBrief = async () => {
    if (!linkedProjectId || busy) return;
    setError('');
    setBusy(true);
    try {
      const result = await buildFromBriefRemote(linkedProjectId, {
        buildId,
      });
      await applyAgentResult(result);
    } catch (requestError) {
      setError(
        requestError.response?.data?.detail ||
          requestError.message ||
          'Failed to generate code from brief.'
      );
    } finally {
      setBusy(false);
    }
  };

  const handleRunFullPipeline = async () => {
    if (!linkedProjectId || pipelineRunning || busy) return;
    eventSourceRef.current?.close();
    setError('');
    setPipelineEvents([]);
    setPipelineRunning(true);
    try {
      const started = await startEngineeringPipelineRemote(linkedProjectId, {
        executeInSandbox: true,
        maxRepairAttempts: 2,
      });
      setPipelineJob(started);
      const es = new EventSource(getPipelineStreamUrl(started.job_id));
      eventSourceRef.current = es;

      const handleEvent = (rawEvent) => {
        try {
          const parsed = JSON.parse(rawEvent.data);
          setPipelineEvents((prev) => [...prev, parsed]);
          if (parsed.stage === 'done') {
            es.close();
            setPipelineRunning(false);
            fetchPipelineJobRemote(started.job_id)
              .then((fullJob) => {
                setPipelineJob(fullJob);
                if (fullJob.build_id) {
                  openBuild(fullJob.build_id);
                  refreshBuilds();
                }
              })
              .catch(() => {});
          }
        } catch {
          // Ignore malformed SSE frames
        }
      };

      ['started', 'architect', 'scaffold', 'agent', 'review', 'sandbox', 'repair', 'done'].forEach(
        (evName) => es.addEventListener(evName, handleEvent)
      );
      es.onerror = () => {
        es.close();
        setPipelineRunning(false);
      };
    } catch (err) {
      setError(err?.response?.data?.detail || err.message || 'Could not start engineering pipeline.');
      setPipelineRunning(false);
    }
  };

  const handleDeleteBuild = async (e, targetId) => {
    e.stopPropagation();
    try {
      await deleteAgentBuildRemote(targetId);
      if (targetId === buildId) {
        resetProject();
      }
      await refreshBuilds();
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#F8F9FC]">
      {/* Top Toolbar */}
      <header className="flex h-14 shrink-0 items-center justify-between border-b border-[#E7EAF2] bg-white px-5 gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#405CF5]/10 text-[#405CF5]">
            <Code2 className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <h1 className="text-sm font-semibold text-[#172033]">
              Agentic Code Studio
            </h1>
            <p className="truncate text-[11px] text-[#8C96AA]">
              {capabilities
                ? `${
                    capabilities.mcp_servers?.map((s) => s.name).join(' + ') ||
                    'MCP workspace'
                  }${
                    capabilities.ai?.active_model
                      ? ` · ${capabilities.ai.active_model}`
                      : ''
                  }`
                : 'Connecting to backend runtime...'}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 rounded-lg border border-[#E7EAF2] bg-[#F8F9FC] px-2.5 py-1">
            <Link2 className="h-3.5 w-3.5 text-[#405CF5]" />
            <select
              aria-label="Link BriefMind Project"
              value={linkedProjectId}
              onChange={(e) => setLinkedProjectId(e.target.value)}
              className="max-w-[190px] truncate bg-transparent text-xs font-medium text-[#172033] focus:outline-none"
            >
              <option value="">No linked brief (standalone)</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title} ({p.clarity_score}%)
                </option>
              ))}
            </select>
          </div>

          {linkedProjectId && (
            <>
              <button
                type="button"
                disabled={busy || pipelineRunning}
                onClick={handleGenerateFromBrief}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#8B7CF6] px-3 py-2 text-xs font-semibold text-white hover:opacity-95 disabled:opacity-50"
              >
                <Wand2 className="h-3.5 w-3.5" />
                <span>Generate from Brief</span>
              </button>
              <button
                type="button"
                disabled={busy || pipelineRunning}
                onClick={handleRunFullPipeline}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                <Play className="h-3.5 w-3.5" />
                <span>{pipelineRunning ? 'Pipeline Running...' : 'Run Phase B/C Pipeline (SSE)'}</span>
              </button>
            </>
          )}

          {buildId && files.length > 0 && (
            <a
              href={getAgentProjectZipUrl(buildId)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#405CF5] px-3 py-2 text-xs font-semibold text-white hover:bg-[#344EDB]"
            >
              <Download className="h-3.5 w-3.5" />
              <span>Download ZIP</span>
            </a>
          )}

          <button
            type="button"
            onClick={resetProject}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#E7EAF2] bg-white px-3 py-2 text-xs font-medium text-[#4D5871] hover:bg-[#F8F9FC]"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>New build</span>
          </button>
        </div>
      </header>

      {pipelineJob && (
        <div className="border-b border-[#E7EAF2] bg-white px-5 py-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-semibold text-[#172033]">
              <Radio
                className={`h-3.5 w-3.5 ${
                  pipelineRunning ? 'animate-pulse text-emerald-600' : 'text-[#405CF5]'
                }`}
              />
              <span>
                Engineering Pipeline ({pipelineJob.job_id}) · Status:{' '}
                <strong className="uppercase">{pipelineJob.status}</strong>
              </span>
            </div>
            <div className="flex items-center gap-2">
              {!pipelineRunning && pipelineJob.job_id && (
                <a
                  href={getPipelineDeliveryZipUrl(pipelineJob.job_id)}
                  className="inline-flex items-center gap-1 rounded-lg bg-[#405CF5] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#344EDB]"
                >
                  <Download className="h-3 w-3" />
                  <span>Delivery ZIP + Traceability Report</span>
                </a>
              )}
              <button
                type="button"
                onClick={() => {
                  eventSourceRef.current?.close();
                  setPipelineJob(null);
                  setPipelineEvents([]);
                  setPipelineRunning(false);
                }}
                className="text-[11px] text-[#647087] hover:text-[#172033]"
              >
                Dismiss
              </button>
            </div>
          </div>
          {pipelineEvents.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {pipelineEvents.map((ev) => (
                <span
                  key={ev.seq}
                  className="rounded-md bg-[#F5F7FB] px-2 py-0.5 font-mono text-[11px] text-[#34415A]"
                >
                  #{ev.seq} {ev.stage}
                  {ev.data?.role ? `:${ev.data.role}` : ''}
                  {ev.data?.status ? ` (${ev.data.status})` : ''}
                </span>
              ))}
            </div>
          )}
          {pipelineJob.error && (
            <p className="mt-1.5 text-xs text-rose-700">{pipelineJob.error}</p>
          )}
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        {/* Left Sidebar: Saved Builds & Linked Brief Context */}
        <aside className="hidden w-60 shrink-0 flex-col border-r border-[#E7EAF2] bg-white xl:flex">
          <div className="border-b border-[#E7EAF2] px-4 py-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-[#172033]">
              <FolderGit2 className="h-3.5 w-3.5 text-[#405CF5]" />
              <span>Saved Builds</span>
            </div>
          </div>
          <div className="flex-1 space-y-1 overflow-y-auto p-2.5">
            {loadingBuilds && builds.length === 0 ? (
              <p className="px-2 py-2 text-xs text-[#8C96AA]">Loading builds...</p>
            ) : builds.length === 0 ? (
              <p className="px-2 py-2 text-xs text-[#8C96AA]">
                No saved builds yet. Start a prompt or generate from a brief.
              </p>
            ) : (
              builds.map((item) => {
                const active = item.id === buildId;
                return (
                  <div
                    key={item.id}
                    onClick={() => openBuild(item.id)}
                    className={`group flex cursor-pointer items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-xs transition-colors ${
                      active
                        ? 'bg-[#405CF5]/10 font-medium text-[#405CF5]'
                        : 'text-[#4D5871] hover:bg-[#F8F9FC] hover:text-[#172033]'
                    }`}
                  >
                    <div className="min-w-0">
                      <p className="truncate">{item.title}</p>
                      <p className="text-[10px] text-[#8C96AA]">
                        {item.files?.length || 0} files
                        {item.linked_project_id ? ' · Brief-linked' : ''}
                      </p>
                    </div>
                    <button
                      type="button"
                      title="Delete build"
                      onClick={(e) => handleDeleteBuild(e, item.id)}
                      className="rounded-md p-1 text-[#8C96AA] opacity-0 group-hover:opacity-100 hover:bg-rose-50 hover:text-rose-600"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                );
              })
            )}
          </div>

          {linkedProject && (
            <div className="border-t border-[#E7EAF2] bg-[#F8F9FC] p-3.5">
              <div className="flex items-center justify-between text-[11px]">
                <span className="font-semibold text-[#172033]">Linked Brief</span>
                <span className="font-semibold text-[#405CF5]">
                  {linkedProject.clarity_score}%
                </span>
              </div>
              <p className="mt-1 truncate text-xs font-medium text-[#4D5871]">
                {linkedProject.title}
              </p>
              <p className="mt-0.5 text-[10px] text-[#8C96AA]">
                {linkedProject.requirements.length} requirements ·{' '}
                {linkedProject.sections.length}/12 brief sections
              </p>
              <button
                type="button"
                onClick={() => navigate(`/brief/${linkedProject.id}`)}
                className="mt-2 text-[11px] font-semibold text-[#405CF5] hover:underline"
              >
                Open brief document →
              </button>
            </div>
          )}
        </aside>

        {/* Center Chat Stream */}
        <section className="flex min-w-0 flex-1 flex-col">
          <div className="flex-1 overflow-y-auto px-5 py-6">
            <div className="mx-auto max-w-3xl space-y-5">
              {messages.length === 0 ? (
                <div className="mx-auto max-w-2xl pt-8 text-center">
                  <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-[#405CF5]/10 text-[#405CF5]">
                    <Sparkles className="h-6 w-6" />
                  </div>
                  <h2 className="text-2xl font-semibold tracking-tight text-[#172033]">
                    {linkedProject
                      ? `Build "${linkedProject.title}"`
                      : 'What should the Agent build?'}
                  </h2>
                  <p className="mt-2 text-sm leading-6 text-[#647087]">
                    {linkedProject
                      ? 'The LangGraph agent can read your verified requirements and 12-section Engineering Brief via MCP, then write complete runnable files.'
                      : 'Link a BriefMind project above or describe an app from scratch. The agent executes MCP tools to create and refine files.'}
                  </p>

                  {linkedProject && (
                    <div className="mt-5 flex flex-wrap justify-center gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={handleGenerateFromBrief}
                        className="inline-flex items-center gap-1.5 rounded-xl bg-[#405CF5] px-4 py-2 text-xs font-semibold text-white hover:bg-[#344EDB]"
                      >
                        <Wand2 className="h-3.5 w-3.5" />
                        Generate complete app from brief
                      </button>
                    </div>
                  )}
                </div>
              ) : (
                messages.map((item, index) => (
                  <div
                    key={`${item.role}-${index}`}
                    className={`flex ${item.role === 'user' ? 'justify-end' : 'justify-start'}`}
                  >
                    {item.role === 'user' ? (
                      <p className="max-w-[85%] whitespace-pre-wrap rounded-2xl bg-[#EEF1FA] px-4 py-3 text-sm leading-6 text-[#172033]">
                        {item.content}
                      </p>
                    ) : (
                      <div className="w-full max-w-[94%] rounded-2xl border border-[#E7EAF2] bg-white px-5 py-4 shadow-[0_2px_10px_rgba(23,32,51,0.03)]">
                        <AgentToolTrace
                          toolTrace={item.tool_trace}
                          modelUsed={item.model_used}
                        />
                        <div className="markdown-body">
                          <ReactMarkdown remarkPlugins={[remarkGfm]}>
                            {item.content}
                          </ReactMarkdown>
                        </div>
                      </div>
                    )}
                  </div>
                ))
              )}

              {busy && (
                <div className="flex items-center gap-2 text-xs text-[#647087]">
                  <Loader2 className="h-4 w-4 animate-spin text-[#405CF5]" />
                  <span>
                    LangGraph agent is inspecting specs &amp; writing project files via MCP...
                  </span>
                </div>
              )}

              {error && (
                <div
                  role="alert"
                  className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700"
                >
                  {error}
                </div>
              )}
              <div ref={bottomRef} />
            </div>
          </div>

          <div className="border-t border-[#E7EAF2] bg-white px-5 py-4">
            <div className="mx-auto max-w-3xl rounded-2xl border border-[#DDE2EE] bg-white p-3 shadow-[0_3px_15px_rgba(23,32,51,0.05)] focus-within:border-[#405CF5]/50">
              <textarea
                rows={2}
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && !event.shiftKey) {
                    event.preventDefault();
                    sendMessage();
                  }
                }}
                placeholder={
                  linkedProject
                    ? `Ask the agent to build or update "${linkedProject.title}"...`
                    : 'Describe what to build or change...'
                }
                className="w-full resize-none bg-transparent px-1 text-sm leading-6 text-[#172033] placeholder-[#8C96AA] focus:outline-none"
              />
              <div className="flex items-center justify-between pt-1">
                <span className="text-[11px] text-[#8C96AA]">
                  Agentic files stay scoped to the workspace; download ZIP when ready.
                </span>
                <button
                  type="button"
                  disabled={!input.trim() || busy}
                  onClick={() => sendMessage()}
                  aria-label="Send message"
                  className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#405CF5] text-white hover:bg-[#344EDB] disabled:opacity-35"
                >
                  {busy ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <ArrowUp className="h-4 w-4" />
                  )}
                </button>
              </div>
            </div>
          </div>
        </section>

        {/* Right File Explorer + Live Code Inspector */}
        <aside className="hidden w-96 shrink-0 flex-col border-l border-[#E7EAF2] bg-white lg:flex">
          <div className="border-b border-[#E7EAF2] px-4 py-3.5">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold text-[#172033]">
                Project files ({files.length})
              </h2>
              {buildId && (
                <span className="font-mono text-[10px] text-[#8C96AA]">
                  {buildId}
                </span>
              )}
            </div>
            <p className="mt-1 text-[11px] text-[#8C96AA]">
              {files.length
                ? 'Click any file to inspect, edit, or preview.'
                : 'Files will appear here as the agent builds.'}
            </p>
          </div>

          <div className="max-h-52 overflow-y-auto border-b border-[#E7EAF2] p-2.5">
            {files.map((file) => {
              const active = file === selectedFile;
              return (
                <button
                  key={file}
                  type="button"
                  onClick={() => handleSelectFile(file)}
                  className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
                    active
                      ? 'bg-[#405CF5]/10 font-medium text-[#405CF5]'
                      : 'text-[#4D5871] hover:bg-[#F8F9FC]'
                  }`}
                >
                  <FileCode2 className="h-3.5 w-3.5 shrink-0 text-[#405CF5]" />
                  <span className="truncate" title={file}>
                    {file}
                  </span>
                  <Check className="ml-auto h-3 w-3 shrink-0 text-emerald-500" />
                </button>
              );
            })}
          </div>

          {/* Code Viewer / Editor / HTML Preview */}
          <div className="flex min-h-0 flex-1 flex-col">
            {selectedFile ? (
              <>
                <div className="flex items-center justify-between border-b border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2">
                  <span className="truncate font-mono text-[11px] font-medium text-[#172033]">
                    {selectedFile}
                  </span>
                  <div className="flex items-center gap-1">
                    {selectedFile.endsWith('.html') && (
                      <button
                        type="button"
                        onClick={() => setPreviewHtml((v) => !v)}
                        className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-medium ${
                          previewHtml
                            ? 'bg-[#405CF5] text-white'
                            : 'border border-[#E7EAF2] bg-white text-[#4D5871]'
                        }`}
                      >
                        <Eye className="h-3 w-3" />
                        <span>{previewHtml ? 'Code' : 'Preview'}</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => {
                        navigator.clipboard.writeText(fileContent);
                        setCopiedFile(true);
                        setTimeout(() => setCopiedFile(false), 1500);
                      }}
                      className="inline-flex items-center gap-1 rounded-md border border-[#E7EAF2] bg-white px-2 py-1 text-[10px] font-medium text-[#4D5871]"
                    >
                      {copiedFile ? (
                        <Check className="h-3 w-3 text-emerald-600" />
                      ) : (
                        <Copy className="h-3 w-3" />
                      )}
                    </button>
                    {!previewHtml && (
                      <button
                        type="button"
                        disabled={savingFile}
                        onClick={() => {
                          if (editingFile) {
                            handleSaveFile();
                          } else {
                            setFileDraft(fileContent);
                            setEditingFile(true);
                          }
                        }}
                        className="inline-flex items-center gap-1 rounded-md border border-[#E7EAF2] bg-white px-2 py-1 text-[10px] font-semibold text-[#405CF5]"
                      >
                        <Save className="h-3 w-3" />
                        <span>{editingFile ? 'Save' : 'Edit'}</span>
                      </button>
                    )}
                  </div>
                </div>

                <div className="min-h-0 flex-1 overflow-auto bg-[#172033]">
                  {loadingFile ? (
                    <div className="flex h-full items-center justify-center text-xs text-slate-300">
                      <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                      Loading file...
                    </div>
                  ) : previewHtml ? (
                    <iframe
                      title={`Preview ${selectedFile}`}
                      sandbox="allow-scripts"
                      srcDoc={fileContent}
                      className="h-full w-full bg-white"
                    />
                  ) : editingFile ? (
                    <textarea
                      value={fileDraft}
                      onChange={(e) => setFileDraft(e.target.value)}
                      className="h-full w-full resize-none bg-[#172033] p-3 font-mono text-[11px] leading-relaxed text-slate-100 focus:outline-none"
                    />
                  ) : (
                    <pre className="p-3 font-mono text-[11px] leading-relaxed text-slate-100 whitespace-pre-wrap break-words">
                      {fileContent}
                    </pre>
                  )}
                </div>
              </>
            ) : (
              <div className="flex flex-1 items-center justify-center p-6 text-center text-xs text-[#8C96AA]">
                Select a generated file above to inspect its contents.
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
