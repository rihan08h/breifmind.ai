import { useCallback, useEffect, useState } from 'react';
import { GitCompare, RefreshCw, RotateCcw, Save } from 'lucide-react';
import {
  createBuildSnapshotRemote,
  fetchBuildChangesRemote,
  revertBuildFileRemote,
} from '../../services/api';

export default function ChangesPanel({ buildId, onAfterRevert, onOpenDiff }) {
  const [data, setData] = useState(null);
  const [selectedPath, setSelectedPath] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadChanges = useCallback(async () => {
    if (!buildId) return;
    setBusy(true);
    setError('');
    try {
      const res = await fetchBuildChangesRemote(buildId);
      setData(res);
      if (res.changes?.length > 0 && !selectedPath) {
        setSelectedPath(res.changes[0].path);
      }
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    } finally {
      setBusy(false);
    }
  }, [buildId, selectedPath]);

  useEffect(() => {
    loadChanges();
  }, [loadChanges]);

  const handleCheckpoint = async () => {
    if (!buildId) return;
    setBusy(true);
    try {
      await createBuildSnapshotRemote(buildId, 'manual-checkpoint');
      await loadChanges();
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleRevert = async (path) => {
    if (!buildId) return;
    setBusy(true);
    try {
      await revertBuildFileRemote(buildId, path);
      await loadChanges();
      onAfterRevert?.();
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    } finally {
      setBusy(false);
    }
  };

  const activeChange = (data?.changes || []).find((c) => c.path === selectedPath);

  return (
    <div className="flex min-h-0 flex-1 flex-col text-xs">
      <div className="flex items-center justify-between border-b border-[var(--bm-border)] px-3 py-2">
        <span className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-[var(--bm-text-secondary)]">
          <GitCompare className="h-3.5 w-3.5 text-[var(--bm-accent)]" />
          Changes ({data?.total_changes ?? 0})
        </span>
        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={busy || !buildId}
            onClick={handleCheckpoint}
            title="Save checkpoint snapshot"
            className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text)]"
          >
            <Save className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            disabled={busy || !buildId}
            onClick={loadChanges}
            title="Refresh diffs"
            className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text)]"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <p className="border-b border-rose-500/30 bg-rose-500/10 px-2.5 py-1.5 text-[11px] text-rose-400">
          {error}
        </p>
      )}

      <div className="max-h-40 overflow-y-auto border-b border-[var(--bm-border)] p-1.5 space-y-0.5">
        {(data?.changes || []).length === 0 ? (
          <p className="px-2 py-2 text-[11px] text-[var(--bm-text-muted)]">
            {data?.baseline_snapshot_id
              ? 'Working tree matches latest checkpoint.'
              : 'No checkpoint saved yet. Click Save icon to create baseline.'}
          </p>
        ) : (
          data.changes.map((c) => (
            <div
              key={c.path}
              onClick={() => {
                setSelectedPath(c.path);
                onOpenDiff?.(c.path, c.diff || '', c.status);
              }}
              className={`group flex cursor-pointer items-center justify-between rounded px-2 py-1 font-mono text-[11px] ${
                selectedPath === c.path
                  ? 'bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
                  : 'text-[var(--bm-text)] hover:bg-[var(--bm-hover)]'
              }`}
            >
              <span className="truncate">{c.path}</span>
              <div className="flex items-center gap-1">
                <span
                  className={`text-[10px] font-bold uppercase ${
                    c.status === 'added'
                      ? 'text-emerald-400'
                      : c.status === 'deleted'
                        ? 'text-rose-400'
                        : 'text-amber-400'
                  }`}
                >
                  {c.status[0]}
                </span>
                {data?.baseline_snapshot_id && (
                  <button
                    type="button"
                    title="Revert file to baseline checkpoint"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleRevert(c.path);
                    }}
                    className="hidden rounded p-0.5 text-[var(--bm-text-muted)] hover:text-[var(--bm-text)] group-hover:inline-block"
                  >
                    <RotateCcw className="h-3 w-3" />
                  </button>
                )}
              </div>
            </div>
          ))
        )}
      </div>

      {activeChange && (
        <pre className="min-h-0 flex-1 overflow-auto bg-[var(--bm-editor)] p-2.5 font-mono text-[10.5px] leading-relaxed text-[var(--bm-text-secondary)]">
          {activeChange.diff || '(empty diff)'}
        </pre>
      )}
    </div>
  );
}
