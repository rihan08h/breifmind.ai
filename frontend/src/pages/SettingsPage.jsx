import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  Bot,
  CheckCircle2,
  CircleAlert,
  Copy,
  Database,
  Download,
  FileJson,
  LockKeyhole,
  Play,
  RefreshCw,
  Server,
  Settings2,
  ShieldCheck,
  Workflow,
  Wrench,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import {
  DEFAULT_BACKEND_URL,
  fetchAvailableModelsRemote,
  getBackendBaseUrl,
  probeMcpServersRemote,
  probeModelInferenceRemote,
} from '../services/api';
import {
  diagnosticReport,
  normalizeBackendUrl,
  parseHealth,
  summarizeRuntime,
} from '../utils/integrationHealth.mjs';

const panel = 'rounded-2xl border border-[#E7EAF2] bg-white p-5';
const primary =
  'inline-flex items-center justify-center gap-2 rounded-xl bg-[#405CF5] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#344EDB] disabled:opacity-50';
const secondary =
  'inline-flex items-center justify-center gap-2 rounded-xl border border-[#E7EAF2] bg-white px-3 py-2 text-sm font-medium text-[#34415A] hover:bg-[#F8F9FC] disabled:opacity-50';

function Heading({ icon: Icon, title, subtitle }) {
  return (
    <div className="mb-4 flex items-start gap-3">
      <div className="rounded-xl bg-[#EEF2FF] p-2.5 text-[#405CF5]">
        <Icon size={19} />
      </div>
      <div>
        <h2 className="font-semibold text-[#172033]">{title}</h2>
        <p className="mt-1 text-xs leading-relaxed text-[#647087]">
          {subtitle}
        </p>
      </div>
    </div>
  );
}

function Tag({ children, tone = 'neutral' }) {
  const toneClass =
    tone === 'good'
      ? 'bg-emerald-50 text-emerald-700'
      : tone === 'warn'
        ? 'bg-amber-50 text-amber-800'
        : tone === 'bad'
          ? 'bg-rose-50 text-rose-700'
          : 'bg-slate-100 text-slate-600';
  return (
    <span className={`rounded-full px-2.5 py-1 text-xs font-medium ${toneClass}`}>
      {children}
    </span>
  );
}

function Detail({ label, children }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#EEF0F5] py-3 last:border-0">
      <span className="text-sm text-[#647087]">{label}</span>
      <div className="min-w-0 break-all text-right text-sm font-medium text-[#172033]">
        {children}
      </div>
    </div>
  );
}

