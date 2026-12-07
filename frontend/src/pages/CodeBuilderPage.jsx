import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import Editor from '@monaco-editor/react';
import {
  ArrowUp,
  Bot,
  Check,
  ChevronDown,
  ChevronUp,
  Code2,
  Columns2,
  Copy,
  Download,
  ExternalLink,
  FileCode2,
  FilePlus2,
  FolderGit2,
  Globe,
  Link2,
  Loader2,
  Maximize2,
  Minimize2,
  PanelLeft,
  PanelRight,
  Play,
  Plus,
  Radio,
  RotateCw,
  Save,
  Sparkles,
  Square,
  Terminal as TerminalIcon,
  Trash2,
  Wand2,
  X,
} from 'lucide-react';
import {
  buildFromBriefRemote,
  chatWithCodeAgentRemote,
  deleteAgentBuildRemote,
  fetchAgentBuildById,
  fetchAgentBuilds,
  fetchBuildProcessStatusRemote,
  fetchPipelineJobRemote,
  getAgentProjectZipUrl,
  getBuildPreviewUrl,
  getPipelineDeliveryZipUrl,
  getPipelineStreamUrl,
  initAgentBuildWorkspaceRemote,
  readGeneratedFileRemote,
  restartBuildProcessRemote,
  startBuildProcessRemote,
  startEngineeringPipelineRemote,
  stopBuildProcessRemote,
  writeGeneratedFileRemote,
} from '../services/api';
import { useAppStore } from '../store/useAppStore';
import AgentToolTrace from '../components/AgentToolTrace';
import BuildTerminal from '../components/BuildTerminal';

function detectMonacoLanguage(filePath = '') {
  const lower = filePath.toLowerCase();
  if (lower.endsWith('.tsx') || lower.endsWith('.ts')) return 'typescript';
  if (lower.endsWith('.jsx') || lower.endsWith('.js') || lower.endsWith('.mjs'))
    return 'javascript';
  if (lower.endsWith('.py')) return 'python';
  if (lower.endsWith('.json')) return 'json';
  if (lower.endsWith('.html') || lower.endsWith('.htm')) return 'html';
  if (lower.endsWith('.css')) return 'css';
  if (lower.endsWith('.md')) return 'markdown';
  if (lower.endsWith('.sql')) return 'sql';
  if (lower.endsWith('.yml') || lower.endsWith('.yaml')) return 'yaml';
  if (lower.endsWith('.sh')) return 'shell';
  return 'plaintext';
}

