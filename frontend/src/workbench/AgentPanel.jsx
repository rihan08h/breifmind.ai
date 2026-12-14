import { isBareGreeting } from './fastIntent';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  FileCode2,
  FileText,
  GitCompare,
  Globe,
  History,
  Image as ImageIcon,
  Loader2,
  Paperclip,
  Play,
  Plus,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Square,
  X,
  Zap,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import {
  analyzeChangeImpactRemote,
  answerQuestionRemote,
  fetchProjectById,
  watchBuildFiles,
  approveRequirementSummaryRemote,
  autonomousBuildRemote,
  cancelAgentTaskRemote,
  chatWithCodeAgentRemote,
  fetchAgentTaskRemote,
  fetchAgentTasksRemote,
  restartBuildProcessRemote,
  runProjectVerificationRemote,
} from '../services/api';
import AgentToolTrace from '../components/AgentToolTrace';
import { getBuildStatusMessage, shouldShowBuildStatus } from './buildStatus';

const MessageMarkdown = lazy(() => import('../components/MessageMarkdown'));

const CONFIRM_RE =
  /^(y|yes|yep|yeah|ok|okay|sure|proceed|go ahead|looks good|approve|approved|build|build it|start|continue|confirm|confirmed|do it)[!. ]*$/i;
const TERMINAL_BUILD_STATUSES = new Set(['COMPLETED', 'FAILED', 'PARTIAL', 'CANCELLED']);
const ACTIVE_BUILD_STATUSES = new Set(['QUEUED', 'PLANNING', 'RUNNING', 'BUILDING', 'TESTING', 'REPAIRING']);

const STARTER_PROMPTS = [
  'Build a Kanban project board with drag-and-drop columns and dark mode',
  'Create a Pomodoro focus timer with session history and analytics',
  'Build a personal finance tracker with interactive charts and categories',
];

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

