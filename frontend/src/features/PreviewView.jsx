import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CornerDownLeft,
  ExternalLink,
  Globe,
  Loader2,
  Monitor,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Smartphone,
  Square,
  Tablet,
  Wrench,
  XCircle,
} from 'lucide-react';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import {
  fetchAgentBuildById,
  fetchBuildProcessStatusRemote,
  fetchLivePreviewStatusRemote,
  fetchWorkspacePlanRemote,
  getBuildPreviewPortUrl,
  getBuildPreviewUrl,
  issueBuildPreviewAccessRemote,
  selectWorkspacePlanRemote,
  startLivePreviewRemote,
  stopBuildProcessRemote,
} from '../services/api';
import PrivateBrowser from '../components/PrivateBrowser';

const VIEWPORTS = [
  { id: 'desktop', width: '100%', icon: Monitor, label: 'Desktop' },
  { id: 'tablet', width: '768px', icon: Tablet, label: 'Tablet' },
  { id: 'mobile', width: '390px', icon: Smartphone, label: 'Mobile' },
];

const STAGE_LABELS = {
  awaiting_execution: 'Awaiting execution',
  validating_workspace: 'Validating workspace',
  synchronizing_workspace: 'Synchronizing workspace',
  installing_dependencies: 'Installing dependencies',
  starting_backend: 'Starting backend',
  verifying_backend: 'Verifying backend',
  starting_frontend: 'Starting frontend',
  verifying_frontend: 'Verifying frontend',
  initializing_secure_browser: 'Initializing secure browser',
  rendering_application: 'Rendering application',
  running_functional_checks: 'Running functional checks',
  repairing_application: 'Repairing application',
  preview_ready: 'Preview ready',
  failed: 'Failed',
  cancelled: 'Cancelled',
};

const CHECK_LABELS = [
  ['workspace_sync', 'Workspace sync'],
  ['dependency_install', 'Dependencies'],
  ['backend_process', 'Backend process'],
  ['backend_api', 'Backend API'],
  ['frontend_process', 'Frontend process'],
  ['frontend_html', 'Frontend HTML'],
  ['js_rendering', 'JS rendering'],
  ['frontend_backend_comm', 'Frontend ↔ API'],
  ['preview_transport', 'Secure transport'],
  ['interactive_browser', 'Interactive view'],
];

/**
 * Resolve any typed or pasted link/path in the editable Preview URL bar into a concrete
 * iframe URL (or Private Browser loopback path). Supports:
 * - Relative app routes: `/`, `/analytics`, `/settings?tab=1`
 * - Relative backend API routes: `/api/emails`, `/api/health`
 * - Sandbox localhost URLs: `http://localhost:3000/api/emails`, `http://0.0.0.0:3000/api/health`,
 *   `http://127.0.0.1:5173/`, `localhost:4000/hello`
 * - BriefMind preview links: `/api/agent/builds/<id>/preview/...`
 * - External `http(s)://...` URLs
 */
