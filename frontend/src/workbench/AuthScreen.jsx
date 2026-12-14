import { useEffect, useRef, useState } from 'react';
import { Eye, EyeOff, Loader2, UserRound, X } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import { fetchAuthConfigRemote, isTransientNetworkError } from '../services/api';

const SHOWCASE_STEPS = [
  {
    badge: '1 · PLAN',
    title: 'Plan it.',
    subtitle: 'The agent writes the plan. You approve it.',
    rows: [
      'Clarify requirements & user flows',
      'Design clean architecture & files',
      'Approve spec before building',
    ],
  },
  {
    badge: '2 · BUILD',
    title: 'Build it.',
    subtitle: 'Watch real code stream directly into your IDE.',
    rows: [
      'Generate full-stack source tree',
      'Inspect live diffs & edit inline',
      'Run commands in sandbox shell',
    ],
  },
  {
    badge: '3 · SHIP',
    title: 'Ship it.',
    subtitle: 'Preview, verify, and export your live application.',
    rows: [
      'Boot isolated preview runtime',
      'Verify responsive desktop & mobile',
      'Export brief & workspace bundle',
    ],
  },
];

function PixelPlus({ className = 'h-3.5 w-3.5 text-[#111214]' }) {
  return (
    <svg viewBox="0 0 12 12" fill="currentColor" className={className} aria-hidden="true">
      <rect x="4.5" y="0.5" width="3" height="3" />
      <rect x="4.5" y="4.5" width="3" height="3" />
      <rect x="4.5" y="8.5" width="3" height="3" />
      <rect x="0.5" y="4.5" width="3" height="3" />
      <rect x="8.5" y="4.5" width="3" height="3" />
    </svg>
  );
}