export default function CodeBuilderPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const fromProjectParam = searchParams.get('fromProject');
  const autoBuildParam = searchParams.get('autoBuild');
  const autoBuildTriggeredRef = useRef(false);

  const { projects, activeProjectId, capabilities } = useAppStore();

  // Layout panels (Antigravity IDE layout: Explorer left, Editor + Bottom Terminal center, Agent right)
  const [explorerOpen, setExplorerOpen] = useState(true);
  const [agentPanelOpen, setAgentPanelOpen] = useState(true);
  const [terminalOpen, setTerminalOpen] = useState(true);
  const [terminalTall, setTerminalTall] = useState(false);
  const [bottomTab, setBottomTab] = useState('terminal'); // 'terminal' | 'output'
  const [workbenchView, setWorkbenchView] = useState('code'); // 'code' | 'split' | 'preview'

  // Workspace & Builds
  const [builds, setBuilds] = useState([]);
  const [buildId, setBuildId] = useState(null);
  const [linkedProjectId, setLinkedProjectId] = useState(
    fromProjectParam || activeProjectId || ''
  );
  const [messages, setMessages] = useState([]);
  const [files, setFiles] = useState([]);

  // Open Editor Tabs & Active File
  const [openTabs, setOpenTabs] = useState([]);
  const [selectedFile, setSelectedFile] = useState(null);
  const [fileContent, setFileContent] = useState('');
  const [fileDraft, setFileDraft] = useState('');
  const [loadingFile, setLoadingFile] = useState(false);
  const [savingFile, setSavingFile] = useState(false);
  const [copiedFile, setCopiedFile] = useState(false);
  const [creatingFile, setCreatingFile] = useState(false);
  const [newFileName, setNewFileName] = useState('');

  // Agent Chat & Pipeline
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [pipelineJob, setPipelineJob] = useState(null);
  const [pipelineEvents, setPipelineEvents] = useState([]);
  const [pipelineRunning, setPipelineRunning] = useState(false);

  // Sandbox Preview Supervisor
  const [procStatus, setProcStatus] = useState(null);
  const [procBusy, setProcBusy] = useState(false);
  const [previewKey, setPreviewKey] = useState(0);

  const eventSourceRef = useRef(null);
  const chatEndRef = useRef(null);

  const linkedProject = useMemo(
    () => projects.find((p) => p.id === linkedProjectId) || null,
    [projects, linkedProjectId]
  );

  useEffect(() => {
    return () => {
      eventSourceRef.current?.close();
    };
  }, []);

  const refreshBuilds = useCallback(async () => {
    try {
      const list = await fetchAgentBuilds();
      setBuilds(list);
      return list;
    } catch {
      return [];
    }
  }, []);

  const selectAndLoadFile = useCallback(
    async (targetBuildId, filePath) => {
      if (!targetBuildId || !filePath) return;
      setSelectedFile(filePath);
      setOpenTabs((tabs) => (tabs.includes(filePath) ? tabs : [...tabs, filePath]));
      setLoadingFile(true);
      try {
        const res = await readGeneratedFileRemote(targetBuildId, filePath);
        const text = res.content || '';
        setFileContent(text);
        setFileDraft(text);
      } catch (err) {
        setError(err?.response?.data?.detail || 'Could not load file.');
      } finally {
        setLoadingFile(false);
      }
    },
    []
  );

  const openBuild = useCallback(
    async (targetBuildId) => {
      setError('');
      try {
        const record = await fetchAgentBuildById(targetBuildId);
        setBuildId(record.id);
        if (record.linked_project_id) {
          setLinkedProjectId(record.linked_project_id);
        }
        setMessages(record.messages || []);
        const nextFiles = record.files || [];
        setFiles(nextFiles);
        setOpenTabs(nextFiles.slice(0, 5));
        if (nextFiles.length > 0) {
          const preferred =
            nextFiles.find((f) => f === 'src/App.jsx') ||
            nextFiles.find((f) => f === 'index.html') ||
            nextFiles[0];
          await selectAndLoadFile(record.id, preferred);
        } else {
          setSelectedFile(null);
          setFileContent('');
          setFileDraft('');
        }
      } catch (err) {
        setError(err?.response?.data?.detail || err.message);
      }
    },
    [selectAndLoadFile]
  );

  const applyAgentResult = useCallback(
    async (result) => {
      const resolvedBuildId = result.build_id || result.project_id;
      setBuildId(resolvedBuildId);
      if (result.linked_project_id) {
        setLinkedProjectId(result.linked_project_id);
      }
      if (result.build?.messages) {
        setMessages(result.build.messages);
      } else if (result.answer) {
        setMessages((curr) => [
          ...curr,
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
      if (nextFiles.length > 0) {
        const preferred =
          (selectedFile && nextFiles.includes(selectedFile) && selectedFile) ||
          nextFiles.find((f) => f === 'src/App.jsx') ||
          nextFiles.find((f) => f === 'index.html') ||
          nextFiles[0];
        await selectAndLoadFile(resolvedBuildId, preferred);
      }
      await refreshBuilds();
    },
    [refreshBuilds, selectAndLoadFile, selectedFile]
  );

  // Initialize workspace immediately so the separate bottom Terminal always has a real directory path
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const list = await refreshBuilds();
      if (cancelled) return;

      const targetProject = fromProjectParam || activeProjectId || null;
      if (fromProjectParam) setLinkedProjectId(fromProjectParam);

      const matching = targetProject
        ? list.find((b) => b.linked_project_id === targetProject)
        : list[0];

      let activeWorkspaceId = matching?.id || null;
      if (matching) {
        await openBuild(matching.id);
      } else {
        try {
          const created = await initAgentBuildWorkspaceRemote({
            linkedProjectId: targetProject,
          });
          if (!cancelled && created?.id) {
            activeWorkspaceId = created.id;
            setBuildId(created.id);
            setFiles(created.files || []);
            await refreshBuilds();
          }
        } catch {
          // Backend might be starting up
        }
      }

      if (
        fromProjectParam &&
        autoBuildParam === '1' &&
        !autoBuildTriggeredRef.current &&
        !cancelled
      ) {
        autoBuildTriggeredRef.current = true;
        setSearchParams({ fromProject: fromProjectParam }, { replace: true });
        setError('');
        setBusy(true);
        try {
          const res = await buildFromBriefRemote(fromProjectParam, {
            buildId: activeWorkspaceId,
          });
          if (!cancelled) await applyAgentResult(res);
        } catch (err) {
          if (!cancelled) {
            setError(
              err?.response?.data?.detail ||
                err.message ||
                'Failed to generate application from brief.'
            );
          }
        } finally {
          if (!cancelled) setBusy(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromProjectParam, autoBuildParam]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length, busy]);

  useEffect(() => {
    if (!buildId) {
      setProcStatus(null);
      return;
    }
    fetchBuildProcessStatusRemote(buildId)
      .then(setProcStatus)
      .catch(() => setProcStatus(null));
  }, [buildId]);

  const handleSaveFile = useCallback(async () => {
    if (!buildId || !selectedFile || savingFile) return;
    setSavingFile(true);
    setError('');
    try {
      const res = await writeGeneratedFileRemote(buildId, selectedFile, fileDraft);
      setFileContent(fileDraft);
      if (Array.isArray(res.files)) setFiles(res.files);
    } catch (err) {
      setError(err?.response?.data?.detail || 'Could not save file.');
    } finally {
      setSavingFile(false);
    }
  }, [buildId, selectedFile, fileDraft, savingFile]);

  const handleCreateNewFile = async (e) => {
    e.preventDefault();
    const clean = newFileName.trim().replace(/^\/+/, '');
    if (!clean || !buildId) return;
    setError('');
    try {
      const res = await writeGeneratedFileRemote(buildId, clean, '');
      setCreatingFile(false);
      setNewFileName('');
      if (Array.isArray(res.files)) setFiles(res.files);
      await selectAndLoadFile(buildId, clean);
    } catch (err) {
      setError(err?.response?.data?.detail || 'Could not create file.');
    }
  };

  const handleCreateNewWorkspace = async () => {
    setError('');
    try {
      const created = await initAgentBuildWorkspaceRemote({
        linkedProjectId: linkedProjectId || null,
      });
      setBuildId(created.id);
      setMessages([]);
      setFiles([]);
      setOpenTabs([]);
      setSelectedFile(null);
      setFileContent('');
      setFileDraft('');
      await refreshBuilds();
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    }
  };

  const sendMessage = async (value = input) => {
    const message = value.trim();
    if (!message || busy) return;

    const history = messages.slice(-20).map((m) => ({
      role: m.role,
      content: m.content,
    }));
    setMessages((curr) => [...curr, { role: 'user', content: message }]);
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
      await applyAgentResult(result);
    } catch (err) {
      setError(
        err?.response?.data?.detail ||
          err.message ||
          'The coding agent encountered an error.'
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
      const result = await buildFromBriefRemote(linkedProjectId, { buildId });
      await applyAgentResult(result);
    } catch (err) {
      setError(
        err?.response?.data?.detail ||
          err.message ||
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
    setTerminalOpen(true);
    setBottomTab('output');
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
          // Ignore malformed frame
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
      setError(err?.response?.data?.detail || err.message || 'Could not start pipeline.');
      setPipelineRunning(false);
    }
  };

  const handleProcessAction = async (action) => {
    if (!buildId || procBusy) return;
    setProcBusy(true);
    setError('');
    try {
      const next =
        action === 'start'
          ? await startBuildProcessRemote(buildId)
          : action === 'restart'
            ? await restartBuildProcessRemote(buildId)
            : await stopBuildProcessRemote(buildId);
      setProcStatus(next);
      if (next.running) {
        if (workbenchView === 'code') setWorkbenchView('split');
        setPreviewKey((k) => k + 1);
      }
    } catch (err) {
      setError(err?.response?.data?.detail || err.message || 'Preview server error.');
    } finally {
      setProcBusy(false);
    }
  };

  const handleDeleteBuild = async (e, targetId) => {
    e.stopPropagation();
    try {
      await deleteAgentBuildRemote(targetId);
      const remaining = await refreshBuilds();
      if (targetId === buildId) {
        if (remaining.length > 0) {
          await openBuild(remaining[0].id);
        } else {
          await handleCreateNewWorkspace();
        }
      }
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    }
  };

  const closeTab = (e, tabPath) => {
    e.stopPropagation();
    const nextTabs = openTabs.filter((t) => t !== tabPath);
    setOpenTabs(nextTabs);
    if (selectedFile === tabPath) {
      if (nextTabs.length > 0) {
        selectAndLoadFile(buildId, nextTabs[nextTabs.length - 1]);
      } else {
        setSelectedFile(null);
      }
    }
  };

  const isDirty = selectedFile && fileDraft !== fileContent;
  const htmlFallbackDoc =
    selectedFile?.endsWith('.html') ? fileDraft : null;

  return (
    <div className="flex h-full min-h-0 w-full flex-col bg-[#0D1117] text-[#E6EDF3]">
      {/* Antigravity Top IDE Titlebar */}
      <header className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-[#21262D] bg-[#161B22] px-3">
        <div className="flex items-center gap-2 min-w-0">
          <button
            type="button"
            onClick={() => setExplorerOpen((v) => !v)}
            title="Toggle Explorer"
            className={`rounded p-1.5 transition-colors ${
              explorerOpen ? 'bg-[#21262D] text-[#58A6FF]' : 'text-[#8B949E] hover:text-white'
            }`}
          >
            <PanelLeft className="h-4 w-4" />
          </button>
          <div className="flex items-center gap-2 min-w-0">
            <Code2 className="h-4 w-4 shrink-0 text-[#58A6FF]" />
            <span className="truncate text-xs font-semibold tracking-tight text-white">
              BriefMind Studio
            </span>
            {buildId && (
              <span className="hidden rounded bg-[#21262D] px-1.5 py-0.5 font-mono text-[10px] text-[#8B949E] sm:inline">
                {buildId}
              </span>
            )}
          </div>

          <div className="ml-2 flex items-center gap-1.5 rounded-md border border-[#30363D] bg-[#0D1117] px-2 py-1">
            <Link2 className="h-3.5 w-3.5 text-[#58A6FF]" />
            <select
              aria-label="Link BriefMind Project"
              value={linkedProjectId}
              onChange={(e) => setLinkedProjectId(e.target.value)}
              className="max-w-[180px] truncate bg-[#0D1117] text-[11px] font-medium text-[#E6EDF3] focus:outline-none"
            >
              <option value="">Standalone workspace</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title} ({p.clarity_score}%)
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Center Workbench View Switcher + Run Controls */}
        <div className="flex items-center gap-1.5">
          <div className="hidden items-center rounded-md border border-[#30363D] bg-[#0D1117] p-0.5 md:flex">
            {[
              ['code', 'Editor', Code2],
              ['split', 'Split', Columns2],
              ['preview', 'Preview', Globe],
            ].map(([mode, label, Icon]) => (
              <button
                key={mode}
                type="button"
                onClick={() => setWorkbenchView(mode)}
                className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium ${
                  workbenchView === mode
                    ? 'bg-[#21262D] text-white'
                    : 'text-[#8B949E] hover:text-white'
                }`}
              >
                <Icon className="h-3 w-3" />
                <span>{label}</span>
              </button>
            ))}
          </div>

          {linkedProjectId && (
            <>
              <button
                type="button"
                disabled={busy || pipelineRunning}
                onClick={handleGenerateFromBrief}
                className="inline-flex items-center gap-1 rounded-md bg-[#6366F1] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#5558E6] disabled:opacity-45"
              >
                {busy ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Wand2 className="h-3.5 w-3.5" />
                )}
                <span>{busy ? 'Building...' : 'Generate App'}</span>
              </button>
              <button
                type="button"
                disabled={busy || pipelineRunning}
                onClick={handleRunFullPipeline}
                title="Run Phase B/C multi-agent pipeline with live SSE stream"
                className="hidden items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-semibold text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-45 xl:inline-flex"
              >
                <Radio className="h-3 w-3" />
                <span>{pipelineRunning ? 'Pipeline...' : 'Pipeline (SSE)'}</span>
              </button>
            </>
          )}

          {!procStatus?.running ? (
            <button
              type="button"
              disabled={!buildId || procBusy || files.length === 0}
              onClick={() => handleProcessAction('start')}
              title="Start live preview server"
              className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
            >
              <Play className="h-3 w-3" />
              <span className="hidden sm:inline">{procBusy ? 'Starting...' : 'Run App'}</span>
            </button>
          ) : (
            <div className="flex items-center gap-1">
              <button
                type="button"
                disabled={procBusy}
                onClick={() => handleProcessAction('restart')}
                title="Restart preview server"
                className="rounded-md border border-[#30363D] bg-[#21262D] p-1 text-[#E6EDF3] hover:bg-[#30363D]"
              >
                <RotateCw className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                disabled={procBusy}
                onClick={() => handleProcessAction('stop')}
                title="Stop preview server"
                className="rounded-md bg-rose-600 px-2 py-1 text-[11px] font-semibold text-white hover:bg-rose-500"
              >
                <Square className="h-3 w-3" />
              </button>
            </div>
          )}

          {buildId && files.length > 0 && (
            <a
              href={getAgentProjectZipUrl(buildId)}
              title="Download workspace ZIP"
              className="inline-flex items-center gap-1 rounded-md border border-[#30363D] bg-[#21262D] px-2 py-1 text-[11px] font-medium text-[#E6EDF3] hover:bg-[#30363D]"
            >
              <Download className="h-3.5 w-3.5 text-[#58A6FF]" />
              <span className="hidden lg:inline">ZIP</span>
            </a>
          )}

          <button
            type="button"
            onClick={() => setTerminalOpen((v) => !v)}
            title="Toggle Separate Bottom Terminal"
            className={`rounded p-1.5 transition-colors ${
              terminalOpen ? 'bg-[#21262D] text-[#58A6FF]' : 'text-[#8B949E] hover:text-white'
            }`}
          >
            <TerminalIcon className="h-4 w-4" />
          </button>

          <button
            type="button"
            onClick={() => setAgentPanelOpen((v) => !v)}
            title="Toggle Agent Co-Pilot"
            className={`rounded p-1.5 transition-colors ${
              agentPanelOpen ? 'bg-[#21262D] text-[#58A6FF]' : 'text-[#8B949E] hover:text-white'
            }`}
          >
            <PanelRight className="h-4 w-4" />
          </button>
        </div>
      </header>

      {/* Main 3-Column Antigravity IDE Body */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* 1. LEFT EXPLORER SIDEBAR */}
        {explorerOpen && (
          <aside className="flex w-56 shrink-0 flex-col border-r border-[#21262D] bg-[#161B22]">
            <div className="flex items-center justify-between border-b border-[#21262D] px-3 py-2">
              <span className="text-[10px] font-bold uppercase tracking-wider text-[#8B949E]">
                Explorer ({files.length})
              </span>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  title="New file"
                  onClick={() => setCreatingFile((v) => !v)}
                  className="rounded p-1 text-[#8B949E] hover:bg-[#21262D] hover:text-white"
                >
                  <FilePlus2 className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  title="New workspace"
                  onClick={handleCreateNewWorkspace}
                  className="rounded p-1 text-[#8B949E] hover:bg-[#21262D] hover:text-white"
                >
                  <Plus className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            {creatingFile && (
              <form onSubmit={handleCreateNewFile} className="border-b border-[#21262D] p-2">
                <input
                  autoFocus
                  type="text"
                  value={newFileName}
                  onChange={(e) => setNewFileName(e.target.value)}
                  placeholder="src/Component.jsx"
                  className="w-full rounded border border-[#58A6FF] bg-[#0D1117] px-2 py-1 font-mono text-[11px] text-white focus:outline-none"
                />
              </form>
            )}

            <div className="flex-1 overflow-y-auto p-1.5 space-y-0.5">
              {files.length === 0 ? (
                <p className="px-2 py-3 text-[11px] leading-relaxed text-[#8B949E]">
                  Empty workspace. Ask the AI agent on the right or click{' '}
                  <strong className="text-white">Generate App</strong>.
                </p>
              ) : (
                files.map((file) => {
                  const active = file === selectedFile;
                  return (
                    <button
                      key={file}
                      type="button"
                      onClick={() => selectAndLoadFile(buildId, file)}
                      className={`flex w-full items-center gap-2 rounded px-2 py-1 text-left font-mono text-[11.5px] transition-colors ${
                        active
                          ? 'bg-[#1F6FEB]/25 text-[#58A6FF]'
                          : 'text-[#C9D1D9] hover:bg-[#21262D]'
                      }`}
                    >
                      <FileCode2 className="h-3.5 w-3.5 shrink-0 text-[#58A6FF]" />
                      <span className="truncate" title={file}>
                        {file}
                      </span>
                    </button>
                  );
                })
              )}
            </div>

            {/* Saved Workspaces Switcher */}
            <div className="border-t border-[#21262D]">
              <div className="flex items-center justify-between px-3 py-1.5">
                <span className="flex items-center gap-1 text-[10px] font-bold uppercase tracking-wider text-[#8B949E]">
                  <FolderGit2 className="h-3 w-3 text-[#58A6FF]" />
                  Workspaces ({builds.length})
                </span>
              </div>
              <div className="max-h-36 overflow-y-auto px-1.5 pb-2 space-y-0.5">
                {builds.map((b) => {
                  const active = b.id === buildId;
                  return (
                    <div
                      key={b.id}
                      onClick={() => openBuild(b.id)}
                      className={`group flex cursor-pointer items-center justify-between rounded px-2 py-1 text-[11px] ${
                        active
                          ? 'bg-[#21262D] font-medium text-white'
                          : 'text-[#8B949E] hover:bg-[#21262D]/60 hover:text-[#C9D1D9]'
                      }`}
                    >
                      <span className="truncate">{b.title}</span>
                      <button
                        type="button"
                        onClick={(e) => handleDeleteBuild(e, b.id)}
                        className="hidden rounded p-0.5 text-[#8B949E] hover:text-rose-400 group-hover:inline-block"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          </aside>
        )}

        {/* 2. CENTER WORKBENCH: TOP EDITOR/PREVIEW + SEPARATE BOTTOM TERMINAL */}
        <section className="flex min-w-0 flex-1 flex-col overflow-hidden bg-[#0D1117]">
          {/* Top Half: Editor + Live Preview */}
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
            {/* Open Editor Tabs Bar */}
            <div className="flex h-9 shrink-0 items-center justify-between border-b border-[#21262D] bg-[#161B22] px-2">
              <div className="flex items-center overflow-x-auto no-scrollbar">
                {openTabs.map((tabPath) => {
                  const active = tabPath === selectedFile;
                  const baseName = tabPath.split('/').pop();
                  return (
                    <div
                      key={tabPath}
                      onClick={() => selectAndLoadFile(buildId, tabPath)}
                      className={`group flex cursor-pointer items-center gap-1.5 border-r border-[#21262D] px-3 py-1.5 font-mono text-[11.5px] ${
                        active
                          ? 'border-t-2 border-t-[#58A6FF] bg-[#0D1117] text-white'
                          : 'text-[#8B949E] hover:bg-[#21262D]/50 hover:text-[#C9D1D9]'
                      }`}
                    >
                      <FileCode2 className="h-3.5 w-3.5 text-[#58A6FF]" />
                      <span>{baseName}</span>
                      {active && isDirty && (
                        <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />
                      )}
                      <button
                        type="button"
                        onClick={(e) => closeTab(e, tabPath)}
                        className="rounded p-0.5 opacity-60 hover:bg-[#30363D] hover:opacity-100"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  );
                })}
              </div>

              {selectedFile && (
                <div className="flex items-center gap-1.5 pl-2">
                  <button
                    type="button"
                    onClick={() => {
                      navigator.clipboard.writeText(fileDraft || fileContent);
                      setCopiedFile(true);
                      setTimeout(() => setCopiedFile(false), 1400);
                    }}
                    className="inline-flex items-center gap-1 rounded border border-[#30363D] bg-[#21262D] px-2 py-0.5 text-[10.5px] text-[#C9D1D9] hover:bg-[#30363D]"
                  >
                    {copiedFile ? (
                      <Check className="h-3 w-3 text-emerald-400" />
                    ) : (
                      <Copy className="h-3 w-3" />
                    )}
                    <span>Copy</span>
                  </button>
                  <button
                    type="button"
                    disabled={savingFile || !isDirty}
                    onClick={handleSaveFile}
                    className="inline-flex items-center gap-1 rounded bg-[#238636] px-2.5 py-0.5 text-[10.5px] font-semibold text-white hover:bg-[#2EA043] disabled:opacity-35"
                  >
                    <Save className="h-3 w-3" />
                    <span>{savingFile ? 'Saving...' : 'Save'}</span>
                  </button>
                </div>
              )}
            </div>

            {/* Editor & Preview Split Canvas */}
            <div className="flex min-h-0 flex-1 overflow-hidden">
              {/* Monaco Editor Pane */}
              {workbenchView !== 'preview' && (
                <div
                  className={`min-h-0 flex-1 overflow-hidden bg-[#1E1E1E] ${
                    workbenchView === 'split' ? 'border-r border-[#21262D]' : ''
                  }`}
                >
                  {selectedFile ? (
                    loadingFile ? (
                      <div className="flex h-full items-center justify-center text-xs text-[#8B949E]">
                        <Loader2 className="mr-2 h-4 w-4 animate-spin text-[#58A6FF]" />
                        Loading {selectedFile}...
                      </div>
                    ) : (
                      <Editor
                        height="100%"
                        theme="vs-dark"
                        path={selectedFile}
                        language={detectMonacoLanguage(selectedFile)}
                        value={fileDraft}
                        onChange={(val) => setFileDraft(val ?? '')}
                        onMount={(editor, monaco) => {
                          editor.addCommand(
                            monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS,
                            () => handleSaveFile()
                          );
                        }}
                        options={{
                          minimap: { enabled: false },
                          fontSize: 13,
                          fontFamily:
                            'Consolas, "Cascadia Code", ui-monospace, Menlo, monospace',
                          wordWrap: 'on',
                          scrollBeyondLastLine: false,
                          automaticLayout: true,
                          padding: { top: 10 },
                        }}
                      />
                    )
                  ) : (
                    <div className="flex h-full flex-col items-center justify-center p-6 text-center">
                      <Code2 className="mb-3 h-10 w-10 text-[#30363D]" />
                      <p className="text-sm font-medium text-[#C9D1D9]">
                        Antigravity Code Workbench
                      </p>
                      <p className="mt-1 max-w-sm text-xs text-[#8B949E]">
                        {linkedProject
                          ? `Ready to build "${linkedProject.title}". Click Generate App in the top bar or describe changes in the AI panel.`
                          : 'Select a file in the Explorer, create a new file, or prompt the Agentic AI on the right.'}
                      </p>
                      {linkedProjectId && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={handleGenerateFromBrief}
                          className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-[#6366F1] px-4 py-2 text-xs font-semibold text-white hover:bg-[#5558E6] disabled:opacity-45"
                        >
                          {busy ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Wand2 className="h-3.5 w-3.5" />
                          )}
                          <span>
                            {busy
                              ? 'Generating application...'
                              : `Generate "${linkedProject?.title || 'App'}" from Brief`}
                          </span>
                        </button>
                      )}
                    </div>
                  )}
                </div>
              )}

              {/* Live Application Preview Pane */}
              {workbenchView !== 'code' && (
                <div className="flex min-h-0 flex-1 flex-col bg-[#0D1117]">
                  <div className="flex h-8 shrink-0 items-center justify-between gap-2 border-b border-[#21262D] bg-[#161B22] px-2.5 text-[11px]">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${
                          procStatus?.running ? 'bg-emerald-400' : 'bg-slate-500'
                        }`}
                      />
                      <span className="truncate font-mono text-[#8B949E]">
                        {procStatus?.running && buildId
                          ? getBuildPreviewUrl(buildId)
                          : htmlFallbackDoc
                            ? `Static preview: ${selectedFile}`
                            : 'Preview server stopped'}
                      </span>
                    </div>
                    <div className="flex items-center gap-1">
                      {procStatus?.running && buildId && (
                        <>
                          <button
                            type="button"
                            onClick={() => setPreviewKey((k) => k + 1)}
                            title="Reload iframe"
                            className="rounded p-1 text-[#8B949E] hover:bg-[#21262D] hover:text-white"
                          >
                            <RotateCw className="h-3 w-3" />
                          </button>
                          <a
                            href={getBuildPreviewUrl(buildId)}
                            target="_blank"
                            rel="noreferrer"
                            title="Open in new browser tab"
                            className="rounded p-1 text-[#8B949E] hover:bg-[#21262D] hover:text-white"
                          >
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        </>
                      )}
                    </div>
                  </div>

                  {procStatus?.running && buildId ? (
                    <iframe
                      key={previewKey}
                      title={`Live preview ${buildId}`}
                      src={getBuildPreviewUrl(buildId)}
                      sandbox="allow-scripts allow-same-origin allow-forms allow-popups"
                      className="min-h-0 flex-1 w-full bg-white"
                    />
                  ) : htmlFallbackDoc ? (
                    <iframe
                      title={`Static preview ${selectedFile}`}
                      srcDoc={htmlFallbackDoc}
                      sandbox="allow-scripts"
                      className="min-h-0 flex-1 w-full bg-white"
                    />
                  ) : (
                    <div className="flex flex-1 flex-col items-center justify-center p-6 text-center">
                      <Globe className="mb-2 h-8 w-8 text-[#58A6FF]" />
                      <p className="text-xs font-medium text-[#C9D1D9]">
                        Live Application Preview
                      </p>
                      <p className="mt-1 max-w-xs text-[11px] text-[#8B949E]">
                        Click <strong className="text-white">Run App</strong> in the
                        top bar to start Vite HMR / HTTP server and preview your app.
                      </p>
                      {buildId && files.length > 0 && (
                        <button
                          type="button"
                          disabled={procBusy}
                          onClick={() => handleProcessAction('start')}
                          className="mt-3 inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
                        >
                          <Play className="h-3.5 w-3.5" />
                          <span>{procBusy ? 'Starting...' : 'Start Preview Server'}</span>
                        </button>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* SEPARATE BOTTOM TERMINAL & OUTPUT PANEL (Always separate underneath Monaco!) */}
          {terminalOpen && (
            <div
              className={`flex shrink-0 flex-col border-t border-[#30363D] bg-[#0B1120] ${
                terminalTall ? 'h-[52%]' : 'h-60'
              }`}
            >
              <div className="flex h-8 shrink-0 items-center justify-between border-b border-[#1E293B] bg-[#161B22] px-3">
                <div className="flex items-center gap-4 text-[11px] font-semibold">
                  <button
                    type="button"
                    onClick={() => setBottomTab('terminal')}
                    className={`border-b-2 py-1.5 uppercase tracking-wider ${
                      bottomTab === 'terminal'
                        ? 'border-[#58A6FF] text-white'
                        : 'border-transparent text-[#8B949E] hover:text-white'
                    }`}
                  >
                    Terminal
                  </button>
                  <button
                    type="button"
                    onClick={() => setBottomTab('output')}
                    className={`border-b-2 py-1.5 uppercase tracking-wider ${
                      bottomTab === 'output'
                        ? 'border-[#58A6FF] text-white'
                        : 'border-transparent text-[#8B949E] hover:text-white'
                    }`}
                  >
                    Output &amp; Pipeline{' '}
                    {pipelineEvents.length > 0 ? `(${pipelineEvents.length})` : ''}
                  </button>
                </div>

                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setTerminalTall((v) => !v)}
                    title={terminalTall ? 'Restore panel height' : 'Maximize panel'}
                    className="rounded p-1 text-[#8B949E] hover:bg-[#21262D] hover:text-white"
                  >
                    {terminalTall ? (
                      <Minimize2 className="h-3.5 w-3.5" />
                    ) : (
                      <Maximize2 className="h-3.5 w-3.5" />
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => setTerminalOpen(false)}
                    title="Hide terminal panel"
                    className="rounded p-1 text-[#8B949E] hover:bg-[#21262D] hover:text-white"
                  >
                    <ChevronDown className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              {bottomTab === 'terminal' ? (
                buildId ? (
                  <BuildTerminal buildId={buildId} fullHeight />
                ) : (
                  <div className="flex flex-1 items-center justify-center text-xs text-[#8B949E]">
                    <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin text-[#58A6FF]" />
                    Initializing isolated workspace terminal...
                  </div>
                )
              ) : (
                <div className="flex-1 overflow-y-auto p-3 font-mono text-xs text-[#C9D1D9] space-y-1.5">
                  {pipelineJob && (
                    <div className="flex items-center justify-between rounded border border-[#30363D] bg-[#161B22] px-3 py-2">
                      <span>
                        Job <strong>{pipelineJob.job_id}</strong> · Status:{' '}
                        <strong className="uppercase text-[#58A6FF]">
                          {pipelineJob.status}
                        </strong>
                      </span>
                      {!pipelineRunning && pipelineJob.job_id && (
                        <a
                          href={getPipelineDeliveryZipUrl(pipelineJob.job_id)}
                          className="rounded bg-[#238636] px-2.5 py-1 text-[11px] font-sans font-semibold text-white"
                        >
                          Download Delivery ZIP + Report
                        </a>
                      )}
                    </div>
                  )}
                  {pipelineEvents.map((ev) => (
                    <div key={ev.seq} className="text-[11.5px] text-slate-300">
                      <span className="text-[#58A6FF]">[{ev.stage}]</span>{' '}
                      {JSON.stringify(ev.data)}
                    </div>
                  ))}
                  {(procStatus?.logs || []).map((line, i) => (
                    <div key={i} className="text-[11px] text-slate-400">
                      {line}
                    </div>
                  ))}
                  {!pipelineJob && (!procStatus?.logs || procStatus.logs.length === 0) && (
                    <p className="text-[#8B949E]">
                      Preview server logs and SSE pipeline traces will stream here.
                    </p>
                  )}
                </div>
              )}
            </div>
          )}

          {!terminalOpen && (
            <button
              type="button"
              onClick={() => setTerminalOpen(true)}
              className="flex h-6 shrink-0 items-center gap-1.5 border-t border-[#21262D] bg-[#161B22] px-3 text-[11px] text-[#8B949E] hover:text-white"
            >
              <ChevronUp className="h-3 w-3" />
              <TerminalIcon className="h-3 w-3 text-[#58A6FF]" />
              <span>Open Terminal</span>
            </button>
          )}
        </section>

        {/* 3. RIGHT ANTIGRAVITY AGENT CO-PILOT PANEL */}
        {agentPanelOpen && (
          <aside className="flex w-[380px] shrink-0 flex-col border-l border-[#21262D] bg-[#161B22]">
            <div className="flex items-center justify-between border-b border-[#21262D] px-3.5 py-2.5">
              <div className="flex items-center gap-2">
                <Bot className="h-4 w-4 text-[#58A6FF]" />
                <span className="text-xs font-semibold text-white">
                  Antigravity Agent
                </span>
              </div>
              <span className="truncate font-mono text-[10px] text-[#8B949E]">
                {capabilities?.ai?.active_model || 'multi-model'}
              </span>
            </div>

            <div className="flex-1 overflow-y-auto p-3.5 space-y-3">
              {messages.length === 0 && !busy && (
                <div className="rounded-xl border border-[#30363D] bg-[#0D1117] p-4 text-xs">
                  <div className="mb-2 flex items-center gap-1.5 font-semibold text-white">
                    <Sparkles className="h-4 w-4 text-[#58A6FF]" />
                    <span>
                      {linkedProject
                        ? `Linked: ${linkedProject.title}`
                        : 'Agentic Code Builder'}
                    </span>
                  </div>
                  <p className="leading-relaxed text-[#8B949E]">
                    {linkedProject
                      ? `${linkedProject.requirements.length} verified requirements (${linkedProject.clarity_score}% clarity). Click Generate App or ask for specific features below.`
                      : 'Describe any web application or change. The agent writes directly into your workspace and updates Monaco + Terminal live.'}
                  </p>
                </div>
              )}

              {messages.map((item, idx) => (
                <div
                  key={`${item.role}-${idx}`}
                  className={`flex ${
                    item.role === 'user' ? 'justify-end' : 'justify-start'
                  }`}
                >
                  {item.role === 'user' ? (
                    <div className="max-w-[88%] rounded-2xl bg-[#1F6FEB] px-3.5 py-2 text-xs leading-relaxed text-white">
                      {item.content}
                    </div>
                  ) : (
                    <div className="w-full rounded-xl border border-[#30363D] bg-[#0D1117] p-3 text-xs text-[#E6EDF3]">
                      <AgentToolTrace
                        toolTrace={item.tool_trace}
                        modelUsed={item.model_used}
                      />
                      <div className="markdown-body prose-invert text-xs leading-relaxed">
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>
                          {item.content}
                        </ReactMarkdown>
                      </div>
                    </div>
                  )}
                </div>
              ))}

              {busy && (
                <div className="flex items-center gap-2 rounded-xl border border-[#30363D] bg-[#0D1117] px-3 py-2.5 text-xs text-[#58A6FF]">
                  <Loader2 className="h-4 w-4 animate-spin shrink-0" />
                  <span>Agent is reading specs &amp; writing workspace files...</span>
                </div>
              )}

              {error && (
                <div
                  role="alert"
                  className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-300"
                >
                  {error}
                </div>
              )}

              <div ref={chatEndRef} />
            </div>

            {/* Agent Prompt Box */}
            <div className="border-t border-[#21262D] p-3">
              <div className="rounded-xl border border-[#30363D] bg-[#0D1117] p-2.5 focus-within:border-[#58A6FF]">
                <textarea
                  rows={2}
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault();
                      sendMessage();
                    }
                  }}
                  placeholder={
                    linkedProject
                      ? `Ask agent to build or refine "${linkedProject.title}"...`
                      : 'Ask agent to build an app, add components, fix bugs...'
                  }
                  className="w-full resize-none bg-transparent text-xs leading-relaxed text-white placeholder-[#8B949E] focus:outline-none"
                />
                <div className="mt-1.5 flex items-center justify-between">
                  <span className="text-[10px] text-[#8B949E]">
                    Enter to send · Shift+Enter newline
                  </span>
                  <button
                    type="button"
                    disabled={!input.trim() || busy}
                    onClick={() => sendMessage()}
                    className="flex h-7 w-7 items-center justify-center rounded-lg bg-[#1F6FEB] text-white hover:bg-[#388BFD] disabled:opacity-35"
                  >
                    {busy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <ArrowUp className="h-3.5 w-3.5" />
                    )}
                  </button>
                </div>
              </div>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
