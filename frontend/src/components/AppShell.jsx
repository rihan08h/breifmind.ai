import { NavLink, Outlet, useLocation } from 'react-router-dom';
import {
  MessageSquarePlus,
  FolderKanban,
  FileText,
  CheckSquare,
  Settings,
} from 'lucide-react';
import { useEffect } from 'react';
import { useAppStore } from '../store/useAppStore';

const NAV_ITEMS = [
  { to: '/', label: 'Discovery', icon: MessageSquarePlus, end: true },
  { to: '/projects', label: 'Projects', icon: FolderKanban },
  { to: '/requirements', label: 'Requirements', icon: CheckSquare },
  { to: '/brief', label: 'Brief', icon: FileText },
];

export default function AppShell() {
  const location = useLocation();
  const syncProjectsFromBackend = useAppStore(
    (s) => s.syncProjectsFromBackend
  );

  useEffect(() => {
    syncProjectsFromBackend();
  }, [syncProjectsFromBackend]);

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[#F8F9FC] text-[#172033]">
      {/* Minimal Claude-inspired Left Rail */}
      <aside className="flex w-[56px] shrink-0 flex-col items-center justify-between border-r border-[#E7EAF2] bg-white py-4">
        <div className="flex flex-col items-center gap-4">
          <NavLink
            to="/"
            title="BriefMind"
            className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#405CF5] text-white transition-transform hover:scale-105"
          >
            <span className="text-xs font-semibold tracking-tight">B</span>
          </NavLink>

          <nav className="mt-2 flex flex-col items-center gap-1.5">
            {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => {
              const isBriefRoute =
                to === '/brief' && location.pathname.startsWith('/brief');
              return (
                <NavLink
                  key={to}
                  to={to}
                  end={end}
                  title={label}
                  className={({ isActive }) => {
                    const active = isActive || isBriefRoute;
                    return `group relative flex h-9 w-9 items-center justify-center rounded-lg transition-colors ${
                      active
                        ? 'bg-[#405CF5]/10 text-[#405CF5]'
                        : 'text-[#647087] hover:bg-[#F3F5FA] hover:text-[#172033]'
                    }`;
                  }}
                >
                  <Icon className="h-[18px] w-[18px]" strokeWidth={1.75} />
                  <span className="pointer-events-none absolute left-13 z-50 whitespace-nowrap rounded-md bg-[#172033] px-2 py-1 text-[11px] font-medium text-white opacity-0 shadow-sm transition-opacity group-hover:opacity-100">
                    {label}
                  </span>
                </NavLink>
              );
            })}
          </nav>
        </div>

        <NavLink
          to="/settings"
          title="Settings"
          className={({ isActive }) =>
            `group relative flex h-9 w-9 items-center justify-center rounded-lg transition-colors ${
              isActive
                ? 'bg-[#405CF5]/10 text-[#405CF5]'
                : 'text-[#647087] hover:bg-[#F3F5FA] hover:text-[#172033]'
            }`
          }
        >
          <Settings className="h-[18px] w-[18px]" strokeWidth={1.75} />
          <span className="pointer-events-none absolute left-13 z-50 whitespace-nowrap rounded-md bg-[#172033] px-2 py-1 text-[11px] font-medium text-white opacity-0 shadow-sm transition-opacity group-hover:opacity-100">
            Settings
          </span>
        </NavLink>
      </aside>

      <main className="relative flex-1 overflow-hidden">
        <Outlet />
      </main>
    </div>
  );
}
