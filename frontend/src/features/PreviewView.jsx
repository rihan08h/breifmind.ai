import { useEffect, useState } from 'react';
import {
  ExternalLink,
  Globe,
  Loader2,
  Monitor,
  Play,
  RefreshCw,
  Smartphone,
  Square,
  Tablet,
} from 'lucide-react';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import {
  fetchBuildProcessStatusRemote,
  getBuildPreviewUrl,
  issueBuildPreviewAccessRemote,
  startBuildProcessRemote,
  stopBuildProcessRemote,
} from '../services/api';

const VIEWPORTS = [
  { id: 'desktop', width: '100%', icon: Monitor, label: 'Desktop' },
  { id: 'tablet', width: '768px', icon: Tablet, label: 'Tablet' },
  { id: 'mobile', width: '390px', icon: Smartphone, label: 'Mobile' },
];

export default function PreviewView({ buildId }) {
  const wb = useWorkbenchStore();
  const targetBuildId = buildId || wb.activeBuildId;
  const [viewport, setViewport] = useState('desktop');
  const [reloadNonce, setReloadNonce] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const [grant, setGrant] = useState(null);
  const grantKey = targetBuildId + ':' + reloadNonce;
  const doc = grant?.key === grantKey ? grant.doc : null;
  const status = wb.runtimeStatus;
  const isRunning = !doc && Boolean(status?.running && (!status.build_id || status.build_id === targetBuildId));
  const previewUrl = targetBuildId ? getBuildPreviewUrl(targetBuildId) : '';

  useEffect(() => {
    if (!targetBuildId) return;
    fetchBuildProcessStatusRemote(targetBuildId)
      .then((res) => wb.setRuntimeStatus(res))
      .catch((err) => setError(err?.response?.data?.detail || err.message));
  }, [targetBuildId]);

  useEffect(() => {
    if (!targetBuildId) return undefined;
    let active = true;
    const refreshPreviewAccess = () => {
      issueBuildPreviewAccessRemote(targetBuildId)
        .then((access) => {
          if (!active) return;
          setGrant({ key: grantKey, doc: access?.browser_document });
          setError('');
        })
        .catch((err) => {
          if (!active) return;
          setGrant(null);
          setError(err?.response?.data?.detail || err.message);
        });
    };
    refreshPreviewAccess();
    const interval = window.setInterval(refreshPreviewAccess, 240000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [targetBuildId, grantKey]);

  const handleStart = async () => {
    if (!targetBuildId || busy) return;
    setBusy(true);
    setError('');
    try {
      const res = await startBuildProcessRemote(targetBuildId);
      wb.setRuntimeStatus(res);
      await issueBuildPreviewAccessRemote(targetBuildId);
      setReloadNonce((n) => n + 1);
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleStop = async () => {
    if (!targetBuildId || busy) return;
    setBusy(true);
    setError('');
    try {
      const res = await stopBuildProcessRemote(targetBuildId);
      wb.setRuntimeStatus(res);
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    } finally {
      setBusy(false);
    }
  };

  const vpWidth = VIEWPORTS.find((v) => v.id === viewport)?.width || '100%';

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[var(--bm-editor)] text-[13.5px]">
      {/* Browser Bar */}
      <div className="flex h-[44px] shrink-0 items-center justify-between gap-2.5 border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-3">
        <div className="flex items-center gap-1.5">
          {doc ? <span>Browser preview</span> : !isRunning ? (
            <button
              type="button"
              disabled={!targetBuildId || busy}
              onClick={handleStart}
              className="inline-flex items-center gap-1.5 rounded-[7px] bg-emerald-600 px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-emerald-500 disabled:opacity-40"
            >
              {busy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              Start Preview
            </button>
          ) : (
            <button
              type="button"
              disabled={busy}
              onClick={handleStop}
              className="inline-flex items-center gap-1.5 rounded-[7px] bg-rose-600 px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-rose-500 disabled:opacity-40"
            >
              <Square className="h-3.5 w-3.5" />
              Stop
            </button>
          )}
          <button
            type="button"
            disabled={!isRunning && !doc}
            onClick={() => setReloadNonce((n) => n + 1)}
            title="Reload preview"
            className="rounded-[6px] p-1.5 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)] disabled:opacity-40"
          >
            <RefreshCw className="h-4 w-4" />
          </button>
        </div>

        {/* Address Bar */}
        <div className="flex min-w-0 flex-1 items-center gap-2 rounded-[8px] border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-3 py-1.5 font-mono text-[12.5px] text-[var(--bm-text-secondary)]">
          <Globe className="h-4 w-4 shrink-0 text-[var(--bm-text-muted)]" />
          <span className="truncate">
            {doc ? 'Isolated starter · temporary data' : isRunning ? previewUrl : 'Runtime stopped — no active preview server'}
          </span>
        </div>

        {/* Viewport Toggles + External */}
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
          {isRunning && (
            <a
              href={previewUrl}
              target="_blank"
              rel="noreferrer"
              title="Open in new tab"
              className="rounded-[6px] p-1.5 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              <ExternalLink className="h-4 w-4" />
            </a>
          )}
        </div>
      </div>

      {error && (
        <div className="border-b border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-[13px] text-rose-300">
          {error}
        </div>
      )}

      {/* Frame or Honest Stopped State */}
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
        ) : isRunning ? (
          <iframe
            key={`${targetBuildId}-${reloadNonce}`}
            src={`${previewUrl}?t=${reloadNonce}`}
            title="Live Workspace Preview"
            style={{ width: vpWidth }}
            className="h-full rounded-lg border border-[var(--bm-border)] bg-white shadow-sm"
          />
        ) : (
          <div className="max-w-md rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-6 text-center space-y-2.5">
            <div className="text-[15.5px] font-semibold text-[var(--bm-text-bright)]">
              Live Preview Server Not Running
            </div>
            <p className="text-[13.5px] leading-relaxed text-[var(--bm-text-secondary)]">
              Start the isolated runtime server to inspect the real running application. BriefMind
              never displays static mock previews in place of a live process.
            </p>
            {status?.error && (
              <p className="font-mono text-[12.5px] text-amber-400">{status.error}</p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