function resolveAddressInput(rawInput, buildId, status) {
  const trimmed = String(rawInput || '').trim();
  const basePreview = buildId ? getBuildPreviewUrl(buildId) : '';
  if (!trimmed || trimmed === '/') {
    return {
      kind: 'app_route',
      display: '/',
      iframeUrl: basePreview,
      privatePath: '/',
      needsPreviewStart: true,
    };
  }

  // 1. Pasted BriefMind preview path (relative or full origin)
  const previewPathMatch = trimmed.match(/(\/api\/agent\/builds\/[^/]+\/preview(?:-port\/\d+)?(?:\/.*)?)$/i);
  if (previewPathMatch) {
    const relPreview = previewPathMatch[1];
    return {
      kind: 'direct_proxy',
      display: trimmed,
      iframeUrl: relPreview,
      privatePath: '/',
      needsPreviewStart: false,
    };
  }

  // 2. Pasted localhost / 127.0.0.1 / 0.0.0.0 URL (with or without http://) -> route into build sandbox port!
  const localMatch = trimmed.match(
    /^(?:https?:\/\/)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0):(\d{4,5})(\/.*)?$/i
  );
  if (localMatch && buildId) {
    const port = Number(localMatch[1]);
    const restPath = localMatch[2] || '/';
    // If pasted port matches the managed Vite frontend port, serve through main preview URL so base path works cleanly!
    if (status?.running && status?.frontend_port && port === Number(status.frontend_port)) {
      const cleanSub = restPath.replace(/^\/+/, '');
      return {
        kind: 'app_route',
        display: `http://localhost:${port}${restPath}`,
        iframeUrl: `${basePreview}${cleanSub}`,
        privatePath: restPath,
        needsPreviewStart: false,
      };
    }
    return {
      kind: 'sandbox_port',
      port,
      display: `http://localhost:${port}${restPath}`,
      iframeUrl: getBuildPreviewPortUrl(buildId, port, restPath),
      privatePath: restPath,
      needsPreviewStart: false,
    };
  }

  // 3. External HTTP/HTTPS URL pasted directly by user
  if (/^https?:\/\//i.test(trimmed)) {
    return {
      kind: 'external',
      display: trimmed,
      iframeUrl: trimmed,
      privatePath: null,
      needsPreviewStart: false,
    };
  }

  // 4. Relative path (e.g. `/analytics`, `/api/emails`, `settings`)
  const normalizedPath = trimmed.startsWith('/') ? trimmed : `/${trimmed}`;
  if (
    (normalizedPath === '/api' || normalizedPath.startsWith('/api/')) &&
    status?.backend_port &&
    status?.frontend_port &&
    buildId
  ) {
    // Full-stack app: route `/api/...` cleanly through Vite's `__app_api` proxy!
    const apiTail = normalizedPath.slice(4).replace(/^\/+/, '');
    return {
      kind: 'app_route',
      display: normalizedPath,
      iframeUrl: `${basePreview}__app_api/${apiTail}`,
      privatePath: normalizedPath,
      needsPreviewStart: true,
    };
  }

  const cleanSub = normalizedPath.replace(/^\/+/, '');
  return {
    kind: 'app_route',
    display: normalizedPath,
    iframeUrl: `${basePreview}${cleanSub}`,
    privatePath: normalizedPath,
    needsPreviewStart: true,
  };
}

