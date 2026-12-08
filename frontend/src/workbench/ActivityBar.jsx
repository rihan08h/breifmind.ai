import {
  Files,
  GitBranch,
  Globe,
  Search,
  Settings,
  UserCircle2,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

export default function ActivityBar() {
  const currentUser = useAppStore((s) => s.currentUser);

  const activeSidebar = useWorkbenchStore((s) => s.activeSidebar);
  const explorerVisible = useWorkbenchStore((s) => s.explorerVisible);
  const activeTabId = useWorkbenchStore((s) => s.activeTabId);
  const activeBuildId = useWorkbenchStore((s) => s.activeBuildId);
  const openSidebar = useWorkbenchStore((s) => s.openSidebar);
  const openPreview = useWorkbenchStore((s) => s.openPreview);
  const openSettings = useWorkbenchStore((s) => s.openSettings);
  const setAuthModalOpen = useWorkbenchStore((s) => s.setAuthModalOpen);

  const sidebarItems = [
    { id: 'explorer', label: 'Explorer (Projects, Docs & Files)', icon: Files },
    { id: 'search', label: 'Search Workspace', icon: Search },
    { id: 'changes', label: 'Changes & Diffs', icon: GitBranch },
  ];

  const previewActive = activeTabId.startsWith('preview:');

  return (
    <aside className="flex w-12 shrink-0 select-none flex-col items-center justify-between border-r border-[var(--bm-border)] bg-[var(--bm-bg)] py-1">
      <div className="flex w-full flex-col items-center">
        {sidebarItems.map(({ id, label, icon: Icon }) => {
          const active = explorerVisible && activeSidebar === id;
          return (
            <button
              key={id}
              type="button"
              title={label}
              onClick={() => openSidebar(id)}
              className={`relative flex h-11 w-12 items-center justify-center transition-colors ${
                active
                  ? 'text-[var(--bm-text-bright)] before:absolute before:left-0 before:top-0 before:bottom-0 before:w-[2px] before:bg-[var(--bm-text-bright)]'
                  : 'text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]'
              }`}
            >
              <Icon className="h-[20px] w-[20px]" strokeWidth={1.5} />
            </button>
          );
        })}

        <div className="my-1.5 h-px w-6 bg-[var(--bm-border)]" />

        <button
          type="button"
          title="Browser Preview"
          onClick={() => openPreview(activeBuildId)}
          className={`relative flex h-11 w-12 items-center justify-center transition-colors ${
            previewActive
              ? 'text-[var(--bm-accent)] before:absolute before:left-0 before:top-0 before:bottom-0 before:w-[2px] before:bg-[var(--bm-accent)]'
              : 'text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          <Globe className="h-[20px] w-[20px]" strokeWidth={1.5} />
        </button>
      </div>

      <div className="flex w-full flex-col items-center pb-1">
        <button
          type="button"
          title={currentUser ? `Account: ${currentUser.email}` : 'Sign In / Account'}
          onClick={() => setAuthModalOpen(true)}
          className="flex h-10 w-12 items-center justify-center text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]"
        >
          <UserCircle2 className="h-[20px] w-[20px]" strokeWidth={1.5} />
        </button>
        <button
          type="button"
          title="Settings"
          onClick={() => openSettings()}
          className={`relative flex h-10 w-12 items-center justify-center ${
            activeTabId === 'settings'
              ? 'text-[var(--bm-text-bright)] before:absolute before:left-0 before:top-0 before:bottom-0 before:w-[2px] before:bg-[var(--bm-text-bright)]'
              : 'text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          <Settings className="h-[20px] w-[20px]" strokeWidth={1.5} />
        </button>
      </div>
    </aside>
  );
}
