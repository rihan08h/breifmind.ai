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

  const status = wb.runtimeStatus;
  const isRunning = Boolean(status?.running);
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
        .then(() => {
          if (active) setError('');
        })
        .catch((err) => {
          if (active) setError(err?.response?.data?.detail || err.message);
        });
    };
    refreshPreviewAccess();
    const interval = window.setInterval(refreshPreviewAccess, 240000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [targetBuildId]);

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
    <div className="flex h-full flex-col overflow-hidden bg-[var(--bm-editor)] text-[12px]">
      {/* Browser Bar */}
      <div className="flex h-9 shrink-0 items-center justify-between gap-2 border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-2.5">
        <div className="flex items-center gap-1.5">
          {!isRunning ? (
            <button
              type="button"
              disabled={!targetBuildId || busy}
              onClick={handleStart}
              className="inline-flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-emerald-500 disabled:opacity-40"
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
              className="inline-flex items-center gap-1 rounded bg-rose-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-rose-500 disabled:opacity-40"
            >
              <Square className="h-3 w-3" />
              Stop
            </button>
          )}
          <button
            type="button"
            disabled={!isRunning}
            onClick={() => setReloadNonce((n) => n + 1)}
            title="Reload preview"
            className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text)] disabled:opacity-40"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>

        {/* Address Bar */}
        <div className="flex min-w-0 flex-1 items-center gap-1.5 rounded border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2.5 py-1 font-mono text-[11px] text-[var(--bm-text-secondary)]">
          <Globe className="h-3.5 w-3.5 shrink-0 text-[var(--bm-text-muted)]" />
          <span className="truncate">
            {isRunning ? previewUrl : 'Runtime stopped — no active preview server'}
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
              className={`rounded p-1 ${
                viewport === id
                  ? 'bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
                  : 'text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]'
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
            </button>
          ))}
          {isRunning && (
            <a
              href={previewUrl}
              target="_blank"
              rel="noreferrer"
              title="Open in new tab"
              className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text)]"
            >
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
          )}
        </div>
      </div>

      {error && (
        <div className="border-b border-rose-500/30 bg-rose-500/10 px-3 py-2 text-[11.5px] text-rose-300">
          {error}
        </div>
      )}

      {/* Frame or Honest Stopped State */}
      <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-[var(--bm-bg)] p-2">
        {isRunning ? (
          <iframe
            key={`${targetBuildId}-${reloadNonce}`}
            src={`${previewUrl}?t=${reloadNonce}`}
            title="Live Workspace Preview"
            style={{ width: vpWidth }}
            className="h-full rounded border border-[var(--bm-border)] bg-white"
          />
        ) : (
          <div className="max-w-md rounded border border-[var(--bm-border)] bg-[var(--bm-panel)] p-5 text-center space-y-2">
            <div className="font-medium text-[var(--bm-text)]">
              Live Preview Server Not Running
            </div>
            <p className="text-[11.5px] text-[var(--bm-text-secondary)]">
              Start the isolated runtime server to inspect the real running application. BriefMind
              never displays static mock previews in place of a live process.
            </p>
            {status?.error && (
              <p className="font-mono text-[11px] text-amber-400">{status.error}</p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