export default function PreviewView({ buildId, initialUrl = '' }) {
  const wb = useWorkbenchStore();
  const targetBuildId = buildId || wb.activeBuildId;
  const [viewport, setViewport] = useState('desktop');
  const [reloadNonce, setReloadNonce] = useState(0);
  const [busy, setBusy] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [error, setError] = useState('');
  const [starterDoc, setDoc] = useState(null);
  const [grantKey, setGrantKey] = useState(0);
  const [workspacePlan, setWorkspacePlan] = useState(null);
  const [showDiagnostics, setShowDiagnostics] = useState(false);

  // Editable URL / Paste-and-Run Navigation state (independent per Preview tab!)
  const [urlInput, setUrlInput] = useState(initialUrl || '/');
  const [activeTarget, setActiveTarget] = useState(() =>
    initialUrl ? resolveAddressInput(initialUrl, buildId || wb.activeBuildId, wb.runtimeStatus) : null
  );
  const [history, setHistory] = useState([initialUrl || '/']);
  const [historyIdx, setHistoryIdx] = useState(0);
  const [privateNavCmd, setPrivateNavCmd] = useState(null);

  const startInFlightRef = useRef(false);
  const autoStartedBuildRef = useRef('');
  const userStoppedBuildRef = useRef('');

  const status = wb.runtimeStatus?.build_id && wb.runtimeStatus.build_id !== targetBuildId ? null : wb.runtimeStatus;
  const stage = status?.stage || 'awaiting_execution';
  const stageLabel = status?.stage_label || STAGE_LABELS[stage] || stage;
  const isFailed = stage === 'failed' || Boolean(error);
  const isRunning = Boolean(status?.running) && !isFailed;
  const isReady = Boolean(status?.ready || (isRunning && status?.verified && stage === 'preview_ready'));
  const privateMode = status?.mode === 'e2b_private_browser';
  const doc = privateMode ? null : starterDoc;
  const isPrivateBrowser = privateMode && isReady && isRunning && status?.viewer_available;
  const pendingPrivate = privateMode && !isFailed && !isReady && stage !== 'cancelled';
  const basePreviewUrl = targetBuildId ? getBuildPreviewUrl(targetBuildId) : '';
  const checks = status?.checks || null;
  const repairsApplied = Array.isArray(status?.repairs_applied) ? status.repairs_applied : [];

  // Drop a previous launch error when the agent successfully repairs and restarts this build.
  useEffect(() => {
    if (privateMode && status?.ready && status?.verified) setError('');
  }, [targetBuildId, privateMode, status?.ready, status?.verified, status?.started_at]);

  // Whether an explicit pasted sandbox-port or external URL is active even if Start Preview wasn't clicked
  const hasDirectPastedFrame = Boolean(
    activeTarget && (activeTarget.kind === 'sandbox_port' || activeTarget.kind === 'external' || activeTarget.kind === 'direct_proxy')
  );

  const effectiveIframeUrl = (() => {
    if (activeTarget?.iframeUrl) return activeTarget.iframeUrl;
    return basePreviewUrl;
  })();

  useEffect(() => {
    setDoc(null);
    setWorkspacePlan(null);
    setError('');
    setShowDiagnostics(false);
    if (!targetBuildId) return;
    let active = true;
    const IN_PROGRESS_STAGES = new Set([
      'validating_workspace',
      'synchronizing_workspace',
      'installing_dependencies',
      'starting_backend',
      'verifying_backend',
      'starting_frontend',
      'verifying_frontend',
      'initializing_browser',
      'rendering_application',
      'running_functional_checks',
      'repairing_application',
    ]);

    Promise.allSettled([
      fetchBuildProcessStatusRemote(targetBuildId),
      fetchWorkspacePlanRemote(targetBuildId),
      issueBuildPreviewAccessRemote(targetBuildId),
    ]).then(([statusRes, planRes, accessRes]) => {
      if (!active || startInFlightRef.current) return;
      const res = statusRes.status === 'fulfilled' ? statusRes.value : null;
      const plan = planRes.status === 'fulfilled' ? planRes.value : null;
      const access = accessRes.status === 'fulfilled' ? accessRes.value : null;
      if (plan) setWorkspacePlan(plan);
      if (res) {
        wb.setRuntimeStatus(res);
        if (res?.stage === 'failed' && res?.error) {
          setError(res.error);
          setShowDiagnostics(true);
        }
      } else if (statusRes.status === 'rejected') {
        const err = statusRes.reason;
        setError(err?.response?.data?.detail || err?.message || 'Could not load preview status.');
        return;
      }

      if (res?.mode !== 'e2b_private_browser' && access?.browser_document) {
        setDoc(access.browser_document);
        setGrantKey((k) => k + 1);
        autoStartedBuildRef.current = targetBuildId;
        return;
      }

      // Opening Browser Preview on a build with runnable files automatically starts it
      // (sync -> install -> start -> interactive browser) unless already running, failed,
      // cancelled, manually stopped, or served instantly by a verified starter document.
      const currentStage = res?.stage || 'awaiting_execution';
      const canAutoStart =
        Boolean(plan?.selected_id) &&
        !res?.running &&
        !res?.ready &&
        !IN_PROGRESS_STAGES.has(currentStage) &&
        currentStage !== 'failed' &&
        currentStage !== 'cancelled' &&
        userStoppedBuildRef.current !== targetBuildId &&
        autoStartedBuildRef.current !== targetBuildId;

      if (!canAutoStart || !active || startInFlightRef.current) return;
      autoStartedBuildRef.current = targetBuildId;
      void handleStart({ candidateId: plan.selected_id });
    });

    return () => { active = false; };
  }, [targetBuildId]);

  useEffect(() => {
    if (!targetBuildId || privateMode) return undefined;
    let active = true;
    const refreshPreviewAccess = () => {
      if (startInFlightRef.current) return;
      issueBuildPreviewAccessRemote(targetBuildId)
        .then((res) => {
          if (!active) return;
          setDoc(res?.browser_document || null);
          setGrantKey((k) => k + 1);
        })
        .catch((err) => {
          if (!active || startInFlightRef.current) return;
          setDoc(null);
          const msg = err?.response?.data?.detail || err.message;
          if (err?.response?.status !== 409 && err?.response?.status !== 503 && !String(msg).includes('Public previews are disabled')) {
            setError(msg);
          }
        });
    };
    const interval = window.setInterval(refreshPreviewAccess, 240000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [targetBuildId, privateMode]);

  // Live elapsed timer + real execution-stage polling while Start/Restart Preview is running
  useEffect(() => {
    if ((!busy && !pendingPrivate) || !targetBuildId) {
      setElapsedSec(0);
      return undefined;
    }
    const startedMs = Date.now();
    const timer = window.setInterval(() => {
      setElapsedSec(Math.round((Date.now() - startedMs) / 100) / 10);
    }, 200);
    let active = true;
    let fetching = false;
    const poll = window.setInterval(() => {
      if (fetching) return;
      fetching = true;
      fetchLivePreviewStatusRemote(targetBuildId)
        .then((liveSt) => {
          // While a new Start/Retry request is in flight, ignore a previous failed snapshot
          // from before this attempt began so the old red banner never flashes back.
          if (
            active &&
            liveSt?.stage &&
            !(busy && (liveSt.stage === 'awaiting_execution' || liveSt.stage === 'failed'))
          ) {
            wb.setRuntimeStatus(liveSt);
          } else if (active && !busy && liveSt?.stage === 'failed' && liveSt.error) {
            wb.setRuntimeStatus(liveSt);
            setError(liveSt.error);
          }
        })
        .catch(() => null)
        .finally(() => { fetching = false; });
    }, 650);
    return () => {
      active = false;
      window.clearInterval(timer);
      window.clearInterval(poll);
    };
  }, [busy, pendingPrivate, targetBuildId]);

  const handleSelectCandidate = async (candidateId) => {
    if (!targetBuildId || !candidateId) return;
    try {
      const updated = await selectWorkspacePlanRemote(
        targetBuildId,
        candidateId,
        workspacePlan?.revision_hash || null
      );
      setWorkspacePlan(updated);
      setError('');
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    }
  };

  const handleStart = async (opts = {}) => {
    if (!targetBuildId || busy || startInFlightRef.current) return null;
    userStoppedBuildRef.current = '';
    startInFlightRef.current = true;
    setBusy(true);
    setError('');
    wb.setRuntimeStatus({
      ...(status || {}),
      running: false,
      ready: false,
      build_id: targetBuildId,
      verified: false,
      failed_stage: null,
      checks: {},
      timings_ms: {},
      repairs_applied: [],
      stage: 'validating_workspace',
      stage_label: STAGE_LABELS.validating_workspace,
      error: null,
    });
    try {
      const res = await startLivePreviewRemote(targetBuildId, {
        candidateId: opts.candidateId || workspacePlan?.selected_id || null,
        preferPrivateBrowser: opts.preferPrivateBrowser ?? null,
        forceRestart: Boolean(opts.forceRestart),
        autoRepair: opts.autoRepair ?? true,
      });
      wb.setRuntimeStatus(res);
      if (res?.repairs_applied?.length > 0) {
        // Refresh the Explorer without switching builds or clobbering editor drafts.
        fetchAgentBuildById(targetBuildId)
          .then((record) => {
            if (useWorkbenchStore.getState().activeBuildId === targetBuildId) {
              useWorkbenchStore.setState({ buildFiles: record.files || [], buildFolders: record.folders || [] });
            }
          })
          .catch(() => null);
        fetchWorkspacePlanRemote(targetBuildId)
          .then((plan) => setWorkspacePlan(plan))
          .catch(() => null);
      }
      if (!res?.viewer_available && res?.mode !== 'e2b_private_browser') {
        const access = await issueBuildPreviewAccessRemote(targetBuildId).catch(() => null);
        if (access?.browser_document) setDoc(access.browser_document);
      }
      setShowDiagnostics(false);
      setReloadNonce((n) => n + 1);
      return res;
    } catch (err) {
      const msg = err?.response?.data?.detail || err.message;
      setError(msg);
      setShowDiagnostics(true);
      const failedStatus = await fetchLivePreviewStatusRemote(targetBuildId).catch(() => null);
      if (failedStatus) {
        wb.setRuntimeStatus(failedStatus);
      } else {
        wb.setRuntimeStatus({
          ...(status || {}),
          running: false,
          ready: false,
          stage: 'failed',
          stage_label: STAGE_LABELS.failed,
          error: msg,
        });
      }
      return null;
    } finally {
      setBusy(false);
      startInFlightRef.current = false;
    }
  };

  const handleStop = async () => {
    if (!targetBuildId || busy) return;
    userStoppedBuildRef.current = targetBuildId;
    setBusy(true);
    setError('');
    try {
      const res = await stopBuildProcessRemote(targetBuildId);
      wb.setRuntimeStatus(res);
      setActiveTarget(null);
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    } finally {
      setBusy(false);
    }
  };

  const navigateTo = async (rawValue, { pushHistory = true } = {}) => {
    if (!targetBuildId) return;
    setError('');
    let currentStatus = status;
    let resolved = resolveAddressInput(rawValue, targetBuildId, currentStatus);

    // If user typed a relative route while the preview server isn't started yet, auto-start it!
    if (resolved.needsPreviewStart && !isRunning && !doc && !busy) {
      const started = await handleStart();
      if (!started) return;
      currentStatus = started;
      resolved = resolveAddressInput(rawValue, targetBuildId, currentStatus);
    }

    setUrlInput(resolved.display);
    setActiveTarget(resolved);
    if (pushHistory) {
      setHistory((prev) => {
        const sliced = prev.slice(0, historyIdx + 1);
        if (sliced[sliced.length - 1] === resolved.display) return sliced;
        return [...sliced, resolved.display];
      });
      setHistoryIdx((prev) => prev + 1);
    }

    if (isPrivateBrowser && resolved.privatePath) {
      setPrivateNavCmd({ path: resolved.privatePath, nonce: Date.now() });
    } else {
      setReloadNonce((n) => n + 1);
    }
  };

  const handleAddressSubmit = (e) => {
    e.preventDefault();
    void navigateTo(urlInput, { pushHistory: true });
  };

  const handleBack = () => {
    if (historyIdx <= 0) return;
    const nextIdx = historyIdx - 1;
    setHistoryIdx(nextIdx);
    void navigateTo(history[nextIdx], { pushHistory: false });
  };

  const handleForward = () => {
    if (historyIdx >= history.length - 1) return;
    const nextIdx = historyIdx + 1;
    setHistoryIdx(nextIdx);
    void navigateTo(history[nextIdx], { pushHistory: false });
  };

  const vpWidth = VIEWPORTS.find((v) => v.id === viewport)?.width || '100%';

  const statusBadge = (() => {
    if (doc) return { tone: 'emerald', text: 'Starter Verified' };
    if (busy || pendingPrivate) return { tone: 'sky', text: `${stageLabel} · ${elapsedSec.toFixed(1)}s` };
    if (isFailed) return { tone: 'rose', text: 'Failed' };
    if (isReady) return { tone: 'emerald', text: 'Preview ready' };
    if (hasDirectPastedFrame) return { tone: 'sky', text: 'Custom URL' };
    if (workspacePlan?.selected) return { tone: 'slate', text: 'Configuration Validated' };
    return { tone: 'slate', text: 'Awaiting execution' };
  })();

  const badgeToneCls = {
    emerald: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30',
    sky: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
    rose: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
    slate: 'bg-[var(--bm-hover)] text-[var(--bm-text-secondary)] border-[var(--bm-border)]',
  }[statusBadge.tone];

  const iframeSrcWithBust = (() => {
    if (!effectiveIframeUrl) return '';
    if (activeTarget?.kind === 'external') return effectiveIframeUrl;
    const sep = effectiveIframeUrl.includes('?') ? '&' : '?';
    return `${effectiveIframeUrl}${sep}_t=${reloadNonce}`;
  })();

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[var(--bm-editor)] text-[13.5px]">
      {/* Browser Bar */}
      <div className="flex h-[44px] shrink-0 items-center justify-between gap-2 border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-3">
        <div className="flex items-center gap-1">
          {doc ? (
            <span className="inline-flex items-center gap-1.5 rounded-[7px] bg-emerald-500/15 px-2.5 py-1 text-[12px] font-medium text-emerald-400">
              <ShieldCheck className="h-3.5 w-3.5" />
              Isolated starter
            </span>
          ) : !isRunning ? (
            <button
              type="button"
              disabled={!targetBuildId || busy}
              onClick={() => handleStart()}
              className="inline-flex items-center gap-1.5 rounded-[7px] bg-emerald-600 px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-emerald-500 disabled:opacity-40"
            >
              {busy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              {busy ? 'Starting…' : 'Start Preview'}
            </button>
          ) : (
            <>
              <button
                type="button"
                disabled={busy}
                onClick={handleStop}
                className="inline-flex items-center gap-1.5 rounded-[7px] bg-rose-600 px-2.5 py-1.5 text-[12px] font-medium text-white hover:bg-rose-500 disabled:opacity-40"
              >
                <Square className="h-3.5 w-3.5" />
                Stop
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => handleStart({ forceRestart: true })}
                title="Restart Preview"
                className="rounded-[6px] p-1.5 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)] disabled:opacity-40"
              >
                <RotateCcw className="h-4 w-4" />
              </button>
            </>
          )}
          <button
            type="button"
            disabled={historyIdx <= 0}
            onClick={handleBack}
            title="Back"
            className="rounded-[6px] p-1.5 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)] disabled:opacity-35"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            disabled={historyIdx >= history.length - 1}
            onClick={handleForward}
            title="Forward"
            className="rounded-[6px] p-1.5 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)] disabled:opacity-35"
          >
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            disabled={!isRunning && !doc && !hasDirectPastedFrame}
            onClick={() => setReloadNonce((n) => n + 1)}
            title="Reload preview"
            className="rounded-[6px] p-1.5 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)] disabled:opacity-35"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>

        {/* Editable Paste-and-Run Address Bar + Strict Status Pill */}
        <form
          onSubmit={handleAddressSubmit}
          className="flex min-w-0 flex-1 items-center gap-1.5 rounded-[8px] border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-2.5 py-1 font-mono text-[12px] text-[var(--bm-text-bright)] focus-within:border-[var(--bm-accent)]"
        >
          <Globe className="h-3.5 w-3.5 shrink-0 text-[var(--bm-text-muted)]" />
          <input
            type="text"
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            placeholder="Paste URL (e.g. http://localhost:3000/api/emails) or route (/settings) and press Enter"
            aria-label="Preview URL or route"
            className="min-w-0 flex-1 bg-transparent text-[12px] text-[var(--bm-text-bright)] placeholder:text-[var(--bm-text-muted)] outline-none"
          />
          <button
            type="submit"
            disabled={!targetBuildId || busy}
            title="Go / Run URL"
            className="inline-flex shrink-0 items-center gap-1 rounded bg-[var(--bm-hover)] px-1.5 py-0.5 font-sans text-[11px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-accent)] hover:text-white disabled:opacity-40"
          >
            <span>Go</span>
            <CornerDownLeft className="h-3 w-3" />
          </button>
          <button
            type="button"
            onClick={() => setShowDiagnostics((v) => !v)}
            title="Toggle readiness checks & diagnostics"
            className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 font-sans text-[11px] font-medium ${badgeToneCls}`}
          >
            {busy && <Loader2 className="h-3 w-3 animate-spin" />}
            {!busy && isReady && <CheckCircle2 className="h-3 w-3" />}
            {!busy && isFailed && <XCircle className="h-3 w-3" />}
            <span>{statusBadge.text}</span>
            {checks && (showDiagnostics ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />)}
          </button>
        </form>

        {/* Viewport Toggles + New Preview Tab + External */}
        <div className="flex items-center gap-1">
          {VIEWPORTS.map(({ id, icon: Icon, label }) => (
            <button
              key={id}
              type="button"
              onClick={() => setViewport(id)}
              title={label}
              className={`rounded-[6px] p-1.5 transition-colors ${
                viewport === id
                  ? 'bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
                  : 'text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]'
              }`}
            >
              <Icon className="h-4 w-4" />
            </button>
          ))}
          {targetBuildId && (
            <button
              type="button"
              onClick={() => wb.openPreview(targetBuildId, { createNew: true, initialUrl: '/' })}
              title="Open another live preview tab"
              className="inline-flex items-center gap-1 rounded-[6px] border border-[var(--bm-border)] px-2 py-1 text-[11.5px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              <Plus className="h-3.5 w-3.5" />
              <span className="hidden xl:inline">New Preview</span>
            </button>
          )}
          {(isRunning || hasDirectPastedFrame) && !isPrivateBrowser && (
            <a
              href={effectiveIframeUrl}
              target="_blank"
              rel="noreferrer"
              title="Open in new browser tab"
              className="rounded-[6px] p-1.5 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              <ExternalLink className="h-4 w-4" />
            </a>
          )}
        </div>
      </div>

      {/* Quick Service Bar when Full-Stack Services are Running (Frontend + Backend API) */}
      {isRunning && !isPrivateBrowser && status?.frontend_port && status?.backend_port && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--bm-border)] bg-[var(--bm-sidebar)] px-3.5 py-1 text-[11.5px]">
          <div className="flex items-center gap-2">
            <span className="text-[var(--bm-text-muted)]">Running services:</span>
            <button
              type="button"
              onClick={() => void navigateTo('/')}
              className="rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[11px] text-emerald-300 hover:bg-emerald-500/20"
            >
              Frontend :{status.frontend_port}
            </button>
            <button
              type="button"
              onClick={() =>
                void navigateTo(`http://localhost:${status.backend_port}${status.backend_health_path || '/api/health'}`)
              }
              className="rounded border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[11px] text-sky-300 hover:bg-sky-500/20"
            >
              Backend :{status.backend_port} ({status.backend_health_path || '/api'})
            </button>
            <button
              type="button"
              onClick={() =>
                wb.openPreview(targetBuildId, {
                  createNew: true,
                  title: `API Preview :${status.backend_port}`,
                  initialUrl: `http://localhost:${status.backend_port}${status.backend_health_path || '/api/health'}`,
                })
              }
              className="rounded border border-[var(--bm-border)] px-2 py-0.5 text-[11px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              + Open API in 2nd Preview
            </button>
          </div>
          {status?.mode && (
            <span className="font-mono text-[11px] text-[var(--bm-text-muted)]">
              {status.mode === 'e2b_proxy' ? 'E2B Isolated Runtime' : status.mode}
            </span>
          )}
        </div>
      )}

      {/* Workspace Target Selector when multiple viable apps/roots exist */}
      {workspacePlan?.candidates?.length > 1 && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--bm-border)] bg-[var(--bm-sidebar)] px-3.5 py-2 text-[12px]">
          <div className="flex items-center gap-2 text-amber-300">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span>Preview target (automatically selected, change if needed)</span>
          </div>
          <select
            value={workspacePlan.selected_id || ''}
            onChange={(e) => handleSelectCandidate(e.target.value)}
            className="rounded-md border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-2.5 py-1 text-[12px] text-[var(--bm-text-bright)] outline-none"
          >
            {workspacePlan.candidates.map((c) => (
              <option key={c.id} value={c.id}>
                {c.label}
              </option>
            ))}
          </select>
        </div>
      )}

      {/* Deterministic Repair Notice */}
      {repairsApplied.length > 0 && (
        <div className="flex items-center gap-2 border-b border-emerald-500/25 bg-emerald-500/8 px-3.5 py-1.5 text-[12px] text-emerald-300">
          <Wrench className="h-3.5 w-3.5 shrink-0" />
          <span className="truncate">Auto-repaired workspace: {repairsApplied.join(' · ')}</span>
        </div>
      )}

      {/* Actionable Failure Banner */}
      {!busy && error && (
        <div className="flex items-start justify-between gap-3 border-b border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-[12.5px] text-rose-300">
          <div className="min-w-0 flex-1 break-words">
            {status?.failed_stage && (
              <span className="mr-1.5 rounded bg-rose-500/20 px-1.5 py-0.5 font-mono text-[11px] text-rose-200">
                {STAGE_LABELS[status.failed_stage] || status.failed_stage}
              </span>
            )}
            {error}
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={() => handleStart({ forceRestart: true, autoRepair: true })}
            className="shrink-0 rounded-md bg-rose-500/20 px-2.5 py-1 text-[11.5px] font-medium text-rose-100 hover:bg-rose-500/30"
          >
            {status?.error_class === 'application' ? 'Auto-Fix & Retry' : 'Retry'}
          </button>
        </div>
      )}

      {/* Collapsible 10-Stage Readiness Diagnostics Panel */}
      {showDiagnostics && checks && (
        <div className="border-b border-[var(--bm-border)] bg-[var(--bm-sidebar)] px-4 py-2.5 text-[12px]">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-[var(--bm-text-muted)]">
            <span>
              Mode: <strong className="text-[var(--bm-text-secondary)]">{status?.mode || 'none'}</strong>
              {status?.sandbox_id ? ` · Sandbox: ${status.sandbox_id}` : ''}
              {status?.frontend_port ? ` · FE:${status.frontend_port}` : ''}
              {status?.backend_port ? ` · BE:${status.backend_port} (${status.backend_ownership})` : ''}
            </span>
            {status?.timings_ms?.total_start_ms != null && (
              <span className="font-mono">{Math.round(status.timings_ms.total_start_ms)} ms total</span>
            )}
          </div>
          <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-5">
            {CHECK_LABELS.map(([key, label]) => {
              const c = checks[key] || { status: 'pending' };
              const color =
                c.status === 'passed'
                  ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
                  : c.status === 'failed'
                    ? 'border-rose-500/40 bg-rose-500/15 text-rose-300'
                    : c.status === 'skipped'
                      ? 'border-[var(--bm-border)] bg-[var(--bm-editor)] text-[var(--bm-text-muted)]'
                      : 'border-[var(--bm-border)] bg-[var(--bm-editor)] text-[var(--bm-text-secondary)]';
              return (
                <div
                  key={key}
                  title={c.detail || c.status}
                  className={`rounded-md border px-2 py-1 ${color}`}
                >
                  <div className="flex items-center justify-between gap-1 font-medium text-[11px]">
                    <span className="truncate">{label}</span>
                    <span className="font-mono text-[10px] uppercase">{c.status}</span>
                  </div>
                  {c.detail && (
                    <div className="mt-0.5 truncate font-mono text-[10px] opacity-80">{c.detail}</div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Frame, Private Browser, Active Progress, or Honest Stopped State */}
      <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-[var(--bm-bg)] p-3">
        {doc ? (
          <iframe
            key={grantKey}
            sandbox="allow-scripts allow-forms"
            referrerPolicy="no-referrer"
            srcDoc={doc}
            title="Isolated starter preview"
            style={{ width: vpWidth }}
            className="h-full rounded-lg border border-[var(--bm-border)] bg-white"
          />
        ) : busy || pendingPrivate ? (
          <div className="max-w-md rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-6 text-center space-y-3">
            <Loader2 className="mx-auto h-7 w-7 animate-spin text-[var(--bm-accent)]" />
            <div className="text-[15px] font-semibold text-[var(--bm-text-bright)]">
              {stageLabel}
            </div>
            <p className="text-[12.5px] text-[var(--bm-text-muted)]">
              Synchronizing workspace, verifying dependencies, starting services, and running live health checks… ({elapsedSec.toFixed(1)}s)
            </p>
            {workspacePlan?.selected && (
              <div className="font-mono text-[11.5px] text-[var(--bm-text-secondary)]">
                Target: {workspacePlan.selected.description}
              </div>
            )}
          </div>
        ) : isPrivateBrowser ? (
          <div style={{ width: vpWidth }} className="h-full">
            <PrivateBrowser
              key={`${targetBuildId}-${status.started_at}`}
              buildId={targetBuildId}
              viewport={viewport}
              reloadNonce={reloadNonce}
              navigateCommand={privateNavCmd}
            />
          </div>
        ) : (isRunning && !privateMode) || hasDirectPastedFrame ? (
          <iframe
            key={`${targetBuildId}-${iframeSrcWithBust}`}
            src={iframeSrcWithBust}
            title="Live Workspace Preview"
            style={{ width: vpWidth }}
            className="h-full rounded-lg border border-[var(--bm-border)] bg-white shadow-sm"
          />
        ) : (
          <div className="max-w-md rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-6 text-center space-y-2.5">
            <div className="text-[15px] font-semibold text-[var(--bm-text-bright)]">
              {isFailed ? 'Preview Verification Failed' : 'Live Preview Server Not Running'}
            </div>
            <p className="text-[13px] text-[var(--bm-text-muted)]">
              {isFailed
                ? 'Inspect the failed stage above or open diagnostics to review server logs. Your workspace files remain safely preserved.'
                : 'Start the isolated runtime server or paste a sandbox server URL (e.g. http://localhost:3000/api/emails) in the address bar above.'}
            </p>
            {workspacePlan?.selected && (
              <div className="pt-1 font-mono text-[11.5px] text-[var(--bm-text-secondary)]">
                Configuration Validated: {workspacePlan.selected.description}
              </div>
            )}
            {workspacePlan?.selected?.warnings?.length > 0 && (
              <div className="rounded-lg border border-amber-500/25 bg-amber-500/8 px-3 py-2 text-left text-[11.5px] text-amber-200">
                {workspacePlan.selected.warnings[0]}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
