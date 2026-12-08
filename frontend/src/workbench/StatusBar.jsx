import { Cpu, GitBranch, Radio } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

export default function StatusBar() {
  const projects = useAppStore((s) => s.projects);
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const backendStatus = useAppStore((s) => s.backendStatus);
  const capabilities = useAppStore((s) => s.capabilities);

  const wb = useWorkbenchStore();
  const activeProject = projects.find((p) => p.id === activeProjectId) || null;
  const activeTab = wb.openTabs.find((t) => t.id === wb.activeTabId) || null;
  const dirtyCount = Object.values(wb.unsavedBuffers).filter(
    (b) => b.draft !== b.original
  ).length;
  const isoMode = capabilities?.runtime_isolation?.mode || 'sandbox';

  return (
    <footer className="flex h-[22px] shrink-0 select-none items-center justify-between border-t border-[var(--bm-border)] bg-[var(--bm-titlebar)] text-[11px] text-[var(--bm-text-secondary)]">
      <div className="flex h-full min-w-0 items-center">
        <div
          className="flex h-full items-center gap-1.5 bg-[var(--bm-accent)] px-2.5 font-medium text-white"
          title={`Backend API: ${backendStatus}`}
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              backendStatus === 'online'
                ? 'bg-emerald-300'
                : backendStatus === 'offline'
                  ? 'bg-rose-300'
                  : 'bg-amber-200'
            }`}
          />
          <span>BriefMind</span>
        </div>

        {activeProject && (
          <div className="flex h-full items-center gap-1 px-2 text-[var(--bm-text)]">
            <GitBranch className="h-3 w-3 text-[var(--bm-text-muted)]" />
            <span className="max-w-[180px] truncate">{activeProject.title}</span>
          </div>
        )}

        {dirtyCount > 0 && (
          <span className="px-2 text-amber-400">{dirtyCount} unsaved</span>
        )}
      </div>

      <div className="flex h-full items-center">
        {activeTab?.type === 'file' && (
          <span className="hidden px-2 font-mono text-[10.5px] sm:inline">UTF-8</span>
        )}

        <button
          type="button"
          onClick={() => wb.openSettings()}
          className="hidden h-full items-center gap-1 px-2 hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)] sm:flex"
          title="Settings"
        >
          <Cpu className="h-3 w-3" />
          <span className="font-mono text-[10.5px]">
            {capabilities?.ai?.active_model || 'unconfigured'}
          </span>
        </button>

        <button
          type="button"
          onClick={() => wb.openPreview(wb.activeBuildId)}
          className="flex h-full items-center gap-1 px-2.5 hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          title="Preview Runtime"
        >
          <Radio
            className={`h-3 w-3 ${
              wb.runtimeStatus?.running ? 'text-emerald-400' : 'text-[var(--bm-text-muted)]'
            }`}
          />
          <span className="font-mono text-[10.5px]">
            {wb.runtimeStatus?.running ? `:${wb.runtimeStatus.port}` : isoMode}
          </span>
        </button>
      </div>
    </footer>
  );
}
