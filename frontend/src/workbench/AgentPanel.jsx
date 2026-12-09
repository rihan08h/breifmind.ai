import { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  AlertTriangle,
  ArrowUp,
  CheckCircle2,
  FileCode2,
  GitCompare,
  Globe,
  Image as ImageIcon,
  Loader2,
  Paperclip,
  Play,
  Plus,
  Sparkles,
  X,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import {
  answerQuestionRemote,
  watchBuildFiles,
  approveRequirementSummaryRemote,
  autonomousBuildRemote,
  cancelAgentTaskRemote,
  chatWithCodeAgentRemote,
  fetchAgentTaskRemote,
  fetchAgentTasksRemote,
  restartBuildProcessRemote,
} from '../services/api';
import AgentToolTrace from '../components/AgentToolTrace';
import { getBuildStatusMessage, shouldShowBuildStatus } from './buildStatus';

const CONFIRM_RE =
  /^(y|yes|yep|yeah|ok|okay|sure|proceed|go ahead|looks good|approve|approved|build|build it|start|continue|confirm|confirmed|do it)[!. ]*$/i;
const TERMINAL_BUILD_STATUSES = new Set(['COMPLETED', 'FAILED', 'PARTIAL', 'CANCELLED']);
const ACTIVE_BUILD_STATUSES = new Set(['QUEUED', 'PLANNING', 'RUNNING', 'BUILDING', 'TESTING', 'REPAIRING']);

function taskStorageKey(projectId) {
  return `briefmind_active_build_${projectId}`;
}

function saveActiveBuildMeta(projectId, data) {
  if (!projectId) return;
  try {
    if (!data) {
      sessionStorage.removeItem(taskStorageKey(projectId));
    } else {
      sessionStorage.setItem(taskStorageKey(projectId), JSON.stringify(data));
    }
  } catch {
    // ignore storage quota errors
  }
}

function loadActiveBuildMeta(projectId) {
  if (!projectId) return null;
  try {
    const raw = sessionStorage.getItem(taskStorageKey(projectId));
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function isTransientPollError(err) {
  if (!err?.response) return true; // network blip or Axios timeout (ECONNABORTED)
  return [408, 429, 502, 503, 504].includes(err.response.status);
}

export default function AgentPanel({ onSwitchProject }) {
  const projects = useAppStore((s) => s.projects);
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const agentMessagesByProject = useAppStore((s) => s.agentMessagesByProject);
  const intelligenceByProject = useAppStore((s) => s.intelligenceByProject);
  const capabilities = useAppStore((s) => s.capabilities);
  const analyzePrompt = useAppStore((s) => s.analyzePrompt);
  const discoverInProject = useAppStore((s) => s.discoverInProject);
  const runProjectAgent = useAppStore((s) => s.runProjectAgent);
  const upsertProject = useAppStore((s) => s.upsertProject);
  const loadProjectIntelligence = useAppStore((s) => s.loadProjectIntelligence);

  const wb = useWorkbenchStore();
  const activeProject =
    projects.find((p) => p.id === activeProjectId) || projects[0] || null;
  const intel = activeProject ? intelligenceByProject[activeProject.id] : null;
  const discoveryMessages = activeProject
    ? agentMessagesByProject[activeProject.id] || []
    : [];

  const [input, setInput] = useState('');
  const [attachments, setAttachments] = useState([]);
  const [busy, setBusy] = useState(false);
  const [watchedBuild, setWatchedBuild] = useState(null);
  useEffect(() => {
    if (!watchedBuild || watchedBuild.project !== activeProjectId) return;
    const controller = new AbortController();
    const { id } = watchedBuild;
    let openedFirstFile = false;
    const receive = ({ files, updates }) => {
      if (controller.signal.aborted || useWorkbenchStore.getState().activeBuildId !== id ||
          useAppStore.getState().activeProjectId !== watchedBuild.project) return;
      useWorkbenchStore.setState((state) => {
        const buffers = { ...state.unsavedBuffers };
        const folderSet = new Set(state.buildFolders || []);
        for (const f of files || []) {
          const parts = f.split('/');
          for (let i = 1; i < parts.length; i += 1) {
            folderSet.add(parts.slice(0, i).join('/'));
          }
        }
        for (const { path, content } of updates) {
          const key = `${id}::${path}`;
          const old = buffers[key];
          if (typeof content === 'string' && (!old || old.draft === old.original)) {
            buffers[key] = { original: content, draft: content };
          }
        }
        return {
          buildFiles: files,
          buildFolders: Array.from(folderSet).sort(),
          unsavedBuffers: buffers,
        };
      });
      if (updates?.length > 0) {
        const newest = updates[updates.length - 1];
        if (newest?.path) {
          setBusyLabel(`Generated ${newest.path} (${(files || []).length} files)...`);
        }
      }
      const state = useWorkbenchStore.getState();
      const firstSource = updates.find(({ path, content }) => typeof content === 'string' && /\.(html|css|jsx?|tsx?)$/i.test(path));
      if (!openedFirstFile && firstSource && state.activeTabId === 'welcome') {
        openedFirstFile = true;
        state.openEditorTab({
          id: `file:${id}:${firstSource.path}`, type: 'file', buildId: id,
          filePath: firstSource.path, title: firstSource.path.split('/').pop(),
        });
      }
    };
    const follow = async () => {
      while (!controller.signal.aborted) {
        try {
          await watchBuildFiles(id, controller.signal, receive);
        } catch (err) {
          if ([401, 403, 404].includes(err.response?.status)) return;
        }
        if (!controller.signal.aborted) await new Promise(resolve => setTimeout(resolve, 1500));
      }
    };
    follow();
    return () => controller.abort();
  }, [watchedBuild, activeProjectId]);
  const [busyLabel, setBusyLabel] = useState('');
  const [buildState, setBuildState] = useState('idle'); // idle | submitting | queued | running | reconnecting | completed | failed | cancelled | ready
  const [activeTaskMeta, setActiveTaskMeta] = useState(null);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [cancellingTask, setCancellingTask] = useState(false);
  const [error, setError] = useState('');
  const [lastModelUsed, setLastModelUsed] = useState('');
  const [lastSteps, setLastSteps] = useState([]);
  const scrollRef = useRef(null);
  const fileInputRef = useRef(null);
  const pollAbortRef = useRef(null);

  const handleAttachFiles = async (e) => {
    const picked = Array.from(e.target.files || []);
    e.target.value = '';
    if (picked.length === 0) return;

    const readOne = (file) =>
      new Promise((resolve) => {
        const isImage = file.type.startsWith('image/');
        const reader = new FileReader();
        reader.onload = () => {
          resolve({
            id: `${file.name}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
            name: file.name,
            type: file.type || 'application/octet-stream',
            size: file.size,
            isImage,
            previewUrl: isImage ? String(reader.result || '') : null,
            textContent: isImage
              ? null
              : String(reader.result || '').slice(0, 32000),
          });
        };
        reader.onerror = () => resolve(null);
        if (isImage) {
          reader.readAsDataURL(file);
        } else {
          reader.readAsText(file);
        }
      });

    const loaded = (await Promise.all(picked.map(readOne))).filter(Boolean);
    setAttachments((prev) => [...prev, ...loaded]);
  };

  const removeAttachment = (id) => {
    setAttachments((prev) => prev.filter((a) => a.id !== id));
  };

  const allQuestions = activeProject?.questions || [];
  const answeredQuestions = allQuestions.filter((q) => q.answered);
  const unansweredQuestions = allQuestions.filter((q) => !q.answered);
  const activeQuestion = unansweredQuestions[0] || null;
  const openConflicts = (activeProject?.conflicts || []).filter((c) => !c.resolved);
  const missingReqs = (activeProject?.requirements || []).filter(
    (r) => r.status === 'MISSING'
  );
  const gate = intel?.validation_gate || null;
  const developmentReady = Boolean(gate?.development_ready === true);
  const hasBuiltApp = wb.buildFiles.length > 0;
  const previewHealthy = Boolean(
    wb.runtimeStatus?.running &&
      wb.runtimeStatus?.workspace_synced &&
      wb.runtimeStatus?.preview_healthy &&
      wb.runtimeStatus?.preview_health_status >= 200 &&
      wb.runtimeStatus?.preview_health_status < 400
  );
  const applicationReady = Boolean(
    developmentReady && hasBuiltApp && previewHealthy
  );
  const activeModel = lastModelUsed || capabilities?.ai?.active_model || 'unconfigured';

  const awaitingUserConfirmation =
    Boolean(activeProject) &&
    !activeQuestion &&
    openConflicts.length === 0 &&
    missingReqs.length === 0 &&
    (activeProject.requirements?.length || 0) > 0 &&
    !developmentReady;

  useEffect(() => {
    pollAbortRef.current?.abort?.();
    setLastSteps([]);
    setError('');
    setLastModelUsed('');
    setBuildState('idle');
    setActiveTaskMeta(null);
    setElapsedSec(0);
    setCancellingTask(false);
  }, [activeProject?.id]);

  // Live elapsed timer while a build task is active
  useEffect(() => {
    if (!['submitting', 'queued', 'running', 'reconnecting'].includes(buildState)) {
      return undefined;
    }
    const startedMs = activeTaskMeta?.startedAt
      ? new Date(activeTaskMeta.startedAt).getTime()
      : Date.now();
    const tick = () => {
      setElapsedSec(Math.max(0, Math.floor((Date.now() - startedMs) / 1000)));
    };
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [buildState, activeTaskMeta?.startedAt]);

  const getRequestError = (err) => {
    const detail = err?.response?.data?.detail;
    const message = typeof detail === 'string' ? detail : detail?.message || err.message;
    if (!message?.startsWith('Your answer is saved.') && message?.includes('Structured response validation failed')) {
      return `${message} No project changes were saved. Try again; if it persists, contact support with the field path and error type above.`;
    }
    return message;
  };

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [
    answeredQuestions.length,
    discoveryMessages.length,
    wb.buildMessages.length,
    activeQuestion?.id,
    lastSteps.length,
    busy,
  ]);

  const submitClarification = async (project, question, text) => {
    setBusyLabel('Saving your answer…');
    const saved = await answerQuestionRemote(project.id, question.id, text, true);
    if (useAppStore.getState().activeProjectId !== project.id) return;
    upsertProject(saved);
    if (saved.questions.find(q => q.id === question.id)?.answered) return;
    setBusyLabel('Answer saved. Checking requirements…');
    try {
      const updated = await answerQuestionRemote(project.id, question.id, text);
      if (useAppStore.getState().activeProjectId !== project.id) return;
      upsertProject(updated);
      if (updated?._model_used) setLastModelUsed(updated._model_used);
      await loadProjectIntelligence(project.id);
    } catch (err) {
      const detail = err?.response?.data?.detail;
      throw new Error(`Your answer is saved. Analysis is pending. ${typeof detail === 'string' ? detail : err.message}`);
    }
  };

  const handleAnswerOption = async (answerText) => {
    if (!activeProject || !activeQuestion || busy) return;
    setBusy(true);
    setBusyLabel('Thinking...');
    setError('');
    try {
      await submitClarification(activeProject, activeQuestion, answerText);
    } catch (err) {
      setError(getRequestError(err));
    } finally {
      setWatchedBuild(null);
      setBusy(false);
      setBusyLabel('');
    }
  };

  const monitorBuildTask = async (taskId, projectId, fallbackBuildId) => {
    pollAbortRef.current?.abort?.();
    const controller = new AbortController();
    pollAbortRef.current = controller;

    setBusy(true);
    setBuildState('queued');
    setWatchedBuild(fallbackBuildId ? { id: fallbackBuildId, project: projectId } : null);
    let backoffMs = 1500;
    let consecutivePollErrors = 0;
    let lastKnownFileCount = 0;

    try {
      let completedTask = { id: taskId, status: 'QUEUED', events: [] };
      while (!controller.signal.aborted && !TERMINAL_BUILD_STATUSES.has(completedTask.status)) {
        try {
          completedTask = await fetchAgentTaskRemote(taskId);
          consecutivePollErrors = 0;
          backoffMs = 1500;

          if (controller.signal.aborted || useAppStore.getState().activeProjectId !== projectId) {
            return;
          }

          const taskBuildId = completedTask.build_id || fallbackBuildId;
          if (taskBuildId && (!watchedBuild || watchedBuild.id !== taskBuildId)) {
            setWatchedBuild({ id: taskBuildId, project: projectId });
          }

          const latestEvent = completedTask.events?.at(-1);
          const nextState =
            completedTask.status === 'QUEUED'
              ? 'queued'
              : TERMINAL_BUILD_STATUSES.has(completedTask.status)
                ? completedTask.status.toLowerCase()
                : 'running';
          setBuildState(nextState);
          setBusyLabel(
            latestEvent?.message || completedTask.stage_label || 'Building your application...'
          );
          if (completedTask.model_used) setLastModelUsed(completedTask.model_used);
          setActiveTaskMeta({
            taskId: completedTask.id,
            buildId: taskBuildId,
            status: completedTask.status,
            stageLabel: completedTask.stage_label || completedTask.status,
            modelUsed: completedTask.model_used || '',
            provider: completedTask.provider || '',
            fileCount: completedTask.file_count || 0,
            startedAt: completedTask.started_at || completedTask.created_at,
          });

          if (
            taskBuildId &&
            (completedTask.file_count || 0) > lastKnownFileCount
          ) {
            lastKnownFileCount = completedTask.file_count || 0;
            wb.loadBuild(taskBuildId, projectId).catch(() => null);
          }

          if (TERMINAL_BUILD_STATUSES.has(completedTask.status)) {
            break;
          }
          await new Promise((resolve) => setTimeout(resolve, 1500));
        } catch (pollErr) {
          if (controller.signal.aborted) return;
          if (isTransientPollError(pollErr) && consecutivePollErrors < 12) {
            consecutivePollErrors += 1;
            setBuildState('reconnecting');
            setBusyLabel(
              `Connection interrupted — reconnecting to build task (attempt ${consecutivePollErrors})...`
            );
            await new Promise((resolve) => setTimeout(resolve, backoffMs));
            backoffMs = Math.min(10000, Math.round(backoffMs * 1.8));
            continue;
          }
          throw pollErr;
        }
      }

      if (controller.signal.aborted) return;
      saveActiveBuildMeta(projectId, null);

      if (completedTask.status === 'CANCELLED') {
        setBuildState('cancelled');
        setError('Build was cancelled. Your approved requirements and existing files were preserved.');
        return;
      }
      if (completedTask.status !== 'COMPLETED') {
        setBuildState('failed');
        throw new Error(completedTask.error || `Build ended with status ${completedTask.status}.`);
      }

      const res = completedTask.result;
      if (!res) {
        setBuildState('failed');
        throw new Error('The build completed without returning its result.');
      }
      if (!res.workspace_sync?.complete || !res.application_ready) {
        setBuildState('completed');
        throw new Error('The build did not complete workspace and preview verification.');
      }

      const requestModel = res.model_used || res.build?.model_used;
      if (requestModel) setLastModelUsed(requestModel);
      if (res.project) upsertProject(res.project);
      await loadProjectIntelligence(projectId);
      if (Array.isArray(res.steps)) setLastSteps(res.steps);

      const resolvedBuildId = res.build?.id || fallbackBuildId;
      if (resolvedBuildId) {
        const syncedBuild = await wb.loadBuild(resolvedBuildId, projectId);
        if (useAppStore.getState().activeProjectId !== projectId) return;
        const syncedFiles = new Set(syncedBuild.files || []);
        if (
          !(res.build?.files || []).length ||
          !(res.build.files || []).every((file) => syncedFiles.has(file))
        ) {
          wb.setRuntimeStatus(null);
          setBuildState('failed');
          throw new Error('The generated workspace files could not be synchronized to the editor.');
        }
        if (res.runtime) {
          wb.setRuntimeStatus(res.runtime);
        }
        if (res.build?.files?.length > 0) {
          const entry =
            res.build.files.find((f) => f.endsWith('index.html')) ||
            res.build.files.find((f) => !f.startsWith('docs/')) ||
            res.build.files[0];
          await wb.openFile(resolvedBuildId, entry);
          if (useAppStore.getState().activeProjectId !== projectId) return;
        }
        if (res.runtime?.running) {
          wb.openPreview(resolvedBuildId);
        }
      }
      setBuildState('ready');
    } catch (err) {
      if (!controller.signal.aborted) {
        setBuildState('failed');
        setError(getRequestError(err));
      }
    } finally {
      if (!controller.signal.aborted) {
        setWatchedBuild(null);
        setBusy(false);
        setBusyLabel('');
        setCancellingTask(false);
      }
    }
  };

  // Auto-resume active build monitoring after browser refresh or project switch
  useEffect(() => {
    if (!activeProject?.id) return;
    let cancelled = false;
    (async () => {
      const saved = loadActiveBuildMeta(activeProject.id);
      if (saved?.taskId) {
        if (!cancelled) {
          monitorBuildTask(saved.taskId, activeProject.id, saved.buildId || null);
        }
        return;
      }
      try {
        const res = await fetchAgentTasksRemote(activeProject.id);
        const tasks = res?.tasks || [];
        const active = tasks.find(
          (t) => t.mode === 'execution' && ACTIVE_BUILD_STATUSES.has(t.status)
        );
        if (!cancelled && active) {
          saveActiveBuildMeta(activeProject.id, {
            taskId: active.id,
            buildId: active.build_id,
            startedAt: active.started_at || active.created_at,
          });
          monitorBuildTask(active.id, activeProject.id, active.build_id || null);
        }
      } catch {
        // ignore passive recovery check failure
      }
    })();
    return () => {
      cancelled = true;
      pollAbortRef.current?.abort?.();
    };
  }, [activeProject?.id]);

  const handleCancelBuild = async () => {
    const taskId = activeTaskMeta?.taskId;
    if (!taskId || cancellingTask) return;
    setCancellingTask(true);
    try {
      await cancelAgentTaskRemote(taskId);
      setBusyLabel('Cancelling build...');
    } catch (err) {
      setError(getRequestError(err));
      setCancellingTask(false);
    }
  };

  const runAutonomousBuildFlow = async ({ approveFirst = false, customMessage = null } = {}) => {
    if (
      !activeProject ||
      busy ||
      ['submitting', 'queued', 'running', 'reconnecting'].includes(buildState)
    ) {
      return;
    }
    setBusy(true);
    setBuildState('submitting');
    setError('');
    setLastSteps([]);
    wb.setRuntimeStatus(null);
    try {
      if (approveFirst) {
        setBusyLabel('Confirming specification...');
        const approved = await approveRequirementSummaryRemote(
          activeProject.id,
          'Confirmed by user in chat'
        );
        if (approved.project) upsertProject(approved.project);
        await loadProjectIntelligence(activeProject.id);
      }

      setBusyLabel('Submitting build request...');
      const currentBuild = wb.builds.find((b) => b.id === wb.activeBuildId);
      const validBuildId =
        currentBuild && currentBuild.linked_project_id === activeProject.id
          ? currentBuild.id
          : null;
      const targetBuild =
        validBuildId ||
        (await wb.ensureWorkspaceForProject(activeProject.id, activeProject.title))?.id;

      // Reuse or generate stable idempotency key for this logical build request
      const existingMeta = loadActiveBuildMeta(activeProject.id);
      const idempotencyKey =
        existingMeta?.idempotencyKey ||
        `bm-${activeProject.id}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      saveActiveBuildMeta(activeProject.id, {
        idempotencyKey,
        buildId: targetBuild,
        startedAt: new Date().toISOString(),
      });

      let buildTask = null;
      try {
        buildTask = await autonomousBuildRemote(activeProject.id, {
          buildId: targetBuild,
          message: customMessage,
          startPreview: true,
          idempotencyKey,
        });
      } catch (submitErr) {
        // If submission itself timed out, check backend tasks before failing (never duplicate!)
        if (isTransientPollError(submitErr)) {
          const listRes = await fetchAgentTasksRemote(activeProject.id).catch(() => null);
          const match = (listRes?.tasks || []).find(
            (t) =>
              t.idempotency_key === `${activeProject.id}:${idempotencyKey}` ||
              ACTIVE_BUILD_STATUSES.has(t.status)
          );
          if (match) {
            buildTask = {
              task_id: match.id,
              build_id: match.build_id || targetBuild,
              status: match.status,
            };
          } else {
            throw submitErr;
          }
        } else {
          throw submitErr;
        }
      }

      if (!buildTask?.task_id) {
        throw new Error('The backend did not return a build task ID.');
      }

      saveActiveBuildMeta(activeProject.id, {
        taskId: buildTask.task_id,
        buildId: buildTask.build_id || targetBuild,
        idempotencyKey,
        startedAt: new Date().toISOString(),
      });

      await monitorBuildTask(
        buildTask.task_id,
        activeProject.id,
        buildTask.build_id || targetBuild
      );
    } catch (err) {
      saveActiveBuildMeta(activeProject.id, null);
      setBuildState('failed');
      setError(getRequestError(err));
      setWatchedBuild(null);
      setBusy(false);
      setBusyLabel('');
    }
  };

  const handleSubmit = async (e) => {
    e?.preventDefault?.();
    const rawText = input.trim();
    if ((!rawText && attachments.length === 0) || busy) return;

    const attachmentBlocks = attachments.map((att) =>
      att.isImage
        ? `[Attached Image: ${att.name} (${att.type}, ${Math.round(att.size / 1024)}KB)]`
        : `[Attached File: ${att.name}]\n\`\`\`\n${att.textContent || ''}\n\`\`\``
    );
    const text = [rawText, ...attachmentBlocks].filter(Boolean).join('\n\n');

    setInput('');
    setAttachments([]);
    setError('');

    // If awaiting explicit user confirmation and user says "Yes" / "Proceed", approve & build!
    if (awaitingUserConfirmation && CONFIRM_RE.test(text)) {
      await runAutonomousBuildFlow({ approveFirst: true });
      return;
    }

    setBusy(true);
    try {
      // 1. No active project -> start discovery from prompt
      if (!activeProject) {
        setBusyLabel('Understanding your project...');
        const created = await analyzePrompt({ prompt: text });
        await onSwitchProject(created.id);
        if (created?._model_used) setLastModelUsed(created._model_used);
        return;
      }

      // 1b. Active project is a newly created empty workspace -> run discovery inside it (preserving its exact name!)
      if (!activeProject.original_prompt) {
        setBusyLabel('Understanding your project...');
        const discovered = await discoverInProject(activeProject.id, text);
        if (discovered?._model_used) setLastModelUsed(discovered._model_used);
        await loadProjectIntelligence(activeProject.id);
        return;
      }

      // 2. Open clarification question -> answer it in chat
      if (activeQuestion) {
        setBusyLabel('Processing your answer...');
        await submitClarification(activeProject, activeQuestion, text);
        return;
      }

      // 3. Built workspace exists -> modify source files & restart preview
      if (developmentReady && hasBuiltApp) {
        setBusyLabel('Updating your application...');
        wb.setRuntimeStatus(null);
        const currentBuild = wb.builds.find((b) => b.id === wb.activeBuildId);
        const validBuildId =
          currentBuild && currentBuild.linked_project_id === activeProject.id
            ? currentBuild.id
            : null;
        const targetBuild =
          validBuildId ||
          (await wb.ensureWorkspaceForProject(activeProject.id, activeProject.title))?.id;
        const folderScopePrefix = wb.selectedFolder
          ? `[Active Folder Scope: "${wb.selectedFolder}/" — ONLY modify or create files inside "${wb.selectedFolder}/" unless explicitly asked to edit outside it.]\n\n`
          : '';
        setWatchedBuild({ id: targetBuild, project: activeProject.id });
        const result = await chatWithCodeAgentRemote({
          message: `${folderScopePrefix}${text}`,
          projectId: targetBuild,
          linkedProjectId: activeProject.id,
          history: wb.buildMessages.slice(-12).map((m) => ({
            role: m.role,
            content: m.content,
          })),
        });
        if (result?.model_used) setLastModelUsed(result.model_used);
        const resolvedBuildId = result.project_id || result.build_id || targetBuild;
        try {
          const rt = await restartBuildProcessRemote(resolvedBuildId);
          if (useAppStore.getState().activeProjectId === activeProject.id) {
            wb.setRuntimeStatus(rt);
          }
        } catch {
          // optional if preview was stopped
        }
        if (useAppStore.getState().activeProjectId !== activeProject.id) return;
        await wb.loadBuild(resolvedBuildId, activeProject.id);
        return;
      }

      // 4. Otherwise refine requirements conversationally
      setBusyLabel('Refining requirements...');
      const agentResult = await runProjectAgent(activeProject.id, text);
      if (agentResult?._model_used || agentResult?.model_used) {
        setLastModelUsed(agentResult._model_used || agentResult.model_used);
      }
      await loadProjectIntelligence(activeProject.id);
    } catch (err) {
      setError(getRequestError(err));
    } finally {
      setWatchedBuild(null);
      setBusy(false);
      setBusyLabel('');
    }
  };

  const combinedMessages = [
    ...discoveryMessages,
    ...wb.buildMessages,
  ];

  return (
    <aside
      style={{ width: `${wb.agentPanelWidth}px` }}
      className="flex h-full shrink-0 flex-col border-l border-[var(--bm-border)] bg-[var(--bm-panel)] text-[12.5px]"
    >
      {/* Top Header (35px) */}
      <div className="flex h-[35px] shrink-0 select-none items-center justify-between border-b border-[var(--bm-border)] px-3">
        <div className="flex min-w-0 items-center gap-2">
          <Sparkles className="h-3.5 w-3.5 shrink-0 text-[var(--bm-accent)]" />
          <span className="truncate text-[12px] font-medium text-[var(--bm-text-bright)]">
            {activeProject ? activeProject.title : 'BriefMind'}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-0.5">
          <button
            type="button"
            onClick={() => wb.setNewProjectModalOpen(true)}
            title="New Project"
            className="flex h-6 w-6 items-center justify-center rounded-[4px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => wb.toggleAgentPanel()}
            title="Close Chat"
            className="flex h-6 w-6 items-center justify-center rounded-[4px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Conversational Thread */}
      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto px-3.5 py-3 space-y-3.5">
        {error && (
          <div className="rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-[11.5px] text-rose-300">
            {error}
            {buildState === 'failed' && developmentReady && (
              <button
                type="button"
                onClick={() => runAutonomousBuildFlow({ approveFirst: false })}
                className="ml-2 underline underline-offset-2"
              >
                Retry build
              </button>
            )}
          </div>
        )}

        {/* Empty State (no project OR brand-new empty project waiting for first chat prompt) */}
        {(!activeProject || !activeProject.original_prompt) && (
          <div className="flex flex-col items-center justify-center py-10 text-center space-y-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] text-[var(--bm-accent)]">
              <Sparkles className="h-4 w-4" />
            </div>
            <div className="space-y-1">
              <div className="text-[13px] font-medium text-[var(--bm-text-bright)]">
                {activeProject
                  ? `What would you like to build in ${activeProject.title}?`
                  : 'What would you like to build?'}
              </div>
              <p className="max-w-[260px] text-[11.5px] text-[var(--bm-text-muted)]">
                Describe your idea. I will ask a few quick questions, confirm your plan, and build
                and preview your application automatically.
              </p>
            </div>
          </div>
        )}

        {/* Original Prompt + Discovery Summary */}
        {activeProject && activeProject.original_prompt && (
          <div className="space-y-2.5">
            <div className="rounded-lg border border-[var(--bm-border)] bg-[var(--bm-composer)] px-3 py-2 text-[12.5px] text-[var(--bm-text-bright)]">
              {activeProject.original_prompt}
            </div>
            {activeProject.discovery_summary && (
              <p className="px-0.5 text-[12.5px] leading-relaxed text-[var(--bm-text)]">
                {activeProject.discovery_summary}
              </p>
            )}
          </div>
        )}

        {/* Past Answered Clarification Turns */}
        {answeredQuestions.map((q) => (
          <div key={q.id} className="space-y-2">
            <p className="px-0.5 text-[12.5px] leading-relaxed text-[var(--bm-text)]">
              {q.prompt}
            </p>
            {q.answer && (
              <div className="rounded-lg border border-[var(--bm-border)] bg-[var(--bm-composer)] px-3 py-2 text-[12.5px] text-[var(--bm-text-bright)]">
                {q.answer}
              </div>
            )}
          </div>
        ))}

        {/* Active Clarification Question */}
        {activeProject && activeQuestion && (
          <div className="rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] p-3 space-y-2.5">
            <p className="text-[12.5px] font-medium leading-snug text-[var(--bm-text-bright)]">
              {activeQuestion.prompt}
            </p>
            {activeQuestion.selected_option && (
              <div className="text-xs">
                <p>Saved answer: {activeQuestion.selected_option}</p>
                <button type="button" disabled={busy} className="underline"
                  onClick={() => handleAnswerOption(activeQuestion.selected_option)}>Retry analysis</button>
              </div>
            )}
            {activeQuestion.options?.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {activeQuestion.options.map((opt) => (
                  <button
                    key={opt}
                    type="button"
                    disabled={busy}
                    onClick={() => handleAnswerOption(opt)}
                    className="rounded-md border border-[var(--bm-border-strong)] bg-[var(--bm-panel)] px-2.5 py-1 text-left text-[11.5px] text-[var(--bm-text-bright)] hover:border-[var(--bm-accent)] hover:bg-[var(--bm-accent-subtle)] disabled:opacity-40"
                  >
                    {opt}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Open Conflicts (handled conversationally) */}
        {activeProject && !activeQuestion && openConflicts.length > 0 && (
          <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 space-y-1.5">
            <div className="flex items-center gap-1.5 text-[12px] font-medium text-amber-300">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>Conflicting requirements detected</span>
            </div>
            <p className="text-[11.5px] text-amber-200/90">
              {openConflicts[0].description || 'Please clarify which requirement should take priority in the chat below.'}
            </p>
          </div>
        )}

        {/* Concise Final Requirement Summary & User Confirmation */}
        {awaitingUserConfirmation && (
          <div className="rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] p-3 space-y-2.5">
            <p className="text-[12.5px] font-medium text-[var(--bm-text-bright)]">
              Understood. Here is what I will build:
            </p>
            <ul className="space-y-1 text-[12px] text-[var(--bm-text)]">
              {(activeProject.requirements || []).map((req) => (
                <li key={req.id} className="flex items-start gap-1.5">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--bm-accent)]" />
                  <span>{req.statement}</span>
                </li>
              ))}
            </ul>
            <p className="text-[12px] text-[var(--bm-text-secondary)]">
              Shall I proceed? (Click below or reply &ldquo;Yes&rdquo;)
            </p>
            <button
              type="button"
              disabled={busy}
              onClick={() => runAutonomousBuildFlow({ approveFirst: true })}
              className="inline-flex items-center gap-1.5 rounded-md bg-[var(--bm-accent)] px-3 py-1.5 text-[11.5px] font-medium text-white hover:opacity-90 disabled:opacity-40"
            >
              <Play className="h-3.5 w-3.5" />
              Yes, Build Application
            </button>
          </div>
        )}

        {/* Verified & Ready / Built Action */}
        {shouldShowBuildStatus({
          activeProject,
          activeQuestion,
          developmentReady,
          busy,
          buildState,
        }) && (
          <div className="rounded-lg border border-emerald-500/30 bg-[var(--bm-composer)] p-3 space-y-2">
            <div className="flex items-center gap-2 text-[12px] font-medium text-emerald-400">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>
                {getBuildStatusMessage({
                  applicationReady,
                  hasBuiltApp,
                  runtimeStatus: wb.runtimeStatus,
                })}
              </span>
            </div>
            {!applicationReady ? (
              <button
                type="button"
                onClick={() => runAutonomousBuildFlow({ approveFirst: false })}
                className="inline-flex items-center gap-1.5 rounded-md bg-[var(--bm-accent)] px-3 py-1 text-[11.5px] font-medium text-white hover:opacity-90"
              >
                <Play className="h-3.5 w-3.5" />
                Build Application
              </button>
            ) : (
              <button
                type="button"
                onClick={() => wb.openPreview(wb.activeBuildId)}
                className="inline-flex items-center gap-1.5 rounded-md bg-[var(--bm-accent)] px-3 py-1 text-[11.5px] font-medium text-white hover:opacity-90"
              >
                <Globe className="h-3.5 w-3.5" />
                Open Live Preview
              </button>
            )}
          </div>
        )}

        {/* Concise Autonomous Progress Steps */}
        {lastSteps.length > 0 && (
          <div className="rounded-lg border border-[var(--bm-border)] bg-[var(--bm-composer)] p-2.5 space-y-1.5 text-[11.5px]">
            {lastSteps.map((s, idx) => (
              <div key={idx} className="flex items-center gap-2">
                {s.status === 'done' ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                ) : (
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                )}
                <span className="text-[var(--bm-text-bright)]">{s.detail}</span>
              </div>
            ))}
          </div>
        )}

        {/* Additional Conversational Turns */}
        {combinedMessages.map((msg, idx) =>
          msg.role === 'user' ? (
            <div
              key={idx}
              className="rounded-lg border border-[var(--bm-border)] bg-[var(--bm-composer)] px-3 py-2 text-[12.5px] text-[var(--bm-text-bright)]"
            >
              <div className="whitespace-pre-wrap leading-relaxed">{msg.content}</div>
            </div>
          ) : (
            <div key={idx} className="space-y-2 px-0.5 text-[12.5px] text-[var(--bm-text)]">
              {wb.developerMode && msg.tool_trace?.length > 0 && (
                <AgentToolTrace trace={msg.tool_trace} />
              )}
              <div className="markdown-body text-[12.5px]">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content}</ReactMarkdown>
              </div>
            </div>
          )
        )}

        {busy && (
          <div className="rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] p-2.5 space-y-1.5 text-[11.5px]">
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2 text-[var(--bm-text-bright)]">
                <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--bm-accent)]" />
                <span className="truncate font-medium">
                  {activeTaskMeta?.stageLabel || busyLabel || 'Working...'}
                </span>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {['submitting', 'queued', 'running', 'reconnecting'].includes(buildState) && (
                  <span className="font-mono text-[10.5px] text-[var(--bm-text-muted)]">
                    {elapsedSec}s
                  </span>
                )}
                {activeTaskMeta?.taskId &&
                  ['queued', 'running', 'reconnecting'].includes(buildState) && (
                    <button
                      type="button"
                      disabled={cancellingTask}
                      onClick={handleCancelBuild}
                      className="rounded border border-rose-500/40 px-1.5 py-0.5 text-[10px] text-rose-300 hover:bg-rose-500/10 disabled:opacity-40"
                    >
                      {cancellingTask ? 'Cancelling...' : 'Cancel'}
                    </button>
                  )}
              </div>
            </div>
            <div className="text-[11px] text-[var(--bm-text-secondary)]">
              {busyLabel || 'Processing...'}
            </div>
            {(activeTaskMeta?.modelUsed || (activeTaskMeta?.fileCount || 0) > 0 || buildState === 'reconnecting') && (
              <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-[var(--bm-text-muted)]">
                {activeTaskMeta?.modelUsed && <span>model: {activeTaskMeta.modelUsed}</span>}
                {(activeTaskMeta?.fileCount || 0) > 0 && (
                  <span>files: {activeTaskMeta.fileCount}</span>
                )}
                {buildState === 'reconnecting' && (
                  <span className="text-amber-400">reconnecting…</span>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Workspace Files / Review Changes Strip */}
      {wb.buildFiles.length > 0 && (
        <div className="flex items-center justify-between border-t border-[var(--bm-border)] bg-[var(--bm-panel)] px-3 py-1.5 text-[11px]">
          <span className="flex items-center gap-1.5 text-[var(--bm-text-secondary)]">
            <FileCode2 className="h-3.5 w-3.5 text-[var(--bm-text-muted)]" />
            {wb.buildFiles.length} file{wb.buildFiles.length === 1 ? '' : 's'}
          </span>
          <button
            type="button"
            onClick={() => wb.openSidebar('changes')}
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-medium text-[var(--bm-accent)] hover:bg-[var(--bm-accent-subtle)]"
          >
            <GitCompare className="h-3 w-3" />
            Review Changes
          </button>
        </div>
      )}

      {/* Composer */}
      <div className="shrink-0 p-2.5 pt-1.5">
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept="image/*,.txt,.md,.json,.js,.jsx,.ts,.tsx,.py,.html,.css,.csv,.xml,.yaml,.yml,.sql"
          onChange={handleAttachFiles}
          className="hidden"
        />
        <form
          onSubmit={handleSubmit}
          className="rounded-[10px] border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] transition-colors focus-within:border-[var(--bm-accent)]"
        >
          {attachments.length > 0 && (
            <div className="flex flex-wrap gap-1.5 px-2.5 pt-2">
              {attachments.map((att) => (
                <div
                  key={att.id}
                  className="flex items-center gap-1.5 rounded-md border border-[var(--bm-border-strong)] bg-[var(--bm-panel)] px-2 py-1 text-[11px] text-[var(--bm-text-bright)]"
                >
                  {att.isImage && att.previewUrl ? (
                    <img
                      src={att.previewUrl}
                      alt={att.name}
                      className="h-5 w-5 rounded object-cover"
                    />
                  ) : att.isImage ? (
                    <ImageIcon className="h-3.5 w-3.5 text-[var(--bm-accent)]" />
                  ) : (
                    <Paperclip className="h-3.5 w-3.5 text-[var(--bm-text-muted)]" />
                  )}
                  <span className="max-w-[130px] truncate">{att.name}</span>
                  <button
                    type="button"
                    onClick={() => removeAttachment(att.id)}
                    className="rounded p-0.5 text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              ))}
            </div>
          )}

          <textarea
            rows={2}
            value={input}
            disabled={busy}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                handleSubmit(e);
              }
            }}
            placeholder={
              !activeProject
                ? 'Describe the app you want to build...'
                : activeQuestion
                  ? 'Type your answer...'
                  : awaitingUserConfirmation
                    ? 'Reply "Yes" to build, or ask to adjust anything...'
                    : 'Ask to add a feature, change design, or fix a bug...'
            }
            className="max-h-32 w-full resize-none bg-transparent px-3 pt-2.5 pb-1.5 text-[12.5px] text-[var(--bm-text-bright)] outline-none placeholder:text-[var(--bm-text-muted)]"
          />

          <div className="flex items-center justify-between px-2 pb-2 pt-1">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={busy}
                onClick={() => fileInputRef.current?.click()}
                title="Attach files or images"
                className="flex h-6 w-6 items-center justify-center rounded-md text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)] disabled:opacity-40"
              >
                <Plus className="h-4 w-4" />
              </button>
              <span className="truncate font-mono text-[10.5px] text-[var(--bm-text-muted)]">
                {activeModel}
              </span>
            </div>

            <button
              type="submit"
              disabled={busy || (!input.trim() && attachments.length === 0)}
              title="Send (Enter)"
              className="flex h-6 w-6 items-center justify-center rounded-full bg-[var(--bm-text-bright)] text-[var(--bm-bg)] transition-opacity hover:opacity-90 disabled:opacity-25"
            >
              {busy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <ArrowUp className="h-3.5 w-3.5" strokeWidth={2.2} />
              )}
            </button>
          </div>
        </form>
      </div>
    </aside>
  );
}
