import {
  Files,
  GitBranch,
  Globe,
  Search,
  Settings,
  ShieldCheck,
  UserCircle2,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

export default function ActivityBar() {
  const currentUser = useAppStore((s) => s.currentUser);
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const projects = useAppStore((s) => s.projects);

  const activeSidebar = useWorkbenchStore((s) => s.activeSidebar);
  const explorerVisible = useWorkbenchStore((s) => s.explorerVisible);
  const activeTabId = useWorkbenchStore((s) => s.activeTabId);
  const activeBuildId = useWorkbenchStore((s) => s.activeBuildId);
  const openSidebar = useWorkbenchStore((s) => s.openSidebar);
  const openPreview = useWorkbenchStore((s) => s.openPreview);
  const openVerificationReport = useWorkbenchStore((s) => s.openVerificationReport);
  const openSettings = useWorkbenchStore((s) => s.openSettings);
  const setAuthModalOpen = useWorkbenchStore((s) => s.setAuthModalOpen);

  const activeProject = projects.find((p) => p.id === activeProjectId) || null;
  const verificationActive = activeTabId.startsWith('verification:');

  const sidebarItems = [
    { id: 'explorer', label: 'Explorer (Files & Folders)', icon: Files },
    { id: 'search', label: 'Search Workspace', icon: Search },
    { id: 'changes', label: 'Source Changes & Diffs', icon: GitBranch },
  ];

  const previewActive = activeTabId.startsWith('preview:');
  const userInitial = (currentUser?.name || currentUser?.email || '')
    .trim()
    .charAt(0)
    .toUpperCase();

  return (
    <aside className="flex w-[50px] shrink-0 select-none flex-col items-center justify-between border-r border-[var(--bm-border)] bg-[var(--bm-activitybar)] py-2">
      <div className="flex w-full flex-col items-center gap-1">
        {sidebarItems.map(({ id, label, icon: Icon }) => {
          const active = explorerVisible && activeSidebar === id;
          return (
            <button
              key={id}
              type="button"
              title={label}
              onClick={() => openSidebar(id)}
              className={`relative flex h-11 w-full items-center justify-center transition-colors ${
                active
                  ? 'text-[var(--bm-text-bright)] before:absolute before:left-0 before:top-2 before:bottom-2 before:w-[3px] before:rounded-r-full before:bg-[var(--bm-accent)]'
                  : 'text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]'
              }`}
            >
              <span
                className={`flex h-9 w-9 items-center justify-center rounded-[8px] transition-colors ${
                  active ? 'bg-[var(--bm-hover)]' : 'hover:bg-[var(--bm-hover)]/70'
                }`}
              >
                <Icon className="h-[21px] w-[21px]" strokeWidth={1.6} />
              </span>
            </button>
          );
        })}

        <div className="my-1.5 h-px w-6 bg-[var(--bm-border)]" />

        <button
          type="button"
          title="Browser Preview"
          onClick={() => openPreview(activeBuildId)}
          className={`relative flex h-11 w-full items-center justify-center transition-colors ${
            previewActive
              ? 'text-[var(--bm-accent)] before:absolute before:left-0 before:top-2 before:bottom-2 before:w-[3px] before:rounded-r-full before:bg-[var(--bm-accent)]'
              : 'text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          <span
            className={`flex h-9 w-9 items-center justify-center rounded-[8px] transition-colors ${
              previewActive ? 'bg-[var(--bm-accent-subtle)]' : 'hover:bg-[var(--bm-hover)]/70'
            }`}
          >
            <Globe className="h-[21px] w-[21px]" strokeWidth={1.6} />
          </span>
        </button>

        <button
          type="button"
          title="Engineering Verification & Traceability Report"
          onClick={() =>
            openVerificationReport(activeProject?.id || activeProjectId, activeProject?.title || 'Project')
          }
          className={`relative flex h-11 w-full items-center justify-center transition-colors ${
            verificationActive
              ? 'text-emerald-400 before:absolute before:left-0 before:top-2 before:bottom-2 before:w-[3px] before:rounded-r-full before:bg-emerald-400'
              : 'text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          <span
            className={`flex h-9 w-9 items-center justify-center rounded-[8px] transition-colors ${
              verificationActive ? 'bg-emerald-500/15' : 'hover:bg-[var(--bm-hover)]/70'
            }`}
          >
            <ShieldCheck className="h-[21px] w-[21px]" strokeWidth={1.6} />
          </span>
        </button>
      </div>

      <div className="flex w-full flex-col items-center gap-1 pb-1">
        <button
          type="button"
          title={currentUser ? `Account: ${currentUser.email}` : 'Sign In / Create Account'}
          onClick={() => setAuthModalOpen(true)}
          className="flex h-10 w-full items-center justify-center text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]"
        >
          {currentUser && userInitial ? (
            <span className="flex h-7 w-7 items-center justify-center rounded-full bg-[var(--bm-accent-subtle)] text-[12.5px] font-bold text-[var(--bm-accent)] ring-1 ring-[var(--bm-accent)]/40">
              {userInitial}
            </span>
          ) : (
            <span className="flex h-9 w-9 items-center justify-center rounded-[8px] hover:bg-[var(--bm-hover)]/70">
              <UserCircle2 className="h-[21px] w-[21px]" strokeWidth={1.6} />
            </span>
          )}
        </button>
        <button
          type="button"
          title="Settings"
          onClick={() => openSettings()}
          className="flex h-10 w-full items-center justify-center text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]"
        >
          <span className="flex h-9 w-9 items-center justify-center rounded-[8px] hover:bg-[var(--bm-hover)]/70">
            <Settings className="h-[21px] w-[21px]" strokeWidth={1.6} />
          </span>
        </button>
      </div>
    </aside>
  );
}