function AgentSparkleMark({ className = 'h-4 w-4' }) {
  return (
    <svg viewBox="0 0 24 24" className={`${className} shrink-0`} fill="none" aria-hidden="true">
      <defs>
        <linearGradient id="ag-agent-grad" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#6B9BFF" />
          <stop offset="55%" stopColor="#948BFF" />
          <stop offset="100%" stopColor="#5CD8EC" />
        </linearGradient>
      </defs>
      <path
        d="M12 3L14.4 9.6L21 12L14.4 14.4L12 21L9.6 14.4L3 12L9.6 9.6L12 3Z"
        fill="url(#ag-agent-grad)"
      />
    </svg>
  );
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
  const [greeting, setGreeting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [watchedBuild, setWatchedBuild] = useState(null);
  const [stepsExpanded, setStepsExpanded] = useState(true);
  const [historyOpen, setHistoryOpen] = useState(false);

  useEffect(() => {
    if (!watchedBuild || watchedBuild.project !== activeProjectId) return;
    const controller = new AbortController();
    const { id } = watchedBuild;
    let openedFirstFile = false;
    const receive = ({ files, updates }) => {
      if (
        controller.signal.aborted ||
        useWorkbenchStore.getState().activeBuildId !== id ||
        useAppStore.getState().activeProjectId !== watchedBuild.project
      )
        return;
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
        if (buildStartedMsRef.current != null) {
          setFirstFileSec((prev) =>
            prev === null
              ? Math.max(0.1, Number(((Date.now() - buildStartedMsRef.current) / 1000).toFixed(1)))
              : prev
          );
        }
        const newest = updates[updates.length - 1];
        if (newest?.path) {
          setBusyLabel(`Generated ${newest.path} (${(files || []).length} files)...`);
        }
      }
      const state = useWorkbenchStore.getState();
      const firstSource = updates.find(
        ({ path, content }) =>
          typeof content === 'string' && /\.(html|css|jsx?|tsx?)$/i.test(path)
      );
      if (!openedFirstFile && firstSource && state.activeTabId === 'welcome') {
        openedFirstFile = true;
        state.openEditorTab({
          id: `file:${id}:${firstSource.path}`,
          type: 'file',
          buildId: id,
          filePath: firstSource.path,
          title: firstSource.path.split('/').pop(),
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
        if (!controller.signal.aborted)
          await new Promise((resolve) => setTimeout(resolve, 1500));
      }
    };
    follow();
    return () => controller.abort();
  }, [watchedBuild, activeProjectId]);

  const [busyLabel, setBusyLabel] = useState('');
  const [buildState, setBuildState] = useState('idle');
  const [activeTaskMeta, setActiveTaskMeta] = useState(null);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [firstFileSec, setFirstFileSec] = useState(null);
  const [cancellingTask, setCancellingTask] = useState(false);
  const [error, setError] = useState('');
  const [lastModelUsed, setLastModelUsed] = useState('');
  const [lastFallbackFrom, setLastFallbackFrom] = useState('');
  const [lastSteps, setLastSteps] = useState([]);
  const [pendingImpact, setPendingImpact] = useState(null);
  const [modelPickerOpen, setModelPickerOpen] = useState(false);
  const scrollRef = useRef(null);
  const fileInputRef = useRef(null);
  const pollAbortRef = useRef(null);
  const historyRef = useRef(null);
  const modelPickerRef = useRef(null);
  const buildStartedMsRef = useRef(null);

  useEffect(() => {
    if (!modelPickerOpen) return undefined;
    const onDown = (e) => {
      if (modelPickerRef.current && !modelPickerRef.current.contains(e.target)) {
        setModelPickerOpen(false);
      }
    };
    window.addEventListener('mousedown', onDown);
    return () => window.removeEventListener('mousedown', onDown);
  }, [modelPickerOpen]);

  useEffect(() => {
    if (!historyOpen) return undefined;
    const onDown = (e) => {
      if (historyRef.current && !historyRef.current.contains(e.target)) {
        setHistoryOpen(false);
      }
    };
    window.addEventListener('mousedown', onDown);
    return () => window.removeEventListener('mousedown', onDown);
  }, [historyOpen]);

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
  const verifiedModels = Array.isArray(capabilities?.ai?.verified_models)
    ? capabilities.ai.verified_models
    : [];
  const rawSelectedModel = wb.selectedModel || 'auto';
  const selectedModelSpec =
    rawSelectedModel === 'auto'
      ? null
      : verifiedModels.find(
          (m) => m.id === rawSelectedModel || m.model_name === rawSelectedModel
        ) || null;
  const effectivePreferredModel = selectedModelSpec ? selectedModelSpec.id : null;
  const selectedModelLabel = selectedModelSpec ? selectedModelSpec.model_name : 'Auto';
  const executedModelLabel = lastModelUsed || '';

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
    setPendingImpact(null);
    setError('');
    setLastModelUsed('');
    setLastFallbackFrom('');
    setFirstFileSec(null);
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
    if (
      !message?.startsWith('Your answer is saved.') &&
      message?.includes('Structured response validation failed')
    ) {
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
    setBusyLabel('Saving and checking your answer…');
    let updated;
    try {
      updated = await answerQuestionRemote(project.id, question.id, text, false, {
        preferredModel: effectivePreferredModel,
        agentMode: wb.agentMode || 'planning',
      });
    } catch (err) {
      const saved = await fetchProjectById(project.id).catch(() => null);
      if (useAppStore.getState().activeProjectId !== project.id) return;
      const current = saved?.questions?.find(q => q.id === question.id);
      if (current?.selected_option !== text.trim()) throw err;
      upsertProject(saved);
      if (current.answered) return;
      throw new Error(`Answer saved. Analysis pending. ${getRequestError(err)}`);
    }
    if (useAppStore.getState().activeProjectId !== project.id) return;
    upsertProject(updated);
    if (updated?._model_used) setLastModelUsed(updated._model_used);
    setLastFallbackFrom(updated?._fallback_from || '');
    void loadProjectIntelligence(project.id).catch(() => {});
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
    let previewOpenedFor = null;

    try {
      let completedTask = { id: taskId, status: 'QUEUED', events: [] };
      const pollStarted = performance.now();
      while (!controller.signal.aborted && !TERMINAL_BUILD_STATUSES.has(completedTask.status)) {
        try {
          completedTask = await fetchAgentTaskRemote(taskId);
          consecutivePollErrors = 0;
          backoffMs = 1500;

          if (controller.signal.aborted || useAppStore.getState().activeProjectId !== projectId) {
            return;
          }

          const taskBuildId = completedTask.build_id || fallbackBuildId;
          if (taskBuildId) {
            // Preserve the subscription while polling the same build.
            setWatchedBuild(current =>
              current?.id === taskBuildId && current.project === projectId
                ? current : { id: taskBuildId, project: projectId }
            );
          }

          // Let the developer use the verified runtime while the report finishes.
          if (taskBuildId && completedTask.status === 'TESTING' &&
              completedTask.stage_code === 'preview_ready' && previewOpenedFor !== taskBuildId) {
            // Refresh a preview tab that may already be mounted for this same build.
            wb.loadBuild(taskBuildId, projectId).catch(() => null);
            wb.openPreview(taskBuildId);
            previewOpenedFor = taskBuildId;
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

          if (taskBuildId && (completedTask.file_count || 0) > lastKnownFileCount) {
            lastKnownFileCount = completedTask.file_count || 0;
            wb.loadBuild(taskBuildId, projectId).catch(() => null);
          }

          if (TERMINAL_BUILD_STATUSES.has(completedTask.status)) {
            break;
          }
          const elapsed = performance.now() - pollStarted;
          const delay = elapsed < 1500 ? 250 : elapsed < 7000 ? 600 : 1500;
          await new Promise((resolve) => setTimeout(resolve, delay));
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
      if (!res.workspace_sync?.complete || (!res.application_ready && !res.browser_preview)) {
        setBuildState('completed');
        throw new Error('The build did not complete workspace and preview verification.');
      }

      const requestModel = res.model_used || res.build?.model_used;
      if (requestModel) setLastModelUsed(requestModel);
      setLastFallbackFrom(res.fallback_from || '');
      if (res.project) upsertProject(res.project);
      void loadProjectIntelligence(projectId);
      const timing = res.timings_ms;
      const steps = Array.isArray(res.steps) ? [...res.steps] : [];
      if (timing && Number.isFinite(timing.worker_total)) {
        const firstFilePart = Number.isFinite(timing.time_to_first_file)
          ? `First file ${timing.time_to_first_file} ms · `
          : '';
        steps.push({
          stage: 'timing',
          status: 'done',
          detail: `${firstFilePart}${Number.isFinite(timing.worker_to_preview_ms) ? `Worker to preview ${timing.worker_to_preview_ms} ms · ` : ''}Build worker ${timing.worker_total} ms · Generation & validation ${timing.generation_and_validation} ms · Brief wait ${timing.brief_wait ?? "—"} ms · Preview & repair ${timing.preview_and_repair ?? "—"} ms`,
        });
      }
      setLastSteps(steps);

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
        if (previewOpenedFor !== resolvedBuildId && (res.browser_preview || res.runtime?.ready)) {
          wb.openPreview(resolvedBuildId);
        }
        if (!res.browser_preview && !res.runtime?.running && res.build?.files?.length > 0) {
          const entry =
            res.build.files.find((f) => f.endsWith('index.html')) ||
            res.build.files.find((f) => !f.startsWith('docs/')) ||
            res.build.files[0];
          await wb.openFile(resolvedBuildId, entry);
          if (useAppStore.getState().activeProjectId !== projectId) return;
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
    setLastFallbackFrom('');
    setFirstFileSec(null);
    buildStartedMsRef.current = Date.now();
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
        if (approved.intelligence) {
          useAppStore.setState(state => ({
            intelligenceByProject: { ...state.intelligenceByProject, [activeProject.id]: approved.intelligence },
          }));
        } else {
          void loadProjectIntelligence(activeProject.id);
        }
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
          preferredModel: effectivePreferredModel,
          agentMode: wb.agentMode || 'planning',
        });
      } catch (submitErr) {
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

  const executeTargetedCodeModification = async (text, targetBuild) => {
    setBusy(true);
    setBusyLabel('Applying targeted modification...');
    setError('');
    try {
      wb.setRuntimeStatus(null);
      const folderScopePrefix = wb.selectedFolder
        ? `[Active Folder Scope: "${wb.selectedFolder}/" — ONLY modify or create files inside "${wb.selectedFolder}/" unless explicitly asked to edit outside it.]\n\n`
        : '';
      setWatchedBuild({ id: targetBuild, project: activeProject.id });
      const result = await chatWithCodeAgentRemote({
        message: `${folderScopePrefix}${text}`,
        projectId: targetBuild,
        linkedProjectId: activeProject.id,
        preferredModel: effectivePreferredModel,
        agentMode: wb.agentMode || 'planning',
        history: wb.buildMessages.slice(-12).map((m) => ({
          role: m.role,
          content: m.content,
        })),
      });
      if (result?.model_used) setLastModelUsed(result.model_used);
      setLastFallbackFrom(result?.fallback_from || '');
      const resolvedBuildId = result.project_id || result.build_id || targetBuild;
      try {
        const rt = await restartBuildProcessRemote(resolvedBuildId);
        if (useAppStore.getState().activeProjectId === activeProject.id) {
          wb.setRuntimeStatus(rt);
          if (rt?.ready && rt?.verified) wb.openPreview(resolvedBuildId);
        }
      } catch (err) {
        if (useAppStore.getState().activeProjectId === activeProject.id) {
          setError(`Files updated. Preview restart failed. ${getRequestError(err)}`);
        }
      }
      // Retest affected requirements after targeted modification
      void runProjectVerificationRemote(activeProject.id, {
        buildId: resolvedBuildId,
        ensureRunning: false,
      }).catch(() => null);
      if (useAppStore.getState().activeProjectId !== activeProject.id) return;
      await wb.loadBuild(resolvedBuildId, activeProject.id);
    } catch (err) {
      setError(getRequestError(err));
    } finally {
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

    // Only handle a bare greeting on an empty workspace, never an interview answer.
    const greet = isBareGreeting(text, {
      attachments: attachments.length, prompt: activeProject?.original_prompt,
      question: activeQuestion, confirmation: awaitingUserConfirmation, build: wb.activeBuildId,
    });
    setGreeting(greet);
    if (greet) return;

    // If awaiting explicit user confirmation and user says "Yes" / "Proceed", approve & build!
    if (awaitingUserConfirmation && CONFIRM_RE.test(text)) {
      await runAutonomousBuildFlow({ approveFirst: true });
      return;
    }

    setBusy(true);
    try {
      if (!activeProject) {
        setBusyLabel('Understanding your project...');
        const created = await analyzePrompt({
          prompt: text,
          preferredModel: effectivePreferredModel,
          agentMode: wb.agentMode || 'planning',
        });
        await onSwitchProject(created.id);
        if (created?._model_used) setLastModelUsed(created._model_used);
        setLastFallbackFrom(created?._fallback_from || '');
        return;
      }

      if (!activeProject.original_prompt) {
        setBusyLabel('Understanding your project...');
        const discovered = await discoverInProject(activeProject.id, text, {
          preferredModel: effectivePreferredModel,
          agentMode: wb.agentMode || 'planning',
        });
        if (discovered?._model_used) setLastModelUsed(discovered._model_used);
        setLastFallbackFrom(discovered?._fallback_from || '');
        void loadProjectIntelligence(activeProject.id).catch(() => {});
        return;
      }

      if (activeQuestion) {
        setBusyLabel('Processing your answer...');
        await submitClarification(activeProject, activeQuestion, text);
        return;
      }

      if (developmentReady && hasBuiltApp) {
        setBusyLabel('Analyzing requirement & code change impact...');
        const currentBuild = wb.builds.find((b) => b.id === wb.activeBuildId);
        const validBuildId =
          currentBuild && currentBuild.linked_project_id === activeProject.id
            ? currentBuild.id
            : null;
        const targetBuild =
          validBuildId ||
          (await wb.ensureWorkspaceForProject(activeProject.id, activeProject.title))?.id;
        try {
          const impact = await analyzeChangeImpactRemote(activeProject.id, text, targetBuild);
          if (impact?.requires_approval) {
            setPendingImpact({ text, targetBuild, impact });
            return;
          }
        } catch {
          // Proceed directly if passive impact check is unavailable
        }
        await executeTargetedCodeModification(text, targetBuild);
        return;
      }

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

  const combinedMessages = [...discoveryMessages, ...wb.buildMessages];
  const agentMode = wb.agentMode || 'planning';

  return (
    <aside
      style={{ width: `${wb.agentPanelWidth}px` }}
      className="flex h-full shrink-0 flex-col border-l border-[var(--bm-border)] bg-[var(--bm-panel)] text-[14px]"
    >
      {/* Top Antigravity Agent Panel Header */}
      <div className="relative flex h-[42px] shrink-0 select-none items-center justify-between border-b border-[var(--bm-border)] px-3.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <AgentSparkleMark className="h-[18px] w-[18px]" />
          <span className="truncate text-[14px] font-semibold text-[var(--bm-text-bright)]">
            {activeProject ? activeProject.title : 'Agent'}
          </span>
          {busy && (
            <span className="inline-flex items-center gap-1 rounded-full bg-[var(--bm-accent-subtle)] px-2 py-0.5 text-[11px] font-medium text-[var(--bm-accent)]">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--bm-accent)]" />
              Working
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-0.5">
          <button
            type="button"
            onClick={() => wb.setNewProjectModalOpen(true)}
            title="New Conversation / Project"
            className="flex h-7 w-7 items-center justify-center rounded-[6px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <Plus className="h-4 w-4" />
          </button>

          <div ref={historyRef} className="relative">
            <button
              type="button"
              onClick={() => setHistoryOpen((v) => !v)}
              title="Recent Conversations & Workspaces"
              className={`flex h-7 w-7 items-center justify-center rounded-[6px] transition-colors ${
                historyOpen
                  ? 'bg-[var(--bm-hover)] text-[var(--bm-text-bright)]'
                  : 'text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]'
              }`}
            >
              <History className="h-4 w-4" />
            </button>
            {historyOpen && (
              <div className="absolute right-0 top-full z-40 mt-1.5 w-[270px] rounded-xl border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] p-1.5 shadow-2xl">
                <div className="px-2.5 py-1.5 text-[11.5px] font-semibold uppercase tracking-[0.08em] text-[var(--bm-text-muted)]">
                  Conversations
                </div>
                {projects.length === 0 ? (
                  <div className="px-2.5 py-2 text-[13px] text-[var(--bm-text-muted)]">
                    No conversations yet.
                  </div>
                ) : (
                  <div className="max-h-64 overflow-y-auto space-y-0.5">
                    {projects.map((p) => (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => {
                          setHistoryOpen(false);
                          onSwitchProject(p.id);
                        }}
                        className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-[13px] transition-colors ${
                          p.id === activeProjectId
                            ? 'bg-[var(--bm-active-row)] font-medium text-[var(--bm-text-bright)]'
                            : 'text-[var(--bm-text)] hover:bg-[var(--bm-hover)]'
                        }`}
                      >
                        <span className="truncate">{p.title}</span>
                        {p.stage && (
                          <span className="shrink-0 font-mono text-[11px] text-[var(--bm-text-muted)]">
                            {p.stage}
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={() => wb.openSettings()}
            title="Agent & IDE Settings"
            className="flex h-7 w-7 items-center justify-center rounded-[6px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
          </button>

          <button
            type="button"
            onClick={() => wb.toggleAgentPanel()}
            title="Close Agent Panel"
            className="flex h-7 w-7 items-center justify-center rounded-[6px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Conversational Thread */}
      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto px-4 py-4 space-y-5">
        {greeting && !activeProject?.original_prompt && (
          <p role="status">Hi! What would you like to build? Describe the app and its main feature.</p>
        )}
        {error && (
          <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3.5 py-2.5 text-[13.5px] leading-relaxed text-rose-300">
            {error}
            {buildState === 'failed' && developmentReady && (
              <button
                type="button"
                onClick={() => runAutonomousBuildFlow({ approveFirst: false })}
                className="ml-2 font-semibold underline underline-offset-2"
              >
                Retry build
              </button>
            )}
          </div>
        )}

        {/* Antigravity Empty State */}
        {(!activeProject || !activeProject.original_prompt) && (
          <div className="flex flex-col items-center justify-center py-8 text-center space-y-5">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] shadow-sm">
              <AgentSparkleMark className="h-6 w-6" />
            </div>
            <div className="space-y-1.5">
              <div className="text-[17px] font-semibold tracking-tight text-[var(--bm-text-bright)]">
                {activeProject
                  ? `Build inside ${activeProject.title}`
                  : 'What would you like to build?'}
              </div>
              <p className="mx-auto max-w-[310px] text-[13.5px] leading-relaxed text-[var(--bm-text-secondary)]">
                Describe your idea. I will write the plan, confirm requirements with you, and build
                and preview your application live.
              </p>
            </div>

            <div className="w-full space-y-2 pt-1 text-left">
              {STARTER_PROMPTS.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  onClick={() => setInput(suggestion)}
                  className="flex w-full items-center gap-2.5 rounded-xl border border-[var(--bm-border)] bg-[var(--bm-composer)] px-3.5 py-2.5 text-left text-[13px] text-[var(--bm-text)] transition-colors hover:border-[var(--bm-accent)]/60 hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
                >
                  <Sparkles className="h-3.5 w-3.5 shrink-0 text-[var(--bm-accent)]" />
                  <span className="leading-snug">{suggestion}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Original Prompt + Discovery Summary */}
        {activeProject && activeProject.original_prompt && (
          <div className="space-y-3.5">
            <div className="rounded-[12px] border border-[var(--bm-border)] bg-[var(--bm-user-bubble)] px-4 py-3 text-[14px] leading-[1.6] text-[var(--bm-text-bright)]">
              {activeProject.original_prompt}
            </div>
            {activeProject.discovery_summary && (
              <p className="px-0.5 text-[14px] leading-[1.68] text-[var(--bm-text)]">
                {activeProject.discovery_summary}
              </p>
            )}
          </div>
        )}

        {/* Past Answered Clarification Turns */}
        {answeredQuestions.map((q) => {
          const answerText = q.selected_option || q.answer;
          return (
            <div key={q.id} className="space-y-3">
              <p className="px-0.5 text-[14px] leading-[1.68] text-[var(--bm-text)]">
                {q.prompt}
              </p>
              {answerText && (
                <div className="rounded-[12px] border border-[var(--bm-border)] bg-[var(--bm-user-bubble)] px-4 py-3 text-[14px] leading-[1.6] text-[var(--bm-text-bright)]">
                  {answerText}
                </div>
              )}
            </div>
          );
        })}

        {/* Active Clarification Question Card */}
        {activeProject && activeQuestion && (
          <div className="rounded-[12px] border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] p-4 space-y-3.5 shadow-sm">
            <div className="text-[11.5px] font-semibold uppercase tracking-[0.08em] text-[var(--bm-accent)]">
              Clarification Question
            </div>
            <p className="text-[14.5px] font-medium leading-snug text-[var(--bm-text-bright)]">
              {activeQuestion.prompt}
            </p>
            {activeQuestion.selected_option && (
              <div className="rounded-lg border border-[var(--bm-border)] bg-[var(--bm-panel)] px-3 py-2 text-[13px] text-[var(--bm-text-secondary)]">
                <p>Saved answer: {activeQuestion.selected_option}</p>
                <button
                  type="button"
                  disabled={busy}
                  className="mt-1 font-medium text-[var(--bm-accent)] underline"
                  onClick={() => handleAnswerOption(activeQuestion.selected_option)}
                >
                  Retry analysis
                </button>
              </div>
            )}
            {activeQuestion.options?.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {activeQuestion.options.map((opt) => (
                  <button
                    key={opt}
                    type="button"
                    disabled={busy}
                    onClick={() => handleAnswerOption(opt)}
                    className="rounded-[9px] border border-[var(--bm-border-strong)] bg-[var(--bm-panel)] px-3.5 py-2 text-left text-[13px] font-medium text-[var(--bm-text-bright)] transition-colors hover:border-[var(--bm-accent)] hover:bg-[var(--bm-accent-subtle)] disabled:opacity-40"
                  >
                    {opt}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Open Conflicts */}
        {activeProject && !activeQuestion && openConflicts.length > 0 && (
          <div className="rounded-[12px] border border-amber-500/30 bg-amber-500/10 p-4 space-y-2">
            <div className="flex items-center gap-2 text-[14px] font-semibold text-amber-300">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>Conflicting requirements detected</span>
            </div>
            <p className="text-[13.5px] leading-relaxed text-amber-200/90">
              {openConflicts[0].description ||
                'Please clarify which requirement should take priority in the chat below.'}
            </p>
          </div>
        )}

        {/* Antigravity Implementation Plan & Proceed Approval Card */}
        {awaitingUserConfirmation && (
          <div className="overflow-hidden rounded-[12px] border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] shadow-sm">
            <div className="flex items-center justify-between border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-4 py-2.5">
              <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--bm-text-bright)]">
                <FileText className="h-4 w-4 text-[var(--bm-accent)]" />
                <span>Implementation Plan</span>
              </div>
              <span className="rounded-full bg-[var(--bm-accent-subtle)] px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-[var(--bm-accent)]">
                Ready for Review
              </span>
            </div>
            <div className="p-4 space-y-3.5">
              <p className="text-[14px] font-medium text-[var(--bm-text-bright)]">
                Understood. Here is what I will build:
              </p>
              <ul className="space-y-2 text-[13.5px] leading-relaxed text-[var(--bm-text)]">
                {(activeProject.requirements || []).map((req) => (
                  <li key={req.id} className="flex items-start gap-2.5">
                    <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--bm-accent)]" />
                    <span>{req.statement}</span>
                  </li>
                ))}
              </ul>
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--bm-border)] pt-3">
                <span className="text-[13px] text-[var(--bm-text-secondary)]">
                  Approve to start building (or reply &ldquo;Yes&rdquo;)
                </span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => runAutonomousBuildFlow({ approveFirst: true })}
                  className="inline-flex items-center gap-1.5 rounded-[8px] bg-[var(--bm-accent)] px-4 py-2 text-[13px] font-semibold text-white transition-colors hover:bg-[var(--bm-accent-hover)] disabled:opacity-40"
                >
                  <Play className="h-3.5 w-3.5" />
                  Proceed &amp; Build
                </button>
              </div>
            </div>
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
          <div className="rounded-[12px] border border-emerald-500/30 bg-[var(--bm-elevated)] p-4 space-y-3">
            <div className="flex items-center gap-2.5 text-[14px] font-medium text-emerald-400">
              <CheckCircle2 className="h-[18px] w-[18px] shrink-0" />
              <span>
                {getBuildStatusMessage({
                  applicationReady,
                  hasBuiltApp,
                  runtimeStatus: wb.runtimeStatus,
                })}
              </span>
            </div>
            {!applicationReady ? (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => runAutonomousBuildFlow({ approveFirst: false })}
                  className="inline-flex items-center gap-2 rounded-[8px] bg-[var(--bm-accent)] px-4 py-2 text-[13px] font-semibold text-white hover:bg-[var(--bm-accent-hover)]"
                >
                  <Play className="h-3.5 w-3.5" />
                  Build Application
                </button>
                <button
                  type="button"
                  onClick={() =>
                    wb.openVerificationReport(activeProject.id, activeProject.title)
                  }
                  className="inline-flex items-center gap-1.5 rounded-[8px] border border-[var(--bm-border-strong)] bg-[var(--bm-panel)] px-3 py-2 text-[12.5px] font-medium text-[var(--bm-text-bright)] hover:bg-[var(--bm-hover)]"
                >
                  <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
                  Verification Report
                </button>
              </div>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => wb.openPreview(wb.activeBuildId)}
                  className="inline-flex items-center gap-2 rounded-[8px] bg-[var(--bm-accent)] px-4 py-2 text-[13px] font-semibold text-white hover:bg-[var(--bm-accent-hover)]"
                >
                  <Globe className="h-4 w-4" />
                  Open Live Preview
                </button>
                <button
                  type="button"
                  onClick={() =>
                    wb.openVerificationReport(activeProject.id, activeProject.title)
                  }
                  className="inline-flex items-center gap-1.5 rounded-[8px] border border-[var(--bm-border-strong)] bg-[var(--bm-panel)] px-3 py-2 text-[12.5px] font-medium text-[var(--bm-text-bright)] hover:bg-[var(--bm-hover)]"
                >
                  <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
                  Verification Report
                </button>
              </div>
            )}
          </div>
        )}

        {/* Requirement Change-Impact Approval Card */}
        {pendingImpact && (
          <div className="overflow-hidden rounded-[12px] border border-amber-500/35 bg-[var(--bm-elevated)] shadow-sm">
            <div className="flex items-center justify-between border-b border-[var(--bm-border)] bg-amber-500/10 px-4 py-2.5">
              <span className="text-[13px] font-semibold text-amber-300">
                Change-Impact Analysis (Material Scope Change)
              </span>
              <button
                type="button"
                onClick={() => setPendingImpact(null)}
                className="rounded p-1 text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="p-4 space-y-2.5 text-[13px]">
              <p className="text-[var(--bm-text-bright)]">{pendingImpact.impact.explanation}</p>
              {pendingImpact.impact.affected_requirements?.length > 0 && (
                <div className="space-y-1">
                  <div className="text-[11.5px] font-semibold uppercase text-[var(--bm-text-muted)]">
                    Affected Requirements
                  </div>
                  {pendingImpact.impact.affected_requirements.map((r) => (
                    <div key={r.requirement_id} className="text-[12.5px] text-[var(--bm-text)]">
                      <span className="font-mono font-semibold text-[var(--bm-accent)]">{r.code}</span>
                      {' · '}
                      {r.statement} <span className="text-[var(--bm-text-muted)]">({r.reason})</span>
                    </div>
                  ))}
                </div>
              )}
              {pendingImpact.impact.affected_files?.length > 0 && (
                <div className="text-[12px] text-[var(--bm-text-secondary)]">
                  <span className="font-semibold text-[var(--bm-text-muted)]">Files: </span>
                  {pendingImpact.impact.affected_files.map((f) => f.path).join(', ')}
                </div>
              )}
              {pendingImpact.impact.affected_tests?.length > 0 && (
                <div className="text-[12px] text-[var(--bm-text-secondary)]">
                  <span className="font-semibold text-[var(--bm-text-muted)]">Tests to re-run: </span>
                  {pendingImpact.impact.affected_tests.join(', ')}
                </div>
              )}
              <div className="flex items-center justify-end gap-2 border-t border-[var(--bm-border)] pt-3">
                <button
                  type="button"
                  onClick={() => setPendingImpact(null)}
                  className="rounded-lg border border-[var(--bm-border)] px-3 py-1.5 text-[12.5px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    const { text: reqText, targetBuild } = pendingImpact;
                    setPendingImpact(null);
                    void executeTargetedCodeModification(reqText, targetBuild);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--bm-accent)] px-3.5 py-1.5 text-[12.5px] font-semibold text-white hover:bg-[var(--bm-accent-hover)] disabled:opacity-40"
                >
                  <Play className="h-3.5 w-3.5" />
                  Approve &amp; Apply Changes
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Collapsible Antigravity Progress Steps */}
        {lastSteps.length > 0 && (
          <div className="overflow-hidden rounded-[12px] border border-[var(--bm-border)] bg-[var(--bm-elevated)]">
            <button
              type="button"
              onClick={() => setStepsExpanded((v) => !v)}
              className="flex w-full items-center justify-between px-3.5 py-2.5 text-[13px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              <span className="flex items-center gap-2">
                {stepsExpanded ? (
                  <ChevronDown className="h-4 w-4" />
                ) : (
                  <ChevronRight className="h-4 w-4" />
                )}
                <span>Progress Updates ({lastSteps.length} steps)</span>
              </span>
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
            </button>
            {stepsExpanded && (
              <div className="border-t border-[var(--bm-border)] px-3.5 py-2.5 space-y-2 text-[13px]">
                {lastSteps.map((s, idx) => (
                  <div key={idx} className="flex items-start gap-2.5">
                    {s.status === 'done' ? (
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                    ) : (
                      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                    )}
                    <span className="leading-snug text-[var(--bm-text)]">{s.detail}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Additional Conversational Turns */}
        {combinedMessages.map((msg, idx) =>
          msg.role === 'user' ? (
            <div
              key={idx}
              className="rounded-[12px] border border-[var(--bm-border)] bg-[var(--bm-user-bubble)] px-4 py-3 text-[14px] leading-[1.6] text-[var(--bm-text-bright)]"
            >
              <div className="whitespace-pre-wrap">{msg.content}</div>
            </div>
          ) : (
            <div key={idx} className="space-y-2.5 px-0.5 text-[14px] text-[var(--bm-text)]">
              {wb.developerMode && msg.tool_trace?.length > 0 && (
                <AgentToolTrace toolTrace={msg.tool_trace} />
              )}
              <div className="markdown-body">
                <Suspense fallback={msg.content}>
                  <MessageMarkdown>{msg.content}</MessageMarkdown>
                </Suspense>
              </div>
            </div>
          )
        )}

        {/* Antigravity Live Activity / Thought Card */}
        {busy && (
          <div className="rounded-[12px] border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] p-3.5 space-y-2 text-[13px]">
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2.5 text-[var(--bm-text-bright)]">
                <Loader2 className="h-4 w-4 shrink-0 animate-spin text-[var(--bm-accent)]" />
                <span className="truncate text-[13.5px] font-semibold">
                  {activeTaskMeta?.stageLabel || busyLabel || 'Thinking...'}
                </span>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {['submitting', 'queued', 'running', 'reconnecting'].includes(buildState) && (
                  <span className="rounded-md bg-[var(--bm-panel)] px-2 py-0.5 font-mono text-[11.5px] text-[var(--bm-text-secondary)]">
                    {elapsedSec}s
                  </span>
                )}
                {activeTaskMeta?.taskId &&
                  ['queued', 'running', 'reconnecting'].includes(buildState) && (
                    <button
                      type="button"
                      disabled={cancellingTask}
                      onClick={handleCancelBuild}
                      className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/10 px-2 py-0.5 text-[12px] font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-40"
                    >
                      <Square className="h-2.5 w-2.5 fill-current" />
                      {cancellingTask ? 'Stopping...' : 'Stop'}
                    </button>
                  )}
              </div>
            </div>
            <div className="text-[13px] leading-relaxed text-[var(--bm-text-secondary)]">
              {busyLabel || 'Processing request...'}
            </div>
            {(activeTaskMeta?.modelUsed ||
              (activeTaskMeta?.fileCount || 0) > 0 ||
              firstFileSec !== null ||
              buildState === 'reconnecting') && (
              <div className="flex flex-wrap items-center gap-2 pt-0.5 font-mono text-[11.5px] text-[var(--bm-text-muted)]">
                {activeTaskMeta?.modelUsed && (
                  <span className="rounded bg-[var(--bm-panel)] px-2 py-0.5">
                    {activeTaskMeta.modelUsed}
                  </span>
                )}
                {firstFileSec !== null && (
                  <span className="rounded bg-[var(--bm-panel)] px-2 py-0.5 text-emerald-400">
                    1st file {firstFileSec}s
                  </span>
                )}
                {(activeTaskMeta?.fileCount || 0) > 0 && (
                  <span className="rounded bg-[var(--bm-panel)] px-2 py-0.5">
                    {activeTaskMeta.fileCount} files
                  </span>
                )}
                {buildState === 'reconnecting' && (
                  <span className="text-amber-400">reconnecting…</span>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Antigravity Files / Review Changes Strip docked above composer */}
      {wb.buildFiles.length > 0 && (
        <div className="flex items-center justify-between border-t border-[var(--bm-border)] bg-[var(--bm-panel)] px-4 py-2 text-[13px]">
          <span className="flex items-center gap-2 font-medium text-[var(--bm-text-secondary)]">
            <FileCode2 className="h-4 w-4 text-[var(--bm-accent)]" />
            {wb.buildFiles.length} file{wb.buildFiles.length === 1 ? '' : 's'} in workspace
          </span>
          <button
            type="button"
            onClick={() => wb.openSidebar('changes')}
            className="inline-flex items-center gap-1.5 rounded-[7px] border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] px-2.5 py-1 text-[12.5px] font-medium text-[var(--bm-text-bright)] transition-colors hover:border-[var(--bm-accent)] hover:text-[var(--bm-accent)]"
          >
            <GitCompare className="h-3.5 w-3.5" />
            Review Changes
          </button>
        </div>
      )}

      {/* Executed Model / Fallback Telemetry Strip */}
      {(executedModelLabel || lastFallbackFrom) && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--bm-border)] bg-[var(--bm-panel)]/70 px-4 py-1.5 text-[12px]">
          {executedModelLabel && (
            <span className="truncate font-mono text-[11.5px] text-[var(--bm-text-secondary)]">
              Executed: <span className="text-[var(--bm-text-bright)]">{executedModelLabel}</span>
            </span>
          )}
          {lastFallbackFrom && (
            <span className="rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[11px] font-medium text-amber-300">
              Fallback from {lastFallbackFrom}
            </span>
          )}
        </div>
      )}

      {/* Signature Antigravity Rounded Multi-Line Composer */}
      <div className="shrink-0 p-3 pt-2">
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
          className="rounded-[14px] border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] shadow-sm transition-all focus-within:border-[var(--bm-accent)] focus-within:ring-2 focus-within:ring-[var(--bm-accent)]/20"
        >
          {attachments.length > 0 && (
            <div className="flex flex-wrap gap-1.5 px-3 pt-2.5">
              {attachments.map((att) => (
                <div
                  key={att.id}
                  className="flex items-center gap-2 rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-panel)] px-2.5 py-1 text-[12.5px] text-[var(--bm-text-bright)]"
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
                  <span className="max-w-[140px] truncate">{att.name}</span>
                  <button
                    type="button"
                    onClick={() => removeAttachment(att.id)}
                    className="rounded p-0.5 text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]"
                  >
                    <X className="h-3.5 w-3.5" />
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
                ? 'Ask anything, describe an app to build...'
                : activeQuestion
                  ? 'Type your answer...'
                  : awaitingUserConfirmation
                    ? 'Reply "Yes" to proceed, or ask to adjust the plan...'
                    : 'Ask to add a feature, refine UI, or fix a bug...'
            }
            className="max-h-36 min-h-[58px] w-full resize-none bg-transparent px-3.5 pt-3 pb-2 text-[14px] leading-[1.55] text-[var(--bm-text-bright)] outline-none placeholder:text-[var(--bm-text-muted)]"
          />

          {/* Bottom Composer Controls — Antigravity Style (+, Planning/Fast Mode, Model, Send) */}
          <div className="flex items-center justify-between gap-2 px-2.5 pb-2.5 pt-1">
            <div className="flex min-w-0 items-center gap-1">
              <button
                type="button"
                disabled={busy}
                onClick={() => fileInputRef.current?.click()}
                title="Attach files or images"
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)] disabled:opacity-40"
              >
                <Plus className="h-4 w-4" />
              </button>

              <button
                type="button"
                onClick={() => wb.setAgentMode(agentMode === 'planning' ? 'fast' : 'planning')}
                title="Switch agent workflow mode"
                className="flex h-7 shrink-0 items-center gap-1 rounded-[7px] px-2 text-[12.5px] font-medium text-[var(--bm-text-secondary)] transition-colors hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
              >
                {agentMode === 'planning' ? (
                  <ChevronUp className="h-3.5 w-3.5 text-[var(--bm-accent)]" />
                ) : (
                  <Zap className="h-3.5 w-3.5 text-amber-400" />
                )}
                <span>{agentMode === 'planning' ? 'Planning' : 'Fast'}</span>
              </button>

              <div ref={modelPickerRef} className="relative min-w-0">
                <button
                  type="button"
                  onClick={() => setModelPickerOpen((v) => !v)}
                  title={
                    selectedModelSpec
                      ? `Selected model: ${selectedModelSpec.provider}:${selectedModelSpec.model_name}`
                      : 'Auto model routing (Groq LPU / Gemini / NVIDIA)'
                  }
                  className="flex h-7 max-w-[205px] items-center gap-1 rounded-[7px] px-2 text-[12.5px] font-medium text-[var(--bm-text-secondary)] transition-colors hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
                >
                  <ChevronUp className="h-3.5 w-3.5 shrink-0 text-[var(--bm-text-muted)]" />
                  <span className="truncate font-mono text-[12px]">{selectedModelLabel}</span>
                </button>

                {modelPickerOpen && (
                  <div className="absolute bottom-full left-0 z-40 mb-2 w-[300px] overflow-hidden rounded-xl border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] p-1.5 shadow-2xl">
                    <div className="px-2.5 py-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-[var(--bm-text-muted)]">
                      Verified Model Routing
                    </div>

                    <button
                      type="button"
                      onClick={() => {
                        wb.setSelectedModel('auto');
                        setModelPickerOpen(false);
                      }}
                      className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-[13px] transition-colors ${
                        !selectedModelSpec
                          ? 'bg-[var(--bm-active-row)] font-medium text-[var(--bm-text-bright)]'
                          : 'text-[var(--bm-text)] hover:bg-[var(--bm-hover)]'
                      }`}
                    >
                      <div className="min-w-0">
                        <div className="truncate">Auto (Recommended)</div>
                        <div className="text-[11.5px] text-[var(--bm-text-muted)]">
                          Fast discovery · High-capability coding
                        </div>
                      </div>
                      <span className="shrink-0 rounded bg-[var(--bm-accent-subtle)] px-1.5 py-0.5 text-[10.5px] font-semibold text-[var(--bm-accent)]">
                        AUTO
                      </span>
                    </button>

                    {verifiedModels.length > 0 && (
                      <div className="my-1.5 h-px bg-[var(--bm-border)]" />
                    )}

                    <div className="max-h-56 overflow-y-auto space-y-0.5">
                      {verifiedModels.map((m) => {
                        const isSelected = selectedModelSpec?.id === m.id;
                        return (
                          <button
                            key={m.id}
                            type="button"
                            onClick={() => {
                              wb.setSelectedModel(m.id);
                              setModelPickerOpen(false);
                            }}
                            className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-[12.5px] transition-colors ${
                              isSelected
                                ? 'bg-[var(--bm-active-row)] font-medium text-[var(--bm-text-bright)]'
                                : 'text-[var(--bm-text)] hover:bg-[var(--bm-hover)]'
                            }`}
                          >
                            <div className="min-w-0">
                              <div className="truncate font-mono text-[12px]">{m.model_name}</div>
                              <div className="text-[11px] text-[var(--bm-text-muted)]">
                                {m.provider_name || m.provider}
                              </div>
                            </div>
                            <span
                              className={`shrink-0 rounded px-1.5 py-0.5 text-[10.5px] font-semibold uppercase ${
                                m.provider === 'groq'
                                  ? 'bg-emerald-500/15 text-emerald-400'
                                  : m.complexity === 'high'
                                    ? 'bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
                                    : 'bg-[var(--bm-panel)] text-[var(--bm-text-secondary)]'
                              }`}
                            >
                              {m.provider === 'groq' ? 'LPU' : m.complexity}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            </div>

            <button
              type="submit"
              disabled={busy || (!input.trim() && attachments.length === 0)}
              title="Send message (Enter)"
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--bm-text-bright)] text-[var(--bm-bg)] transition-all hover:opacity-90 disabled:opacity-25"
            >
              {busy ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <ArrowUp className="h-4 w-4" strokeWidth={2.3} />
              )}
            </button>
          </div>
        </form>
      </div>
    </aside>
  );
}
