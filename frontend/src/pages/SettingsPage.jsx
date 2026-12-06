import { useState } from 'react';
import {
  Download,
  RotateCcw,
  Server,
  Check,
  Database,
  Activity,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { checkBackendHealth } from '../services/api';

export default function SettingsPage() {
  const {
    projects,
    apiBaseUrl,
    setApiBaseUrl,
    syncProjectsFromBackend,
    backendStatus,
    resetWorkspace,
  } = useAppStore();

  const [urlInput, setUrlInput] = useState(apiBaseUrl || 'http://localhost:8000');
  const [savedNotice, setSavedNotice] = useState(false);
  const [healthText, setHealthText] = useState('');

  const handleSaveApi = async (e) => {
    e.preventDefault();
    setApiBaseUrl(urlInput);
    setSavedNotice(true);
    await syncProjectsFromBackend();
    setTimeout(() => setSavedNotice(false), 1800);
  };

  const handlePing = async () => {
    setApiBaseUrl(urlInput);
    try {
      const res = await checkBackendHealth();
      setHealthText(`Connected: ${res.service} (${res.status})`);
      await syncProjectsFromBackend();
    } catch {
      setHealthText('Could not reach FastAPI backend — running in LocalStorage mode.');
    }
  };

  const handleExportJson = () => {
    const blob = new Blob(
      [JSON.stringify({ exportedAt: new Date().toISOString(), projects }, null, 2)],
      { type: 'application/json' }
    );
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `briefmind-backup-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="h-full overflow-y-auto bg-[#F8F9FC] px-6 py-8 sm:px-10">
      <div className="mx-auto max-w-2xl space-y-6">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[#172033]">
            Backend &amp; Storage Settings
          </h1>
          <p className="mt-1 text-xs text-[#647087]">
            Connect the FastAPI backend (`http://localhost:8000`) and manage LocalStorage drafts.
          </p>
        </div>

        {/* FastAPI Axios Config */}
        <form
          onSubmit={handleSaveApi}
          className="rounded-2xl border border-[#E7EAF2] bg-white p-6 shadow-2xs"
        >
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#405CF5]/10 text-[#405CF5]">
                <Server className="h-4 w-4" />
              </div>
              <div>
                <h2 className="text-sm font-semibold text-[#172033]">
                  FastAPI Backend URL (Axios)
                </h2>
                <p className="text-xs text-[#647087]">
                  Status: <strong className="uppercase">{backendStatus}</strong>
                </p>
              </div>
            </div>

            <button
              type="button"
              onClick={handlePing}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7EAF2] px-3 py-1.5 text-xs font-medium text-[#405CF5] hover:bg-[#F8F9FC]"
            >
              <Activity className="h-3.5 w-3.5" />
              <span>Test Health</span>
            </button>
          </div>

          <div className="mt-4 flex gap-2">
            <input
              type="url"
              value={urlInput}
              onChange={(e) => setUrlInput(e.target.value)}
              placeholder="http://localhost:8000"
              className="flex-1 rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3.5 py-2 text-xs text-[#172033] focus:border-[#405CF5] focus:bg-white focus:outline-none"
            />
            <button
              type="submit"
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#405CF5] px-4 py-2 text-xs font-semibold text-white hover:bg-[#344EDB]"
            >
              {savedNotice ? (
                <>
                  <Check className="h-3.5 w-3.5" />
                  <span>Saved</span>
                </>
              ) : (
                <span>Save &amp; Sync</span>
              )}
            </button>
          </div>

          {healthText && (
            <p className="mt-3 text-xs font-medium text-[#4D5871]">
              {healthText}
            </p>
          )}
        </form>

        {/* LocalStorage Backup */}
        <div className="rounded-2xl border border-[#E7EAF2] bg-white p-6 shadow-2xs">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#8B7CF6]/12 text-[#8B7CF6]">
              <Database className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-[#172033]">
                LocalStorage Cache (Zustand)
              </h2>
              <p className="text-xs text-[#647087]">
                {projects.length} project(s) cached locally for instant reload recovery.
              </p>
            </div>
          </div>

          <div className="mt-5 flex flex-wrap gap-3">
            <button
              type="button"
              onClick={handleExportJson}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7EAF2] bg-white px-4 py-2 text-xs font-semibold text-[#172033] hover:bg-[#F8F9FC]"
            >
              <Download className="h-3.5 w-3.5 text-[#405CF5]" />
              <span>Export JSON Backup</span>
            </button>
            <button
              type="button"
              onClick={resetWorkspace}
              className="inline-flex items-center gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-xs font-semibold text-rose-700 hover:bg-rose-100"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              <span>Reset Demo Data</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