function downloadJson(name, data) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
  );
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function probeEndpoint(base, path, signal) {
  const res = await fetch(`${base}${path}`, {
    signal,
    cache: 'no-store',
    credentials: 'omit',
    redirect: 'error',
    headers: { Accept: 'application/json' },
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export default function SettingsPage() {
  const {
    projects,
    setApiBaseUrl,
    syncProjectsFromBackend,
    loadAgentStatus,
    loadCapabilities,
  } = useAppStore();

  const [urlInput, setUrlInput] = useState(() => getBackendBaseUrl());
  const [activeUrl, setActiveUrl] = useState(() => getBackendBaseUrl());
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [mcpBusy, setMcpBusy] = useState(false);
  const [modelsBusy, setModelsBusy] = useState(false);
  const [probeBusy, setProbeBusy] = useState(false);
  const [catalogue, setCatalogue] = useState(null);
  const [selectedModel, setSelectedModel] = useState('');
  const [modelProbe, setModelProbe] = useState(null);
  const [notice, setNotice] = useState('');
  const [synced, setSynced] = useState(false);
  const [confirmBackup, setConfirmBackup] = useState(false);
  const [tab, setTab] = useState('overview');

  const runId = useRef(0);
  const current = useRef(null);
  const locked = Boolean(import.meta.env.VITE_API_BASE_URL);

  const runtime = summarizeRuntime(result?.health, result?.diagnostics);
  const valid = Boolean(result?.health && result.base === activeUrl);
  const checked = result?.checkedAt;
  const report = diagnosticReport({ ...(result || {}), modelProbe });

  const inspect = useCallback(
    async (raw, apply = false, refreshMcp = false) => {
      const id = ++runId.current;
      current.current?.abort();
      setBusy(true);
      setNotice('');
      setSynced(false);
      setConfirmBackup(false);
      let base;
      const controller = new AbortController();
      current.current = controller;
      const timeout = setTimeout(() => controller.abort(), 35000);
      try {
        base = normalizeBackendUrl(raw);
        const start = performance.now();
        const health = parseHealth(
          await probeEndpoint(base, '/api/health', controller.signal)
        );
        const latencyMs = Math.round(performance.now() - start);
        let diagnostics = null;
        let diagnosticsError = false;
        try {
          diagnostics = await probeEndpoint(
            base,
            refreshMcp
              ? '/api/system/diagnostics?refresh=true'
              : '/api/system/diagnostics',
            controller.signal
          );
        } catch {
          diagnosticsError = true;
        }
        if (id !== runId.current) return;
        const safeHealth = {
          service: health.service,
          status: health.status,
          mcp_servers: health.mcp_servers,
          ai: {
            gemini_configured: health.ai?.gemini_configured,
            agent_sdk_ready: health.ai?.agent_sdk_ready,
            primary_model: health.ai?.primary_model,
            fallback_models: health.ai?.fallback_models,
            fallback_source: health.ai?.fallback_source,
          },
        };
        setResult({
          base,
          health: safeHealth,
          diagnostics,
          diagnosticsError,
          latencyMs,
          checkedAt: new Date().toISOString(),
        });
        const reportedModel =
          diagnostics?.provider?.active_model ||
          diagnostics?.provider?.primary_model ||
          health.ai?.primary_model ||
          '';
        setSelectedModel((prev) => prev || reportedModel);

        if (apply) {
          if (locked && base !== normalizeBackendUrl(getBackendBaseUrl())) {
            throw new Error('Backend URL is locked by VITE_API_BASE_URL.');
          }
          setApiBaseUrl(base);
          setActiveUrl(base);
          setUrlInput(base);
          try {
            await Promise.all([
              syncProjectsFromBackend(),
              loadAgentStatus(),
              loadCapabilities(),
            ]);
            if (id !== runId.current) return;
            setSynced(true);
            setNotice('Backend saved and project data synchronized.');
          } catch {
            if (id === runId.current) {
              setNotice(
                'Backend reachable, but project synchronization failed. Retry before exporting project data.'
              );
              setSynced(false);
            }
          }
        } else {
          setNotice('Live diagnostics completed.');
        }
      } catch (error) {
        if (id === runId.current) {
          setResult({
            base,
            checkedAt: new Date().toISOString(),
            error: true,
          });
          setNotice(
            error?.name === 'AbortError'
              ? 'Diagnostics request timed out or was cancelled.'
              : 'Unable to verify a BriefMind backend. Check the URL, CORS and server availability.'
          );
        }
      } finally {
        clearTimeout(timeout);
        if (id === runId.current) setBusy(false);
      }
    },
    [locked, setApiBaseUrl, syncProjectsFromBackend, loadAgentStatus, loadCapabilities]
  );

  useEffect(() => {
    inspect(getBackendBaseUrl());
    return () => {
      runId.current++;
      current.current?.abort();
    };
  }, [inspect]);

  const handleRefreshMcp = async () => {
    setMcpBusy(true);
    setNotice('');
    try {
      const mcp = await probeMcpServersRemote(true);
      setResult((prev) =>
        prev
          ? {
              ...prev,
              diagnostics: { ...(prev.diagnostics || {}), mcp },
              checkedAt: new Date().toISOString(),
            }
          : prev
      );
      await loadCapabilities().catch(() => {});
      setNotice('Live MCP server handshakes completed.');
    } catch (err) {
      setNotice(err?.response?.data?.detail || err.message || 'MCP probe failed.');
    } finally {
      setMcpBusy(false);
    }
  };

  const handleDiscoverModels = async () => {
    setModelsBusy(true);
    setNotice('');
    try {
      const data = await fetchAvailableModelsRemote();
      setCatalogue(data);
      if (data.status === 'ok' && data.models?.length > 0 && !selectedModel) {
        setSelectedModel(data.models[0].name);
      }
      setNotice(
        data.status === 'ok'
          ? `Discovered ${data.models.length} callable Gemini models from the configured API key.`
          : data.error || 'Model discovery failed.'
      );
    } catch (err) {
      setNotice(err?.response?.data?.detail || err.message || 'Model discovery failed.');
    } finally {
      setModelsBusy(false);
    }
  };

  const handleProbeInference = async () => {
    setProbeBusy(true);
    setNotice('');
    try {
      const probeRes = await probeModelInferenceRemote(selectedModel || null);
      setModelProbe(probeRes);
      setNotice(
        probeRes.status === 'ok'
          ? `Live inference succeeded on ${probeRes.model} in ${probeRes.latency_ms} ms.`
          : `Model probe failed on ${probeRes.model}: ${probeRes.error || probeRes.status}`
      );
    } catch (err) {
      setNotice(err?.response?.data?.detail || err.message || 'Model probe failed.');
    } finally {
      setProbeBusy(false);
    }
  };

  const tone = (value) =>
    ['Configured', 'Ready', 'Query OK', 'connected', 'ok'].includes(value)
      ? 'good'
      : ['Missing', 'Missing SDK', 'Unavailable', 'error', 'rate_limited', 'unavailable'].includes(
            value
          )
        ? 'bad'
        : 'neutral';

  const connectedMcpCount = runtime.servers.filter(
    (s) => s.status === 'connected'
  ).length;
  const totalToolsCount = runtime.servers.reduce(
    (acc, s) => acc + (Array.isArray(s.tools) ? s.tools.length : 0),
    0
  );

  const cards = [
    {
      icon: Server,
      label: 'API health',
      value: result?.health
        ? 'Reachable'
        : result?.error
          ? 'Unavailable'
          : 'Not checked',
      detail: result?.health
        ? `${result.latencyMs} ms browser round trip`
        : 'Check the backend endpoint',
      tone: result?.health ? 'good' : result?.error ? 'bad' : 'neutral',
    },
    {
      icon: Bot,
      label: 'AI provider',
      value: runtime.key,
      detail: modelProbe
        ? modelProbe.status === 'ok'
          ? `Live probe: ${modelProbe.latency_ms} ms (${modelProbe.model})`
          : `Probe failed: ${modelProbe.status}`
        : `Model: ${runtime.model}`,
      tone: modelProbe ? tone(modelProbe.status) : tone(runtime.key),
    },
    {
      icon: Workflow,
      label: 'MCP servers',
      value: runtime.servers.length
        ? `${connectedMcpCount}/${runtime.servers.length} connected`
        : 'Not checked',
      detail:
        totalToolsCount > 0
          ? `${totalToolsCount} live tools discovered`
          : 'Run MCP handshake to inspect tools',
      tone:
        runtime.servers.length === 0
          ? 'neutral'
          : connectedMcpCount === runtime.servers.length
            ? 'good'
            : 'warn',
    },
    {
      icon: Database,
      label: 'Database',
      value: runtime.database,
      detail:
        result?.diagnostics?.database?.engine
          ? `${result.diagnostics.database.engine}${
              runtime.databaseLatencyMs != null
                ? ` · ${runtime.databaseLatencyMs} ms`
                : ''
            }`
          : 'Engine not reported',
      tone: tone(runtime.database),
    },
  ];

  const tables = result?.diagnostics?.database?.tables || {};

  return (
    <main className="h-full overflow-y-auto bg-[#F5F7FB] px-4 py-6 sm:px-8">
      <div className="mx-auto max-w-7xl space-y-5">
        <header className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <p className="text-xs font-semibold tracking-widest text-[#405CF5]">
              BRIEFMIND / INTEGRATION CENTER
            </p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-[#172033]">
              AI Configuration &amp; Integration Center
            </h1>
            <p className="mt-1 text-sm text-[#647087]">
              Inspect live runtime diagnostics, MCP tool handshakes, model
              availability, and project exports.
            </p>
          </div>
          <button
            disabled={busy}
            onClick={() => inspect(activeUrl, false, true)}
            className={primary}
          >
            <RefreshCw size={16} className={busy ? 'animate-spin' : ''} />
            Refresh live diagnostics
          </button>
        </header>

        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {cards.map(({ icon: Icon, label, value, detail, tone: cardTone }) => (
            <div key={label} className={panel}>
              <Icon className="mb-3 text-[#405CF5]" size={21} />
              <p className="text-xs font-medium text-[#647087]">{label}</p>
              <p className="my-2 break-words text-lg font-semibold text-[#172033]">
                {value}
              </p>
              <p className="text-xs text-[#647087]">{detail}</p>
              <div className="mt-3">
                <Tag tone={cardTone}>
                  {cardTone === 'good'
                    ? 'Verified'
                    : cardTone === 'bad'
                      ? 'Needs attention'
                      : cardTone === 'warn'
                        ? 'Partial'
                        : 'Pending'}
                </Tag>
              </div>
            </div>
          ))}
        </div>

        <div
          className="flex flex-wrap gap-1 rounded-xl border border-[#E7EAF2] bg-white p-1"
          role="group"
          aria-label="Settings sections"
        >
          {[
            ['overview', 'Connection & runtime'],
            ['tools', 'MCP servers & models'],
            ['privacy', 'Privacy & exports'],
          ].map(([id, label]) => (
            <button
              key={id}
              aria-pressed={tab === id}
              onClick={() => setTab(id)}
              className={`rounded-lg px-4 py-2 text-sm font-medium ${
                tab === id
                  ? 'bg-[#EEF2FF] text-[#405CF5]'
                  : 'text-[#647087] hover:bg-slate-50'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {notice && (
          <p
            role="status"
            className="rounded-xl border border-[#E7EAF2] bg-white p-3 text-sm text-[#475569]"
          >
            {notice}
          </p>
        )}

        {checked && (
          <p className="text-xs text-[#647087]">
            Last check: {new Date(checked).toLocaleString()} ·{' '}
            {valid ? 'Active backend' : 'Candidate or unavailable backend'}
            {result?.diagnostics?.python_version
              ? ` · Python ${result.diagnostics.python_version}`
              : ''}
          </p>
        )}

        {tab === 'overview' && (
          <div className="grid gap-4 xl:grid-cols-2">
            <section className={panel}>
              <Heading
                icon={Server}
                title="Backend connection"
                subtitle="Test a candidate endpoint before saving. Testing never changes your active backend."
              />
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  inspect(urlInput, true);
                }}
                className="space-y-3"
              >
                <label
                  className="block text-xs font-semibold text-[#647087]"
                  htmlFor="backend-url"
                >
                  FastAPI base URL
                </label>
                <input
                  id="backend-url"
                  type="url"
                  required
                  disabled={locked || busy}
                  value={urlInput}
                  onChange={(e) => setUrlInput(e.target.value)}
                  placeholder={DEFAULT_BACKEND_URL}
                  className="w-full rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] p-3 text-sm text-[#172033]"
                />
                <p className="break-all text-xs text-[#647087]">
                  Active: {activeUrl}
                </p>
                {locked && (
                  <p className="text-xs text-amber-800">
                    Locked by deployment configuration (VITE_API_BASE_URL).
                  </p>
                )}
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => inspect(urlInput)}
                    className={secondary}
                  >
                    <Activity size={16} /> Test connection
                  </button>
                  <button type="submit" disabled={busy} className={primary}>
                    <CheckCircle2 size={16} />{' '}
                    {locked ? 'Sync projects' : 'Save & sync'}
                  </button>
                </div>
              </form>
            </section>

            <section className={panel}>
              <Heading
                icon={Bot}
                title="AI runtime & live inference probe"
                subtitle="Verify backend credentials and optionally execute a minimal real inference call."
              />
              <Detail label="Provider">{runtime.provider}</Detail>
              <Detail label="Active model">{runtime.model}</Detail>
              <Detail label="API credential">
                <Tag tone={tone(runtime.key)}>{runtime.key}</Tag>
              </Detail>
              <Detail label="Agent SDK">
                <Tag tone={tone(runtime.sdk)}>{runtime.sdk}</Tag>
              </Detail>
              <div className="mt-4 flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={selectedModel}
                  onChange={(e) => setSelectedModel(e.target.value)}
                  placeholder="Model name to probe"
                  className="min-w-[180px] flex-1 rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs text-[#172033]"
                />
                <button
                  type="button"
                  disabled={probeBusy || !valid}
                  onClick={handleProbeInference}
                  className={primary}
                >
                  <Play size={14} />
                  {probeBusy ? 'Probing...' : 'Test live inference'}
                </button>
              </div>
              {modelProbe && (
                <div className="mt-3 rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] p-3 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-[#172033]">
                      {modelProbe.model}
                    </span>
                    <Tag tone={tone(modelProbe.status)}>{modelProbe.status}</Tag>
                  </div>
                  {modelProbe.status === 'ok' ? (
                    <p className="mt-1.5 text-[#475569]">
                      Latency: {modelProbe.latency_ms} ms
                      {modelProbe.prompt_tokens != null
                        ? ` · Tokens: ${modelProbe.prompt_tokens} in / ${modelProbe.output_tokens ?? 0} out`
                        : ''}
                      {modelProbe.response_preview
                        ? ` · Reply: "${modelProbe.response_preview}"`
                        : ''}
                    </p>
                  ) : (
                    <p className="mt-1.5 text-rose-700">{modelProbe.error}</p>
                  )}
                </div>
              )}
            </section>

            <section className={panel}>
              <Heading
                icon={Database}
                title="Storage diagnostics"
                subtitle="Live SELECT 1 health check and table row counts from the backend database."
              />
              <Detail label="Engine">
                {result?.diagnostics?.database?.engine || 'Not reported'}
              </Detail>
              <Detail label="Read query">
                <Tag tone={tone(runtime.database)}>{runtime.database}</Tag>
              </Detail>
              <Detail label="Query latency">
                {runtime.databaseLatencyMs != null
                  ? `${runtime.databaseLatencyMs} ms`
                  : '—'}
              </Detail>
              <Detail label="Projects in DB">
                {tables.projects != null ? tables.projects : projects.length}
              </Detail>
              <Detail label="Agent conversations">
                {tables.agent_conversations != null
                  ? tables.agent_conversations
                  : '—'}
              </Detail>
              <Detail label="Generated builds">
                {tables.agent_builds != null ? tables.agent_builds : '—'}
              </Detail>
            </section>

            <section className={panel}>
              <Heading
                icon={Settings2}
                title="Installed backend SDKs"
                subtitle="Live Python module discovery on the running FastAPI process."
              />
              {Object.entries(report.packages).length > 0 ? (
                <div className="grid grid-cols-1 gap-x-6 sm:grid-cols-2">
                  {Object.entries(report.packages).map(([name, ok]) => (
                    <Detail key={name} label={name}>
                      <Tag tone={ok ? 'good' : 'neutral'}>
                        {ok ? 'Installed' : 'Not installed'}
                      </Tag>
                    </Detail>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-[#647087]">
                  Connect to the backend to inspect installed packages.
                </p>
              )}
            </section>
          </div>
        )}

        {tab === 'tools' && (
          <div className="grid gap-4 xl:grid-cols-2">
            <section className={panel}>
              <div className="mb-4 flex items-start justify-between gap-3">
                <Heading
                  icon={Workflow}
                  title="Live MCP server handshakes"
                  subtitle="Spawns each stdio MCP server, runs initialize + list_tools, and reports real tools."
                />
                <button
                  type="button"
                  disabled={mcpBusy || !valid}
                  onClick={handleRefreshMcp}
                  className={secondary}
                >
                  <RefreshCw size={14} className={mcpBusy ? 'animate-spin' : ''} />
                  Re-probe
                </button>
              </div>
              {runtime.servers.length > 0 ? (
                <div className="space-y-3">
                  {runtime.servers.map((s) => (
                    <div
                      key={s.name}
                      className="rounded-xl border border-[#E7EAF2] p-4"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <Server size={16} className="text-[#405CF5]" />
                          <h3 className="font-medium text-[#172033]">
                            {s.name}
                          </h3>
                          {s.server_name && (
                            <span className="text-xs text-[#647087]">
                              ({s.server_name})
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2">
                          {s.latency_ms != null && (
                            <span className="text-xs text-[#647087]">
                              {s.latency_ms} ms
                            </span>
                          )}
                          <Tag tone={tone(s.status)}>{s.status}</Tag>
                        </div>
                      </div>
                      {s.error && (
                        <p className="mt-2 text-xs text-rose-700">{s.error}</p>
                      )}
                      {Array.isArray(s.tools) && s.tools.length > 0 && (
                        <div className="mt-3 space-y-1.5">
                          <p className="text-[11px] font-semibold uppercase tracking-wide text-[#647087]">
                            Discovered tools ({s.tools.length})
                          </p>
                          <div className="flex flex-wrap gap-1.5">
                            {s.tools.map((tool) => (
                              <span
                                key={tool.name}
                                title={tool.description || tool.name}
                                className="inline-flex items-center gap-1 rounded-lg bg-[#F5F7FB] px-2 py-1 font-mono text-[11px] text-[#172033]"
                              >
                                <Wrench size={11} className="text-[#405CF5]" />
                                {tool.name}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-[#647087]">
                  No MCP server data received yet.
                </p>
              )}
            </section>

            <section className={panel}>
              <div className="mb-4 flex items-start justify-between gap-3">
                <Heading
                  icon={Bot}
                  title="Live model catalogue"
                  subtitle="Query the configured provider API to list callable models (no static fallback list)."
                />
                <button
                  type="button"
                  disabled={modelsBusy || !valid}
                  onClick={handleDiscoverModels}
                  className={secondary}
                >
                  <RefreshCw
                    size={14}
                    className={modelsBusy ? 'animate-spin' : ''}
                  />
                  Discover models
                </button>
              </div>
              {catalogue ? (
                catalogue.status === 'ok' ? (
                  <div className="max-h-[420px] divide-y divide-[#EEF0F5] overflow-y-auto">
                    {catalogue.models.map((m) => (
                      <div
                        key={m.name}
                        className="flex items-center justify-between gap-2 py-2.5 text-xs"
                      >
                        <div className="min-w-0">
                          <p className="truncate font-mono font-semibold text-[#172033]">
                            {m.name}
                          </p>
                          <p className="text-[11px] text-[#647087]">
                            {m.display_name}
                            {m.input_token_limit
                              ? ` · ${(m.input_token_limit / 1000).toFixed(0)}k ctx`
                              : ''}
                          </p>
                        </div>
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedModel(m.name);
                            setTab('overview');
                          }}
                          className="rounded-lg border border-[#E7EAF2] px-2.5 py-1 text-[11px] font-medium text-[#405CF5] hover:bg-[#F8F9FC]"
                        >
                          Select
                        </button>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-rose-700">{catalogue.error}</p>
                )
              ) : (
                <div className="space-y-2 text-xs text-[#647087]">
                  <p>
                    Active candidate chain:{' '}
                    <span className="font-mono text-[#172033]">
                      {(result?.health?.ai?.fallback_models || []).join(', ') ||
                        runtime.model}
                    </span>
                  </p>
                  <p>
                    Click <strong>Discover models</strong> to fetch the live
                    model list from Google Gemini for your configured key.
                  </p>
                </div>
              )}
            </section>
          </div>
        )}

        {tab === 'privacy' && (
          <div className="grid gap-4 xl:grid-cols-2">
            <section className={panel}>
              <Heading
                icon={ShieldCheck}
                title="Privacy & security posture"
                subtitle="Accurate disclosure of current backend controls."
              />
              <Detail label="API keys in browser">
                <Tag tone="good">Never exposed</Tag>
              </Detail>
              <Detail label="Project persistence">
                {result?.diagnostics?.database?.engine || 'Backend database'}
              </Detail>
              <Detail label="User authentication / RBAC">
                <Tag tone="warn">Pending Milestone 2</Tag>
              </Detail>
              <p className="mt-3 flex gap-2 text-xs text-amber-800">
                <CircleAlert size={16} className="shrink-0" />
                Keep this backend local until Milestone 2 adds JWT
                authentication and per-project isolation.
              </p>
            </section>

            <section className={panel}>
              <Heading
                icon={Database}
                title="Project JSON export"
                subtitle="Exports all project records currently synchronized from the backend."
              />
              <button
                disabled={busy}
                onClick={() => inspect(activeUrl, true)}
                className={secondary}
              >
                <RefreshCw size={16} /> Sync project records
              </button>
              <label className="mt-4 flex items-start gap-2 text-sm text-[#475569]">
                <input
                  type="checkbox"
                  checked={confirmBackup}
                  onChange={(e) => setConfirmBackup(e.target.checked)}
                />
                I understand this export may contain confidential client
                requirements.
              </label>
              <button
                disabled={!valid || !synced || !confirmBackup || busy}
                onClick={() => {
                  downloadJson('briefmind-projects.json', {
                    exportedAt: new Date().toISOString(),
                    projects: useAppStore.getState().projects,
                  });
                  setConfirmBackup(false);
                }}
                className={`${primary} mt-4`}
              >
                <Download size={16} /> Export project data
              </button>
            </section>
          </div>
        )}

        <section className={panel}>
          <Heading
            icon={FileJson}
            title="Diagnostic report"
            subtitle="Export an allowlisted runtime snapshot. No credentials, raw tool arguments or project content included."
          />
          <div className="flex flex-wrap gap-2">
            <button
              disabled={!result || busy}
              onClick={() =>
                downloadJson('briefmind-diagnostics.json', report)
              }
              className={secondary}
            >
              <Download size={16} /> Download report
            </button>
            <button
              disabled={!result || busy}
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(
                    JSON.stringify(report, null, 2)
                  );
                  setNotice('Diagnostic report copied.');
                } catch {
                  setNotice('Clipboard unavailable. Download the report instead.');
                }
              }}
              className={secondary}
            >
              <Copy size={16} /> Copy report
            </button>
          </div>
          <p className="mt-3 flex items-center gap-2 text-xs text-[#647087]">
            <LockKeyhole size={14} /> Diagnostics never expose API keys or
            execute generated application code.
          </p>
        </section>
      </div>
    </main>
  );
}
