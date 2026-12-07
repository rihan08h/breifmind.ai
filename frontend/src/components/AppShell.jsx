import { NavLink, Outlet, useLocation } from 'react-router-dom';
import {
  MessageSquarePlus,
  FolderKanban,
  FileText,
  CheckSquare,
  Settings,
  Code2,
  Activity,
  LogIn,
  LogOut,
  X,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { useAppStore } from '../store/useAppStore';

const NAV_ITEMS = [
  { to: '/', label: 'Discovery', icon: MessageSquarePlus, end: true },
  { to: '/build', label: 'Code Builder', icon: Code2 },
  { to: '/projects', label: 'Projects', icon: FolderKanban },
  { to: '/requirements', label: 'Requirements', icon: CheckSquare },
  { to: '/brief', label: 'Brief', icon: FileText },
  { to: '/evaluation', label: 'Evaluation', icon: Activity },
];

export default function AppShell() {
  const location = useLocation();
  const syncProjectsFromBackend = useAppStore(
    (s) => s.syncProjectsFromBackend
  );
  const loadCapabilities = useAppStore((s) => s.loadCapabilities);
  const loadCurrentUser = useAppStore((s) => s.loadCurrentUser);
  const currentUser = useAppStore((s) => s.currentUser);
  const loginUser = useAppStore((s) => s.loginUser);
  const registerUser = useAppStore((s) => s.registerUser);
  const logoutUser = useAppStore((s) => s.logoutUser);

  const [authOpen, setAuthOpen] = useState(false);
  const [authMode, setAuthMode] = useState('login');
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState('pm');
  const [authError, setAuthError] = useState('');
  const [authBusy, setAuthBusy] = useState(false);

  useEffect(() => {
    syncProjectsFromBackend().catch(() => {
      // The store exposes the connection error to pages; avoid an unhandled promise.
    });
    loadCapabilities().catch(() => {});
    loadCurrentUser().catch(() => {});
  }, [syncProjectsFromBackend, loadCapabilities, loadCurrentUser]);

  const handleAuthSubmit = async (e) => {
    e.preventDefault();
    setAuthError('');
    setAuthBusy(true);
    try {
      if (authMode === 'login') {
        await loginUser({ email, password });
      } else {
        await registerUser({ email, name, password, role });
      }
      setAuthOpen(false);
      setPassword('');
    } catch (err) {
      setAuthError(err?.response?.data?.detail || err.message || 'Authentication failed.');
    } finally {
      setAuthBusy(false);
    }
  };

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

        <div className="flex flex-col items-center gap-2">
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

          {currentUser ? (
            <button
              type="button"
              onClick={logoutUser}
              title={`${currentUser.name} (${currentUser.role}) — Click to sign out`}
              className="group relative flex h-8 w-8 items-center justify-center rounded-full bg-[#405CF5]/15 text-[11px] font-semibold text-[#405CF5] hover:bg-rose-50 hover:text-rose-600"
            >
              <span>{currentUser.name.slice(0, 2).toUpperCase()}</span>
              <span className="pointer-events-none absolute left-13 z-50 flex items-center gap-1 whitespace-nowrap rounded-md bg-[#172033] px-2 py-1 text-[11px] font-medium text-white opacity-0 shadow-sm transition-opacity group-hover:opacity-100">
                <LogOut className="h-3 w-3" />
                Sign out ({currentUser.role})
              </span>
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                setAuthError('');
                setAuthOpen(true);
              }}
              title="Sign in / Register"
              className="group relative flex h-9 w-9 items-center justify-center rounded-lg text-[#647087] hover:bg-[#F3F5FA] hover:text-[#172033]"
            >
              <LogIn className="h-[18px] w-[18px]" strokeWidth={1.75} />
              <span className="pointer-events-none absolute left-13 z-50 whitespace-nowrap rounded-md bg-[#172033] px-2 py-1 text-[11px] font-medium text-white opacity-0 shadow-sm transition-opacity group-hover:opacity-100">
                Sign in
              </span>
            </button>
          )}
        </div>
      </aside>

      <main className="relative flex-1 overflow-hidden">
        <Outlet />
      </main>

      {authOpen && (
        <div
          onClick={() => setAuthOpen(false)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#172033]/35 p-4 backdrop-blur-[2px]"
        >
          <form
            onClick={(e) => e.stopPropagation()}
            onSubmit={handleAuthSubmit}
            className="w-full max-w-sm rounded-2xl border border-[#E7EAF2] bg-white p-6 shadow-xl"
          >
            <div className="mb-4 flex items-center justify-between">
              <h3 className="text-base font-semibold text-[#172033]">
                {authMode === 'login' ? 'Sign in to BriefMind' : 'Create BriefMind account'}
              </h3>
              <button
                type="button"
                onClick={() => setAuthOpen(false)}
                className="rounded-lg p-1 text-[#647087] hover:bg-[#F3F5FA]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {authError && (
              <p role="alert" className="mb-3 rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {authError}
              </p>
            )}

            <div className="space-y-3">
              {authMode === 'register' && (
                <div>
                  <label className="mb-1 block text-xs font-medium text-[#4D5871]">Name</label>
                  <input
                    required
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                  />
                </div>
              )}
              <div>
                <label className="mb-1 block text-xs font-medium text-[#4D5871]">Email</label>
                <input
                  required
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-[#4D5871]">
                  Password (min 8 chars)
                </label>
                <input
                  required
                  minLength={8}
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                />
              </div>
              {authMode === 'register' && (
                <div>
                  <label className="mb-1 block text-xs font-medium text-[#4D5871]">Role</label>
                  <select
                    value={role}
                    onChange={(e) => setRole(e.target.value)}
                    className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs focus:outline-none"
                  >
                    <option value="pm">Product Manager (pm)</option>
                    <option value="engineer">Engineer (engineer)</option>
                    <option value="client">Client (client)</option>
                    <option value="admin">Admin (admin)</option>
                  </select>
                </div>
              )}
            </div>

            <div className="mt-5 flex items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => {
                  setAuthError('');
                  setAuthMode((m) => (m === 'login' ? 'register' : 'login'));
                }}
                className="text-xs font-medium text-[#405CF5] hover:underline"
              >
                {authMode === 'login' ? 'Need an account?' : 'Have an account?'}
              </button>
              <button
                type="submit"
                disabled={authBusy}
                className="rounded-xl bg-[#405CF5] px-4 py-2 text-xs font-semibold text-white hover:bg-[#344EDB] disabled:opacity-50"
              >
                {authBusy ? 'Please wait...' : authMode === 'login' ? 'Sign in' : 'Register'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
