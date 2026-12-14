import { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Link2,
  Loader2,
  RefreshCw,
  Sparkles,
  Terminal,
  Trash2,
  X,
} from 'lucide-react';
import {
  cleanupUserTerminalSessionsRemote,
  deleteUserTerminalSessionRemote,
  listAllUserTerminalSessionsRemote,
} from '../services/api';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

const STATUS_STYLES = {
  active: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  detached: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  idle: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
  reconnecting: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  expired: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  stopped: 'bg-[var(--bm-hover)] text-[var(--bm-text-muted)] border-[var(--bm-border)]',
  failed: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
};

function formatAge(seconds) {
  const s = Number(seconds || 0);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

export default function ManageTerminalsModal({ onClose, onReconnectSession = null }) {
  const projects = useAppStore((s) => s.projects);
  const builds = useWorkbenchStore((s) => s.builds);

  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState('');
  const [error, setError] = useState('');
  const [summary, setSummary] = useState({
    sessions: [],
    active_count: 0,
    attached_count: 0,
    detached_count: 0,
    idle_count: 0,
    max_sessions: 6,
    max_build_sessions: 4,
  });

  const refresh = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await listAllUserTerminalSessionsRemote();
      setSummary(data);
    } catch (err) {
      setError(err?.response?.data?.detail || err.message || 'Unable to load terminal sessions.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const handleKill = async (sessionId) => {
    setBusyAction(`kill:${sessionId}`);
    setError('');
    try {
      const data = await deleteUserTerminalSessionRemote(sessionId);
      setSummary((prev) => ({ ...prev, ...data }));
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    } finally {
      setBusyAction('');
    }
  };

  const handleCleanup = async (closeDetached) => {
    setBusyAction(closeDetached ? 'cleanup-detached' : 'cleanup-expired');
    setError('');
    try {
      const data = await cleanupUserTerminalSessionsRemote(closeDetached);
      setSummary((prev) => ({ ...prev, ...data }));
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    } finally {
      setBusyAction('');
    }
  };

  const labelForBuild = (buildId) => {
    const build = builds.find((b) => b.id === buildId);
    if (build?.linked_project_id) {
      const proj = projects.find((p) => p.id === build.linked_project_id);
      if (proj) return proj.title;
    }
    return build?.title || buildId;
  };

  const atLimit = summary.active_count >= (summary.max_sessions || 6);

  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="flex max-h-[82vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] text-[13.5px] text-[var(--bm-text)] shadow-2xl"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[var(--bm-border)] px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <Terminal className="h-4 w-4 text-[var(--bm-accent)]" />
            <span className="text-[15px] font-semibold text-[var(--bm-text-bright)]">
              Manage Terminal Sessions
            </span>
            <span
              className={`rounded-full border px-2.5 py-0.5 font-mono text-[11.5px] font-semibold ${
                atLimit
                  ? 'border-rose-500/40 bg-rose-500/15 text-rose-300'
                  : 'border-[var(--bm-border-strong)] bg-[var(--bm-panel)] text-[var(--bm-text-secondary)]'
              }`}
            >
              {summary.active_count} / {summary.max_sessions} active
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={loading}
              onClick={refresh}
              title="Refresh sessions"
              className="rounded-lg p-1.5 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Summary & Cleanup Actions */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-5 py-2.5 text-[12.5px]">
          <div className="flex flex-wrap items-center gap-3 text-[var(--bm-text-secondary)]">
            <span>Attached: <strong className="text-[var(--bm-text-bright)]">{summary.attached_count}</strong></span>
            <span>Detached: <strong className="text-amber-300">{summary.detached_count}</strong></span>
            <span>Idle: <strong className="text-sky-300">{summary.idle_count}</strong></span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={Boolean(busyAction)}
              onClick={() => handleCleanup(false)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-2.5 py-1 text-[12px] font-medium text-[var(--bm-text-bright)] hover:bg-[var(--bm-hover)] disabled:opacity-40"
            >
              {busyAction === 'cleanup-expired' ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5 text-[var(--bm-accent)]" />
              )}
              Clean Expired
            </button>
            {summary.detached_count > 0 && (
              <button
                type="button"
                disabled={Boolean(busyAction)}
                onClick={() => handleCleanup(true)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[12px] font-medium text-amber-300 hover:bg-amber-500/20 disabled:opacity-40"
              >
                {busyAction === 'cleanup-detached' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Trash2 className="h-3.5 w-3.5" />
                )}
                Close Unused Detached ({summary.detached_count})
              </button>
            )}
          </div>
        </div>

        {/* Error Banner */}
        {error && (
          <div className="mx-5 mt-3 flex items-center gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-[12.5px] text-rose-300">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {/* Session List */}
        <div className="min-h-0 flex-1 overflow-y-auto p-5 space-y-2.5">
          {loading ? (
            <div className="flex items-center justify-center py-10 text-[var(--bm-text-muted)]">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              Loading active terminal sessions...
            </div>
          ) : summary.sessions.length === 0 ? (
            <div className="rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-6 text-center text-[var(--bm-text-muted)]">
              No active terminal sessions are currently allocated to your account.
            </div>
          ) : (
            summary.sessions.map((sess) => {
              const badgeStyle = STATUS_STYLES[sess.status] || STATUS_STYLES.stopped;
              const killing = busyAction === `kill:${sess.session_id}`;
              return (
                <div
                  key={sess.session_id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] px-4 py-3"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate font-semibold text-[var(--bm-text-bright)]">
                        {labelForBuild(sess.build_id)}
                      </span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold uppercase ${badgeStyle}`}
                      >
                        {sess.status}
                      </span>
                      {sess.preview_active && (
                        <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                          Preview Active (preserved)
                        </span>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-3 font-mono text-[11.5px] text-[var(--bm-text-muted)]">
                      <span>{sess.session_id}</span>
                      <span>runtime: {sess.runtime_kind}</span>
                      {sess.pid && <span>PID {sess.pid}</span>}
                      {sess.detached_seconds > 0 && (
                        <span>detached {formatAge(sess.detached_seconds)}</span>
                      )}
                      {sess.idle_seconds > 0 && (
                        <span>idle {formatAge(sess.idle_seconds)}</span>
                      )}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {onReconnectSession && (
                      <button
                        type="button"
                        onClick={() => {
                          onReconnectSession(sess);
                          onClose();
                        }}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--bm-text-bright)] hover:border-[var(--bm-accent)] hover:text-[var(--bm-accent)]"
                        title="Reconnect to this existing session without allocating a new slot"
                      >
                        <Link2 className="h-3.5 w-3.5" />
                        Reconnect
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={killing}
                      onClick={() => handleKill(sess.session_id)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-2.5 py-1.5 text-[12px] font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-40"
                    >
                      {killing ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Trash2 className="h-3.5 w-3.5" />
                      )}
                      Close
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Footer note */}
        <div className="border-t border-[var(--bm-border)] bg-[var(--bm-panel)] px-5 py-2.5 text-[12px] text-[var(--bm-text-muted)]">
          Closing a terminal session terminates only that shell and releases its slot. Active Live Previews remain unaffected.
        </div>
      </div>
    </div>
  );
}