function PentagonIcon() {
  return (
    <svg
      viewBox="0 0 28 28"
      fill="none"
      className="h-[22px] w-[22px] shrink-0 text-[#111214]"
      aria-hidden="true"
    >
      <path
        d="M14 3.4L24.1 10.7L20.3 22.6H7.7L3.9 10.7L14 3.4Z"
        stroke="currentColor"
        strokeWidth="2.5"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function BrandLayersMark() {
  return (
    <div
      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] shadow-[0_2px_10px_rgba(140,158,245,0.28)]"
      style={{
        background: 'linear-gradient(135deg, #B8B5FA 0%, #9CC5FF 52%, #86F0F8 100%)',
        transform: 'rotate(-8deg)',
      }}
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        className="h-5 w-5 text-[#111214]"
        style={{ transform: 'rotate(8deg)' }}
        aria-hidden="true"
      >
        <path
          d="M12 4.5L4.5 8.5L12 12.5L19.5 8.5L12 4.5Z"
          stroke="currentColor"
          strokeWidth="2.1"
          strokeLinejoin="round"
        />
        <path
          d="M4.5 12.5L12 16.5L19.5 12.5"
          stroke="currentColor"
          strokeWidth="2.1"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M4.5 16.5L12 20.5L19.5 16.5"
          stroke="currentColor"
          strokeWidth="2.1"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </div>
  );
}

function PlannerCharacterIllustration() {
  return (
    <svg
      viewBox="0 0 220 240"
      fill="none"
      className="h-[195px] w-[180px] sm:h-[220px] sm:w-[205px] shrink-0 select-none"
      aria-hidden="true"
    >
      {/* Sweeping messy dark hair back layer */}
      <path
        d="M52 96C42 74 49 46 72 34C74 24 85 18 96 22C108 11 128 11 138 22C155 19 172 31 174 48C188 57 190 79 178 96L170 112L58 112L52 96Z"
        fill="#111214"
      />
      {/* Top hair cowlick */}
      <path
        d="M110 20C115 8 128 5 135 12C127 14 123 19 122 25"
        fill="#111214"
      />
      <path
        d="M167 45C179 41 187 49 183 60"
        fill="#111214"
      />

      {/* Ears */}
      <circle cx="58" cy="108" r="11" fill="#FFFFFF" stroke="#111214" strokeWidth="3.6" />
      <circle cx="168" cy="108" r="11" fill="#FFFFFF" stroke="#111214" strokeWidth="3.6" />

      {/* Face */}
      <path
        d="M62 86C62 64 85 52 113 52C141 52 164 64 164 86V110C164 139 142 156 113 156C84 156 62 139 62 110V86Z"
        fill="#FFFFFF"
        stroke="#111214"
        strokeWidth="3.6"
        strokeLinejoin="round"
      />

      {/* Front hair bangs */}
      <path
        d="M56 96C58 64 82 44 113 44C144 44 168 64 170 96C163 87 153 81 144 84C139 74 132 69 125 79C120 67 110 66 105 80C97 70 86 73 82 85C72 80 62 86 56 96Z"
        fill="#111214"
      />

      {/* Cute dot eyes */}
      <circle cx="91" cy="112" r="5.2" fill="#111214" />
      <circle cx="135" cy="112" r="5.2" fill="#111214" />

      {/* Gentle smile */}
      <path
        d="M104 127C107.5 132.5 118.5 132.5 122 127"
        stroke="#111214"
        strokeWidth="3.4"
        strokeLinecap="round"
      />

      {/* Body / patterned sweater */}
      <path
        d="M66 164C76 156 95 153 113 153C133 153 152 158 164 170L178 232H46L52 184C54 174 59 169 66 164Z"
        fill="#FFFFFF"
        stroke="#111214"
        strokeWidth="3.6"
        strokeLinejoin="round"
      />
      {/* Left arm curved inward */}
      <path
        d="M62 168C45 178 40 202 48 218C55 230 76 226 90 212"
        fill="#FFFFFF"
        stroke="#111214"
        strokeWidth="3.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />

      {/* Cute geometric sweater pattern (triangles, dots, dashes) */}
      <path
        d="M84 174L90 184H78L84 174Z"
        stroke="#111214"
        strokeWidth="2.4"
        strokeLinejoin="round"
      />
      <circle cx="67" cy="195" r="3" stroke="#111214" strokeWidth="2.4" />
      <circle cx="101" cy="169" r="2.2" fill="#111214" />
      <path
        d="M72 214L79 208"
        stroke="#111214"
        strokeWidth="2.6"
        strokeLinecap="round"
      />
      <path
        d="M106 218L113 224"
        stroke="#111214"
        strokeWidth="2.6"
        strokeLinecap="round"
      />
      <circle cx="122" cy="217" r="3.2" stroke="#111214" strokeWidth="2.4" />
      <path
        d="M61 217L67 226H55L61 217Z"
        stroke="#111214"
        strokeWidth="2.2"
        strokeLinejoin="round"
      />

      {/* Clipboard */}
      <rect
        x="126"
        y="148"
        width="64"
        height="78"
        rx="10"
        fill="#FFFFFF"
        stroke="#111214"
        strokeWidth="3.6"
      />
      {/* Clipboard top clip */}
      <rect
        x="145"
        y="141"
        width="26"
        height="13"
        rx="5"
        fill="#FFFFFF"
        stroke="#111214"
        strokeWidth="3.4"
      />
      <circle cx="158" cy="147.5" r="2" fill="#111214" />

      {/* Checklist Row 1 (Checked) */}
      <rect
        x="136"
        y="165"
        width="12"
        height="12"
        rx="2.5"
        stroke="#111214"
        strokeWidth="2.5"
      />
      <path
        d="M138.8 171L141.3 173.6L146.5 167.8"
        stroke="#111214"
        strokeWidth="2.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M155 171H179" stroke="#111214" strokeWidth="2.8" strokeLinecap="round" />

      {/* Checklist Row 2 (Checked) */}
      <rect
        x="136"
        y="184"
        width="12"
        height="12"
        rx="2.5"
        stroke="#111214"
        strokeWidth="2.5"
      />
      <path
        d="M138.8 190L141.3 192.6L146.5 186.8"
        stroke="#111214"
        strokeWidth="2.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M155 190H176" stroke="#111214" strokeWidth="2.8" strokeLinecap="round" />

      {/* Checklist Row 3 (Pending) */}
      <rect
        x="136"
        y="203"
        width="12"
        height="12"
        rx="2.5"
        stroke="#111214"
        strokeWidth="2.5"
      />
      <path d="M155 209H179" stroke="#111214" strokeWidth="2.8" strokeLinecap="round" />

      {/* Cute hand holding pen pointing to checklist */}
      <path
        d="M111 183L131 174L133 179L114 189L111 183Z"
        fill="#FFFFFF"
        stroke="#111214"
        strokeWidth="2.8"
        strokeLinejoin="round"
      />
      <path
        d="M84 198C88 188 102 184 113 189C119 192 121 200 116 206C111 212 96 213 88 208"
        fill="#FFFFFF"
        stroke="#111214"
        strokeWidth="3.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* Holding hand on right side of clipboard */}
      <path
        d="M188 184C196 184 199 190 198 196C197 202 192 206 186 206"
        fill="#FFFFFF"
        stroke="#111214"
        strokeWidth="3.4"
        strokeLinecap="round"
      />
    </svg>
  );
}

export default function AuthScreen({ isModal = false, initialMode = 'login', onClose }) {
  const loginUser = useAppStore((s) => s.loginUser);
  const registerUser = useAppStore((s) => s.registerUser);
  const continueAsGuest = useAppStore((s) => s.continueAsGuest);
  const syncProjectsFromBackend = useAppStore((s) => s.syncProjectsFromBackend);

  const [mode, setMode] = useState(initialMode); // 'login' | 'register'
  const [stepIdx, setStepIdx] = useState(0);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [statusMessage, setStatusMessage] = useState('');
  const [error, setError] = useState('');

  const nameInputRef = useRef(null);
  const emailInputRef = useRef(null);

  const activeStep = SHOWCASE_STEPS[stepIdx];

  // Wake up Render backend silently as soon as the sign-in screen mounts
  useEffect(() => {
    fetchAuthConfigRemote().catch(() => null);
  }, []);

  useEffect(() => {
    setError('');
    setStatusMessage('');
  }, [mode]);

  const switchMode = (nextMode) => {
    setMode(nextMode);
    setError('');
    requestAnimationFrame(() => {
      if (nextMode === 'register') {
        nameInputRef.current?.focus();
      } else {
        emailInputRef.current?.focus();
      }
    });
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    setStatusMessage('');
    const onRetry = (attempt, total) => {
      setStatusMessage(
        `Backend server is waking up on Render… retrying (${attempt}/${total})`
      );
    };
    try {
      if (mode === 'login') {
        await loginUser({ email: email.trim(), password }, { onRetry });
      } else {
        await registerUser({ name: name.trim(), email: email.trim(), password }, { onRetry });
      }
      setStatusMessage('');
      useWorkbenchStore.getState().setAuthModalOpen(false);
      onClose?.();
      syncProjectsFromBackend().catch(() => null);
    } catch (err) {
      setStatusMessage('');
      const detail = err?.response?.data?.detail;
      if (typeof detail === 'string') {
        setError(detail);
      } else if (Array.isArray(detail)) {
        setError(detail.map((d) => d.msg || String(d)).join('; '));
      } else if (isTransientNetworkError(err)) {
        setError(
          'Cannot reach the BriefMind backend right now (it may still be starting up on Render). Wait a few seconds and click Sign In again.'
        );
      } else {
        setError(err.message || 'Authentication failed.');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleContinueAsGuest = async () => {
    if (busy) return;
    setBusy(true);
    setError('');
    setStatusMessage('');
    const onRetry = (attempt, total) => {
      setStatusMessage(
        `Backend server is waking up on Render… retrying (${attempt}/${total})`
      );
    };
    try {
      await continueAsGuest({ onRetry });
      setStatusMessage('');
      useWorkbenchStore.getState().setAuthModalOpen(false);
      onClose?.();
      syncProjectsFromBackend().catch(() => null);
    } catch (err) {
      setStatusMessage('');
      const detail = err?.response?.data?.detail;
      if (typeof detail === 'string') {
        setError(detail);
      } else if (isTransientNetworkError(err)) {
        setError(
          'Cannot reach the BriefMind backend right now (it may still be starting up on Render). Wait a few seconds and try again.'
        );
      } else {
        setError(err.message || 'Could not start guest session.');
      }
    } finally {
      setBusy(false);
    }
  };

  const content = (
    <div
      className={`relative grid w-full grid-cols-1 bg-[#FAF9F7] text-[#111214] lg:grid-cols-[1.12fr_0.88fr] ${
        isModal
          ? 'max-h-[92vh] max-w-[1040px] overflow-y-auto rounded-[28px] border border-[#E7E5E0] shadow-[0_28px_80px_-16px_rgba(0,0,0,0.45)]'
          : 'min-h-screen'
      }`}
    >
      {isModal && onClose && (
        <button
          type="button"
          onClick={onClose}
          title="Close"
          className="absolute right-5 top-5 z-20 flex h-9 w-9 items-center justify-center rounded-full border border-[#E5E3DE] bg-white text-[#555B65] transition-colors hover:border-[#111214] hover:text-[#111214]"
        >
          <X className="h-4 w-4" />
        </button>
      )}

      {/* LEFT EDITORIAL SHOWCASE — Directly matching the reference aesthetic */}
      <div
        className={`flex flex-col justify-between ${
          isModal ? 'p-8 sm:p-10' : 'px-7 py-10 sm:px-14 sm:py-12 lg:px-16 lg:py-14'
        }`}
      >
        <div className="space-y-6">
          {/* Top Step Pill Bar */}
          <div className="flex flex-wrap items-center gap-2">
            {SHOWCASE_STEPS.map((step, idx) => {
              const active = idx === stepIdx;
              return (
                <button
                  key={step.badge}
                  type="button"
                  onClick={() => setStepIdx(idx)}
                  className={`rounded-full px-3.5 py-1.5 text-[11.5px] font-bold uppercase tracking-[0.14em] transition-all ${
                    active
                      ? 'bg-[#E1EBFA] text-[#284B84]'
                      : 'bg-transparent text-[#8B919C] hover:bg-[#EFECE6] hover:text-[#111214]'
                  }`}
                >
                  {step.badge}
                </button>
              );
            })}
          </div>

          {/* Dot-Matrix Display Headline */}
          <div className="space-y-3 pt-1">
            <h1 className="font-dot flex items-baseline gap-1 text-[52px] font-extrabold leading-[1.02] tracking-[-0.02em] text-[#111214] sm:text-[66px]">
              <span>{activeStep.title.replace('.', '')}</span>
              <PixelPlus className="mb-1 inline-block h-4 w-4 text-[#111214] sm:h-5 sm:w-5" />
            </h1>
            <p className="max-w-[440px] text-[18px] font-normal leading-[1.5] text-[#555B65]">
              {activeStep.subtitle}
            </p>
          </div>

          {/* Primary Black Pill CTA */}
          <div className="pt-1">
            <button
              type="button"
              onClick={() => switchMode(mode === 'login' ? 'register' : 'login')}
              className="inline-flex items-center justify-center rounded-full bg-[#111214] px-7 py-3.5 text-[12px] font-bold uppercase tracking-[0.16em] text-white transition-all hover:bg-[#26282E] active:scale-[0.99]"
            >
              {mode === 'login' ? 'CREATE YOUR FREE ACCOUNT' : 'SIGN IN TO YOUR ACCOUNT'}
            </button>
          </div>
        </div>

        {/* Signature Pastel Gradient Card + Playful Doodle Character */}
        <div className="relative mt-10 flex items-end pt-8 sm:mt-12">
          <div
            className="relative flex w-full max-w-[485px] flex-col gap-3 rounded-[26px] p-5 pr-28 sm:p-6 sm:pr-40"
            style={{
              background:
                'linear-gradient(96deg, #B5B2F8 0%, #9CC6FF 54%, #82F0F8 100%)',
            }}
          >
            {activeStep.rows.map((label, idx) => (
              <div
                key={idx}
                className="flex h-[46px] items-center gap-3.5 rounded-[16px] bg-white px-4 shadow-[0_2px_8px_rgba(17,18,20,0.04)]"
              >
                <PentagonIcon />
                <span className="truncate text-[13.5px] font-medium text-[#2A2E37]">
                  {label}
                </span>
              </div>
            ))}
          </div>

          {/* Overlapping Cute Character Illustration */}
          <div className="pointer-events-none -ml-28 -mb-2 z-10 sm:-ml-36">
            <PlannerCharacterIllustration />
          </div>
        </div>

        {/* Footer Brand Lockup */}
        <div className="mt-8 flex items-center gap-3 pt-2">
          <BrandLayersMark />
          <div className="flex items-end gap-1">
            <span className="font-dot text-[23px] font-bold uppercase tracking-[0.16em] text-[#111214]">
              BRIEFMIND
            </span>
            <PixelPlus className="mb-1 h-2.5 w-2.5 text-[#8D93A0]" />
          </div>
        </div>
      </div>

      {/* RIGHT AUTH CARD PANEL — Clean Light Editorial Login & Signup */}
      <div
        className={`flex items-center justify-center ${
          isModal
            ? 'border-t border-[#ECEAE4] bg-[#F4F3EF]/70 p-7 sm:p-10 lg:border-l lg:border-t-0'
            : 'border-t border-[#ECEAE4] bg-[#F4F3EF]/75 px-6 py-10 sm:px-12 lg:border-l lg:border-t-0'
        }`}
      >
        <div className="w-full max-w-[420px] rounded-[26px] border border-[#E6E4DE] bg-white p-7 shadow-[0_18px_50px_-24px_rgba(17,18,20,0.12)] sm:p-9">
          {/* Segmented Login / Signup Mode Switcher */}
          <div className="mb-7 grid grid-cols-2 rounded-full bg-[#F3F2EE] p-1">
            <button
              type="button"
              onClick={() => switchMode('login')}
              className={`rounded-full py-2.5 text-[13px] font-semibold transition-all ${
                mode === 'login'
                  ? 'bg-[#111214] text-white shadow-sm'
                  : 'text-[#5C626E] hover:text-[#111214]'
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => switchMode('register')}
              className={`rounded-full py-2.5 text-[13px] font-semibold transition-all ${
                mode === 'register'
                  ? 'bg-[#111214] text-white shadow-sm'
                  : 'text-[#5C626E] hover:text-[#111214]'
              }`}
            >
              Sign Up
            </button>
          </div>

          {/* Heading */}
          <div className="mb-6 space-y-1.5">
            <div className="inline-flex items-center gap-1.5 rounded-full bg-[#E1EBFA] px-3 py-1 text-[11px] font-bold uppercase tracking-[0.12em] text-[#284B84]">
              {mode === 'login' ? 'WORKSPACE ACCESS' : 'FREE ACCOUNT'}
            </div>
            <h2 className="font-dot pt-1 text-[32px] font-bold leading-tight text-[#111214]">
              {mode === 'login' ? 'Welcome back.' : 'Start building.'}
            </h2>
            <p className="text-[14.5px] leading-relaxed text-[#555B65]">
              {mode === 'login'
                ? 'Sign in to continue into your BriefMind IDE workspace.'
                : 'Create your free account to plan, generate, and preview apps.'}
            </p>
          </div>

          {/* Status Banner (cold-start retry) */}
          {statusMessage && (
            <div className="mb-5 flex items-center gap-2 rounded-[14px] border border-sky-200 bg-sky-50 px-4 py-3 text-[13.5px] font-medium text-sky-800">
              <Loader2 className="h-4 w-4 shrink-0 animate-spin" />
              <span>{statusMessage}</span>
            </div>
          )}

          {/* Error Banner */}
          {error && (
            <div className="mb-5 rounded-[14px] border border-rose-200 bg-rose-50 px-4 py-3 text-[13.5px] font-medium text-rose-700">
              {error}
            </div>
          )}

          {/* Form */}
          <form onSubmit={handleSubmit} className="space-y-4">
            {mode === 'register' && (
              <div className="space-y-1.5">
                <label
                  htmlFor="bm-auth-name"
                  className="block text-[12.5px] font-semibold uppercase tracking-[0.08em] text-[#454B57]"
                >
                  Full Name
                </label>
                <input
                  id="bm-auth-name"
                  ref={nameInputRef}
                  type="text"
                  required
                  disabled={busy}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Alex Rivera"
                  className="h-[46px] w-full rounded-[14px] border border-[#DDDAD3] bg-[#FAF9F7] px-4 text-[15px] text-[#111214] outline-none transition-all placeholder:text-[#9AA0AC] focus:border-[#111214] focus:bg-white focus:ring-2 focus:ring-[#9CC6FF]/40"
                />
              </div>
            )}

            <div className="space-y-1.5">
              <label
                htmlFor="bm-auth-email"
                className="block text-[12.5px] font-semibold uppercase tracking-[0.08em] text-[#454B57]"
              >
                Email Address
              </label>
              <input
                id="bm-auth-email"
                ref={emailInputRef}
                type="email"
                required
                disabled={busy}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@company.com"
                className="h-[46px] w-full rounded-[14px] border border-[#DDDAD3] bg-[#FAF9F7] px-4 text-[15px] text-[#111214] outline-none transition-all placeholder:text-[#9AA0AC] focus:border-[#111214] focus:bg-white focus:ring-2 focus:ring-[#9CC6FF]/40"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="bm-auth-password"
                className="block text-[12.5px] font-semibold uppercase tracking-[0.08em] text-[#454B57]"
              >
                Password
              </label>
              <div className="relative">
                <input
                  id="bm-auth-password"
                  type={showPassword ? 'text' : 'password'}
                  required
                  disabled={busy}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={mode === 'login' ? 'Enter your password' : 'Create a strong password'}
                  className="h-[46px] w-full rounded-[14px] border border-[#DDDAD3] bg-[#FAF9F7] pl-4 pr-11 text-[15px] text-[#111214] outline-none transition-all placeholder:text-[#9AA0AC] focus:border-[#111214] focus:bg-white focus:ring-2 focus:ring-[#9CC6FF]/40"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  title={showPassword ? 'Hide password' : 'Show password'}
                  className="absolute right-3 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-[#7A818E] hover:bg-[#EFECE6] hover:text-[#111214]"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>

            <button
              type="submit"
              disabled={busy}
              className="mt-2 flex h-[50px] w-full items-center justify-center gap-2 rounded-full bg-[#111214] px-6 text-[12.5px] font-bold uppercase tracking-[0.15em] text-white transition-all hover:bg-[#26282E] active:scale-[0.99] disabled:opacity-50"
            >
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}
              {mode === 'login' ? 'SIGN IN TO IDE' : 'CREATE YOUR FREE ACCOUNT'}
            </button>
          </form>

          {/* Guest Access Divider + Button */}
          <div className="my-4 flex items-center gap-3 text-[11.5px] font-semibold uppercase tracking-[0.14em] text-[#8B919C]">
            <div className="h-px flex-1 bg-[#E7E5E0]" />
            <span>or</span>
            <div className="h-px flex-1 bg-[#E7E5E0]" />
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={handleContinueAsGuest}
            className="flex h-[46px] w-full items-center justify-center gap-2 rounded-full border border-[#D8D5CD] bg-[#FAF9F7] px-6 text-[12.5px] font-bold uppercase tracking-[0.14em] text-[#111214] transition-all hover:border-[#111214] hover:bg-white active:scale-[0.99] disabled:opacity-50"
          >
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <UserRound className="h-4 w-4" />}
            Continue as Guest
          </button>

          {/* Bottom Switch Link */}
          <div className="mt-6 border-t border-[#EFECE6] pt-5 text-center text-[14px] text-[#555B65]">
            {mode === 'login' ? (
              <>
                New to BriefMind?{' '}
                <button
                  type="button"
                  onClick={() => switchMode('register')}
                  className="font-semibold text-[#111214] underline decoration-[#9CC6FF] decoration-2 underline-offset-4 hover:decoration-[#111214]"
                >
                  Create your free account
                </button>
              </>
            ) : (
              <>
                Already have an account?{' '}
                <button
                  type="button"
                  onClick={() => switchMode('login')}
                  className="font-semibold text-[#111214] underline decoration-[#9CC6FF] decoration-2 underline-offset-4 hover:decoration-[#111214]"
                >
                  Sign in here
                </button>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );

  if (isModal) {
    return (
      <div
        onClick={onClose}
        className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4 backdrop-blur-sm"
      >
        <div onClick={(e) => e.stopPropagation()} className="w-full max-w-[1040px]">
          {content}
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen w-screen overflow-y-auto bg-[#FAF9F7]">
      {content}
    </div>
  );
}
