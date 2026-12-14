import { Cpu, GitBranch, Radio } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

function formatRuntimeStatusLabel(runtimeStatus, runtimeIsolation) {
  const providerFallback = (() => {
    if (!runtimeIsolation) return 'Not initialized';
    if (runtimeIsolation.provider_label) return runtimeIsolation.provider_label;
    switch (runtimeIsolation.mode) {
      case 'e2b_sandbox':
        return 'E2B Sandbox';
      case 'docker_sandbox':
        return 'Docker Sandbox';
      case 'local_dev_opt_in':
        return 'Local Dev';
      case 'disabled':
        return 'Unavailable';
      default:
        return runtimeIsolation.terminal_available ? 'Sandbox' : 'Unavailable';
    }
  })();

  if (!runtimeStatus) return providerFallback;

  const activeProvider =
    runtimeStatus.runtime_label ||
    (runtimeStatus.mode === 'e2b_proxy' || runtimeStatus.mode === 'e2b_private_browser'
      ? 'E2B'
      : runtimeStatus.mode === 'local_fullstack' || runtimeStatus.mode === 'local_single'
        ? 'Local'
        : providerFallback);

  if (runtimeStatus.running) {
    const fePort = Number.isInteger(runtimeStatus.frontend_port)
      ? runtimeStatus.frontend_port
      : Number.isInteger(runtimeStatus.port)
        ? runtimeStatus.port
        : null;
    const bePort = Number.isInteger(runtimeStatus.backend_port)
      ? runtimeStatus.backend_port
      : null;
    if (fePort && bePort && fePort !== bePort) {
      return `${activeProvider} · :${fePort} / :${bePort}`;
    }
    if (fePort) return `${activeProvider} · :${fePort}`;
    if (bePort) return `${activeProvider} · :${bePort}`;
    return `${activeProvider} · running`;
  }

  if (runtimeStatus.stage === 'failed') {
    return `${activeProvider} · failed`;
  }
  return providerFallback;
}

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
  const runtimeLabel = formatRuntimeStatusLabel(
    wb.runtimeStatus,
    capabilities?.runtime_isolation
  );
  const runtimeTooltip = wb.runtimeStatus?.running
    ? `Active Preview Runtime: ${runtimeLabel}${wb.runtimeStatus.sandbox_id ? ` (sandbox ${wb.runtimeStatus.sandbox_id})` : ''}`
    : `Configured Runtime Provider: ${runtimeLabel}`;

  return (
    <footer className="flex h-[26px] shrink-0 select-none items-center justify-between border-t border-[var(--bm-border)] bg-[var(--bm-titlebar)] text-[12px] text-[var(--bm-text-secondary)]">
      <div className="flex h-full min-w-0 items-center">
        <div
          className="flex h-full items-center gap-2 bg-[var(--bm-accent)] px-3 font-semibold text-white"
          title={`Backend API: ${backendStatus}`}
        >
          <span
            className={`h-2 w-2 rounded-full ${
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
          <div className="flex h-full items-center gap-1.5 px-3 text-[var(--bm-text)]">
            <GitBranch className="h-3.5 w-3.5 text-[var(--bm-text-muted)]" />
            <span className="max-w-[200px] truncate font-medium">{activeProject.title}</span>
          </div>
        )}

        {dirtyCount > 0 && (
          <span className="px-2.5 font-medium text-amber-400">
            {dirtyCount} unsaved
          </span>
        )}
      </div>

      <div className="flex h-full items-center">
        {activeTab?.type === 'file' && (
          <span className="hidden px-2.5 font-mono text-[11.5px] sm:inline">UTF-8</span>
        )}

        <button
          type="button"
          onClick={() => wb.openSettings()}
          className="hidden h-full items-center gap-1.5 px-2.5 hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)] sm:flex"
          title="Configured & Verified AI Routing — Open Settings"
        >
          <Cpu className="h-3.5 w-3.5 text-[var(--bm-accent)]" />
          <span className="font-mono text-[11.5px]">
            {capabilities?.ai?.groq_verified_models?.length > 0
              ? `Groq LPU · ${capabilities?.ai?.active_model || 'auto'}`
              : capabilities?.ai?.active_model || 'unconfigured'}
          </span>
        </button>

        <button
          type="button"
          onClick={() => wb.openPreview(wb.activeBuildId)}
          className="flex h-full items-center gap-1.5 px-3 hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          title={runtimeTooltip}
        >
          <Radio
            className={`h-3.5 w-3.5 ${
              wb.runtimeStatus?.running
                ? 'text-emerald-400'
                : wb.runtimeStatus?.stage === 'failed'
                  ? 'text-rose-400'
                  : 'text-[var(--bm-text-muted)]'
            }`}
          />
          <span className="font-mono text-[11.5px]">{runtimeLabel}</span>
        </button>
      </div>
    </footer>
  );
}
